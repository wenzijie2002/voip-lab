"""启动包自检：在后台无窗口启动两个 pjsua 实例，完成一次真实的 SIP 通话并抓包。

不使用鼠标、不打开任何窗口、不需要交互输入。所有子进程都以
CREATE_NO_WINDOW 启动，stdin/stdout 全部重定向到管道或文件。

用法：
    python verify-kit.py            # 在当前目录生成 logs/<时间戳>/
    python verify-kit.py --no-capture   # 不抓包，只验证通话与音频

退出码 0 表示全流程通过。
"""

import csv
import math
import os
import shutil
import struct
import subprocess
import sys
import threading
import time
import wave
from datetime import datetime
from pathlib import Path

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

HERE = Path(__file__).resolve().parent
EXE = HERE / "pjsua-x86_64-x64-vc14-Release.exe"
WIRESHARK = Path(os.environ.get("WIRESHARK_DIR", r"C:\Program Files\Wireshark"))
DUMPCAP = WIRESHARK / "dumpcap.exe"
TSHARK = WIRESHARK / "tshark.exe"

SIP_PORTS = (15060, 15061)
RTP_PORTS = (14000, 14010)
FREQUENCIES = {"A": 440, "B": 660}      # 本端发什么
EXPECT = {"A": 660, "B": 440}           # 本端应该收到什么
LOOPBACK_DEVICE = r"\Device\NPF_Loopback"


class Step:
    """记录每一步的结果，最后统一打印。"""

    def __init__(self):
        self.rows = []

    def ok(self, name, detail=""):
        self.rows.append((True, name, detail))
        print(f"  [PASS] {name}" + (f"  —— {detail}" if detail else ""))

    def fail(self, name, detail=""):
        self.rows.append((False, name, detail))
        print(f"  [FAIL] {name}" + (f"  —— {detail}" if detail else ""))

    def passed(self):
        return all(r[0] for r in self.rows)


def make_tone(path, frequency, seconds=1.0, rate=8000):
    """生成 16 bit 单声道 PCM 单音，pjsua 的 --play-file 只认这种格式。"""
    count = int(rate * seconds)
    samples = [round(5200 * math.sin(math.tau * frequency * n / rate)) for n in range(count)]
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        wav.writeframes(struct.pack(f"<{count}h", *samples))


def dft_amplitude(block, rate, hz):
    real = sum(s * math.cos(math.tau * hz * n / rate) for n, s in enumerate(block))
    imag = sum(s * math.sin(math.tau * hz * n / rate) for n, s in enumerate(block))
    return 2 * math.hypot(real, imag) / len(block)


def analyse_recording(path, expected, other, rate=8000):
    """把录音切成 100 ms 一块，逐块判断主导频率，返回 (命中块数, 串入块数, 总块数)。"""
    with wave.open(str(path), "rb") as wav:
        rate = wav.getframerate()
        width, channels = wav.getsampwidth(), wav.getnchannels()
        frames = wav.readframes(wav.getnframes())
    if (width, channels) != (2, 1):
        raise RuntimeError(f"{path.name} 不是 16 bit 单声道 PCM")
    size = rate // 10
    total = len(frames) // (size * 2)
    hit = cross = 0
    for i in range(total):
        block = struct.unpack_from(f"<{size}h", frames, i * size * 2)
        a_exp = dft_amplitude(block, rate, expected)
        a_oth = dft_amplitude(block, rate, other)
        if a_exp > 500 and a_exp > 3 * a_oth:
            hit += 1
        elif a_oth > a_exp:
            cross += 1
    return hit, cross, total


class Endpoint:
    """一个 pjsua 实例：stdin 管道投喂命令，stdout 与日志都落盘。"""

    def __init__(self, name, sip_port, rtp_port, logdir):
        self.name = name
        self.sip_port = sip_port
        self.rtp_port = rtp_port
        self.logpath = logdir / f"{name}.log"
        self.consolepath = logdir / f"{name}-console.log"
        self.proc = None
        self._console = None
        self._offset = 0

    def start(self, logdir):
        args = [
            str(EXE),
            "--no-tcp", "--no-color", "--log-level=5", "--no-tones", "--no-vad",
            "--ip-addr=127.0.0.1", "--bound-addr=127.0.0.1", "--max-calls=1",
            f"--local-port={self.sip_port}", f"--rtp-port={self.rtp_port}",
            "--null-audio", "--clock-rate=8000", "--add-codec=PCMU/8000/1",
            f"--log-file={self.logpath.name}",
            f"--play-file={self.name}-sent.wav", "--auto-play",
            f"--rec-file={self.name}-received.wav", "--auto-rec",
        ]
        self._console = open(self.consolepath, "wb")
        self.proc = subprocess.Popen(
            args, cwd=str(logdir),
            stdin=subprocess.PIPE, stdout=self._console, stderr=subprocess.STDOUT,
            creationflags=CREATE_NO_WINDOW,
        )

    def send(self, text):
        if self.proc is None or self.proc.stdin is None:
            raise RuntimeError(f"{self.name} 未启动")
        self.proc.stdin.write(text.encode("ascii"))
        self.proc.stdin.flush()

    def wait_log(self, marker, timeout=12):
        """增量扫描日志文件，等到 marker 出现；进程提前退出则立即报错。"""
        deadline = time.monotonic() + timeout
        needle = marker.encode() if isinstance(marker, str) else marker
        while time.monotonic() < deadline:
            if self.logpath.exists():
                data = self.logpath.read_bytes()
                if needle in data[self._offset:]:
                    self._offset = len(data)
                    return True
            if self.proc is not None and self.proc.poll() is not None:
                if self.logpath.exists() and needle in self.logpath.read_bytes():
                    return True
                raise RuntimeError(
                    f"{self.name} 在等待 {marker!r} 时退出，退出码 {self.proc.returncode}")
            time.sleep(0.05)
        raise TimeoutError(f"{self.name} 等待 {marker!r} 超时（{timeout}s）")

    def close(self):
        try:
            if self.proc is not None and self.proc.stdin is not None:
                self.proc.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        if self._console is not None:
            self._console.close()

    def kill(self):
        if self.proc is not None and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait()


def tail(path, n=12):
    if not path.exists():
        return f"（{path.name} 不存在）"
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return "\n".join("      " + ln[:150] for ln in lines[-n:])


def run_capture(logdir, steps, duration=16):
    """启动 dumpcap 抓回环流量；失败只记录警告，不阻断通话验证。"""
    if not DUMPCAP.exists():
        steps.fail("dumpcap 抓包", f"找不到 {DUMPCAP}")
        return None
    pcap = logdir / "voice-kit.pcapng"
    bpf = "udp and (" + " or ".join(f"port {p}" for p in (*SIP_PORTS, *RTP_PORTS,
                                                          *(p + 1 for p in RTP_PORTS))) + ")"
    args = [str(DUMPCAP), "-i", LOOPBACK_DEVICE, "-f", bpf, "-a", f"duration:{duration}",
            "-w", str(pcap)]
    logpath = logdir / "dumpcap.log"
    handle = open(logpath, "wb")
    proc = subprocess.Popen(args, stdout=handle, stderr=subprocess.STDOUT,
                            creationflags=CREATE_NO_WINDOW)
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        if logpath.exists() and b"File:" in logpath.read_bytes():
            steps.ok("dumpcap 启动", f"接口 {LOOPBACK_DEVICE}，过滤 {bpf}")
            return proc, handle, pcap, logpath
        if proc.poll() is not None:
            handle.close()
            steps.fail("dumpcap 启动", "进程提前退出，可能是缺少 Npcap 或权限不足")
            print(tail(logpath))
            return None
        time.sleep(0.05)
    steps.fail("dumpcap 启动", "等待 File: 超时")
    return None


def extract_evidence(pcap, logdir, steps):
    """用 tshark 从新抓的包提取证据，存成 CSV 便于和基线对照。"""
    if not TSHARK.exists():
        steps.fail("tshark 提取", f"找不到 {TSHARK}")
        return {}
    base = [str(TSHARK), "-n", "-r", str(pcap)]
    for port in SIP_PORTS:
        base += ["-d", f"udp.port=={port},sip"]
    for port in RTP_PORTS:
        base += ["-d", f"udp.port=={port},rtp"]
    for port in (p + 1 for p in RTP_PORTS):
        base += ["-d", f"udp.port=={port},rtcp"]

    def dump(args, name):
        out = subprocess.run(args, capture_output=True, text=True, timeout=60,
                             encoding="utf-8", errors="replace")
        (logdir / name).write_text(out.stdout, encoding="utf-8")
        return out.stdout

    dump(base + ["-Y", "sip", "-T", "fields", "-E", "header=y", "-E", "separator=,",
                 "-e", "frame.number", "-e", "frame.time_relative", "-e", "ip.src",
                 "-e", "udp.srcport", "-e", "udp.dstport", "-e", "sip.Method",
                 "-e", "sip.Status-Code", "-e", "sip.CSeq.seq", "-e", "sip.CSeq.method",
                 "-e", "sip.Call-ID"], "sip.csv")
    dump(base + ["-Y", "rtp", "-T", "fields", "-E", "header=y", "-E", "separator=,",
                 "-e", "rtp.ssrc", "-e", "udp.srcport", "-e", "udp.dstport",
                 "-e", "rtp.p_type", "-e", "rtp.seq", "-e", "rtp.timestamp",
                 "-e", "frame.len"], "rtp.csv")
    phr = dump(base + ["-q", "-z", "io,phs"], "protocol-hierarchy.txt")

    stats = {}
    try:
        rows = list(csv.DictReader((logdir / "sip.csv").read_text(encoding="utf-8").splitlines()))
        stats["sip_frames"] = len(rows)
        stats["call_ids"] = {r["sip.Call-ID"] for r in rows if r["sip.Call-ID"]}
        methods = [(r["sip.Method"] or r["sip.Status-Code"], r["sip.CSeq.method"]) for r in rows]
        stats["methods"] = methods
    except Exception:  # noqa: BLE001
        stats["sip_frames"] = 0

    try:
        rows = list(csv.DictReader((logdir / "rtp.csv").read_text(encoding="utf-8").splitlines()))
        stats["rtp_frames"] = len(rows)
        for src, dst in (RTP_PORTS, RTP_PORTS[::-1]):
            key = f"{src}->{dst}"
            sel = [r for r in rows if r["udp.srcport"] == str(src)
                   and r["udp.dstport"] == str(dst) and r["rtp.p_type"] == "0"]
            stats[key] = len(sel)
    except Exception:  # noqa: BLE001
        stats["rtp_frames"] = 0
    stats["hierarchy"] = phr
    return stats


def main():
    no_capture = "--no-capture" in sys.argv
    if not EXE.exists():
        raise SystemExit(f"同目录下找不到 {EXE.name}")

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    logdir = HERE / "logs" / stamp
    logdir.mkdir(parents=True, exist_ok=True)

    print("=" * 62)
    print("VoIP 启动包 · 后台双实例自检")
    print("=" * 62)
    print(f"工作目录  {HERE}")
    print(f"输出目录  {logdir}")
    print(f"可执行    {EXE.name}")
    print()

    for name, hz in FREQUENCIES.items():
        make_tone(logdir / f"{name}-sent.wav", hz)
    print("已生成测试音频：" + "，".join(f"{n} 发 {f} Hz" for n, f in FREQUENCIES.items()))
    print()

    steps = Step()
    procs = []
    capture = None          # dumpcap 进程
    dump_handle = None
    pcap_path = None
    a = b = None
    try:
        print("[1/6] 启动抓包")
        if no_capture:
            print("  [SKIP] 按参数要求跳过抓包")
        else:
            started = run_capture(logdir, steps)
            if started is not None:
                capture, dump_handle, pcap_path, _ = started

        print("[2/6] 启动两个实例（无窗口）")
        a = Endpoint("A", SIP_PORTS[0], RTP_PORTS[0], logdir)
        b = Endpoint("B", SIP_PORTS[1], RTP_PORTS[1], logdir)
        a.start(logdir)
        procs.append(a)
        b.start(logdir)
        procs.append(b)
        a.wait_log("STARTING --> RUNNING")
        b.wait_log("STARTING --> RUNNING")
        steps.ok("两个实例进入 RUNNING 状态", f"A:{SIP_PORTS[0]}  B:{SIP_PORTS[1]}")

        print("[3/6] 拨号与接听")
        a.send(f"m\nsip:b@127.0.0.1:{SIP_PORTS[1]}\n")
        b.wait_log("Incoming call for account")
        steps.ok("B 收到来电")
        b.send("a\n180\n")
        a.wait_log("SIP/2.0 180 Ringing")
        steps.ok("A 收到 180 Ringing")
        b.send("a\n200\n")
        a.wait_log("state changed to CONFIRMED")
        b.wait_log("state changed to CONFIRMED")
        steps.ok("双方进入 CONFIRMED（媒体通道建立）")

        print("[4/6] 通话 4 秒后挂断")
        time.sleep(4)
        a.send("h\n")
        b.wait_log("Call 0 is DISCONNECTED")
        a.wait_log("Received Response msg 200/BYE")
        steps.ok("BYE 往返完成，B 侧显示 DISCONNECTED")
        a.send("q\n")
        b.send("q\n")

        print("[5/6] 等待进程退出")
        for ep in (a, b):
            code = ep.proc.wait(timeout=20)
            if code == 0:
                steps.ok(f"{ep.name} 正常退出", f"退出码 {code}")
            else:
                steps.fail(f"{ep.name} 退出异常", f"退出码 {code}")
        if capture is not None:
            code = capture.wait(timeout=30)
            dump_handle.close()
            if code == 0:
                steps.ok("dumpcap 正常结束", f"退出码 {code}")
            else:
                steps.fail("dumpcap 退出异常", f"退出码 {code}")
    except Exception as exc:  # noqa: BLE001
        steps.fail("流程执行", f"{type(exc).__name__}: {exc}")
        for ep in (a, b):
            if ep is not None:
                print(f"\n  --- {ep.name}.log 末尾 ---")
                print(tail(ep.logpath))
    finally:
        for ep in procs:
            ep.kill()
            ep.close()
        if capture is not None and capture.poll() is None:
            capture.kill()
        if dump_handle is not None and not dump_handle.closed:
            dump_handle.close()

    print("[6/6] 音频与抓包核对")
    for name in ("A", "B"):
        wav = logdir / f"{name}-received.wav"
        if not wav.exists():
            steps.fail(f"{name} 录音存在", "文件未生成")
            continue
        try:
            hit, cross, total = analyse_recording(wav, EXPECT[name], FREQUENCIES[name])
            detail = f"收到 {EXPECT[name]} Hz：{hit}/{total} 块命中，串扰 {cross} 块"
            if hit >= total * 0.9 and cross == 0:
                steps.ok(f"{name} 双向音频", detail)
            else:
                steps.fail(f"{name} 双向音频", detail)
        except Exception as exc:  # noqa: BLE001
            steps.fail(f"{name} 录音分析", str(exc))

    stats = {}
    pcap = pcap_path or (logdir / "voice-kit.pcapng")
    if pcap.exists() and pcap.stat().st_size > 0:
        steps.ok("抓包文件已生成", f"{pcap.name}  {pcap.stat().st_size:,} 字节")
        stats = extract_evidence(pcap, logdir, steps)
        if stats.get("sip_frames", 0) >= 7 and len(stats.get("call_ids", ())) == 1:
            steps.ok("SIP 会话唯一且完整", f"{stats['sip_frames']} 条消息，1 个 Call-ID")
        else:
            steps.fail("SIP 会话完整性", f"{stats.get('sip_frames', 0)} 条消息")
        for key in (f"{RTP_PORTS[0]}->{RTP_PORTS[1]}", f"{RTP_PORTS[1]}->{RTP_PORTS[0]}"):
            count = stats.get(key, 0)
            if count >= 150:
                steps.ok(f"RTP {key}", f"{count} 包 PCMU")
            else:
                steps.fail(f"RTP {key}", f"仅 {count} 包")

    print()
    print("=" * 62)
    total = len(steps.rows)
    ok = sum(1 for r in steps.rows if r[0])
    print(f"结果：{ok}/{total} 项通过")
    if stats.get("hierarchy"):
        for line in stats["hierarchy"].splitlines():
            if any(k in line for k in ("frame", "sip", "rtp", "rtcp")):
                print("  " + line.strip())
    print("=" * 62)
    print(f"日志与证据：{logdir}")
    return 0 if steps.passed() else 1


if __name__ == "__main__":
    sys.exit(main())
