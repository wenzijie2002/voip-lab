#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""最小 SIP 代理服务器 + 注册服务器（RFC 3261 子集），用于课程实验的"有代理"模型。

实现的四件事：
  1. REGISTER：把 AoR（sip:user@domain）映射到真实 Contact（ip:port），写入位置表；
                 支持 expires=0 注销与超时老化。
  2. 请求转发：INVITE / ACK / BYE / CANCEL / OPTIONS / MESSAGE
                 - 目标域名是本代理的域 → 查位置表（这就是"定位服务"）
                 - 否则按 Request-URI 的 host:port 直接转发
  3. Via 与 Record-Route：
                 - 转发时在栈顶压入自己的 Via（RFC 3261 8.1.1.7）
                 - INVITE 额外插 Record-Route，使后续 ACK/BYE 仍经过代理
  4. 响应回送：按栈顶 Via 的 branch 找到上游地址，剥掉自己的 Via 再转发。

不做什么（写清楚，避免误解）：
  - 不做鉴权（无 401/407），不做媒体中转（RTP 仍端到端），不做 TCP/TLS，
    不做 fork（同一 AoR 多个 Contact 只取最新一个），不做完整事务状态机
    （依赖两端重传，回环环境下足够）。

用法：
    python sipproxy.py --port 15060 --domain example.com --log proxy.jsonl
"""

import argparse
import hashlib
import json
import os
import random
import re
import socket
import string
import sys
import threading
import time

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


# ----------------------------------------------------------------- 报文解析

def parse_message(data):
    """返回 (start_line, [(name, value), ...], body)"""
    text = data.decode("utf-8", "replace")
    head, _, body = text.partition("\r\n\r\n")
    lines = head.split("\r\n")
    start = lines[0].strip()
    headers = []
    for ln in lines[1:]:
        if not ln:
            continue
        if ln[0] in " \t" and headers:          # header folding
            name, value = headers[-1]
            headers[-1] = (name, value + " " + ln.strip())
        elif ":" in ln:
            name, value = ln.split(":", 1)
            headers.append((name.strip(), value.strip()))
    return start, headers, body


def hdr_all(headers, name):
    return [v for (k, v) in headers if k.lower() == name.lower()]


def hdr_first(headers, name, default=""):
    for k, v in headers:
        if k.lower() == name.lower():
            return v
    return default


def parse_uri(uri):
    """解析 sip:user@host:port;params → dict(user, host, port)"""
    m = re.match(r"sips?:([^@;>\s]+)@([^;:>\s]+)(?::(\d+))?", uri.strip())
    if not m:
        m = re.match(r"sips?:([^;:>\s]+)(?::(\d+))?", uri.strip())
        if not m:
            return None
        return {"user": "", "host": m.group(1), "port": int(m.group(2)) if m.group(2) else 5060}
    return {
        "user": m.group(1),
        "host": m.group(2),
        "port": int(m.group(3)) if m.group(3) else 5060,
    }


def parse_contact(value):
    """<sip:a@127.0.0.1:15070;ob>;expires=300 → (uri, expires)"""
    m = re.search(r"<([^>]+)>", value)
    uri = m.group(1) if m else value.split(";")[0].strip()
    em = re.search(r"expires\s*=\s*(\d+)", value, re.I)
    return uri, (int(em.group(1)) if em else None)


def new_branch():
    return "z9hG4bK" + "".join(random.choice(string.hexdigits.lower()) for _ in range(16))


def branch_of(via_value):
    m = re.search(r"branch\s*=\s*([^;\s,]+)", via_value, re.I)
    return m.group(1) if m else ""


# ----------------------------------------------------------------- 代理本体

class SipProxy:
    def __init__(self, ip, port, domain, logpath, verbose=True, *, exclusive=False):
        self.ip = ip
        self.port = port
        self.domain = domain
        self.logpath = logpath
        self.verbose = verbose
        self.loc = {}          # user(lower) -> dict(host, port, uri, expires, aor, contact_raw)
        self.txns = {}         # branch(ours) -> dict(addr, method, callid, created)
        self.lock = threading.Lock()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            # The integrated Windows host must never steal another proxy's port.
            opt = socket.SO_EXCLUSIVEADDRUSE if exclusive else socket.SO_REUSEADDR
            self.sock.setsockopt(socket.SOL_SOCKET, opt, 1)
            self.sock.bind((ip, port))
        except OSError:
            self.sock.close()
            raise
        self.logf = open(logpath, "a", encoding="utf-8") if logpath else None
        self.stats = {"register": 0, "invite": 0, "bye": 0, "ack": 0, "other": 0,
                      "responses": 0, "not_found": 0}
        self.log("start", note="%s:%d domain=%s" % (ip, port, domain))

    # -------------------------------------------------------------- 日志

    def log(self, kind, **kw):
        rec = {"ts": time.strftime("%H:%M:%S"), "kind": kind}
        rec.update(kw)
        line = json.dumps(rec, ensure_ascii=False)
        if self.logf:
            self.logf.write(line + "\n")
            self.logf.flush()
        if self.verbose:
            brief = " ".join("%s=%s" % (k, v) for k, v in kw.items() if k in
                             ("method", "status", "src", "dst", "ruri", "user", "vias", "note"))
            print("[%s] %-8s %s" % (rec["ts"], kind, brief), flush=True)

    # -------------------------------------------------------------- 主循环

    def run(self):
        while True:
            try:
                data, addr = self.sock.recvfrom(65535)
            except OSError:
                break
            try:
                self.handle(data, addr)
            except Exception as exc:                       # 不让单包异常搞死代理
                self.log("error", src="%s:%d" % addr, note=repr(exc))

    def handle(self, data, addr):
        start, headers, body = parse_message(data)
        if start.upper().startswith("SIP/2.0"):
            self.on_response(start, headers, body, addr)
        else:
            self.on_request(start, headers, body, addr)

    # -------------------------------------------------------------- 请求

    def on_request(self, start, headers, body, addr):
        parts = start.split()
        if len(parts) < 3:
            return
        method, ruri = parts[0].upper(), parts[1]
        callid = hdr_first(headers, "Call-ID")
        cseq = hdr_first(headers, "CSeq")
        src = "%s:%d" % addr

        if method == "REGISTER":
            self.stats["register"] += 1
            self.on_register(start, headers, ruri, addr)
            self.log("register", method=method, src=src, ruri=ruri, callid=callid)
            return

        if method == "INVITE":
            self.stats["invite"] += 1
        elif method == "BYE":
            self.stats["bye"] += 1
        elif method == "ACK":
            self.stats["ack"] += 1
        else:
            self.stats["other"] += 1

        target, note = self.resolve(ruri, headers, method)
        if target is None:
            # RFC 3261：ACK 永远不能被响应。给 ACK 回错误会触发对端补发 ACK，
            # 形成 ACK↔404 的无限循环（实测 1.2 秒打了 4070 个包）。
            if method == "ACK":
                self.log("drop-ack", src=src, ruri=ruri, note=note)
                return
            if method == "CANCEL":
                self.send_simple_response(481, "Call/Transaction Does Not Exist", headers, addr)
                self.log("481", method=method, src=src, ruri=ruri, note=note)
                return
            self.stats["not_found"] += 1
            self.send_simple_response(404, "Not Found", headers, addr)
            self.log("404", method=method, src=src, ruri=ruri, note=note)
            return

        # 组装转发报文：Via 在栈顶；INVITE 插 Record-Route
        # 同一事务的重传、CANCEL 和非 2xx ACK 必须沿用 INVITE 的下游分支。
        via = hdr_first(headers, "Via")
        original = branch_of(via)
        parts = cseq.split()
        key = (addr, original, callid, parts[0] if parts else "")
        branch = ("z9hG4bK" + hashlib.sha256(repr(key).encode()).hexdigest()[:32]
                  if original else new_branch())
        hops = hdr_first(headers, "Max-Forwards", "70")
        if not hops.isdigit() or int(hops) <= 0:
            if method != "ACK":
                self.send_simple_response(483, "Too Many Hops", headers, addr)
            return
        our_via = "SIP/2.0/UDP %s:%d;branch=%s;rport" % (self.ip, self.port, branch)
        new_headers = [("Via", our_via), ("Max-Forwards", str(int(hops)-1))]
        if method == "INVITE":
            new_headers.append(("Record-Route", "<sip:%s:%d;lr>" % (self.ip, self.port)))

        # 松路由：请求若带着指向本代理的 Route，要剥掉再按 R-URI 发
        for k, v in headers:
            if k.lower() == "max-forwards":
                continue
            if k.lower() == "route":
                remain = [x for x in v.split(",")
                          if not self._route_is_me(x)]
                if remain:
                    new_headers.append((k, ",".join(x.strip() for x in remain)))
                continue
            new_headers.append((k, v))

        out = self.serialize(start, new_headers, body)
        self.sock.sendto(out, target)

        with self.lock:
            self.txns[(branch, method)] = {"addr": addr, "method": method,
                                 "callid": callid, "created": time.time()}

        self.log("forward", method=method, src=src,
                 dst="%s:%d" % target, ruri=ruri, user=note, callid=callid,
                 cseq=cseq, vias=len(hdr_all(new_headers, "Via")))
        self.gc()

    def _route_is_me(self, route_entry):
        # Route 常见形式是 <sip:127.0.0.1:15060;lr>，parse_uri 不认尖括号，先剥掉
        s = route_entry.strip()
        m = re.search(r"<([^>]+)>", s)
        if m:
            s = m.group(1)
        u = parse_uri(s)
        return bool(u) and u["host"] == self.ip and u["port"] == self.port

    def resolve(self, ruri, headers, method):
        """返回 (host, port) 或 (None, 说明)"""
        u = parse_uri(ruri)
        if not u:
            return None, "bad-ruri"

        # Request-URI 指向本代理 → 查位置表（README 里说的"定位服务"）
        if u["host"] == self.domain or (u["host"] == self.ip and u["port"] == self.port):
            user = u["user"].lower()
            entry = self.loc.get(user)
            if not entry:
                return None, "no-registration:%s" % user
            if entry["expires"] < time.time():
                self.loc.pop(user, None)
                return None, "expired:%s" % user
            return (entry["host"], entry["port"]), user

        # 否则按 R-URI 直发（in-dialog 的 ACK/BYE 通常走这里）
        return (u["host"], u["port"]), u["user"]

    # -------------------------------------------------------------- 响应

    def on_response(self, start, headers, body, addr):
        vias = hdr_all(headers, "Via")
        if not vias:
            return
        branch = branch_of(vias[0])
        with self.lock:
            txn = self.txns.get((branch, hdr_first(headers, "CSeq").split()[-1].upper()))
        if not txn:
            self.log("orphan-response", status=start, src="%s:%d" % addr, note="no-txn")
            return

        new_headers = []
        dropped = False
        for k, v in headers:
            if k.lower() == "via" and not dropped:
                dropped = True          # 剥掉自己的 Via
                continue
            new_headers.append((k, v))

        out = self.serialize(start, new_headers, body)
        self.sock.sendto(out, txn["addr"])
        self.stats["responses"] += 1

        status = start.split()[1] if len(start.split()) > 1 else ""
        self.log("response", status=status, src="%s:%d" % addr,
                 dst="%s:%d" % txn["addr"], method=txn["method"],
                 callid=txn.get("callid", ""), vias=len(hdr_all(new_headers, "Via")))

    # -------------------------------------------------------------- REGISTER

    def on_register(self, start, headers, ruri, addr):
        to = hdr_first(headers, "To")
        m = re.search(r"sips?:([^@>;]+)@([^>;]+)", to)
        if not m:
            self.send_simple_response(400, "Bad Request", headers, addr)
            return
        user, host = m.group(1).lower(), m.group(2)

        contacts = hdr_all(headers, "Contact")
        expires_hdr = hdr_first(headers, "Expires")
        default_exp = int(expires_hdr) if expires_hdr.isdigit() else 300

        if contacts:
            uri, exp = parse_contact(contacts[0])
            exp = default_exp if exp is None else exp
            u = parse_uri(uri)
            if exp == 0 or not u:
                self.loc.pop(user, None)
                note = "unregister"
            else:
                self.loc[user] = {"host": u["host"], "port": u["port"], "uri": uri,
                                  "expires": time.time() + exp, "aor": "%s@%s" % (user, host),
                                  "contact_raw": contacts[0]}
                note = "bind %s -> %s:%d exp=%d" % (user, u["host"], u["port"], exp)
        else:
            note = "query"

        self.log("location", user=user, src="%s:%d" % addr, note=note,
                 vias=len(hdr_all(headers, "Via")))
        self.send_simple_response(200, "OK", headers, addr)

    # -------------------------------------------------------------- 组包

    def serialize(self, start, headers, body):
        out = [start]
        for k, v in headers:
            out.append("%s: %s" % (k, v))
        if not any(k.lower() == "content-length" for k, _ in headers):
            out.append("Content-Length: %d" % len(body.encode("utf-8")))
        return ("\r\n".join(out) + "\r\n\r\n" + body).encode("utf-8")

    def send_simple_response(self, code, reason, req_headers, addr):
        """给 REGISTER / 404 用的最简响应：沿用请求的 Via/From/Call-ID/CSeq。"""
        lines = ["SIP/2.0 %d %s" % (code, reason)]
        for v in hdr_all(req_headers, "Via"):
            lines.append("Via: %s" % v)
        frm = hdr_first(req_headers, "From")
        to = hdr_first(req_headers, "To")
        if "tag=" not in to.lower():
            to = to + ";tag=" + "".join(random.choice(string.hexdigits.lower()) for _ in range(8))
        callid = hdr_first(req_headers, "Call-ID")
        cseq = hdr_first(req_headers, "CSeq")
        for name, val in (("From", frm), ("To", to), ("Call-ID", callid), ("CSeq", cseq)):
            if val:
                lines.append("%s: %s" % (name, val))
        if code == 200:
            for c in hdr_all(req_headers, "Contact"):
                lines.append("Contact: %s" % c)
            exp = hdr_first(req_headers, "Expires")
            if exp:
                lines.append("Expires: %s" % exp)
        lines.append("Content-Length: 0")
        self.sock.sendto(("\r\n".join(lines) + "\r\n\r\n").encode("utf-8"), addr)

    # -------------------------------------------------------------- 清理

    def gc(self):
        now = time.time()
        with self.lock:
            for b in [b for b, t in self.txns.items() if now - t["created"] > 120]:
                self.txns.pop(b, None)
            for u in [u for u, e in self.loc.items() if e["expires"] < now]:
                self.loc.pop(u, None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ip", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=15060)
    ap.add_argument("--domain", default="example.com")
    ap.add_argument("--log", default="")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    logpath = args.log or os.path.join(os.path.dirname(os.path.abspath(__file__)), "proxy.jsonl")
    p = SipProxy(args.ip, args.port, args.domain, logpath, verbose=not args.quiet)
    print("SIP 代理/注册服务器已启动：%s:%d，域 %s，日志 %s" % (args.ip, args.port, args.domain, logpath),
          flush=True)
    try:
        p.run()
    except KeyboardInterrupt:
        pass
    finally:
        s = p.stats
        p.log("stop", note="register=%d invite=%d bye=%d ack=%d resp=%d 404=%d"
              % (s["register"], s["invite"], s["bye"], s["ack"], s["responses"], s["not_found"]))


if __name__ == "__main__":
    main()
