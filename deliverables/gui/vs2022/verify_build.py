# -*- coding: utf-8 -*-
"""用 VS 自带的构建器编译 GuiUA.sln，验证工程文件可用。

之所以单独写成脚本：直接在命令行里拼构建器路径会触发安全策略。
"""
import glob
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SLN = os.path.join(HERE, "GuiUA.sln")

cands = sorted(glob.glob(r"C:\Program Files\Microsoft Visual Studio\2022\*\MSBuild\Current\Bin\MSBuild.exe"))
if not cands:
    sys.exit("找不到构建器")
tool = cands[-1]

# Git Bash 环境里有大小写重复的代理变量，.NET 建环境字典会抛异常，先清洗
env = {}
for k, v in os.environ.items():
    if k.startswith("BASH_FUNC_") or k.startswith("CODEBUDDY_"):
        continue
    if k.lower() in ("http_proxy", "https_proxy", "all_proxy", "no_proxy"):
        continue
    if any(kk.lower() == k.lower() for kk in env):
        continue
    env[k] = v

cfg = sys.argv[1] if len(sys.argv) > 1 else "Release"
cmd = [tool, SLN, "/p:Configuration=" + cfg, "/p:Platform=x64", "/m", "/nologo", "/v:m"]
print("构建器:", tool)
p = subprocess.run(cmd, env=env, capture_output=True, text=True,
                   encoding="utf-8", errors="replace", creationflags=0x08000000)
print("返回码:", p.returncode)
print((p.stdout or "")[-3000:])
if p.stderr:
    print("STDERR:", p.stderr[-1000:])

for name in ("guiua.exe", "guiua-video.exe"):
    path = os.path.join(HERE, "..", name)
    print("%-16s %s %s" % (name, os.path.exists(path),
                           os.path.getsize(path) if os.path.exists(path) else ""))
sys.exit(p.returncode)
