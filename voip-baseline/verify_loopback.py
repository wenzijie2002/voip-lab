"""Verify that two native PJSUA endpoints exchange and decode audio locally."""

import csv
import math
import struct
import subprocess
import sys
import time
import wave
from pathlib import Path


ROOT = Path(__file__).resolve().parent
EXE = ROOT / "pjproject-2.18" / "pjsip-apps" / "bin" / "pjsua-x86_64-x64-vc14-Release.exe"
WIRESHARK = Path(r"C:\Program Files\Wireshark")
SIP_PORTS = (15060, 15061)
RTP_PORTS = (14000, 14010)
FREQUENCIES = (440, 660)


def wait_for(path, marker, process, timeout=8):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists() and marker in path.read_bytes():
            return
        if process.poll() is not None:
            break
        time.sleep(0.08)
    raise RuntimeError(f"Missing {marker!r} in {path.name}; process status {process.poll()}")


def send(process, commands):
    process.stdin.write(commands.encode("ascii"))
    process.stdin.flush()


def make_tone(path, frequency):
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        samples = [round(5200 * math.sin(math.tau * frequency * n / 8000)) for n in range(8000)]
        wav.writeframes(struct.pack(f"<{len(samples)}h", *samples))


def verify_recording(path, expected, other):
    with wave.open(str(path), "rb") as wav:
        rate, width, channels = wav.getframerate(), wav.getsampwidth(), wav.getnchannels()
        if (width, channels) != (2, 1):
            raise RuntimeError(f"Unexpected PCM format in {path.name}")
        samples = wav.readframes(wav.getnframes())
    size = rate // 10
    vectors = [
        [(math.cos(math.tau * hz * n / rate), math.sin(math.tau * hz * n / rate)) for n in range(size)]
        for hz in (expected, other)
    ]
    matches = 0
    for offset in range(0, len(samples) - size * 2 + 1, size * 2):
        block = struct.unpack_from(f"<{size}h", samples, offset)
        amplitudes = []
        for vector in vectors:
            real = sum(sample * basis[0] for sample, basis in zip(block, vector))
            imag = sum(sample * basis[1] for sample, basis in zip(block, vector))
            amplitudes.append(2 * math.hypot(real, imag) / size)
        if amplitudes[0] > max(500, 5 * amplitudes[1]):
            matches += 1
    if matches < 15:
        raise RuntimeError(f"Only {matches / 10:.1f}s of decoded {expected} Hz in {path.name}")
    return f"{path.name}: decoded peer's {expected} Hz in {matches / 10:.1f}s of PCM"


def launch_endpoint(directory, name, index, output):
    options = [
        "--no-tcp", "--no-color", "--log-level=5", "--no-tones", "--no-vad",
        "--ip-addr=127.0.0.1", "--bound-addr=127.0.0.1", "--max-calls=1",
        f"--local-port={SIP_PORTS[index]}", f"--rtp-port={RTP_PORTS[index]}",
        "--null-audio", "--clock-rate=8000", "--add-codec=PCMU/8000/1",
        f"--log-file={name}.log", f"--play-file={name}-sent.wav", "--auto-play",
        f"--rec-file={name}-received.wav", "--auto-rec",
    ]
    return subprocess.Popen([str(EXE), *options], cwd=directory, stdin=subprocess.PIPE,
                            stdout=output, stderr=subprocess.STDOUT)


def capture_call(directory):
    capture = directory / "voice-baseline.pcapng"
    ports = (*SIP_PORTS, *RTP_PORTS, *(port + 1 for port in RTP_PORTS))
    port_filter = " or ".join(f"port {port}" for port in ports)
    args = [str(WIRESHARK / "dumpcap.exe"), "-i", r"\Device\NPF_Loopback", "-f",
            f"udp and ({port_filter})", "-a", "duration:14", "-w", str(capture)]
    processes = []
    with (directory / "dumpcap.log").open("wb") as dump_log, \
         (directory / "A-console.log").open("wb") as a_out, \
         (directory / "B-console.log").open("wb") as b_out:
        try:
            dump = subprocess.Popen(args, stdout=dump_log, stderr=subprocess.STDOUT)
            processes.append(dump)
            wait_for(directory / "dumpcap.log", b"File:", dump)
            a = launch_endpoint(directory, "A", 0, a_out)
            processes.append(a)
            b = launch_endpoint(directory, "B", 1, b_out)
            processes.append(b)
            a_log = directory / "A.log"
            b_log = directory / "B.log"
            wait_for(a_log, b"STARTING --> RUNNING", a)
            wait_for(b_log, b"STARTING --> RUNNING", b)
            send(a, f"m\nsip:b@127.0.0.1:{SIP_PORTS[1]}\n")
            wait_for(b_log, b"Incoming call for account", b)
            send(b, "a\n180\n")
            wait_for(a_log, b"SIP/2.0 180 Ringing", a)
            send(b, "a\n200\n")
            wait_for(a_log, b"state changed to CONFIRMED", a)
            wait_for(b_log, b"state changed to CONFIRMED", b)
            time.sleep(4)
            send(a, "dq\nh\n")
            wait_for(b_log, b"Call 0 is DISCONNECTED", b)
            wait_for(a_log, b"Received Response msg 200/BYE", a)
            send(a, "q\n")
            send(b, "q\n")
            for process in (a, b, dump):
                if process.wait(timeout=18) != 0:
                    raise RuntimeError(f"Process {process.pid} failed, exit {process.returncode}")
        finally:
            for process in reversed(processes):
                if process.poll() is None:
                    process.kill()
                    process.wait()
                if process.stdin is not None:
                    process.stdin.close()
    return capture


def verify_packets(capture):
    args = [str(WIRESHARK / "tshark.exe"), "-n", "-r", str(capture)]
    for port in SIP_PORTS:
        args += ["-d", f"udp.port=={port},sip"]
    for port in RTP_PORTS:
        args += ["-d", f"udp.port=={port},rtp"]
    fields = ("frame.number", "udp.srcport", "udp.dstport", "sip.Method", "sip.Status-Code",
              "sip.CSeq.method", "sip.Call-ID", "rtp.p_type")
    args += ["-Y", "sip || rtp", "-T", "fields", "-E", "header=y", "-E", "separator=,"]
    for field in fields:
        args += ["-e", field]
    packets = subprocess.check_output(args, text=True, encoding="utf-8", timeout=15)
    (capture.parent / "packets.csv").write_text(packets, encoding="utf-8")
    rows = list(csv.DictReader(packets.splitlines()))
    sip = [row for row in rows if row["sip.Call-ID"]]
    events = [(row["sip.Method"], row["sip.Status-Code"], row["sip.CSeq.method"]) for row in sip]
    expected = [("INVITE", "", "INVITE"), ("", "180", "INVITE"), ("", "200", "INVITE"),
                ("ACK", "", "ACK"), ("BYE", "", "BYE"), ("", "200", "BYE")]
    ordered = iter(events)
    if len({row["sip.Call-ID"] for row in sip}) != 1 or any(event not in ordered for event in expected):
        raise RuntimeError(f"Unexpected SIP exchange: {events}")
    print("SIP: INVITE -> 180 -> 200/INVITE -> ACK -> BYE -> 200/BYE")
    for source, destination in (RTP_PORTS, RTP_PORTS[::-1]):
        count = sum(row["udp.srcport"] == str(source) and row["udp.dstport"] == str(destination)
                    and row["rtp.p_type"] == "0" for row in rows)
        if count < 75:
            raise RuntimeError(f"Insufficient PCMU RTP packets: {source} -> {destination}: {count}")
        print(f"RTP PCMU: {source} -> {destination}: {count} packets")


if __name__ == "__main__":
    directory = ROOT / (sys.argv[1] if len(sys.argv) > 1 else "verification")
    directory.mkdir(exist_ok=False)
    for name, frequency in zip(("A", "B"), FREQUENCIES):
        make_tone(directory / f"{name}-sent.wav", frequency)
    verify_packets(capture_call(directory))
    print(verify_recording(directory / "A-received.wav", FREQUENCIES[1], FREQUENCIES[0]))
    print(verify_recording(directory / "B-received.wav", FREQUENCIES[0], FREQUENCIES[1]))
