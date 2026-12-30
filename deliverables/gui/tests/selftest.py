#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""guiua.exe 无鼠标自检：单机回环完成拨号 / 接听 / 通话 / 挂断，并验证媒体与信令。

不点鼠标、不切窗口。所有子进程用 CREATE_NO_WINDOW 启动，窗口隐藏（或移到屏幕外）。

用法：
    python selftest.py                # 跑全部用例（gui-gui、gui-pjsua、shot）
    python selftest.py --case gui-gui
    python selftest.py --case gui-pjsua
    python selftest.py --case shot
    python selftest.py --no-capture   # 不抓包
"""
import argparse
import math
import os
import shutil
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

CREATE_NO_WINDOW = 0x08000000
HERE = Path(__file__).resolve().parent
GUI_DIR = HERE.parent
EXE = GUI_DIR / "guiua.exe"
KIT_DIR = GUI_DIR.parent / "baseline-kit"
PJSUA = Path(__file__).resolve().parents[2] / "baseline-kit" / "pjsua-x86_64-x64-vc14-Release.exe"
if not PJSUA.exists():
    PJSUA = Path(__file__).resolve().parents[3] / "voip-baseline/pjproject-2.18/pjsip-apps/bin" / PJSUA.name
if os.environ.get("PJSUA_EXE"):
    PJSUA = Path(os.environ["PJSUA_EXE"]).resolve()
WIRESHARK = Path(os.environ.get("WIRESHARK_DIR", r"C:\Program Files\Wireshark"))
DUMPCAP = WIRESHARK / "dumpcap.exe"
TSHARK = WIRESHARK / "tshark.exe"
LOOPBACK = r"\Device\NPF_Loopback"

ROWS = []
CURRENT = ["-"]


def record(ok, name, detail=""):
    ROWS.append((ok, CURRENT[0] + " | " + name, detail))
    print(("  [通过] " if ok else "  [失败] ") + name + ("  —— " + detail if detail else ""))


def make_tone(path, freq, seconds=3.0, rate=8000, amp=5200):
    n = int(rate * seconds)
    samples = [int(round(amp * math.sin(math.tau * freq * i / rate))) for i in range(n)]
    with wave.open(str(path), "wb") as w:
        w.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        w.writeframes(struct.pack("<%dh" % n, *samples))


def read_wav(path):
    with wave.open(str(path), "rb") as w:
        rate = w.getframerate()
        n = w.getnframes()
        ch = w.getnchannels()
        data = w.readframes(n)
    vals = struct.unpack("<%dh" % (len(data) // 2), data)
    if ch > 1:
        vals = vals[::ch]
    return rate, vals


def goertzel(samples, rate, freq):
    n = len(samples)
    k = int(0.5 + n * freq / rate)
    w = 2.0 * math.pi * k / n
    c = 2.0 * math.cos(w)
    s1 = s2 = 0.0
    for x in samples:
        s0 = x + c * s1 - s2
        s2 = s1
        s1 = s0
    return math.sqrt(max(s1 * s1 + s2 * s2 - c * s1 * s2, 0.0))


def dominant_freq(path):
    rate, vals = read_wav(path)
    if not vals:
        return 0, 0.0
    start = min(int(rate * 1.0), max(0, len(vals) - int(rate * 0.6)))
    seg = vals[start:start + int(rate * 0.6)]
    rms = math.sqrt(sum(v * v for v in seg) / max(1, len(seg)))
    best, best_mag = 0, -1.0
    for f in range(200, 1205, 5):
        m = goertzel(seg, rate, f)
        if m > best_mag:
            best, best_mag = f, m
    return best, rms


def tail(path, n=12):
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return ""
    return "\n".join("      " + ln[:160] for ln in lines[-n:])


def start_dumpcap(out_pcap, filt, seconds):
    if not DUMPCAP.exists():
        return None
    cmd = [str(DUMPCAP), "-i", LOOPBACK, "-f", filt, "-w", str(out_pcap),
           "-a", "duration:%d" % seconds, "-q"]
    return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            creationflags=CREATE_NO_WINDOW)


def run_proc(name, args, logdir, timeout):
    console = open(logdir / (name + "-console.txt"), "wb")
    p = subprocess.Popen([str(EXE)] + args, cwd=str(logdir),
                         stdout=console, stderr=subprocess.STDOUT,
                         creationflags=CREATE_NO_WINDOW)
    return p, console


def analyze_capture(pcap, logdir, prefix=""):
    if not TSHARK.exists() or not pcap.exists():
        return
    tag = (prefix + "-") if prefix else ""
    cmds = {
        tag + "sip.csv": ["-n", "-r", str(pcap), "-Y", "sip", "-T", "fields",
                    "-e", "frame.number", "-e", "frame.time_relative", "-e", "ip.src",
                    "-e", "udp.srcport", "-e", "udp.dstport", "-e", "sip.Method",
                    "-e", "sip.Status-Code", "-e", "sip.CSeq.method", "-e", "sip.Call-ID",
                    "-E", "header=y", "-E", "separator=,"],
        tag + "rtp.csv": ["-n", "-r", str(pcap), "-Y", "rtp", "-T", "fields",
                    "-e", "frame.number", "-e", "frame.time_relative", "-e", "ip.src",
                    "-e", "udp.srcport", "-e", "udp.dstport", "-e", "rtp.seq",
                    "-e", "rtp.timestamp", "-e", "rtp.p_type", "-e", "frame.len",
                    "-E", "header=y", "-E", "separator=,"],
        tag + "rtp-streams.txt": ["-n", "-r", str(pcap), "-q", "-z", "rtp,streams"],
        tag + "protocol-hierarchy.txt": ["-n", "-r", str(pcap), "-q", "-z", "io,phs"],
    }
    for name, args in cmds.items():
        p = subprocess.run([str(TSHARK)] + args, capture_output=True, text=True,
                           encoding="utf-8", errors="replace",
                           creationflags=CREATE_NO_WINDOW)
        (logdir / name).write_text(p.stdout or "", encoding="utf-8")


def case_gui_gui(logdir, capture=True):
    print("\n[用例 1] GUI ↔ GUI（两个 guiua.exe 实例互拨）")
    wav_a, wav_b = logdir / "tone-440.wav", logdir / "tone-660.wav"
    make_tone(wav_a, 440)
    make_tone(wav_b, 660)

    pcap = logdir / "gui-gui.pcapng"
    cap = None
    if capture:
        cap = start_dumpcap(pcap, "udp port 15070 or udp port 15071 or udp port 14000 or udp port 14010", 22)
        time.sleep(0.8)

    b_args = ["--local-port", "15071", "--rtp-port", "14010", "--ip", "127.0.0.1",
              "--null-audio", "--hidden", "--auto-answer",
              "--play-wav", wav_b.name, "--record", "B-recv.wav",
              "--talk-ms", "6000", "--exit-after-ms", "16000", "--log", "B.log"]
    pb, cb = run_proc("B", b_args, logdir, 25)
    time.sleep(0.6)

    a_args = ["--local-port", "15070", "--rtp-port", "14000", "--ip", "127.0.0.1",
              "--null-audio", "--hidden", "--auto-caller",
              "--uri", "sip:b@127.0.0.1:15071",
              "--play-wav", wav_a.name, "--record", "A-recv.wav",
              "--talk-ms", "4000", "--exit-after-ms", "16000", "--log", "A.log"]
    pa, ca = run_proc("A", a_args, logdir, 25)

    rc_a = pa.wait(timeout=30)
    rc_b = pb.wait(timeout=30)
    ca.close(); cb.close()
    if cap:
        try:
            cap.wait(timeout=15)
        except Exception:
            cap.kill()

    la = (logdir / "A.log").read_text(encoding="utf-8", errors="replace")
    lb = (logdir / "B.log").read_text(encoding="utf-8", errors="replace")

    record(rc_a == 0, "主叫进程退出码 0", "实际 %d" % rc_a)
    record(rc_b == 0, "被叫进程退出码 0", "实际 %d" % rc_b)
    record("通话已建立" in la, "主叫日志出现「通话已建立」")
    record("通话已建立" in lb, "被叫日志出现「通话已建立」")
    record("媒体状态：收发中" in la, "主叫媒体进入收发中")
    record("媒体状态：收发中" in lb, "被叫媒体进入收发中")
    record("来电" in lb, "被叫日志出现「来电」")
    record("通话结束" in la, "主叫日志出现「通话结束」")

    for name, want in (("A-recv.wav", 660), ("B-recv.wav", 440)):
        p = logdir / name
        if not p.exists() or p.stat().st_size < 1000:
            record(False, "%s 已生成" % name)
            continue
        f, rms = dominant_freq(p)
        record(abs(f - want) <= 15 and rms > 200, "%s 主频 %.0f Hz（期望 %d，RMS %.0f）" % (name, f, want, rms))

    if cap:
        analyze_capture(pcap, logdir, "gui-gui")
        record(pcap.exists() and pcap.stat().st_size > 2000, "抓包文件已生成",
               "%d 字节" % (pcap.stat().st_size if pcap.exists() else 0))

    if not all(r[0] for r in ROWS):
        print("  ---- A.log 末尾 ----"); print(tail(logdir / "A.log"))
        print("  ---- B.log 末尾 ----"); print(tail(logdir / "B.log"))


def case_gui_pjsua(logdir, capture=True):
    print("\n[用例 2] GUI ↔ 原版 pjsua.exe（课程基线程序）")
    if not PJSUA.exists():
        record(False, "找到原版 pjsua.exe", str(PJSUA))
        return

    wav_a, wav_b = logdir / "tone-440.wav", logdir / "tone-660.wav"
    make_tone(wav_a, 440)
    make_tone(wav_b, 660)

    pcap = logdir / "gui-pjsua.pcapng"
    cap = None
    if capture:
        cap = start_dumpcap(pcap, "udp port 15070 or udp port 15071 or udp port 14000 or udp port 14010", 22)
        time.sleep(0.8)

    pj_log = logdir / "pjsua.log"
    pj_args = [str(PJSUA), "--no-tcp", "--no-color", "--log-level=5", "--no-tones", "--no-vad",
               "--ip-addr=127.0.0.1", "--bound-addr=127.0.0.1", "--max-calls=1",
               "--local-port=15071", "--rtp-port=14010", "--null-audio",
               "--clock-rate=8000", "--add-codec=PCMU/8000/1",
               "--id=sip:b@127.0.0.1", "--auto-answer=200",
               "--play-file=" + wav_b.name, "--auto-play",
               "--rec-file=B-pjsua-recv.wav", "--auto-rec",
               "--log-file=" + pj_log.name]
    console = open(logdir / "pjsua-console.txt", "wb")
    pb = subprocess.Popen(pj_args, cwd=str(logdir), stdin=subprocess.PIPE,
                          stdout=console, stderr=subprocess.STDOUT,
                          creationflags=CREATE_NO_WINDOW)
    time.sleep(1.5)

    a_args = ["--local-port", "15070", "--rtp-port", "14000", "--ip", "127.0.0.1",
              "--null-audio", "--hidden", "--auto-caller",
              "--uri", "sip:b@127.0.0.1:15071",
              "--play-wav", wav_a.name, "--record", "A-recv.wav",
              "--talk-ms", "5000", "--exit-after-ms", "16000", "--log", "A.log"]
    pa, ca = run_proc("A", a_args, logdir, 25)

    rc_a = pa.wait(timeout=30)
    ca.close()
    time.sleep(1.0)
    try:
        pb.stdin.write(b"q\n"); pb.stdin.flush()
    except Exception:
        pass
    try:
        pb.wait(timeout=8)
    except Exception:
        pb.kill()
    console.close()
    if cap:
        try:
            cap.wait(timeout=15)
        except Exception:
            cap.kill()

    la = (logdir / "A.log").read_text(encoding="utf-8", errors="replace")
    lp = pj_log.read_text(encoding="utf-8", errors="replace") if pj_log.exists() else ""

    record(rc_a == 0, "GUI 主叫退出码 0", "实际 %d" % rc_a)
    record("通话已建立" in la, "GUI 日志出现「通话已建立」")
    record("媒体状态：收发中" in la, "GUI 媒体进入收发中")
    record("CONFIRMED" in lp, "pjsua 日志出现 CONFIRMED")
    record("200 OK" in la or "200 OK" in lp, "信令出现 200 OK")

    p = logdir / "A-recv.wav"
    if p.exists() and p.stat().st_size > 1000:
        f, rms = dominant_freq(p)
        record(abs(f - 660) <= 15 and rms > 200,
               "GUI 收到 pjsua 的 660 Hz（实测 %.0f Hz，RMS %.0f）" % (f, rms))
    else:
        record(False, "A-recv.wav 已生成")

    if cap:
        analyze_capture(pcap, logdir, "gui-pjsua")
        record(pcap.exists() and pcap.stat().st_size > 2000, "抓包文件已生成")

    if not all(r[0] for r in ROWS):
        print("  ---- A.log 末尾 ----"); print(tail(logdir / "A.log"))
        print("  ---- pjsua.log 末尾 ----"); print(tail(pj_log))


def case_shot(logdir):
    print("\n[用例 3] 界面截图（窗口放在屏幕外，不打扰桌面）")
    wav_b = logdir / "tone-660.wav"
    make_tone(wav_b, 660)

    b_args = ["--local-port", "15071", "--rtp-port", "14010", "--ip", "127.0.0.1",
              "--null-audio", "--hidden", "--auto-answer",
              "--play-wav", wav_b.name, "--talk-ms", "7000",
              "--exit-after-ms", "14000", "--log", "B.log"]
    pb, cb = run_proc("B", b_args, logdir, 20)
    time.sleep(0.6)

    shot = logdir / "gui-window.bmp"
    a_args = ["--local-port", "15070", "--rtp-port", "14000", "--ip", "127.0.0.1",
              "--null-audio", "--auto-caller", "--uri", "sip:b@127.0.0.1:15071",
              "--pos", "-2400,-2400", "--shot", str(shot), "--shot-delay-ms", "2600",
              "--talk-ms", "5000", "--exit-after-ms", "9000", "--log", "A.log"]
    pa, ca = run_proc("A", a_args, logdir, 20)
    rc_a = pa.wait(timeout=20)
    ca.close()
    try:
        pb.wait(timeout=20)
    except Exception:
        pb.kill()
    cb.close()

    record(rc_a == 0, "截图实例退出码 0", "实际 %d" % rc_a)
    record(shot.exists() and shot.stat().st_size > 5000, "截图文件已生成",
           "%d 字节" % (shot.stat().st_size if shot.exists() else 0))

    png = logdir / "gui-window.png"
    if shot.exists():
        try:
            from PIL import Image
            Image.open(shot).save(png)
            record(png.exists(), "转成 PNG", str(png))
        except Exception as e:
            record(False, "转成 PNG", repr(e))


WM_COMMAND = 0x0111
IDC_DIAL, IDC_ANSWER, IDC_HANGUP = 1002, 1003, 1004


def find_gui_window(pid):
    """按进程号找到 guiua 的主窗口（类名 GuiUAWindow）。"""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    found = []

    EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, lp):
        p = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value == pid:
            cls = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, cls, 64)
            if cls.value == "GuiUAWindow":
                found.append(hwnd)
                return False
        return True

    user32.EnumWindows(EnumProc(cb), 0)
    return found[0] if found else None


def post_cmd(hwnd, cid):
    """发送 WM_COMMAND，与鼠标点击按钮产生的消息完全一致。"""
    import ctypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    return bool(user32.PostMessageW(hwnd, WM_COMMAND, cid, 0))


def count_text(path, needle):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace").count(needle)
    except Exception:
        return 0


def wait_count(path, needle, want, timeout=12.0):
    end = time.time() + timeout
    while time.time() < end:
        if count_text(path, needle) >= want:
            return True
        time.sleep(0.2)
    return False


def wait_for_text(path, needle, timeout=12.0):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if needle in Path(path).read_text(encoding="utf-8", errors="replace"):
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


def case_buttons(logdir):
    print("\n[用例 4] 按钮点击路径（PostMessage WM_COMMAND，等价于鼠标点击）")
    if not EXE.exists():
        record(False, "guiua.exe 存在")
        return

    b_args = ["--local-port", "15071", "--rtp-port", "14010", "--ip", "127.0.0.1",
              "--null-audio", "--hidden",
              "--talk-ms", "0", "--exit-after-ms", "18000", "--log", "B.log"]
    pb, cb = run_proc("B", b_args, logdir, 25)
    time.sleep(0.5)
    a_args = ["--local-port", "15070", "--rtp-port", "14000", "--ip", "127.0.0.1",
              "--null-audio", "--hidden", "--uri", "sip:b@127.0.0.1:15071",
              "--talk-ms", "0", "--exit-after-ms", "18000", "--log", "A.log"]
    pa, ca = run_proc("A", a_args, logdir, 25)
    time.sleep(1.0)

    ha = find_gui_window(pa.pid)
    hb = find_gui_window(pb.pid)
    record(bool(ha) and bool(hb), "找到两个 GUI 窗口句柄", "A=%s B=%s" % (ha, hb))
    if not (ha and hb):
        pa.kill(); pb.kill(); ca.close(); cb.close()
        return

    record(post_cmd(ha, IDC_DIAL), "向 A 发送「拨号」按钮消息")
    ok_incoming = wait_for_text(logdir / "B.log", "来电", 8)
    record(ok_incoming, "B 收到来电")
    if ok_incoming:
        record(post_cmd(hb, IDC_ANSWER), "向 B 发送「接听」按钮消息")

    ok_conn = wait_for_text(logdir / "A.log", "通话已建立", 8)
    record(ok_conn, "A 侧通话建立")
    time.sleep(0.8)
    record(post_cmd(ha, IDC_HANGUP), "向 A 发送「挂断」按钮消息")
    record(wait_for_text(logdir / "A.log", "通话结束", 8), "A 侧通话结束")

    pa.wait(timeout=25); pb.wait(timeout=25)
    ca.close(); cb.close()

    la = (logdir / "A.log").read_text(encoding="utf-8", errors="replace")
    lb = (logdir / "B.log").read_text(encoding="utf-8", errors="replace")
    record("拨号 → sip:b@127.0.0.1:15071" in la, "A 日志记录拨号动作")
    record("接听 → 200 OK（成功）" in lb, "B 日志记录接听动作")
    record("挂断（成功）" in la, "A 日志记录挂断动作")
    record("媒体状态：收发中" in la and "媒体状态：收发中" in lb, "两端媒体均进入收发中")


def case_audio(logdir):
    print("\n[用例 5] 真实声卡（不接 --null-audio，音量很低，约 2 秒）")
    tone = logdir / "tone-quiet.wav"
    make_tone(tone, 660, seconds=2.0, amp=1200)

    b_args = ["--local-port", "15071", "--rtp-port", "14010", "--ip", "127.0.0.1",
              "--auto-answer", "--hidden", "--play-wav", tone.name,
              "--talk-ms", "4000", "--exit-after-ms", "14000", "--log", "B.log"]
    pb, cb = run_proc("B", b_args, logdir, 20)
    time.sleep(0.8)
    a_args = ["--local-port", "15070", "--rtp-port", "14000", "--ip", "127.0.0.1",
              "--auto-caller", "--uri", "sip:b@127.0.0.1:15071",
              "--record", "A-mic.wav", "--talk-ms", "3000",
              "--exit-after-ms", "14000", "--log", "A.log"]
    pa, ca = run_proc("A", a_args, logdir, 20)

    rc_a = pa.wait(timeout=25); rc_b = pb.wait(timeout=25)
    ca.close(); cb.close()

    la = (logdir / "A.log").read_text(encoding="utf-8", errors="replace")
    lb = (logdir / "B.log").read_text(encoding="utf-8", errors="replace")
    record(rc_a == 0 and rc_b == 0, "两端正常退出", "A=%d B=%d" % (rc_a, rc_b))
    record("通话已建立" in la and "通话已建立" in lb, "两端通话建立")
    record("媒体状态：收发中" in la and "媒体状态：收发中" in lb, "两端媒体收发中（真实声卡）")
    rec = logdir / "A-mic.wav"
    record(rec.exists() and rec.stat().st_size > 2000, "麦克风录音已生成",
           "%d 字节" % (rec.stat().st_size if rec.exists() else 0))
    started = ("playback stream started" in la or "playback stream started" in lb)
    bad = [w for w in ("Unable to open", "error opening", "no sound device")
           if w.lower() in la.lower() or w.lower() in lb.lower()]
    record(started and not bad, "声音设备正常打开（WMME 播放/采集流已启动）", "、".join(bad))


def case_redial(logdir):
    print("\n[用例 6] 错误处理 + 挂断后重新拨号")
    # 6a：非法 URI，应记日志并正常退出，不能卡在弹窗
    c_args = ["--local-port", "15072", "--rtp-port", "14020", "--ip", "127.0.0.1",
              "--null-audio", "--hidden", "--auto-caller",
              "--uri", "b@127.0.0.1:15071",
              "--exit-after-ms", "2500", "--log", "C.log"]
    pc, cc = run_proc("C", c_args, logdir, 10)
    try:
        rc_c = pc.wait(timeout=12)
    except Exception:
        pc.kill(); rc_c = -1
    cc.close()
    lc = (logdir / "C.log").read_text(encoding="utf-8", errors="replace")
    record(rc_c in (0, 2), "非法 URI 时按预期退出，未卡在弹窗", "退出码 %s（2 = 自动模式未建立通话）" % rc_c)
    record("不合法" in lc, "非法 URI 被拒绝并写入日志")

    # 6b：拨号 → 挂断 → 再拨号
    b_args = ["--local-port", "15071", "--rtp-port", "14010", "--ip", "127.0.0.1",
              "--null-audio", "--hidden", "--auto-answer",
              "--talk-ms", "0", "--exit-after-ms", "30000", "--log", "B.log"]
    pb, cb = run_proc("B", b_args, logdir, 35)
    time.sleep(0.5)
    a_args = ["--local-port", "15070", "--rtp-port", "14000", "--ip", "127.0.0.1",
              "--null-audio", "--hidden", "--uri", "sip:b@127.0.0.1:15071",
              "--talk-ms", "0", "--exit-after-ms", "30000", "--log", "A.log"]
    pa, ca = run_proc("A", a_args, logdir, 35)
    time.sleep(1.0)
    ha = find_gui_window(pa.pid)
    record(bool(ha), "找到 A 窗口句柄")
    if not ha:
        pa.kill(); pb.kill(); ca.close(); cb.close()
        return

    post_cmd(ha, IDC_DIAL)
    record(wait_count(logdir / "A.log", "通话已建立", 1, 8), "第一次通话建立")
    post_cmd(ha, IDC_HANGUP)
    record(wait_count(logdir / "A.log", "通话结束", 1, 8), "第一次通话结束")

    time.sleep(1.2)
    post_cmd(ha, IDC_DIAL)
    record(wait_count(logdir / "A.log", "通话已建立", 2, 10), "挂断后第二次通话建立")
    post_cmd(ha, IDC_HANGUP)
    record(wait_count(logdir / "A.log", "通话结束", 2, 8), "第二次通话结束")

    pa.wait(timeout=30); pb.wait(timeout=30)
    ca.close(); cb.close()
    la = (logdir / "A.log").read_text(encoding="utf-8", errors="replace")
    record(la.count("拨号 → sip:b@127.0.0.1:15071") == 2, "日志记录两次拨号",
           "实际 %d 次" % la.count("拨号 → sip:b@127.0.0.1:15071"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", default="all",
                    choices=["all", "gui-gui", "gui-pjsua", "shot", "buttons", "audio", "redial"])
    ap.add_argument("--no-capture", action="store_true")
    args = ap.parse_args()

    if not EXE.exists():
        sys.exit("找不到 guiua.exe，请先运行 build.py --audio")

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    logdir = GUI_DIR / "logs" / stamp
    logdir.mkdir(parents=True, exist_ok=True)
    print("输出目录：%s" % logdir)

    t0 = time.time()
    if args.case in ("all", "gui-gui"):
        case_gui_gui(logdir, not args.no_capture)
    if args.case in ("all", "gui-pjsua"):
        CURRENT[0] = "gui-pjsua"
        case_gui_pjsua(logdir, not args.no_capture)
    if args.case in ("all", "shot"):
        CURRENT[0] = "shot"
        case_shot(logdir)
    if args.case in ("all", "buttons"):
        CURRENT[0] = "buttons"
        case_buttons(logdir)
    if args.case in ("all", "redial"):
        CURRENT[0] = "redial"
        case_redial(logdir)
    if args.case == "audio":
        CURRENT[0] = "audio"
        case_audio(logdir)

    ok = all(r[0] for r in ROWS)
    lines = ["%s  %s  %s" % ("PASS" if r[0] else "FAIL", r[1], r[2]) for r in ROWS]
    (logdir / "summary.txt").write_text("\n".join(lines), encoding="utf-8")

    print("\n用例结果：%s，耗时 %.1f s" % ("全部通过" if ok else "存在失败", time.time() - t0))
    print("汇总：%s" % (logdir / "summary.txt"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
