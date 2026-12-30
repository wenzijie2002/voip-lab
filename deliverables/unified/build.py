"""Build the independent native client. No writes to the original GUI project."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import zipfile

HERE = Path(__file__).resolve().parent
DELIV = HERE.parent
sys.path.insert(0, str(DELIV / "gui"))
from build import find_toolchain, find_dir, SYS_LIBS
from server_runtime import bundle

FILES = ["SDL2.dll", "avcodec-60.dll", "avutil-58.dll", "swscale-7.dll",
         "swresample-4.dll", "vcruntime140.dll", "vcruntime140_1.dll",
         "licenses/PJSIP-COPYING.txt", "licenses/SDL2-COPYING.txt",
         "licenses/FFmpeg-LICENSE.txt"]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--video-dir", type=Path, default=DELIV / "video")
    ap.add_argument("--runtime", type=Path, default=DELIV / "voip-win64-local.zip",
                    help="compatible v0.2.0 win64 zip (runtime DLLs and licenses only)")
    ap.add_argument("--test", action="store_true", help="build invisible test driver only")
    args = ap.parse_args()
    video = args.video_dir.resolve()
    pj = video / "pjproject-video"
    sdl = video / "third_party/SDL2"
    ff = video / "third_party/ffmpeg6"
    temp = HERE / "obj"
    out = temp / "test" if args.test else HERE / "win64"
    out.mkdir(exist_ok=True, parents=True)
    temp.mkdir(exist_ok=True)
    exe = "test-client.exe" if args.test else "VoIP.exe"
    cl, vc, sdk, lib = map(Path, find_toolchain())
    inc = [vc/"include", *(sdk/p for p in ["ucrt", "um", "shared", "winrt"]),
           *(pj/p/"include" for p in ["pjlib", "pjlib-util", "pjmedia", "pjnath", "pjsip"]),
           Path(find_dir(sdl, "SDL.h")), Path(find_dir(ff, "avcodec.h")).parent]
    dirs = [vc/"lib/x64", lib/"ucrt/x64", lib/"um/x64", pj/"lib",
            find_dir(sdl, "SDL2.lib", "x64"), find_dir(ff, "avcodec.lib", "x64")]
    rc = sdk.parents[1] / "bin" / sdk.name / "x64"
    env = dict(os.environ, INCLUDE=";".join(map(str, inc)), LIB=";".join(map(str, dirs)))
    env["PATH"] = f"{cl.parent};{rc};" + env["PATH"]

    def run(cmd):
        result = subprocess.run(cmd, cwd=HERE, env=env, creationflags=subprocess.CREATE_NO_WINDOW,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if result.stdout:
            print(result.stdout.decode("mbcs", errors="replace"))
        result.check_returncode()

    run([rc/"rc.exe", "/nologo", "/c65001", "/fo", temp/"login.res", "login.rc"])
    run([cl, "/nologo", "/EHsc", "/std:c++17", "/MD", "/O2", "/utf-8", "/W3",
         "/DNDEBUG", "/DWIN32", "/D_WINDOWS", "/DUNICODE", "/D_UNICODE",
         "/DPJ_WIN64=1", "/DPJ_M_X86_64=1", "/D_CRT_SECURE_NO_WARNINGS", "/DGUI_WITH_VIDEO",
         *(["/DUNIFIED_TEST"] if args.test else []),
         "/Foobj\\", "/Fe" + str(out/exe), "unified.cpp", "obj/login.res",
         "/link", "/SUBSYSTEM:WINDOWS", "/MACHINE:X64", "/MANIFEST:EMBED",
         "/INCREMENTAL:NO", "/OPT:REF", "/OPT:ICF", "libpjproject-x86_64-x64-vc14-Release.lib",
         *SYS_LIBS, "SDL2.lib", "avcodec.lib", "avutil.lib", "swscale.lib", "swresample.lib"])
    with zipfile.ZipFile(args.runtime) as runtime:
        for name in FILES:
            path = out / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(runtime.read(name))
    # std::future also imports the C++ standard library, absent from v0.2.0.
    redist = vc.parents[2] / "Redist/MSVC"
    dlls = sorted(redist.glob("*/x64/Microsoft.VC143.CRT/msvcp140.dll"))
    if not dlls:
        sys.exit("Missing Visual Studio 2022 x64 VC143 redistributable files")
    (out/"msvcp140.dll").write_bytes(dlls[-1].read_bytes())
    helper_files = bundle(out)
    print("Built", out / exe)
    if not args.test:
        (out / "使用说明.txt").write_bytes((HERE/"使用说明.txt").read_bytes())
        with zipfile.ZipFile(HERE/"VoIP-unified-win64.zip", "w", zipfile.ZIP_DEFLATED) as z:
            for name in [exe, *FILES, "msvcp140.dll", *helper_files, "使用说明.txt"]:
                z.write(out/name, name)


if __name__ == "__main__":
    main()
