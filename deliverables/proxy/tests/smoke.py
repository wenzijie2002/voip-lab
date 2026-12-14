#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""冒烟测试：两个 pjsua 注册到自研代理，用 sip:b@example.com 呼叫。

用法：python smoke.py
退出码 0 表示注册、转发、通话、挂断四步都成功。
"""
import os
import subprocess
import sys
import time
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = Path(__file__).resolve().parent
PROXY_DIR = HERE.parent
PJSUA = Path(__file__).resolve().parents[2] / "baseline-kit" / "pjsua-x86_64-x64-vc14-Release.exe"
if not PJSUA.exists():
    PJSUA = Path(__file__).resolve().parents[3] / "voip-baseline/pjproject-2.18/pjsip-apps/bin" / PJSUA.name
if os.environ.get("PJSUA_EXE"):
    PJSUA = Path(os.environ["PJSUA_EXE"]).resolve()
RUN = PROXY_DIR / "runs" / time.strftime("smoke-%Y%m%d-%H%M%S")
RUN.mkdir(parents=True, exist_ok=True)
CREATE_NO_WINDOW = 0x08000000


DUMPCAP = Path(r"C://Program Files//Wireshark//dumpcap.exe")
TSHARK = Path(r"C://Program Files//Wireshark//tshark.exe")


def start_capture():
    pcap = RUN / "proxy-smoke.pcapng"
    con = open(RUN / "dumpcap.txt", "wb")
    p = subprocess.Popen([str(DUMPCAP), "-i", r"\Device\NPF_Loopback",
                          "-f", "udp port 15060 or udp port 15070 or udp port 15071 or udp port 14000 or udp port 14010",
                          "-w", str(pcap), "-a", "duration:30", "-q"],
                         stdout=con, stderr=subprocess.STDOUT, creationflags=CREATE_NO_WINDOW)
    time.sleep(0.8)
    return p, con, pcap


def start_proxy():
    log = RUN / "proxy.jsonl"
    out = open(RUN / "proxy-console.txt", "wb")
    p = subprocess.Popen([sys.executable, "-u", str(PROXY_DIR / "sipproxy.py"),
                          "--port", "15060", "--domain", "example.com", "--log", str(log)],
                         cwd=str(PROXY_DIR), stdout=out, stderr=subprocess.STDOUT,
                         creationflags=CREATE_NO_WINDOW)
    time.sleep(0.8)
    return p, out


def start_ua(name, sip_port, rtp_port, user, answer=False):
    log = RUN / ("pjsua-%s.log" % name)
    con = open(RUN / ("pjsua-%s-console.txt" % name), "wb")
    args = [str(PJSUA), "--no-tcp", "--no-color", "--log-level=5", "--no-tones", "--no-vad",
            "--ip-addr=127.0.0.1", "--bound-addr=127.0.0.1", "--max-calls=1",
            "--local-port=%d" % sip_port, "--rtp-port=%d" % rtp_port,
            "--null-audio", "--clock-rate=8000", "--add-codec=PCMU/8000/1",
            "--id=sip:%s@example.com" % user,
            "--registrar=sip:127.0.0.1:15060",
            "--proxy=sip:127.0.0.1:15060",
            "--log-file=%s" % log.name]
    if answer:
        args.append("--auto-answer=200")
    p = subprocess.Popen(args, cwd=str(RUN), stdin=subprocess.PIPE, stdout=con,
                         stderr=subprocess.STDOUT, creationflags=CREATE_NO_WINDOW)
    return p, con, log


def send(p, text):
    p.stdin.write(text.encode("ascii"))
    p.stdin.flush()


def wait_log(path, needle, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if needle in path.read_text(encoding="utf-8", errors="replace"):
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


def main():
    cap, cap_out, pcap = start_capture()
    proxy, proxy_out = start_proxy()
    a = b = None
    ok = True
    try:
        a, acon, alog = start_ua("A", 15070, 14000, "a")
        b, bcon, blog = start_ua("B", 15071, 14010, "b", answer=True)

        reg_a = wait_log(alog, "registration success", 10)
        reg_b = wait_log(blog, "registration success", 10)
        print("A 注册:", reg_a)
        print("B 注册:", reg_b)
        ok = ok and reg_a and reg_b

        send(a, "m\nsip:b@example.com\n")
        confirmed = wait_log(alog, "state changed to CONFIRMED", 12)
        print("呼叫建立:", confirmed)
        ok = ok and confirmed

        time.sleep(1.5)
        send(a, "h\n")
        bye = wait_log(alog, "DISCONNECTED", 8)
        print("挂断:", bye)
        ok = ok and bye
    finally:
        for p in (a, b):
            if p:
                try:
                    send(p, "q\n")
                    p.wait(timeout=5)
                except Exception:
                    p.kill()
        try:
            cap.wait(timeout=35)
        except Exception:
            cap.kill()
        cap_out.close()
        proxy.terminate()
        try:
            proxy.wait(timeout=5)
        except Exception:
            proxy.kill()
        proxy_out.close()

    print("\n== 代理日志 ==")
    print((RUN / "proxy.jsonl").read_text(encoding="utf-8", errors="replace")[:3000])
    # 抓包核验 Via 条数
    if pcap.exists() and TSHARK.exists():
        r = subprocess.run([str(TSHARK), "-n", "-r", str(pcap), "-Y", "sip",
                            "-T", "fields", "-e", "frame.number", "-e", "ip.src",
                            "-e", "udp.srcport", "-e", "udp.dstport",
                            "-e", "sip.Method", "-e", "sip.Status-Code", "-e", "sip.Via"],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", creationflags=CREATE_NO_WINDOW)
        print("\n== 抓包里的 Via 条数（tab 分隔，Via 列用 , 分隔） ==")
        for line in r.stdout.splitlines():
            cols = line.split("\t")
            vias = [v for v in (cols[6].split(",") if len(cols) > 6 else []) if v]
            print("帧%-4s %-12s %-5s %-5s %-8s %-4s Via=%d" % (
                cols[0], cols[1] if len(cols) > 1 else "", cols[2] if len(cols) > 2 else "",
                cols[3] if len(cols) > 3 else "", cols[4] if len(cols) > 4 else "",
                cols[5] if len(cols) > 5 else "", len(vias)))
    print("\n输出目录:", RUN)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
