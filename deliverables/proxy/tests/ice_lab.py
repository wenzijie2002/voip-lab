#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ICE / NAT 穿透的单机验证（不需要第二台机器）。

两个用例：
  ICE1  绑真实网卡 + --use-ice：验证 SDP 出现 a=candidate、ICE 协商成功、
        抓包里能看到 STUN 连通性检查、音频仍双向通。
  ICE2  绑回环 + --use-ice：验证程序的保护逻辑——自动关闭 ICE 并告警，
        但通话仍能建立（不能因为 ICE 不可用就拨不出去）。

说明：ICE 的候选地址是真实网卡地址，媒体不走回环，所以 ICE1 的抓包点在主网卡上，
不是 \\Device\\NPF_Loopback。

用法： python ice_lab.py
"""
import math
import os
import socket
import struct
import subprocess
import sys
import time
import wave
from datetime import datetime
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = Path(__file__).resolve().parent
PROXY_DIR = HERE.parent
GUI_DIR = PROXY_DIR.parent / "gui"
EXE_GUI = GUI_DIR / "guiua.exe"
WIRESHARK = Path(os.environ.get("WIRESHARK_DIR", r"C:\Program Files\Wireshark"))
DUMPCAP = WIRESHARK / "dumpcap.exe"
TSHARK = WIRESHARK / "tshark.exe"
CNW = 0x08000000
PROXY_PORT = 15060

ROWS = []
CASE = ["-"]


def record(ok, name, detail=""):
    ROWS.append((ok, CASE[0], name, detail))
    print(("  [通过] " if ok else "  [失败] ") + name + ("  —— " + detail if detail else ""))


# ------------------------------------------------------------------ 网络探测

def primary_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    finally:
        s.close()


def adapter_name_for(ip):
    """从 ipconfig 里找出持有该 IP 的适配器名，如 'WLAN'。"""
    try:
        r = subprocess.run(["ipconfig"], capture_output=True, text=True,
                           encoding="gbk", errors="replace", creationflags=CNW)
    except Exception:
        return None
    cur, hit = None, None
    for line in (r.stdout or "").splitlines():
        if line and not line.startswith(" ") and line.rstrip().endswith(":"):
            cur = line.strip().rstrip(":")
        if ip in line and cur:
            hit = cur
    if not hit:
        return None
    return hit.split()[-1]      # "无线局域网适配器 WLAN" → "WLAN"


def iface_for(name):
    """把适配器名映射成 dumpcap 的接口名。"""
    if not name:
        return None
    r = subprocess.run([str(TSHARK), "-D"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", creationflags=CNW)
    for line in (r.stdout or "").splitlines():
        if "(%s)" % name in line:
            return line.split()[1]
    return None


# ------------------------------------------------------------------ 音频

def make_tone(path, freq, seconds=3.0, rate=8000, amp=5200):
    n = int(rate * seconds)
    with wave.open(str(path), "wb") as w:
        w.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        w.writeframes(struct.pack("<%dh" % n,
                                  *[int(round(amp * math.sin(math.tau * freq * i / rate)))
                                    for i in range(n)]))


def goertzel(samples, rate, freq):
    n = len(samples)
    k = int(0.5 + n * freq / rate)
    c = 2.0 * math.cos(2.0 * math.pi * k / n)
    s1 = s2 = 0.0
    for x in samples:
        s0 = x + c * s1 - s2
        s2, s1 = s1, s0
    return math.sqrt(max(s1 * s1 + s2 * s2 - c * s1 * s2, 0.0))


def dominant(path):
    with wave.open(str(path), "rb") as w:
        rate, n, ch = w.getframerate(), w.getnframes(), w.getnchannels()
        data = w.readframes(n)
    vals = struct.unpack("<%dh" % (len(data) // 2), data)
    if ch > 1:
        vals = vals[::ch]
    if not vals:
        return 0, 0.0
    seg = vals[int(rate * 0.8): int(rate * 0.8) + int(rate * 0.6)]
    rms = math.sqrt(sum(v * v for v in seg) / max(1, len(seg)))
    best, mag = 0, -1.0
    for f in range(200, 1205, 5):
        m = goertzel(seg, rate, f)
        if m > mag:
            best, mag = f, m
    return best, rms


# ------------------------------------------------------------------ 进程

def start_proxy(rundir, bind_ip="0.0.0.0"):
    log = rundir / "proxy.jsonl"
    con = open(rundir / "proxy-console.txt", "wb")
    p = subprocess.Popen([sys.executable, "-u", str(PROXY_DIR / "sipproxy.py"),
                          "--ip", bind_ip, "--port", str(PROXY_PORT),
                          "--domain", "example.com", "--log", str(log), "--quiet"],
                         cwd=str(PROXY_DIR), stdout=con, stderr=subprocess.STDOUT,
                         creationflags=CNW)
    time.sleep(0.8)
    return p, con


def start_capture(rundir, iface, seconds=20, ports=(14000, 14100)):
    pcap = rundir / "ice.pcapng"
    con = open(rundir / "dumpcap.txt", "wb")
    filt = "udp and (port %d or port 15070 or port 15071 or portrange %d-%d)" % (
        PROXY_PORT, ports[0], ports[1])
    p = subprocess.Popen([str(DUMPCAP), "-i", iface, "-f", filt, "-w", str(pcap),
                          "-a", "duration:%d" % seconds, "-q"],
                         stdout=con, stderr=subprocess.STDOUT, creationflags=CNW)
    time.sleep(0.8)
    return p, con, pcap


def run_gui(name, rundir, port, rtp, user, bind_ip, srv_ip, extra):
    log = rundir / (name + ".log")
    con = open(rundir / (name + "-console.txt"), "wb")
    args = [str(EXE_GUI), "--local-port", str(port), "--rtp-port", str(rtp),
            "--ip", bind_ip, "--null-audio", "--hidden",
            "--user", user, "--domain", "example.com",
            "--registrar", "sip:%s:%d" % (srv_ip, PROXY_PORT),
            "--proxy", "sip:%s:%d" % (srv_ip, PROXY_PORT),
            "--log", str(log), "--exit-after-ms", "18000"] + extra
    p = subprocess.Popen(args, cwd=str(rundir), stdin=subprocess.DEVNULL,
                         stdout=con, stderr=subprocess.STDOUT, creationflags=CNW)
    return p, con, log


def wait_text(path, needle, timeout=12):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if needle in Path(path).read_text(encoding="utf-8", errors="replace"):
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


# ------------------------------------------------------------------ 用例

def case_ice1(rundir):
    print("\n[ICE1] 绑真实网卡 + --use-ice")
    d = rundir / "ice1-lan"
    d.mkdir(exist_ok=True)
    ip = primary_ip()
    adapter = adapter_name_for(ip)
    print("  本机主地址 %s（适配器 %s）" % (ip, adapter))
    print("  注意：同机两个实例互发时流量走回环，抓包点用 NPF_Loopback")
    record(bool(ip), "识别到本机主地址", "%s（%s）" % (ip, adapter))
    # 本机自连：即使绑的是网卡地址，Windows 也会把流量送回环，故抓包点仍是 Loopback
    iface = r"\Device\NPF_Loopback"

    make_tone(d / "tone-440.wav", 440)
    make_tone(d / "tone-660.wav", 660)

    cap = capcon = pcap = None
    if iface:
        cap, capcon, pcap = start_capture(d, iface)
    proxy, proxycon = start_proxy(d, ip)   # 代理也要绑真实地址，否则 Via/Record-Route 会是 0.0.0.0
    pa = pb = None
    ca = cb = None
    try:
        pb, cb, blog = run_gui("B", d, 15071, 14010, "b", ip, ip,
                               ["--auto-answer", "--use-ice",
                                "--play-wav", "tone-660.wav", "--record", "B-recv.wav",
                                "--talk-ms", "8000"])
        time.sleep(0.6)
        pa, ca, alog = run_gui("A", d, 15070, 14000, "a", ip, ip,
                               ["--auto-caller", "--uri", "sip:b@example.com",
                                "--use-ice", "--play-wav", "tone-440.wav",
                                "--record", "A-recv.wav", "--talk-ms", "5000"])
        record(wait_text(alog, "注册状态：已注册", 10), "GUI 注册成功（LAN IP）")
        record(wait_text(alog, "通话已建立", 15), "通话建立")
        record(wait_text(blog, "通话已建立", 15), "被叫通话建立")
        pa.wait(timeout=30)
        pb.wait(timeout=30)
    finally:
        for c in (ca, cb):
            if c:
                c.close()
        proxy.terminate()
        try:
            proxy.wait(timeout=5)
        except Exception:
            proxy.kill()
        proxycon.close()
        if cap:
            try:
                cap.wait(timeout=25)
            except Exception:
                cap.kill()
            capcon.close()

    la = (d / "A.log").read_text(encoding="utf-8", errors="replace")
    lb = (d / "B.log").read_text(encoding="utf-8", errors="replace")
    record("NAT 穿透：ICE=开" in la, "日志记录 ICE 已开启")
    record("a=candidate" in la, "SDP 中出现 a=candidate 候选地址",
           "候选行数 %d" % la.count("a=candidate"))
    record("ICE negotiation success" in la and "ICE negotiation success" in lb,
           "两端 ICE 协商成功")
    record("媒体状态：收发中" in la and "媒体状态：收发中" in lb, "两端媒体收发中")

    for name, want in (("A-recv.wav", 660), ("B-recv.wav", 440)):
        p = d / name
        if p.exists() and p.stat().st_size > 2000:
            f, rms = dominant(p)
            record(abs(f - want) <= 15 and rms > 200,
                   "%s 主频 %.0f Hz（期望 %d）" % (name, f, want), "RMS %.0f" % rms)
        else:
            record(False, "%s 已生成" % name)

    if pcap and pcap.exists():
        r = subprocess.run([str(TSHARK), "-n", "-r", str(pcap), "-Y", "stun",
                            "-T", "fields", "-e", "frame.number"],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", creationflags=CNW)
        n = len([x for x in (r.stdout or "").splitlines() if x.strip()])
        record(n > 0, "抓包中出现 STUN 连通性检查报文", "%d 条" % n)
        r2 = subprocess.run([str(TSHARK), "-n", "-r", str(pcap), "-q", "-z", "rtp,streams"],
                            capture_output=True, text=True, encoding="utf-8",
                            errors="replace", creationflags=CNW)
        (d / "rtp-streams.txt").write_text(r2.stdout or "", encoding="utf-8")


def case_ice2(rundir):
    print("\n[ICE2] 绑回环 + --use-ice：应自动关闭 ICE 且通话不受影响")
    d = rundir / "ice2-loopback"
    d.mkdir(exist_ok=True)
    make_tone(d / "tone-660.wav", 660)
    proxy, proxycon = start_proxy(d, "127.0.0.1")
    pa = pb = None
    ca = cb = None
    try:
        pb, cb, blog = run_gui("B", d, 15071, 14010, "b", "127.0.0.1", "127.0.0.1",
                               ["--auto-answer", "--use-ice"])
        time.sleep(0.6)
        pa, ca, alog = run_gui("A", d, 15070, 14000, "a", "127.0.0.1", "127.0.0.1",
                               ["--auto-caller", "--uri", "sip:b@example.com",
                                "--use-ice", "--talk-ms", "3000"])
        record(wait_text(alog, "通话已建立", 15), "通话仍能建立")
        pa.wait(timeout=30)
        pb.wait(timeout=30)
    finally:
        for c in (ca, cb):
            if c:
                c.close()
        proxy.terminate()
        try:
            proxy.wait(timeout=5)
        except Exception:
            proxy.kill()
        proxycon.close()

    la = (d / "A.log").read_text(encoding="utf-8", errors="replace")
    record("已自动关闭 ICE/TURN" in la, "检测到回环绑定并自动关闭 ICE",
           "日志有告警" if "已自动关闭" in la else "未告警")
    record("媒体状态：收发中" in la, "媒体仍正常收发")


def main():
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    rundir = PROXY_DIR / "runs" / (stamp + "-ice")
    rundir.mkdir(parents=True, exist_ok=True)
    print("输出目录：%s" % rundir)

    t0 = time.time()
    CASE[0] = "ICE1"
    case_ice1(rundir)
    CASE[0] = "ICE2"
    case_ice2(rundir)

    ok = all(r[0] for r in ROWS)
    lines = ["%s\t%s\t%s\t%s" % ("PASS" if r[0] else "FAIL", r[1], r[2], r[3]) for r in ROWS]
    (rundir / "summary.txt").write_text("\n".join(lines), encoding="utf-8")
    print("\n结果：%s（%d 项，耗时 %.1f s）" % ("全部通过" if ok else "存在失败",
                                              len(ROWS), time.time() - t0))
    print("汇总：%s" % (rundir / "summary.txt"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
