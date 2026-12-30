"""Local-only Windows test. Never starts the interactive program."""
import json
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from datetime import datetime

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE.parent / "gui/tests"))
sys.path.insert(0, str(HERE.parent / "proxy"))
from selftest import make_tone, read_wav, goertzel
from sipproxy import SipProxy


class TestProxy(SipProxy):
    """Save each initial SDP offer and reject it without establishing media."""

    def on_request(self, start, headers, body, addr):
        if " sip:offer-check@example.com " in start:
            if start.startswith("INVITE "):
                (Path(self.output)/f"offer-{addr[1]}.sdp").write_bytes(body.encode())
                self.send_simple_response(486, "Busy Here", headers, addr)
            return
        return super().on_request(start, headers, body, addr)


def main():
    integrated = "--host" in sys.argv
    root = HERE / "obj" / datetime.now().strftime("loop-%Y%m%d-%H%M%S")
    root.mkdir(parents=True)
    print("Logs", root, flush=True)
    exe = HERE / "obj/test/test-client.exe"
    drop = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    drop.bind(("127.0.0.1", 0))
    if integrated:
        # Reserve an unused port only long enough to discover its number.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
    else:
        proxy = TestProxy("127.0.0.1", 0, "example.com", str(root/"proxy.jsonl"), False)
        proxy.output = root
        port = proxy.port = proxy.sock.getsockname()[1]
        threading.Thread(target=proxy.run, daemon=True).start()
    users = {"lin": 440, "1001": 660}
    clients = {}

    def log(user):
        f = root/user/"run.log"
        return f.read_text(encoding="utf-8", errors="replace") if f.exists() else ""

    try:
        for user, frequency in users.items():
            home = root/user
            home.mkdir()
            make_tone(home/"tone.wav", frequency)
            clients[user] = subprocess.Popen(
                [str(exe), user, str(port), str(drop.getsockname()[1]),
                 *(["host"] if integrated else [])], cwd=home,
                creationflags=subprocess.CREATE_NO_WINDOW)
        end = time.monotonic() + 32
        while not all("PASS registered" in log(u) for u in users):
            if time.monotonic() > end or any(p.poll() is not None for p in clients.values()):
                raise RuntimeError("startup failed")
            time.sleep(.1)
        if not integrated:
            assert len(proxy.loc) == 2 and len({entry["port"] for entry in proxy.loc.values()}) == 2
        print("Connected to", port, "hosted by client" if integrated else "external proxy",flush=True)
        for user in ([] if integrated else users):
            offer = (root / f"offer-{proxy.loc[user]['port']}.sdp").read_text()
            media = {p[0]:int(p[1]) for ln in offer.splitlines() if ln.startswith("m=")
                     for p in [ln[2:].split()]}
            assert media.get("audio", 0) and media.get("video", 0) and "H264/90000" in offer, media
            print("PASS default video offer", user, media, flush=True)
        for user in users:
            (root/user/"start").touch()
        for user, client in clients.items():
            assert client.wait(timeout=18) == 0
            s = log(user)
            assert ("PASS hosted" if integrated and user == "lin" else "PASS reused") in s
            assert all("PASS "+t in s for t in ("input", "retry", "registered", "video default", "finished"))
            assert s.count("PASS established") == 2
            assert s.count("音频文件注入通话") >= 2
            other = 660 if user == "lin" else 440
            for n in (1, 2):
                rate, samples = read_wav(root/user/f"recv{n}.wav")
                windows = []
                for i in range(0, len(samples)-rate//5, rate//5):
                    chunk = samples[i:i+rate//5]
                    signal = goertzel(chunk, rate, other)
                    if signal > 500000 and signal > 5 * goertzel(chunk, rate, users[user]):
                        windows.append(i / rate)
                assert len(windows) >= 7, (user, n, windows)
                print(f"PASS {user} call {n}: received {other} Hz in {len(windows)} windows")
        if integrated:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                probe.bind(("127.0.0.1", port))
            print("PASS hosted proxy, existing service reused, port released on exit",port)
            return
        events = [json.loads(row) for row in (root/"proxy.jsonl").read_text(encoding="utf-8").splitlines()]
        requests = {row["ruri"] for row in events if row.get("method") == "INVITE" and row["kind"] == "forward"}
        assert requests == {"sip:lin@example.com", "sip:1001@example.com"}, requests
        assert proxy.stats["bye"] >= 2 and proxy.stats["not_found"] == 0, proxy.stats
        print("PASS proxy", proxy.stats)
    except BaseException:
        for user, client in clients.items():
            print(user, client.poll(), log(user)[-820:])
        raise
    finally:
        for proc in clients.values():
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=4)
        drop.close()


if __name__ == "__main__":
    main()
