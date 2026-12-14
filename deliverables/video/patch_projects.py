#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""给 pjmedia 的两个 vcxproj 补 SDL2 / FFmpeg 的头文件、库目录与链接依赖。

做法与讲义第 115 页一致：在 pjmedia_videodev 工程里加 SDL2 的 include 与 lib，
在 pjmedia_codec 工程里加 FFmpeg 的 include 与 lib，并把 .lib 写进附加依赖项。
"""
import glob
import os
import re
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
TP = os.path.join(ROOT, "third_party")


def find_dir(base, marker, prefer=None):
    """在 base 下找包含 marker 文件的目录；prefer 用于优先匹配 x64。"""
    hits = []
    for root, dirs, files in os.walk(base):
        if marker in files:
            hits.append(root)
    if prefer:
        hits.sort(key=lambda p: (0 if prefer.lower() in p.lower() else 1, len(p)))
    return hits[0] if hits else None


def patch(path, inc_dirs, lib_dirs, libs):
    if not os.path.exists(path):
        print("缺少工程：", path)
        return False
    s = open(path, encoding="utf-8", errors="replace").read()
    orig = s

    # 头文件目录：所有配置组都加（不能只加第一组，那是 Debug|Win32）
    inc = ";".join(inc_dirs)
    if "<AdditionalIncludeDirectories>" in s:
        s = re.sub(r"<AdditionalIncludeDirectories>([^<]*)</AdditionalIncludeDirectories>",
                   lambda m: "<AdditionalIncludeDirectories>%s</AdditionalIncludeDirectories>"
                             % (m.group(1) if inc.split(";")[0] in m.group(1) else inc + ";" + m.group(1)),
                   s)
    # 库目录（不存在就插到 <Link> 里）
    libd = ";".join(lib_dirs)
    if lib_dirs and "<AdditionalLibraryDirectories>" not in s and "<Link>" in s:
        s = s.replace("<Link>", "<Link>\n      <AdditionalLibraryDirectories>%s;%%(AdditionalLibraryDirectories)</AdditionalLibraryDirectories>" % libd)
    if "<AdditionalLibraryDirectories>" in s:
        s = re.sub(r"<AdditionalLibraryDirectories>([^<]*)</AdditionalLibraryDirectories>",
                   lambda m: "<AdditionalLibraryDirectories>%s</AdditionalLibraryDirectories>"
                             % (m.group(1) if libd.split(";")[0] in m.group(1) else libd + ";" + m.group(1)),
                   s)
    # 附加依赖（幂等）
    deplist = ";".join(libs) + ";%(AdditionalDependencies)"
    if "<AdditionalDependencies>" in s:
        s = re.sub(r"<AdditionalDependencies>([^<]*)</AdditionalDependencies>",
                   lambda m: "<AdditionalDependencies>%s</AdditionalDependencies>"
                             % (m.group(1) if libs[0] in m.group(1) else deplist),
                   s)

    # 后处理：每个 <Link> 块都确保有依赖与库目录（不同配置组结构不一致）
    dep = ";".join(libs) + ";%(AdditionalDependencies)"
    def _link(m):
        body = m.group(1)
        if libs[0] in body:
            return m.group(0)
        add = "<AdditionalDependencies>%s</AdditionalDependencies>" % dep
        if lib_dirs and "<AdditionalLibraryDirectories>" not in body:
            add += ("<AdditionalLibraryDirectories>%s;%%(AdditionalLibraryDirectories)"
                    "</AdditionalLibraryDirectories>") % ";".join(lib_dirs)
        return "<Link>" + add + body + "</Link>"
    if libs:
        s = re.sub(r"<Link>(.*?)</Link>", _link, s, flags=re.S)

    if s != orig:
        open(path, "w", encoding="utf-8", newline="\n").write(s)
        print("已修补：", os.path.basename(path))
        return True
    print("未改动（可能没有对应节点）：", os.path.basename(path))
    return False


def main():
    sdl_inc = find_dir(os.path.join(TP, "SDL2"), "SDL.h")
    sdl_lib = find_dir(os.path.join(TP, "SDL2"), "SDL2.lib", prefer="x64")
    ff_inc = (find_dir(os.path.join(TP, "ffmpeg6"), "avcodec.h")
              or find_dir(os.path.join(TP, "ffmpeg"), "avcodec.h", prefer="6.1"))
    if ff_inc and os.path.basename(ff_inc).lower() == "libavcodec":
        ff_inc = os.path.dirname(ff_inc)          # 头文件根目录是 include，不是 include\libavcodec
    ff_lib = (find_dir(os.path.join(TP, "ffmpeg6"), "avcodec.lib", prefer="x64")
              or find_dir(os.path.join(TP, "ffmpeg"), "avcodec.lib", prefer="6.1"))

    print("SDL include:", sdl_inc)
    print("SDL lib    :", sdl_lib)
    print("FFmpeg inc :", ff_inc)
    print("FFmpeg lib :", ff_lib)
    if not all([sdl_inc, sdl_lib, ff_inc, ff_lib]):
        print("依赖不全，请按 README 配置 SDL2 和 FFmpeg")
        return 1

    build = os.path.join(ROOT, "pjproject-video", "pjmedia", "build")
    patch(os.path.join(build, "pjmedia_videodev.vcxproj"),
          [sdl_inc], [sdl_lib], ["SDL2.lib"])
    patch(os.path.join(build, "pjmedia_codec.vcxproj"),
          [ff_inc], [ff_lib],
          ["avcodec.lib", "avutil.lib", "swscale.lib", "swresample.lib"])
    # pjmedia 本体也用到 ffmpeg_util.h，必须带头文件路径
    patch(os.path.join(build, "pjmedia.vcxproj"), [ff_inc], [], [])

    # 静态库工程不负责链接；SDL2/FFmpeg 的 .lib 要加在最终可执行文件 pjsua 上
    pjsua = os.path.join(ROOT, "pjproject-video", "pjsip-apps", "build", "pjsua.vcxproj")
    patch(pjsua, [], [sdl_lib, ff_lib],
          ["SDL2.lib", "avcodec.lib", "avutil.lib", "swscale.lib", "swresample.lib"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
