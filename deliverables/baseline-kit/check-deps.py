"""检查启动包内的 pjsua 可执行文件：PE 架构、子系统、DLL 依赖、参数可用性。

只读检查，不弹窗口、不改系统。运行：python check-deps.py
退出码 0 表示全部检查通过；1 表示有缺失依赖或缺参数。
"""

import os
import struct
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXE = HERE / "pjsua-x86_64-x64-vc14-Release.exe"
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def read_imports(path):
    d = path.read_bytes()
    if d[:2] != b"MZ":
        raise SystemExit("不是合法的 PE 文件")
    pe = struct.unpack_from("<I", d, 0x3C)[0]
    machine = struct.unpack_from("<H", d, pe + 4)[0]
    nsec = struct.unpack_from("<H", d, pe + 6)[0]
    opt_size = struct.unpack_from("<H", d, pe + 20)[0]
    opt = pe + 24
    magic = struct.unpack_from("<H", d, opt)[0]
    subsystem = struct.unpack_from("<H", d, opt + 68)[0]
    sec_off = opt + opt_size
    sections = []
    for i in range(nsec):
        o = sec_off + i * 40
        vsize, vaddr, rawsize, rawptr = struct.unpack_from("<IIII", d, o + 8)
        sections.append((vaddr, max(vsize, rawsize), rawptr))

    def rva_to_off(rva):
        for vaddr, size, rawptr in sections:
            if vaddr <= rva < vaddr + size:
                return rawptr + (rva - vaddr)
        return None

    data_dir = opt + (112 if magic == 0x20B else 96)
    import_rva = struct.unpack_from("<I", d, data_dir + 8)[0]
    dlls, funcs = [], 0
    if import_rva:
        off = rva_to_off(import_rva)
        while True:
            desc = d[off:off + 20]
            if desc == b"\0" * 20:
                break
            name_off = rva_to_off(struct.unpack_from("<I", desc, 12)[0])
            dlls.append(d[name_off:d.index(b"\0", name_off)].decode())
            # 统计该 DLL 的导入函数个数（仅用于报告规模）
            thunk_rva = struct.unpack_from("<I", desc, 0)[0]
            t = rva_to_off(thunk_rva)
            if t:
                while True:
                    v = struct.unpack_from("<Q" if magic == 0x20B else "<I", d, t)[0]
                    if v == 0:
                        break
                    funcs += 1
                    t += 8 if magic == 0x20B else 4
            off += 20
    return {
        "machine": machine,
        "magic": magic,
        "subsystem": subsystem,
        "dlls": dlls,
        "functions": funcs,
        "size": len(d),
    }


def probe_version():
    try:
        out = subprocess.run([str(EXE), "--version"], capture_output=True, text=True,
                             timeout=15, creationflags=CREATE_NO_WINDOW)
        text = ((out.stdout or "") + (out.stderr or "")).replace("\b", "")
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        return out.returncode, lines[:4]
    except Exception as exc:  # noqa: BLE001
        return -1, [f"启动失败：{exc}"]


def main():
    problems = []
    if not EXE.exists():
        raise SystemExit(f"找不到可执行文件：{EXE}")

    info = read_imports(EXE)
    arch = {0x8664: "x64", 0x14C: "x86", 0xAA64: "ARM64"}.get(info["machine"], "未知")
    subsystem = {2: "GUI（窗口程序）", 3: "CUI（控制台程序）"}.get(info["subsystem"], "未知")

    print("=" * 62)
    print("可执行文件检查")
    print("=" * 62)
    print(f"文件      {EXE.name}")
    print(f"大小      {info['size']:,} 字节（{info['size'] / 1048576:.2f} MB）")
    print(f"架构      {arch}")
    print(f"子系统    {subsystem}")
    print(f"导入函数  {info['functions']} 个，来自 {len(info['dlls'])} 个 DLL")
    if arch != "x64":
        problems.append(f"架构不是 x64，实为 {arch}")
    if info["subsystem"] != 3:
        problems.append("不是控制台子系统，无法用重定向 stdin 的方式后台驱动")

    print()
    print("=" * 62)
    print("DLL 依赖解析（按 Windows 搜索顺序：程序目录 → System32）")
    print("=" * 62)
    system32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    ucrt = (system32 / "ucrtbase.dll").exists()
    missing = []
    for dll in sorted(info["dlls"], key=str.lower):
        local = HERE / dll
        system = system32 / dll
        if local.exists():
            print(f"  [本地]   {dll}")
        elif system.exists():
            print(f"  [系统]   {dll}")
        elif dll.lower().startswith("api-ms-win-"):
            # Windows 10+ 的 UCRT 以 API 集（apiset）形式提供，由加载器按
            # apisetschema 解析到 ucrtbase.dll，磁盘上通常没有同名文件。
            # 其转发器文件位于 System32\downlevel，属系统组件，不可复制分发。
            mark = "UCRT 系统组件" if ucrt else "UCRT 缺失"
            print(f"  [API集]  {dll}  （{mark}）")
            if not ucrt:
                missing.append(dll)
        else:
            print(f"  [缺失]   {dll}")
            missing.append(dll)
    if missing:
        problems.append("缺少 DLL：" + ", ".join(missing))

    own_dlls = [d for d in info["dlls"] if d.lower().startswith(("pjsip", "pjmedia", "pjlib", "pjsua"))]
    if own_dlls:
        problems.append("依赖 PJSIP 自有 DLL，启动包必须一并附带：" + ", ".join(own_dlls))
    else:
        print()
        print("结论：未依赖任何 PJSIP 自有 DLL，PJSUA 各静态库已全部链接进 exe。")

    if any(d.lower().startswith("vcruntime") for d in info["dlls"]):
        print("注意：依赖 VCRUNTIME140.dll。Win10/11 通常已随系统或其他软件安装；")
        print("      若在干净系统上提示找不到该 DLL，见 README 的“运行库缺失”一节。")

    print()
    print("=" * 62)
    print("参数可用性（无窗口启动，重定向输出）")
    print("=" * 62)
    code, lines = probe_version()
    print(f"  pjsua --version  退出码 {code}")
    for ln in lines:
        print(f"    {ln[:96]}")
    if code != 0:
        problems.append("pjsua --version 未能正常执行")

    print()
    if problems:
        print("检查未全部通过：")
        for p in problems:
            print("  ✗", p)
        return 1
    print("全部检查通过：exe 为 x64 控制台程序，依赖齐全，可在无窗口环境后台运行。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
