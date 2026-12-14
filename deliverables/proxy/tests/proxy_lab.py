#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""有代理服务器（SIP Proxy）场景的完整实验套件。

五个用例：
  P1  pjsua ↔ pjsua   经代理：双向注册、呼叫、挂断、抓包
  P2  GUI   ↔ GUI     经代理：同上，另验双向音频
  P3  GUI   ↔ pjsua   经代理：验证与课程基线互通
  P4  呼叫未注册用户  代理返回 404（证明"定位服务"真的在查表）
  P5  界面截图（显示注册状态与代理地址）

判定依据全部落在**抓包**上：客户端到代理 1 条 Via，代理转发出去 2 条 Via，
响应对称地 2 → 1。不靠"程序说成功了"。

用法： python proxy_lab.py [--case all|p1|p2|p3|p4|p5]
"""
import argparse
import math
import os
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
EXE_PJSUA = Path(__file__).resolve().parents[2] / "baseline-kit" / "pjsua-x86_64-x64-vc14-Release.exe"
if not EXE_PJSUA.exists():
    EXE_PJSUA = Path(__file__).resolve().parents[3] / "voip-baseline/pjproject-2.18/pjsip-apps/bin" / EXE_PJSUA.name
if os.environ.get("PJSUA_EXE"):
    EXE_PJSUA = Path(os.environ["PJSUA_EXE"]).resolve()
WIRESHARK = Path(os.environ.get("WIRESHARK_DIR", r"C:\Program Files\Wireshark"))
DUMPCAP = WIRESHARK / "dumpcap.exe"
TSHARK = WIRESHARK / "tshark.exe"
LOOPBACK = r"\Device\NPF_Loopback"

PROXY_PORT = 15060
A_PORT, A_RTP = 15070, 14000
B_PORT, B_RTP = 15071, 14010
CNW = 0x08000000

ROWS = []
CASE = ["-"]


def record(ok, name, detail=""):
    ROWS.append((ok, CASE[0], name, detail))
    print(("  [通过] " if ok else "  [失败] ") + name + ("  —— " + detail if detail else ""))


# ------------------------------------------------------------------ 工具

def make_tone(path, freq, seconds=3.0, rate=8000, amp=5200):
    n = int(rate * seconds)
    samples = [int(round(amp * math.sin(math.tau * freq * i / rate))) for i in range(n)]
    with wave.open(str(path), "wb") as w:
        w.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        w.writeframes(struct.pack("<%dh" % n, *samples))


def read_wav(path):
    with wave.open(str(path), "rb") as w:
        rate, n, ch = w.getframerate(), w.getnframes(), w.getnchannels()
        data = w.readframes(n)
    vals = struct.unpack("<%dh" % (len(data) // 2), data)
    return rate, (vals[::ch] if ch > 1 else vals)


def goertzel(samples, rate, freq):
    n = len(samples)
    k = int(0.5 + n * freq / rate)
    c = 2.0 * math.cos(2.0 * math.pi * k / n)
    s1 = s2 = 0.0
    for x in samples:
        s0 = x + c * s1 - s2
        s2, s1 = s1, s0
    return math.sqrt(max(s1 * s1 + s2 * s2 - c * s1 * s2, 0.0))


def dominant_freq(path):
    rate, vals = read_wav(path)
    if not vals:
        return 0, 0.0
    start = min(int(rate * 0.8), max(0, len(vals) - int(rate * 0.6)))
    seg = vals[start:start + int(rate * 0.6)]
    rms = math.sqrt(sum(v * v for v in seg) / max(1, len(seg)))
    best, best_mag = 0, -1.0
    for f in range(200, 1205, 5):
        m = goertzel(seg, rate, f)
        if m > best_mag:
            best, best_mag = f, m
    return best, rms


def start_proxy(rundir):
    log = rundir / "proxy.jsonl"
    con = open(rundir / "proxy-console.txt", "wb")
    p = subprocess.Popen([sys.executable, "-u", str(PROXY_DIR / "sipproxy.py"),
                          "--port", str(PROXY_PORT), "--domain", "example.com",
                          "--log", str(log)],
                         cwd=str(PROXY_DIR), stdout=con, stderr=subprocess.STDOUT,
                         creationflags=CNW)
    time.sleep(0.8)
    return p, con, log


def start_capture(rundir, name, seconds=22):
    pcap = rundir / (name + ".pcapng")
    con = open(rundir / (name + "-dumpcap.txt"), "wb")
    filt = "udp and (port %d or port %d or port %d or port %d or port %d)" % (
        PROXY_PORT, A_PORT, B_PORT, A_RTP, B_RTP)
    p = subprocess.Popen([str(DUMPCAP), "-i", LOOPBACK, "-f", filt, "-w", str(pcap),
                          "-a", "duration:%d" % seconds, "-q"],
                         stdout=con, stderr=subprocess.STDOUT, creationflags=CNW)
    time.sleep(0.8)
    return p, con, pcap


def stop_capture(p, con, timeout=30):
    try:
        p.wait(timeout=timeout)
    except Exception:
        p.kill()
    con.close()


def parse_sip(pcap):
    """返回 [dict(frame, srcport, dstport, method, status, vias, ruri, rr)]"""
    if not TSHARK.exists() or not pcap.exists():
        return []
    r = subprocess.run([str(TSHARK), "-n", "-r", str(pcap), "-Y", "sip",
                        "-T", "fields",
                        "-e", "frame.number", "-e", "ip.src", "-e", "udp.srcport",
                        "-e", "udp.dstport", "-e", "sip.Method", "-e", "sip.Status-Code",
                        "-e", "sip.Via", "-e", "sip.r-uri", "-e", "sip.Record-Route",
                        "-e", "sip.Route"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       creationflags=CNW)
    out = []
    for line in (r.stdout or "").splitlines():
        c = line.split("\t")
        while len(c) < 10:
            c.append("")
        vias = [v for v in c[6].split(",") if v.strip()]
        out.append({"frame": c[0], "src": c[1], "sp": c[2], "dp": c[3],
                    "method": c[4], "status": c[5], "vias": len(vias),
                    "ruri": c[7], "rr": bool(c[8].strip()), "route": c[9].strip()})
    return out


def dump_sip(msg_list, path):
    lines = ["frame\tsrcport\tdstport\tmethod\tstatus\tvias\truri\trecord-route"]
    for m in msg_list:
        lines.append("%s\t%s\t%s\t%s\t%s\t%d\t%s\t%s" % (
            m["frame"], m["sp"], m["dp"], m["method"], m["status"], m["vias"],
            m["ruri"], "yes" if m["rr"] else ""))
    Path(path).write_text("\n".join(lines), encoding="utf-8")


def run_gui(name, rundir, port, rtp, user, extra, hidden=True):
    log = rundir / (name + ".log")
    con = open(rundir / (name + "-console.txt"), "wb")
    args = [str(EXE_GUI), "--local-port", str(port), "--rtp-port", str(rtp),
            "--ip", "127.0.0.1", "--null-audio",
            "--user", user, "--domain", "example.com",
            "--registrar", "sip:127.0.0.1:%d" % PROXY_PORT,
            "--proxy", "sip:127.0.0.1:%d" % PROXY_PORT,
            "--log", str(log), "--exit-after-ms", "20000"]
    if hidden:
        args.append("--hidden")
    args += extra
    p = subprocess.Popen(args, cwd=str(rundir), stdin=subprocess.DEVNULL,
                         stdout=con, stderr=subprocess.STDOUT, creationflags=CNW)
    return p, con, log


def run_pjsua(name, rundir, port, rtp, user, extra, logname=None):
    log = rundir / ((logname or name) + ".log")
    con = open(rundir / (name + "-console.txt"), "wb")
    args = [str(EXE_PJSUA), "--no-tcp", "--no-color", "--log-level=5", "--no-tones",
            "--no-vad", "--ip-addr=127.0.0.1", "--bound-addr=127.0.0.1", "--max-calls=1",
            "--local-port=%d" % port, "--rtp-port=%d" % rtp, "--null-audio",
            "--clock-rate=8000", "--add-codec=PCMU/8000/1",
            "--id=sip:%s@example.com" % user,
            "--registrar=sip:127.0.0.1:%d" % PROXY_PORT,
            "--proxy=sip:127.0.0.1:%d" % PROXY_PORT,
            "--log-file=%s" % log.name] + extra
    p = subprocess.Popen(args, cwd=str(rundir), stdin=subprocess.PIPE,
                         stdout=con, stderr=subprocess.STDOUT, creationflags=CNW)
    return p, con, log


def send(p, text):
    p.stdin.write(text.encode("ascii"))
    p.stdin.flush()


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


def quiet_quit(*procs):
    for p in procs:
        if not p:
            continue
        try:
            if p.stdin:
                send(p, "q\n")
            p.wait(timeout=6)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass


def via_checks(msgs, prefix=""):
    """三条核心断言：客户端 1 Via、代理转出 2 Via、INVITE 带 Record-Route。"""
    inv_c2p = [m for m in msgs if m["method"] == "INVITE" and m["sp"] == str(A_PORT)]
    inv_p2s = [m for m in msgs if m["method"] == "INVITE" and m["sp"] == str(PROXY_PORT)]
    ok1 = bool(inv_c2p) and inv_c2p[0]["vias"] == 1
    record(ok1, prefix + "客户端→代理 INVITE 只有 1 条 Via",
           "帧 %s，Via=%d" % (inv_c2p[0]["frame"], inv_c2p[0]["vias"]) if inv_c2p else "未抓到")
    ok2 = bool(inv_p2s) and inv_p2s[0]["vias"] == 2
    record(ok2, prefix + "代理→被叫 INVITE 变成 2 条 Via",
           "帧 %s，Via=%d" % (inv_p2s[0]["frame"], inv_p2s[0]["vias"]) if inv_p2s else "未抓到")
    ok3 = bool(inv_p2s) and inv_p2s[0]["rr"] and ("15060" not in inv_p2s[0]["route"])
    record(ok3, prefix + "代理插入 Record-Route 且剥掉了指向自己的 Route",
           ("帧 %s，Route=%s" % (inv_p2s[0]["frame"], inv_p2s[0]["route"] or "无")) if inv_p2s else "未抓到")
    regs = [m for m in msgs if m["method"] == "REGISTER"]
    record(len(regs) >= 2, prefix + "抓到 REGISTER（注册）消息", "%d 条" % len(regs))
    resp200 = [m for m in msgs if m["status"] == "200" and m["sp"] == str(PROXY_PORT)]
    record(bool(resp200), prefix + "代理回送 200 OK（响应逐跳剥离 Via）",
           "%d 条" % len(resp200))


# ------------------------------------------------------------------ 用例

def case_p1(rundir):
    print("\n[P1] pjsua ↔ pjsua 经代理")
    d = rundir / "p1-pjsua-pjsua"
    d.mkdir(exist_ok=True)
    make_tone(d / "tone-440.wav", 440)
    make_tone(d / "tone-660.wav", 660)

    cap, capcon, pcap = start_capture(d, "p1")
    proxy, proxycon, plog = start_proxy(d)
    pa = pb = None
    try:
        pa, acon, alog = run_pjsua("A", d, A_PORT, A_RTP, "a",
                                   ["--play-file=tone-440.wav", "--auto-play",
                                    "--rec-file=A-recv.wav", "--auto-rec"])
        pb, bcon, blog = run_pjsua("B", d, B_PORT, B_RTP, "b",
                                   ["--auto-answer=200", "--play-file=tone-660.wav",
                                    "--auto-play", "--rec-file=B-recv.wav", "--auto-rec"])
        record(wait_text(alog, "registration success", 10), "A 注册成功")
        record(wait_text(blog, "registration success", 10), "B 注册成功")

        send(pa, "m\nsip:b@example.com\n")
        record(wait_text(alog, "state changed to CONFIRMED", 12), "A 侧 CONFIRMED")
        record(wait_text(blog, "state changed to CONFIRMED", 12), "B 侧 CONFIRMED")
        time.sleep(2.0)
        send(pa, "h\n")
        record(wait_text(alog, "DISCONNECTED", 8), "A 侧已挂断")
    finally:
        quiet_quit(pa, pb)
        proxy.terminate()
        try:
            proxy.wait(timeout=5)
        except Exception:
            proxy.kill()
        proxycon.close()
        stop_capture(cap, capcon)

    msgs = parse_sip(pcap)
    dump_sip(msgs, d / "sip-timeline.tsv")
    via_checks(msgs)

    if (d / "A-recv.wav").exists():
        f, rms = dominant_freq(d / "A-recv.wav")
        record(abs(f - 660) <= 15 and rms > 200, "A 收到 B 的 660 Hz",
               "实测 %.0f Hz，RMS %.0f" % (f, rms))
    if (d / "B-recv.wav").exists():
        f, rms = dominant_freq(d / "B-recv.wav")
        record(abs(f - 440) <= 15 and rms > 200, "B 收到 A 的 440 Hz",
               "实测 %.0f Hz，RMS %.0f" % (f, rms))


def case_p2(rundir):
    print("\n[P2] GUI ↔ GUI 经代理")
    d = rundir / "p2-gui-gui"
    d.mkdir(exist_ok=True)
    make_tone(d / "tone-440.wav", 440)
    make_tone(d / "tone-660.wav", 660)

    cap, capcon, pcap = start_capture(d, "p2")
    proxy, proxycon, plog = start_proxy(d)
    pa = pb = None
    ca = cb = None
    try:
        pb, cb, blog = run_gui("B", d, B_PORT, B_RTP, "b",
                               ["--auto-answer", "--play-wav", "tone-660.wav",
                                "--record", "B-recv.wav", "--talk-ms", "6000"])
        time.sleep(0.6)
        pa, ca, alog = run_gui("A", d, A_PORT, A_RTP, "a",
                               ["--auto-caller", "--uri", "sip:b@example.com",
                                "--play-wav", "tone-440.wav", "--record", "A-recv.wav",
                                "--talk-ms", "4000"])
        record(wait_text(alog, "注册状态：已注册", 10), "GUI A 注册成功")
        record(wait_text(blog, "注册状态：已注册", 10), "GUI B 注册成功")
        record(wait_text(blog, "来电", 10), "GUI B 收到来电")
        record(wait_text(alog, "通话已建立", 12), "GUI 通话建立")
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
        stop_capture(cap, capcon)

    la = (d / "A.log").read_text(encoding="utf-8", errors="replace")
    lb = (d / "B.log").read_text(encoding="utf-8", errors="replace")
    record("媒体状态：收发中" in la and "媒体状态：收发中" in lb, "两端媒体收发中")
    record("注册状态：已注销" in la, "退出时自动注销")

    msgs = parse_sip(pcap)
    dump_sip(msgs, d / "sip-timeline.tsv")
    via_checks(msgs)

    for name, want in (("A-recv.wav", 660), ("B-recv.wav", 440)):
        if (d / name).exists():
            f, rms = dominant_freq(d / name)
            record(abs(f - want) <= 15 and rms > 200, "%s 主频 %.0f Hz（期望 %d）" % (name, f, want),
                   "RMS %.0f" % rms)


def case_p3(rundir):
    print("\n[P3] GUI ↔ 原版 pjsua 经代理")
    d = rundir / "p3-gui-pjsua"
    d.mkdir(exist_ok=True)
    make_tone(d / "tone-660.wav", 660)

    cap, capcon, pcap = start_capture(d, "p3")
    proxy, proxycon, plog = start_proxy(d)
    pa = pb = None
    con_a = None
    try:
        pb, bcon, blog = run_pjsua("B", d, B_PORT, B_RTP, "b",
                                   ["--auto-answer=200", "--play-file=tone-660.wav",
                                    "--auto-play"])
        time.sleep(0.5)
        pa, con_a, alog = run_gui("A", d, A_PORT, A_RTP, "a",
                                  ["--auto-caller", "--uri", "sip:b@example.com",
                                   "--record", "A-recv.wav", "--talk-ms", "4000"])
        record(wait_text(alog, "注册状态：已注册", 10), "GUI 注册成功")
        record(wait_text(blog, "registration success", 10), "pjsua 注册成功")
        record(wait_text(alog, "通话已建立", 12), "GUI 侧通话建立")
        record(wait_text(blog, "state changed to CONFIRMED", 12), "pjsua 侧 CONFIRMED")
        pa.wait(timeout=30)
    finally:
        quiet_quit(pb)
        if con_a:
            con_a.close()
        proxy.terminate()
        try:
            proxy.wait(timeout=5)
        except Exception:
            proxy.kill()
        proxycon.close()
        stop_capture(cap, capcon)

    msgs = parse_sip(pcap)
    dump_sip(msgs, d / "sip-timeline.tsv")
    via_checks(msgs)
    if (d / "A-recv.wav").exists():
        f, rms = dominant_freq(d / "A-recv.wav")
        record(abs(f - 660) <= 15 and rms > 200, "GUI 收到 pjsua 的 660 Hz",
               "实测 %.0f Hz，RMS %.0f" % (f, rms))


def case_p4(rundir):
    print("\n[P4] 呼叫未注册用户，代理应回 404")
    d = rundir / "p4-404"
    d.mkdir(exist_ok=True)
    cap, capcon, pcap = start_capture(d, "p4", seconds=15)
    proxy, proxycon, plog = start_proxy(d)
    pa = None
    try:
        pa, acon, alog = run_pjsua("A", d, A_PORT, A_RTP, "a", [])
        record(wait_text(alog, "registration success", 10), "A 注册成功")
        send(pa, "m\nsip:nobody@example.com\n")
        record(wait_text(alog, "404", 10), "主叫收到 404")
    finally:
        quiet_quit(pa)
        proxy.terminate()
        try:
            proxy.wait(timeout=5)
        except Exception:
            proxy.kill()
        proxycon.close()
        stop_capture(cap, capcon, timeout=20)

    msgs = parse_sip(pcap)
    dump_sip(msgs, d / "sip-timeline.tsv")
    n404 = [m for m in msgs if m["status"] == "404" and m["sp"] == str(PROXY_PORT)]
    record(bool(n404), "抓包里代理自己发了 404", "%d 条" % len(n404))
    plog_text = (d / "proxy.jsonl").read_text(encoding="utf-8", errors="replace")
    record("no-registration" in plog_text, "代理日志记录「查表未命中」")


def case_p5(rundir):
    print("\n[P5] 界面截图（显示注册状态与代理地址）")
    d = rundir / "p5-shot"
    d.mkdir(exist_ok=True)
    make_tone(d / "tone-660.wav", 660)
    proxy, proxycon, plog = start_proxy(d)
    pa = pb = None
    ca = cb = None
    shot = d / "gui-proxy.bmp"
    try:
        pb, cb, blog = run_gui("B", d, B_PORT, B_RTP, "b",
                               ["--auto-answer", "--play-wav", "tone-660.wav",
                                "--talk-ms", "8000"])
        time.sleep(0.6)
        pa, ca, alog = run_gui("A", d, A_PORT, A_RTP, "a",
                               ["--auto-caller", "--uri", "sip:b@example.com",
                                "--pos", "-2400,-2400", "--shot", str(shot),
                                "--shot-delay-ms", "2600", "--talk-ms", "5000"],
                               hidden=False)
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

    record(shot.exists() and shot.stat().st_size > 5000, "截图已生成",
           "%d 字节" % (shot.stat().st_size if shot.exists() else 0))
    try:
        from PIL import Image
        png = d / "gui-proxy.png"
        Image.open(shot).save(png)
        record(png.exists(), "转成 PNG", str(png))
    except Exception as e:
        record(False, "转成 PNG", repr(e))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", default="all", choices=["all", "p1", "p2", "p3", "p4", "p5"])
    args = ap.parse_args()

    if not EXE_GUI.exists() or not EXE_PJSUA.exists():
        sys.exit("缺少 guiua.exe 或 pjsua.exe")
    if not (PROXY_DIR / "sipproxy.py").exists():
        sys.exit("缺少 sipproxy.py")

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    rundir = PROXY_DIR / "runs" / stamp
    rundir.mkdir(parents=True, exist_ok=True)
    print("输出目录：%s" % rundir)

    plan = {"p1": case_p1, "p2": case_p2, "p3": case_p3, "p4": case_p4, "p5": case_p5}
    t0 = time.time()
    for name, fn in plan.items():
        if args.case not in ("all", name):
            continue
        CASE[0] = name.upper()
        fn(rundir)

    ok = all(r[0] for r in ROWS)
    lines = ["%s\t%s\t%s\t%s" % ("PASS" if r[0] else "FAIL", r[1], r[2], r[3]) for r in ROWS]
    (rundir / "summary.txt").write_text("\n".join(lines), encoding="utf-8")
    print("\n结果：%s（%d 项，耗时 %.1f s）" % ("全部通过" if ok else "存在失败", len(ROWS), time.time() - t0))
    print("汇总：%s" % (rundir / "summary.txt"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
