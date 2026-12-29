"""Prepare the unified client from a clean Windows checkout."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
VIDEO = HERE.parent / "video"
PJ = VIDEO / "pjproject-video"
SDK = HERE / "voip-sdk-v1.zip"
HASH = "728f5ed89975ffd1bc0eebf12ba5f7089c5e7b25b46a37ecad406e58b95b46d7"
REPO = "wenzijie2002/voip-lab"
TAG = "v0.3.0"


def run(*args):
    print(">", *args, flush=True)
    subprocess.run(args, check=True, cwd=ROOT)


def download():
    import http.client
    import json
    import tempfile
    import urllib.request

    # Send credentials only to api.github.com, never to the asset redirect.
    if not shutil.which("git"):
        raise RuntimeError("未找到 Git")
    result = subprocess.run(["git", "-c", "credential.interactive=false", "credential", "fill"],
                            input=f"protocol=https\nhost=github.com\npath={REPO}.git\n\n",
                            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"},
                            text=True, capture_output=True, timeout=30)
    token = dict(s.split("=", 1) for s in result.stdout.splitlines() if "=" in s).get("password")
    if not token:
        raise RuntimeError("Git 未保存可用的 GitHub 凭据")

    def api(path, accept):
        con = http.client.HTTPSConnection("api.github.com", timeout=45)
        con.request("GET", "/repos/"+REPO+path, headers={
            "Authorization": "Bearer "+token, "User-Agent": "VoIP-build", "Accept": accept})
        response = con.getresponse()
        if response.status not in (200, 302):
            raise RuntimeError(f"GitHub HTTP {response.status}")
        return response

    with api("/releases/tags/"+TAG, "application/vnd.github+json") as info:
        asset = next(a for a in json.load(info)["assets"] if a["name"] == SDK.name)
    with tempfile.TemporaryDirectory(dir=HERE) as td:
        cache = Path(td) / SDK.name
        with api("/releases/assets/"+str(asset["id"]), "application/octet-stream") as response:
            src = response
            if response.status == 302:
                url = response.getheader("Location", "")
                if not url.startswith("https://"):
                    raise RuntimeError("无效的下载地址")
                src = urllib.request.urlopen(url, timeout=60)
            with src, cache.open("wb") as out:
                while chunk := src.read(1024*1024):
                    out.write(chunk)
                    print(f"SDK {out.tell()*100//asset['size']}%", flush=True)
        if hashlib.sha256(cache.read_bytes()).hexdigest() != HASH:
            raise RuntimeError("SDK 校验失败")
        cache.rename(SDK)


def prepare():
    if not SDK.exists():
        print("正在下载视频开发包…", flush=True)
        try:
            download()
        except Exception as exc:
            sys.exit(f"自动下载失败 ({type(exc).__name__})。请登录 https://github.com/{REPO}/releases/tag/{TAG} 下载 {SDK.name} 到 {HERE} 后重试。")
    if hashlib.sha256(SDK.read_bytes()).hexdigest() != HASH:
        sys.exit(f"校验失败，请重新下载并替换 {SDK}")
    tp = VIDEO / "third_party"
    with zipfile.ZipFile(SDK) as z:
        for item in z.infolist():
            dest = tp / item.filename
            if dest.exists():
                if dest.read_bytes() != z.read(item):
                    sys.exit(f"已有依赖与指定版本不一致，请先备份并移走 {dest}")
            else:
                z.extract(item, tp)
    if not PJ.exists():
        import tempfile
        print("解压 PJSIP 源码，首次准备可能需要几分钟…", flush=True)
        with tempfile.TemporaryDirectory(dir=VIDEO) as tmp:
            with tarfile.open(ROOT / "voip-baseline/pjproject-2.18.tar.gz") as tar:
                for i, member in enumerate(tar):
                    if i % 500 == 0:
                        print("已处理源码条目", i, flush=True)
                    tar.extract(member, tmp, filter="data")
            (Path(tmp) / "pjproject-2.18").rename(PJ)
    if not (PJ / "pjproject-vs14.sln").exists():
        sys.exit(f"PJSIP 源码不完整，请检查 {PJ}")
    cfg = PJ / "pjlib/include/pj/config_site.h"
    source = VIDEO / "video-config-site.h"
    if cfg.exists() and cfg.read_bytes().splitlines() != source.read_bytes().splitlines():
        sys.exit(f"请先备份自定义配置 {cfg}")
    if not cfg.exists():
        shutil.copyfile(source, cfg)
    run(sys.executable, "-B", "-X", "utf8", VIDEO / "patch_projects.py")


def portable_exe(path):
    """Remove the checkout prefix from MSVC __FILE__ literals in our unsigned release."""
    blob = path.read_bytes()
    for enc in ("utf-8", "mbcs", "utf-16le"):
        prefix = (str(ROOT) + "\\").encode(enc, errors="replace")
        # Only replace whole string prefixes. Keep offsets and suffix pointers intact.
        sep = "\0".encode(enc)
        width = len(prefix) // len(sep)
        relative = (".\\" * (width // 2) + "\\" * (width % 2)).encode(enc)
        blob = blob.replace(sep + prefix, sep + relative)
        if prefix.lower() in blob.lower():
            raise RuntimeError("本机路径未完全清除，已停止打包")
    return blob


def package(bin_dir, vs):
    from server_runtime import runtime
    _, py = runtime()
    redist = sorted((Path(vs) / "VC/Redist/MSVC").glob("*/x64/Microsoft.VC143.CRT/msvcp140.dll"))
    if not redist:
        sys.exit("缺少 MSVC v143 x64 运行库，请安装 VS C++ 桌面开发组件")
    tp = VIDEO / "third_party"
    files = ["SDL2.dll", "avcodec-60.dll", "avutil-58.dll", "swscale-7.dll",
             "swresample-4.dll", "sipproxy.py", "licenses/Python-LICENSE.txt"]
    files += ["server/"+n for n in ("host.py", "python.exe", py+".dll", py+"._pth",
              py+".zip", "vcruntime140.dll", "vcruntime140_1.dll", "_socket.pyd",
              "select.pyd", "unicodedata.pyd", "zlib1.dll") if (bin_dir/"server"/n).exists()]
    out = HERE / "VoIP-unified-win64.zip"
    with zipfile.ZipFile(out.with_suffix(".tmp"), "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("VoIP.exe", portable_exe(bin_dir/"VoIP.exe"))
        for n in files:
            z.write(bin_dir/n, n)
        for n in ["vcruntime140.dll", "vcruntime140_1.dll", "licenses/PJSIP-COPYING.txt",
                  "licenses/SDL2-COPYING.txt", "licenses/FFmpeg-LICENSE.txt"]:
            z.write(tp/n, n)
        z.write(redist[-1], "msvcp140.dll")
        z.write(HERE/"使用说明.txt", "使用说明.txt")
    out.with_suffix(".tmp").replace(out)
    print("运行包", out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", nargs="?", choices=["Release", "Debug", "Both"], default="Release")
    ap.add_argument("--deps-only", action="store_true")
    args = ap.parse_args()
    print("[1/4] 检查 VS 2022 和 Python", flush=True)
    from server_runtime import runtime
    runtime()
    vswhere = Path(os.environ["ProgramFiles(x86)"]) / "Microsoft Visual Studio/Installer/vswhere.exe"
    if not vswhere.exists():
        sys.exit("请安装 VS 2022 C++ 桌面开发、MSVC v143 和 Windows SDK")
    vs = subprocess.check_output([vswhere, "-latest", "-products", "*", "-version", "[17,18)",
                                  "-requires", "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
                                  "-property", "installationPath", "-utf8"], encoding="utf8").strip()
    ms = Path(vs) / "MSBuild/Current/Bin/MSBuild.exe"
    if not vs or not ms.exists():
        sys.exit("未找到 VS 2022 C++ 工具链，请安装 v143 和 Windows SDK")
    print("[2/4] 校验 SDK 并准备 PJSIP", flush=True)
    prepare()
    os.environ["CL"] = (os.environ.get("CL", "") + " /MP4 /utf-8").strip()
    for config in (["Release", "Debug"] if args.mode == "Both" else [args.mode]):
        opts = ["/m:1", "/nr:false", "/nologo", "/v:m", "/p:Configuration="+config,
                "/p:Platform=x64", "/p:PlatformToolset=v143", "/p:MultiProcessorCompilation=true"]
        opts += ["/fl", f"/flp:LogFile={HERE / ('build-'+config+'.log')};Append;Encoding=UTF-8"]
        print("[3/4] 编译视频依赖", config, flush=True)
        run(ms, PJ / "pjproject-vs14.sln", "/t:libpjproject", *opts)
        lib = PJ / "lib" / f"libpjproject-x86_64-x64-vc14-{config}.lib"
        if not lib.is_file():
            sys.exit(f"缺少产物 {lib}")
        if not args.deps_only:
            print("[4/4] 编译客户端", config, flush=True)
            run(ms, HERE / "vs2022/VoIP.vcxproj", *opts, "/p:HostPython="+sys.executable)
            folder = HERE / "vs2022/bin" / config
            print("完成", folder / "VoIP.exe")
            if config == "Release":
                package(folder, vs)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(f"构建失败，退出码 {error.returncode}，请查看上方首条错误。")
