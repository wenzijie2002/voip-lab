#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""编译 GUI 客户端。

    python build.py            -> guiua-video.exe  （默认视频版，也可显式加 --video）
    python build.py --audio    -> guiua.exe        （纯音频版，链基线静态库）

视频版会把 SDL2.dll 与 FFmpeg 的 DLL 一并拷到本目录，运行时需要它们。
"""
import glob
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DELIV = os.path.dirname(HERE)                       # deliverables/
PJ_BASE = os.path.join(os.path.dirname(DELIV), "voip-baseline", "pjproject-2.18")
PJ_VIDEO = os.path.join(DELIV, "video", "pjproject-video")
TP = os.path.join(DELIV, "video", "third_party")

VIDEO = "--audio" not in sys.argv
PJ = PJ_VIDEO if VIDEO else PJ_BASE
OBJ = os.path.join(HERE, "obj")
OUT = os.path.join(HERE, "guiua-video.exe" if VIDEO else "guiua.exe")

SYS_LIBS = [
    "Iphlpapi.lib", "dsound.lib", "dxguid.lib", "netapi32.lib", "mswsock.lib",
    "ws2_32.lib", "odbc32.lib", "odbccp32.lib", "ole32.lib", "oleaut32.lib",
    "user32.lib", "gdi32.lib", "advapi32.lib", "winmm.lib", "shell32.lib",
    "comctl32.lib", "uuid.lib",
]


def find_dir(base, marker, prefer=None):
    hits = [r for r, _, fs in os.walk(base) if marker in fs]
    if prefer:
        hits.sort(key=lambda p: (0 if prefer.lower() in p.lower() else 1, len(p)))
    return hits[0] if hits else None


def find_toolchain():
    vers = sorted(glob.glob(r"C:\Program Files\Microsoft Visual Studio\2022\*\VC\Tools\MSVC\*\bin\Hostx64\x64\cl.exe"))
    if not vers:
        sys.exit("找不到 cl.exe，请确认已安装 VS2022 的 C++ 桌面开发工作负载")
    cl = vers[-1]
    msvc_root = cl.split(r"\bin\Hostx64\x64\cl.exe")[0]

    sdks = sorted(glob.glob(r"C:\Program Files (x86)\Windows Kits\10\Include\*"))
    sdks = [s for s in sdks if os.path.exists(os.path.join(s, "um", "windows.h"))]
    if not sdks:
        sys.exit("找不到 Windows SDK Include 目录")
    sdk_inc = sdks[-1]
    sdk_lib = os.path.join(r"C:\Program Files (x86)\Windows Kits\10\Lib", os.path.basename(sdk_inc))
    return cl, msvc_root, sdk_inc, sdk_lib


def main():
    sys.stdout.reconfigure(errors="replace")
    if "--audio" in sys.argv and "--video" in sys.argv:
        sys.exit("--audio 和 --video 只能选一个")
    if "--clean" in sys.argv and os.path.isdir(OBJ):
        shutil.rmtree(OBJ)
    os.makedirs(OBJ, exist_ok=True)

    cl, msvc_root, sdk_inc, sdk_lib = find_toolchain()
    print("cl   :", cl)
    print("pj   :", PJ, "(视频版)" if VIDEO else "(音频版)")

    pj_inc = [os.path.join(PJ, p) for p in
              ("pjlib/include", "pjlib-util/include", "pjmedia/include",
               "pjnath/include", "pjsip/include")]
    pj_lib = os.path.join(PJ, "lib", "libpjproject-x86_64-x64-vc14-Release.lib")

    include = [os.path.join(msvc_root, "include"),
               os.path.join(sdk_inc, "ucrt"), os.path.join(sdk_inc, "um"),
               os.path.join(sdk_inc, "shared"), os.path.join(sdk_inc, "winrt")] + pj_inc
    libdirs = [os.path.join(msvc_root, "lib", "x64"),
               os.path.join(sdk_lib, "ucrt", "x64"),
               os.path.join(sdk_lib, "um", "x64"),
               os.path.dirname(pj_lib)]
    libs = [pj_lib] + SYS_LIBS
    defines = ["/DWIN32", "/D_WINDOWS", "/DUNICODE", "/D_UNICODE",
               "/DPJ_WIN64=1", "/DPJ_M_X86_64=1", "/D_CRT_SECURE_NO_WARNINGS"]

    if VIDEO:
        sdl_inc = find_dir(os.path.join(TP, "SDL2"), "SDL.h")
        sdl_lib = find_dir(os.path.join(TP, "SDL2"), "SDL2.lib", prefer="x64")
        ff_inc = find_dir(os.path.join(TP, "ffmpeg6"), "avcodec.h")
        ff_lib = find_dir(os.path.join(TP, "ffmpeg6"), "avcodec.lib", prefer="x64")
        if not all([sdl_inc, sdl_lib, ff_inc, ff_lib]):
            sys.exit("视频依赖不全，请按 README 配置 SDL2、FFmpeg 并运行 patch_projects.py")
        if os.path.basename(ff_inc).lower() == "libavcodec":
            ff_inc = os.path.dirname(ff_inc)
        include += [sdl_inc, ff_inc]
        libdirs += [sdl_lib, ff_lib]
        libs += ["SDL2.lib", "avcodec.lib", "avutil.lib", "swscale.lib", "swresample.lib"]
        defines += ["/DGUI_WITH_VIDEO"]
        print("sdl  :", sdl_inc)
        print("ffmpeg:", ff_inc)

    env = os.environ.copy()
    env["INCLUDE"] = ";".join(include)
    env["LIB"] = ";".join(libdirs)
    rc_dirs = sorted(glob.glob(r"C:\Program Files (x86)\Windows Kits\10\bin\*\x64"))
    rc_dirs = [d for d in rc_dirs if os.path.exists(os.path.join(d, "rc.exe"))]
    env["PATH"] = os.path.dirname(cl) + ";" + (rc_dirs[-1] if rc_dirs else "") + ";" + env.get("PATH", "")

    cmd = [cl, "/nologo", "/EHsc", "/MD", "/O2", "/DNDEBUG", "/utf-8", "/W3"] + defines + [
        "/Fo" + OBJ + os.sep, "/Fe" + OUT,
        os.path.join(HERE, "src", "guiua.cpp"),
        "/link", "/SUBSYSTEM:WINDOWS", "/MACHINE:X64", "/MANIFEST:EMBED",
    ] + libs

    print("\n开始编译 ...\n")
    p = subprocess.run(cmd, env=env, capture_output=True, text=True,
                       encoding="mbcs", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW)
    print((p.stdout or "") + (p.stderr or ""))
    if p.returncode != 0 or not os.path.exists(OUT):
        print("构建失败，返回码", p.returncode)
        return 1

    print("构建成功: %s (%d 字节)" % (OUT, os.path.getsize(OUT)))

    if VIDEO:
        # 运行时 DLL 拷到 exe 旁
        sdl_dir = find_dir(os.path.join(TP, "SDL2"), "SDL2.dll", prefer="x64")
        sdl_dll = os.path.join(sdl_dir, "SDL2.dll") if sdl_dir else None
        ff_bin = find_dir(os.path.join(TP, "ffmpeg6"), "avcodec-60.dll", prefer="bin")
        n = 0
        for src in ([sdl_dll] if sdl_dll else []) + (glob.glob(os.path.join(ff_bin, "*.dll")) if ff_bin else []):
            shutil.copyfile(src, os.path.join(HERE, os.path.basename(src)))
            n += 1
        print("已拷入运行时 DLL：%d 个" % n)
    return 0


if __name__ == "__main__":
    sys.exit(main())
