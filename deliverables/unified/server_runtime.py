"""Bundle an isolated Windows CPython runtime for the SIP helper (build time only)."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

HERE = Path(__file__).resolve().parent


def runtime():
    # Use a standard 64-bit python.org installation, never a venv's site-packages.
    places = [Path(sys.base_prefix)]
    for base in [Path(os.environ.get("LOCALAPPDATA", "."))/"Programs/Python",
                 Path.home()/"AppData/Local/Programs/Python",
                 Path(os.environ.get("ProgramFiles", "C:/Program Files"))]:
        places.extend(base/("Python3"+str(m)) for m in range(15, 12, -1))
    if "VOIP_PYTHON_HOME" in os.environ:
        places = [Path(os.environ["VOIP_PYTHON_HOME"])]
    for root in places:
        for minor in (15, 14, 13):
            name = "python3"+str(minor)
            if all((root/f).is_file() for f in
                   (name+".dll", "python.exe", "LICENSE.txt", "Lib/socket.py", "DLLs/_socket.pyd")):
                with (root/(name+".dll")).open("rb") as pe:
                    pe.seek(60)
                    pe.seek(int.from_bytes(pe.read(4), "little")+4)
                    if pe.read(2) == b"\x64\x86":
                        return root, name
    raise SystemExit("Set VOIP_PYTHON_HOME to a python.org Windows x64 Python 3.13-3.15 install.")


def bundle(output):
    root, name = runtime()
    output = Path(output).resolve()
    server = output/"server"
    server.mkdir(parents=True, exist_ok=True)
    files = []

    def copy(source, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
        files.append(dest.relative_to(output).as_posix())

    for f in ("python.exe", name+".dll", "vcruntime140.dll", "vcruntime140_1.dll"):
        copy(root/f, server/f)
    for f in ("_socket.pyd", "select.pyd", "unicodedata.pyd", "zlib1.dll"):
        if (root/"DLLs"/f).is_file():
            copy(root/"DLLs"/f, server/f)
    copy(root/"LICENSE.txt", output/"licenses/Python-LICENSE.txt")
    copy(HERE/"host.py", server/"host.py")
    copy(HERE.parent/"proxy/sipproxy.py", output/"sipproxy.py")
    # No registry, site-packages, user paths or working directory at runtime.
    (server/(name+"._pth")).write_text(name+".zip\n.\n..\n", encoding="ascii")
    lib = root/"Lib"
    with zipfile.ZipFile(server/(name+".zip"), "w", zipfile.ZIP_DEFLATED) as z:
        for folder in ("", "encodings", "collections", "re", "json", "string", "logging", "importlib",
                       "importlib/resources", "pathlib", "compression", "compression/zstd"):
            for path in sorted((lib/folder).glob("*.py")):
                if path.name not in ("sitecustomize.py", "usercustomize.py"):
                    z.write(path, path.relative_to(lib).as_posix())
    files += ["server/"+name+suffix for suffix in ("._pth", ".zip")]
    # Exercise the extracted interpreter without PATH, PYTHONHOME or external packages.
    subprocess.run([server/"python.exe", "-I", "-S", "-B", "-c",
                    "import host, _winapi, socket, hashlib; assert _winapi.OpenEventW;"
                    "assert hashlib.sha256(b'check').digest(); socket.inet_aton('127.0.0.1')"],
                   cwd=server, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
    print("Included local SIP helper", name)
    return files


if __name__ == "__main__":
    bundle(sys.argv[1])
