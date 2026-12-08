#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""设备热插拔刷新验证。

做法：程序启动后先选中某个摄像头，再向窗口投递 WM_DEVICECHANGE（接入/移除各一次），
检查：
  1. 日志出现"收到设备变更通知"；
  2. 600ms 防抖后出现"设备列表已刷新"；
  3. 刷新前后选中的设备**名字不变**（pjsua 的设备 ID 会错位，只能按名字恢复）；
  4. 下拉项数量不变（设备没真的拔掉，列表应保持一致）。

由于 WM_DEVICECHANGE 是系统消息，跨进程 PostMessage/SendMessage 会被系统拒绝
（错误 1159 / 87），测试改为让程序自己在 1.5s 时投递——除"系统真实通知"外，
消息处理、防抖、重枚举、原名恢复整条链路都被覆盖。

说明：这里验证的是窗口消息处理与重枚举逻辑；真实插拔硬件未在本机执行。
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
RUN = GUI / "logs" / time.strftime("hotplug-%Y%m%d-%H%M%S")
RUN.mkdir(parents=True, exist_ok=True)
CNW = 0x08000000
WM_DEVICECHANGE = 0x0219
DBT_DEVICEARRIVAL = 0x8000
DBT_DEVICEREMOVECOMPLETE = 0x8004
CB_GETCOUNT = 0x0146
CB_GETCURSEL = 0x0147
CB_SETCURSEL = 0x014E
CB_GETLBTEXT = 0x0148

ROWS = []


def rec(ok, name, detail=""):
    ROWS.append((ok, name, detail))
    print(("  [通过] " if ok else "  [失败] ") + name + ("  —— " + detail if detail else ""))


def main():
    if not EXE.exists():
        sys.exit("缺少 guiua-video.exe")

    log = RUN / "A.log"
    p = subprocess.Popen([str(EXE), "--local-port", "15070", "--rtp-port", "14000",
                          "--ip", "127.0.0.1", "--null-audio", "--video",
                          "--video-cap-dev", "5", "--hidden",
                          "--self-hotplug-ms", "1500",
                          "--log", str(log), "--exit-after-ms", "9000"],
                         cwd=str(RUN), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=CNW)
    time.sleep(2.2)

    u = ctypes.WinDLL("user32", use_last_error=True)
    found = []
    CB = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(h, lp):
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(h, ctypes.byref(pid))
        cls = ctypes.create_unicode_buffer(64)
        u.GetClassNameW(h, cls, 64)
        if pid.value == p.pid and cls.value == "GuiUAWindow":
            found.append(h)
            return False
        return True

    u.EnumWindows(CB(cb), 0)
    if not found:
        p.kill()
        sys.exit("找不到主窗口")
    hwnd = found[0]

    combos = {}
    CC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def ccb(ch, lp):
        cid = u.GetDlgCtrlID(ch)
        cls = ctypes.create_unicode_buffer(32)
        u.GetClassNameW(ch, cls, 32)
        if cls.value == "ComboBox":
            combos[cid] = ch
        return True

    u.EnumChildWindows(hwnd, CC(ccb), 0)
    cam = combos.get(1015)
    mic = combos.get(1014)
    rec(bool(cam), "找到摄像头下拉框")
    rec(bool(mic), "找到麦克风下拉框")
    if not cam:
        p.kill()
        return 1

    n0 = u.SendMessageW(cam, CB_GETCOUNT, 0, 0)
    u.SendMessageW(cam, CB_SETCURSEL, 2, 0)          # 选第 3 项
    buf = ctypes.create_unicode_buffer(160)
    u.SendMessageW(cam, CB_GETLBTEXT, 2, ctypes.byref(buf))
    before = buf.value
    rec(bool(before), "刷新前选中设备", before)

    # 程序会在 1.5s 时向自己投递 WM_DEVICECHANGE（跨进程伪造系统消息会被拒）
    time.sleep(2.5)

    text = log.read_text(encoding="utf-8", errors="replace")
    rec("自测：模拟一次设备接入事件" in text, "自测事件已触发")
    rec("收到设备变更通知" in text, "窗口收到 WM_DEVICECHANGE")
    rec("设备列表已刷新" in text, "防抖后执行了重枚举")
    rec(text.count("设备列表已刷新（按系统当前设备重建）") == 1,
        "只执行一次重枚举（防抖生效）",
        "出现 %d 次" % text.count("设备列表已刷新（按系统当前设备重建）"))

    n1 = u.SendMessageW(cam, CB_GETCOUNT, 0, 0)
    u.SendMessageW(cam, CB_GETLBTEXT, u.SendMessageW(cam, CB_GETCURSEL, 0, 0), ctypes.byref(buf))
    after = buf.value
    rec(n1 == n0, "刷新后设备数量不变", "%d → %d" % (n0, n1))
    rec(after == before, "按名字保留了原选中设备", "%s → %s" % (before, after))

    try:
        p.wait(timeout=15)
    except Exception:
        p.kill()

    ok = all(r[0] for r in ROWS)
    (RUN / "summary.txt").write_text(
        "\n".join("%s\t%s\t%s" % ("PASS" if r[0] else "FAIL", r[1], r[2]) for r in ROWS),
        encoding="utf-8")
    print("\n结果：%s（%d 项）\n输出：%s" % ("全部通过" if ok else "存在失败", len(ROWS), RUN))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
