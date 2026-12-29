#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""构建带视频支持的 pjsua（独立源码树，不动基线）。

产物：pjproject-video/pjsip-apps/bin/pjsua-x86_64-x64-vc14-Release.exe
"""
import glob
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
TREE = os.path.join(ROOT, "pjproject-video")
LOG = os.path.join(ROOT, "build-video.log")
CNW = 0x08000000

cands = sorted(glob.glob(r"C:\Program Files\Microsoft Visual Studio\2022\*\MSBuild\Current\Bin\MSBuild.exe"))
if not cands:
    sys.exit("找不到 MSBuild.exe")
msb = cands[-1]
sln = os.path.join(TREE, "pjproject-vs14.sln")
if not os.path.exists(sln):
    sys.exit("找不到解决方案：%s" % sln)

cmd = [msb, sln, "/t:pjsua", "/p:Configuration=Release", "/p:Platform=x64",
       "/p:PlatformToolset=v143", "/m:1", "/nr:false", "/p:MultiProcessorCompilation=true", "/nologo", "/v:m", "/clp:Summary"]

print("MSBuild:", msb)
print("Solution:", sln)
print("日志:", LOG)
# Git Bash 环境里有 http_proxy 与 HTTP_PROXY 两个大小写重复的变量，
# .NET 构造 ProcessStartInfo 环境字典时会抛 "已添加项"，导致 MSB6001。
# 这里传一份去重后的干净环境。
clean = {}
for k, v in os.environ.items():
    if k.startswith("BASH_FUNC_") or k.startswith("CODEBUDDY_"):
        continue
    if k.lower() in ("http_proxy", "https_proxy", "all_proxy", "no_proxy"):
        continue
    if any(kk.lower() == k.lower() for kk in clean):
        continue
    clean[k] = v
print("传入环境变量 %d 个（已去重、去代理）" % len(clean))

t0 = time.time()
print("正在构建视频库，详细日志同步保存到", LOG, flush=True)
with open(LOG, "wb") as f, subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        creationflags=CNW, env=clean) as p:
    for line in p.stdout:
        f.write(line)
        f.flush()
        sys.stdout.buffer.write(line)
        sys.stdout.buffer.flush()
print("返回码 %d，耗时 %.1f s" % (p.returncode, time.time() - t0))

exe = os.path.join(TREE, "pjsip-apps", "bin", "pjsua-x86_64-x64-vc14-Release.exe")
print("产物存在:", os.path.exists(exe), exe)
if os.path.exists(exe):
    print("大小:", os.path.getsize(exe))
sys.exit(p.returncode)
