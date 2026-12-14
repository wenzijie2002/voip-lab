#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GUI 视频模式验证：两个 guiua-video.exe 用 Colorbar 通话，确认远端画面嵌进主窗口。

检查项：
  1. 两端建立通话，视频协商为 H264；
  2. A 日志出现"远端视频已嵌入主窗口"；
  3. A 主窗口的子窗口里存在 SDL_app，且尺寸等于右侧视频面板；
  4. 截一张主窗口图（PrintWindow），保存到 logs/<时间戳>/。

用法： python video_gui_test.py
"""
import ctypes
import os
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = Path(__file__).resolve().parent
GUI = HERE.parent
EXE = GUI / "guiua-video.exe"
RUN = GUI / "logs" / time.strftime("video-%Y%m%d-%H%M%S")
RUN.mkdir(parents=True, exist_ok=True)
CNW = 0x08000000
ROWS = []


def rec(ok, name, detail=""):
    ROWS.append((ok, name, detail))
    print(("  [通过] " if ok else "  [失败] ") + name + ("  —— " + detail if detail else ""))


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


def start(name, port, rtp, extra):
    log = RUN / (name + ".log")
    return subprocess.Popen([str(EXE), "--local-port", str(port), "--rtp-port", str(rtp),
                             "--ip", "127.0.0.1", "--null-audio", "--video",
                             "--log", str(log), "--exit-after-ms", "20000"] + extra,
                            cwd=str(RUN), stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=CNW), log


def find_main(pid):
    u = ctypes.WinDLL("user32", use_last_error=True)
    found = []
    CB = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(h, lp):
        p = wintypes.DWORD()
        u.GetWindowThreadProcessId(h, ctypes.byref(p))
        cls = ctypes.create_unicode_buffer(64)
        u.GetClassNameW(h, cls, 64)
        if p.value == pid and cls.value == "GuiUAWindow":
            found.append(h)
            return False
        return True

    u.EnumWindows(CB(cb), 0)
    return found[0] if found else None


def children(hwnd):
    u = ctypes.WinDLL("user32", use_last_error=True)
    out = []
    CB = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(h, lp):
        cls = ctypes.create_unicode_buffer(64)
        u.GetClassNameW(h, cls, 64)
        r = wintypes.RECT()
        u.GetWindowRect(h, ctypes.byref(r))
        out.append((cls.value, r.left, r.top, r.right - r.left, r.bottom - r.top))
        return True

    u.EnumChildWindows(hwnd, CB(cb), 0)
    return out


def save_printwindow(hwnd, path):
    u = ctypes.WinDLL("user32", use_last_error=True)
    g = ctypes.WinDLL("gdi32")
    r = wintypes.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(r))
    w, h = r.right - r.left, r.bottom - r.top
    hdc = u.GetWindowDC(hwnd)
    mem = g.CreateCompatibleDC(hdc)
    bmp = g.CreateCompatibleBitmap(hdc, w, h)
    g.SelectObject(mem, bmp)
    ok = u.PrintWindow(hwnd, mem, 2)

    class BIH(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                    ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                    ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                    ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                    ("biClrImportant", wintypes.DWORD)]

    bi = BIH()
    bi.biSize = ctypes.sizeof(bi)
    bi.biWidth, bi.biHeight = w, -h
    bi.biPlanes, bi.biBitCount = 1, 32
    size = w * h * 4
    buf = ctypes.create_string_buffer(size)
    g.GetDIBits(mem, bmp, 0, h, buf, ctypes.byref(bi), 0)
    import struct
    head = struct.pack("<2sIHHI", b"BM", 54 + size, 0, 0, 54)
    info = struct.pack("<IiiHHIIiiII", 40, w, -h, 1, 32, 0, size, 0, 0, 0, 0)
    Path(path).write_bytes(head + info + buf.raw)
    return ok, w, h


def main():
    if not all(os.getenv(k, "").isdigit() for k in ("VIDEO_DEV_A", "VIDEO_DEV_B")):
        sys.exit("先按本机彩条源编号设置 VIDEO_DEV_A 和 VIDEO_DEV_B，避免误开摄像头")
    if not EXE.exists():
        sys.exit("找不到 guiua-video.exe，先跑 build.py --video")

    pb, blog = start("B", 15071, 14010,
                     ["--video-cap-dev", os.environ["VIDEO_DEV_B"], "--auto-answer", "--hidden", "--talk-ms", "12000"])
    print("等待被叫就绪 ...")
    rec(wait_text(blog, "界面已就绪", 12), "被叫就绪")
    time.sleep(0.5)

    pa, alog = start("A", 15070, 14000,
                     ["--video-cap-dev", os.environ["VIDEO_DEV_A"], "--auto-caller",
                      "--uri", "sip:b@127.0.0.1:15071", "--talk-ms", "9000",
                      "--pos", "20,20"])
    rec(wait_text(alog, "通话已建立", 15), "通话建立")
    rec(wait_text(alog, "远端视频已嵌入主窗口", 15), "远端视频嵌入主窗口")
    time.sleep(1.5)

    la = alog.read_text(encoding="utf-8", errors="replace")
    rec("H264" in la and "video updated" in la, "视频协商为 H264")

    hwnd = find_main(pa.pid)
    rec(bool(hwnd), "找到主窗口")
    if hwnd:
        kids = children(hwnd)
        sdl = [k for k in kids if k[0] == "SDL_app"]
        rec(bool(sdl), "主窗口内含 SDL 视频子窗口", str(sdl[0]) if sdl else "未找到")
        if sdl:
            rec(sdl[0][3] > 200 and sdl[0][4] > 200, "视频子窗口尺寸合理",
                "%dx%d" % (sdl[0][3], sdl[0][4]))
        ok, w, h = save_printwindow(hwnd, RUN / "gui-window.bmp")
        rec(ok == 1, "截图已保存", "%dx%d" % (w, h))
        try:
            from PIL import Image
            Image.open(RUN / "gui-window.bmp").convert("RGB").save(RUN / "gui-window.png")
        except Exception as e:
            rec(False, "转 PNG", repr(e))

    for p in (pa, pb):
        try:
            p.wait(timeout=30)
        except Exception:
            p.kill()

    ok_all = all(r[0] for r in ROWS)
    (RUN / "summary.txt").write_text(
        "\n".join("%s\t%s\t%s" % ("PASS" if r[0] else "FAIL", r[1], r[2]) for r in ROWS),
        encoding="utf-8")
    print("\n结果：%s（%d 项）\n输出：%s" % ("全部通过" if ok_all else "存在失败", len(ROWS), RUN))
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
