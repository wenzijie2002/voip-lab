# -*- coding: utf-8 -*-
"""为两棵 pjproject 编 Debug 版静态库（libpjproject）。

产物：
    voip-baseline/pjproject-2.18/lib/libpjproject-x86_64-x64-vc14-Debug.lib
    deliverables/video/pjproject-video/lib/libpjproject-x86_64-x64-vc14-Debug.lib

注意：基线树只新增 Debug 库，Release 库不会被改动。
"""
import glob
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DELIV = os.path.abspath(os.path.join(HERE, "..", ".."))
TREES = [
    os.path.join(os.path.dirname(DELIV), "voip-baseline", "pjproject-2.18"),
    os.path.join(DELIV, "video", "pjproject-video"),
]

tool = sorted(glob.glob(r"C:\Program Files\Microsoft Visual Studio\2022\*\MSBuild\Current\Bin\MSBuild.exe"))[-1]

env = {}
for k, v in os.environ.items():
    if k.startswith("BASH_FUNC_") or k.startswith("CODEBUDDY_"):
        continue
    if k.lower() in ("http_proxy", "https_proxy", "all_proxy", "no_proxy"):
        continue
    if any(kk.lower() == k.lower() for kk in env):
        continue
    env[k] = v

rc_all = 0
for tree in TREES:
    sln = os.path.join(tree, "pjproject-vs14.sln")
    print("\n=== 构建 %s ===" % tree, flush=True)
    cmd = [tool, sln, "/t:libpjproject", "/p:Configuration=Debug", "/p:Platform=x64",
           "/m", "/nologo", "/v:m"]
    p = subprocess.run(cmd, env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", creationflags=0x08000000)
    tail = (p.stdout or "") + (p.stderr or "")
    print("\n".join(tail.splitlines()[-8:]), flush=True)
    print("返回码:", p.returncode, flush=True)
    rc_all |= p.returncode

    lib = os.path.join(tree, "lib", "libpjproject-x86_64-x64-vc14-Debug.lib")
    print("Debug 库:", os.path.exists(lib), os.path.getsize(lib) if os.path.exists(lib) else "")
    pdb = os.path.join(tree, "lib", "libpjproject-x86_64-x64-vc14-Debug.pdb")
    print("Debug PDB:", os.path.exists(pdb), os.path.getsize(pdb) if os.path.exists(pdb) else "")

sys.exit(rc_all)
