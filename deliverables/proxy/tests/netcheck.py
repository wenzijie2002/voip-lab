#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""两机联调自检：判断"要不要 STUN/TURN"。

在**两台机器上各跑一次**，然后按输出决定联调方案。

做三件事：
  1. 列出本机网卡、IP、掩码、网关，标出哪些是私网地址；
  2. 用 STUN Binding 请求探测 NAT：换三个本地端口问同一个 STUN 服务器，
     比较它看到的公网端口——
        每次端口相同   → 锥形 NAT（endpoint-independent），打洞有机会
        每次端口不同   → 对称 NAT，必须 TURN
        公网 IP = 本机 IP → 没有 NAT
  3. 给 --peer，判断是否同网段，并 ping 一下。

用法：
    python netcheck.py
    python netcheck.py --peer 10.29.188.137
    python netcheck.py --stun stun.l.google.com:19302

注意：STUN 探测需要能访问外网 UDP。若被防火墙/代理拦截，结论会是"无法判定"，
这本身也是有用信息（说明该网络对 UDP 不友好，联调多半要 TURN over TCP）。
"""
import argparse
import os
import re
import socket
import struct
import subprocess
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

CNW = 0x08000000
STUN_SERVERS = [
    "stun.l.google.com:19302",
    "stun.miwifi.com:3478",
    "stun.qq.com:3478",
]


def is_private(ip):
    parts = [int(x) for x in ip.split(".")]
    return (parts[0] == 10
            or (parts[0] == 172 and 16 <= parts[1] <= 31)
            or (parts[0] == 192 and parts[1] == 168)
            or parts[0] == 127
            or (parts[0] == 169 and parts[1] == 254))


def is_proxy_fake(ip):
    """Clash/Mihomo 一类 TUN 代理常用的 fake-IP 段。"""
    return ip.startswith("198.18.") or ip.startswith("198.19.")


def pick_primary(nics):
    """优先选真实网卡：排除代理 TUN、VMware、vEthernet、蓝牙。"""
    skip = ("mihomo", "vmware", "vethernet", "蓝牙", "bluetooth", "loopback")
    for n in nics:
        name = n["adapter"].lower()
        if any(k in name for k in skip):
            continue
        if is_proxy_fake(n["ip"]):
            continue
        if n["ip"].startswith("127."):
            continue
        return n["ip"]
    return nics[0]["ip"] if nics else ""


def parse_ipconfig():
    """返回 [(适配器, ip, mask, gateway)]，用 GBK 解码中文 Windows 输出。"""
    try:
        r = subprocess.run(["ipconfig"], capture_output=True, text=True,
                           encoding="gbk", errors="replace", creationflags=CNW)
    except Exception:
        return []
    out = r.stdout or ""
    items, cur = [], None
    for line in out.splitlines():
        if line and not line.startswith(" ") and line.rstrip().endswith(":"):
            name = line.strip().rstrip(":")
            cur = {"adapter": name, "ip": None, "mask": None, "gw": None}
            items.append(cur)
            continue
        if cur is None:
            continue
        if "IPv4" in line and ":" in line:
            m = re.search(r"(\d+\.\d+\.\d+\.\d+)", line)
            if m:
                cur["ip"] = m.group(1)
        elif ("子网掩码" in line or "Subnet" in line) and ":" in line:
            m = re.search(r"(\d+\.\d+\.\d+\.\d+)", line)
            if m:
                cur["mask"] = m.group(1)
        elif ("默认网关" in line or "Default Gateway" in line) and ":" in line:
            m = re.search(r"(\d+\.\d+\.\d+\.\d+)", line)
            if m:
                cur["gw"] = m.group(1)
    return [x for x in items if x.get("ip")]


# ------------------------------------------------------------------ STUN

def stun_binding(host, port, timeout=2.0):
    """发一个 Binding Request，返回 (映射IP, 映射端口, 本地端口)。失败抛异常。"""
    tid = os.urandom(12)
    req = struct.pack(">HHI", 0x0001, 0, 0x2112A442) + tid
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("", 0))
    s.settimeout(timeout)
    try:
        local_port = s.getsockname()[1]
        s.sendto(req, (host, port))
        data, _ = s.recvfrom(2048)
    finally:
        s.close()

    if len(data) < 20:
        raise ValueError("响应过短")
    msg_type, msg_len, cookie = struct.unpack(">HHI", data[:8])
    if cookie != 0x2112A442:
        raise ValueError("不是 STUN 响应")
    off = 20
    while off + 4 <= len(data):
        atype, alen = struct.unpack(">HH", data[off:off + 4])
        val = data[off + 4: off + 4 + alen]
        if atype == 0x0020 and alen >= 8:          # XOR-MAPPED-ADDRESS
            fam = val[1]
            xport = struct.unpack(">H", val[2:4])[0] ^ 0x2112
            if fam == 0x01:
                xip = bytes(a ^ b for a, b in zip(val[4:8], struct.pack(">I", 0x2112A442)))
                return socket.inet_ntoa(xip), xport, local_port
        if atype == 0x0001 and alen >= 8:          # MAPPED-ADDRESS（旧）
            port_ = struct.unpack(">H", val[2:4])[0]
            return socket.inet_ntoa(val[4:8]), port_, local_port
        off += 4 + alen + ((4 - alen % 4) % 4)
    raise ValueError("响应里没有 MAPPED-ADDRESS")


def probe_nat(server_spec):
    host, _, port_s = server_spec.partition(":")
    port = int(port_s or 3478)
    print("  STUN 服务器：%s:%d" % (host, port))
    try:
        ip = socket.gethostbyname(host)
    except Exception as e:
        print("  [X] 域名解析失败：%s（可能没有外网 DNS）" % e)
        return "unknown", []

    results = []
    for i in range(3):
        try:
            mapped_ip, mapped_port, local_port = stun_binding(ip, port)
            print("    第 %d 次：本地端口 %-6d → 公网 %s:%d" % (i + 1, local_port, mapped_ip, mapped_port))
            results.append((local_port, mapped_ip, mapped_port))
        except Exception as e:
            print("    第 %d 次失败：%r" % (i + 1, e))
        time.sleep(0.3)

    if not results:
        return "unknown", []
    if len(set(r[2] for r in results)) == 1 and len(results) >= 2:
        return "cone", results
    if len(set(r[1] for r in results)) == 1:
        return "symmetric", results
    return "unknown", results


# ------------------------------------------------------------------ 主流程

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--peer", default="", help="对端机器的 IP，可选")
    ap.add_argument("--stun", default=STUN_SERVERS[0], help="STUN 服务器 host:port")
    args = ap.parse_args()

    print("=" * 68)
    print("两机联调自检 · %s" % time.strftime("%Y-%m-%d %H:%M:%S"))
    print("=" * 68)

    nics = parse_ipconfig()
    print("\n[1] 本机网卡")
    for n in nics:
        if is_proxy_fake(n["ip"]):
            tag = "代理TUN"
        elif is_private(n["ip"]):
            tag = "私网"
        else:
            tag = "公网"
        print("  %-22s %-16s 掩码 %-16s 网关 %-16s %s"
              % (n["adapter"][:22], n["ip"], n["mask"] or "-", n["gw"] or "-", tag))
    if not nics:
        print("  （没解析到，请手动看 ipconfig）")

    primary = pick_primary(nics)
    print("\n[2] 本机主地址判定：%s（%s）" % (primary, "私网，可能在大 NAT 后" if is_private(primary) else "公网"))

    if any(is_proxy_fake(n["ip"]) for n in nics):
        print("\n  !! 检测到 198.18/198.19（代理 TUN 的 fake-IP 段）。")
        print("     若正开着 Clash/V2Ray 之类，STUN 看到的是代理出口，不是校园网 NAT。")
        print("     要测真实 NAT，请先退出代理再跑本脚本。")

    print("\n[3] NAT 类型探测（换 3 个本地端口问同一个 STUN）")
    kind, results = probe_nat(args.stun)

    print("\n[4] 结论")
    if kind == "cone":
        print("  → 锥形 NAT：两台机器都是这种类型时，ICE 打洞大概率成功，配 STUN 即可。")
        print("     建议：双方都加 --use-ice --stun-srv <公网 STUN>，不需要 TURN。")
    elif kind == "symmetric":
        print("  → 对称 NAT：换端口就换映射，打洞基本不通。")
        if any(is_proxy_fake(n["ip"]) for n in nics):
            print("     （注意：本次结果可能由代理造成，请关代理后复测再定论）")
        print("     建议：必须部署 TURN（媒体中继），或改用 TCP 443 的 TURN。")
    else:
        print("  → 无法判定。可能是：没有公网 UDP、STUN 被拦、或本机多网卡选错出口。")
        print("     建议：先确认能访问外网；若校园网封 UDP，直接按 TURN over TCP 准备。")

    if args.peer:
        print("\n[5] 对端 %s" % args.peer)
        same = False
        for n in nics:
            if not n["mask"]:
                continue
            try:
                a = struct.unpack(">I", socket.inet_aton(n["ip"]))[0]
                b = struct.unpack(">I", socket.inet_aton(args.peer))[0]
                m = struct.unpack(">I", socket.inet_aton(n["mask"]))[0]
                if (a & m) == (b & m):
                    same = True
                    print("  与本机 %s 同网段（掩码 %s）" % (n["ip"], n["mask"]))
                    break
            except Exception:
                pass
        if not same:
            print("  与本机不在同一网段（或掩码解析失败）")
        try:
            r = subprocess.run(["ping", "-n", "2", "-w", "1000", args.peer],
                               capture_output=True, text=True, encoding="gbk",
                               errors="replace", creationflags=CNW)
            ok = ("TTL=" in (r.stdout or "")) or ("字节=" in (r.stdout or ""))
            print("  ping：%s" % ("通" if ok else "不通（可能被防火墙拦 ICMP，不代表 SIP 不通）"))
            if same and ok:
                print("  → 同网段且可 ping：不需要 STUN/TURN，直接写对方内网 IP 即可。")
        except Exception as e:
            print("  ping 执行失败：%r" % e)

    print("\n[6] 下一步")
    print("  1) 两台机器都跑一次本脚本，把结论对照看；")
    print("  2) 同网段 → 直接联调，代理跑在其中一台上，UA 绑各自网卡地址；")
    print("  3) 跨 NAT 且都是锥形 → 双方加 --use-ice --stun-srv；")
    print("  4) 出现对称 NAT → 部署 TURN，双方加 --use-ice --use-turn --turn-srv ...")
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
