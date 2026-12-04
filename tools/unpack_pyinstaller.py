# -*- coding: utf-8 -*-
"""解包 PyInstaller onefile exe（CArchive / PYZ），把入口脚本、依赖 pyd、数据文件都摊出来。

方案说明
--------
PyInstaller 的 onefile 产物 = 原生 bootloader + 尾部附加的 CArchive：

    [ PE 镜像 ][ CArchive 数据区 ][ TOC ][ cookie(88B) ]

cookie 结构（大端）：magic(8) + pkgLen(4) + tocOff(4) + tocLen(4) + pyver(4) + pylibname(64)。
其中 `tocOff` / 条目内的 offset 都相对 **归档起点**，归档起点 = cookie 尾 − pkgLen，
而 TOC 紧挨在 cookie 之前（不是之后），这是最容易踩错的一处。

条目：entryLen(4) + offset(4) + compressedLen(4) + uncompressedLen(4) + cmprsFlag(1) + typecode(1) + name。
typecode：s=脚本 m=模块 M=包 b=二进制库 x=数据文件 z=PYZ 归档。

用法
----
    python tools/unpack_pyinstaller.py 梅花易数.exe -o _work/extracted
    python tools/unpack_pyinstaller.py --print-only 梅花易数.exe     # 只看 TOC

输出目录结构：
    extracted/scripts/   入口脚本与 pyimod* 引导脚本（已补 pyc 头，可直接反编译）
    extracted/files/     dll / pyd / 数据文件
    extracted/pyz/       内嵌 PYZ 里的标准库与三方模块（已补 pyc 头）
    extracted/toc.tsv    完整 TOC（typecode、名称、偏移、压缩前后长度），可复现用
"""

import argparse
import io
import marshal
import os
import re
import struct
import sys
import zlib

MAGIC = b"MEI\014\013\012\013\016"
COOKIE_STRUCT = "!IIII"
COOKIE_SIZE = 88
PYZ_MAGIC = b"PYZ\0"
ENTRY_HEAD_STRUCT = "!III"
ILLEGAL_NAME_CHARS = re.compile(r'[<>:"|?*]')


class ArchiveError(RuntimeError):
    pass


def find_cookie(data):
    pos = data.rfind(MAGIC)
    if pos < 0:
        raise ArchiveError("找不到 PyInstaller CArchive cookie（magic MEI\\014\\013\\012\\013\\016）")
    if pos + COOKIE_SIZE > len(data):
        raise ArchiveError("cookie 位置异常：%d（文件长度 %d）" % (pos, len(data)))
    return pos


def read_header(data):
    cookie_pos = find_cookie(data)
    pkg_len, toc_off, toc_len, pyver = struct.unpack(
        COOKIE_STRUCT, data[cookie_pos + 8:cookie_pos + 24]
    )
    pylib = data[cookie_pos + 24:cookie_pos + COOKIE_SIZE].rstrip(b"\0").decode("ascii", "replace")
    base = cookie_pos + COOKIE_SIZE - pkg_len
    if base < 0:
        raise ArchiveError("归档起点算出负数（pkgLen=%d, cookie=%d）" % (pkg_len, cookie_pos))
    return {
        "cookie_pos": cookie_pos,
        "base": base,
        "pkg_len": pkg_len,
        "toc_off": toc_off,
        "toc_len": toc_len,
        "pyver": pyver,
        "pylib": pylib,
    }


def read_entries(data, header):
    pos = header["base"] + header["toc_off"]
    end = pos + header["toc_len"]
    entries = []
    while pos < end:
        if pos + 18 > len(data):
            raise ArchiveError("TOC 越界（pos=%d）" % pos)
        (entry_len,) = struct.unpack("!I", data[pos:pos + 4])
        off, clen, ulen = struct.unpack(ENTRY_HEAD_STRUCT, data[pos + 4:pos + 16])
        cmprs_flag = data[pos + 16]
        typecode = data[pos + 17]
        name_raw = data[pos + 18:pos + entry_len]
        name = name_raw.rstrip(b"\0").decode("utf-8", "replace")
        entries.append(
            {
                "name": name,
                "offset": off,
                "compressed_len": clen,
                "uncompressed_len": ulen,
                "compressed": bool(cmprs_flag),
                "typecode": chr(typecode),
            }
        )
        pos += entry_len
    return entries


def entry_bytes(data, header, entry):
    start = header["base"] + entry["offset"]
    blob = data[start:start + entry["compressed_len"]]
    if entry["compressed"]:
        try:
            blob = zlib.decompress(blob)
        except zlib.error as exc:
            raise ArchiveError("解压失败 %s: %s" % (entry["name"], exc))
    return blob


def safe_name(name):
    return ILLEGAL_NAME_CHARS.sub("_", name)


def pyc_header(magic_int, mtime=0, size=0):
    """补齐 pyc 头：magic(4) + mtime(4) + source size(4)，反编译器只认 magic。"""
    return struct.pack("!I", magic_int) + struct.pack("<II", mtime, size)


def write_file(path, payload):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "wb") as f:
        f.write(payload)


def unpack_pyz(blob, out_dir, magic_int):
    """展开 PYZ。返回 (写入数, 大小写冲突列表)。

    PYZ 里可能存在仅大小写不同的模块（本例：lunar_python.EightChar 与
    lunar_python.eightchar）。Windows 文件系统不区分大小写，直接落盘会互相覆盖，
    因此冲突时给后来者加 __caseN 后缀并在结果里报出来。
    """
    if blob[:4] != PYZ_MAGIC:
        raise ArchiveError("PYZ magic 不符：%r" % blob[:4])
    (pyc_magic,) = struct.unpack("!I", blob[4:8])
    (toc_pos,) = struct.unpack("!i", blob[8:12])
    toc = marshal.loads(blob[toc_pos:])
    items = toc.items() if hasattr(toc, "items") else [(t[0], t[1]) for t in toc]

    def normalize(name):
        if isinstance(name, tuple):
            return ".".join(x.decode() if isinstance(x, bytes) else x for x in name)
        if isinstance(name, bytes):
            return name.decode()
        return name

    taken = {}
    collisions = []
    written = 0
    for mod_name, info in items:
        mod_name = normalize(mod_name)
        ispkg, pos, length = info[0], info[1], info[2]
        # 包（ispkg=1）的代码就是该包的 __init__，落到同名目录下的 __init__.pyc，
        # 既符合 import 语义，也避免与仅大小写不同的同级模块撞名。
        if ispkg:
            rel = os.path.join(mod_name.replace(".", os.sep), "__init__.pyc")
        else:
            rel = mod_name.replace(".", os.sep) + ".pyc"
        key = rel.lower()
        if key in taken:
            collisions.append((taken[key], mod_name))
            stem, ext = os.path.splitext(rel)
            index = 2
            while (stem + "__case%d" % index + ext).lower() in taken:
                index += 1
            rel = stem + "__case%d" % index + ext
            key = rel.lower()
        taken[key] = mod_name
        write_file(os.path.join(out_dir, rel), pyc_header(pyc_magic or magic_int) + blob[pos:pos + length])
        written += 1
    return written, collisions


def write_toc(path, header, entries):
    with io.open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(
            "pkgLen=%d base=%d tocOff=%d tocLen=%d pyver=%d pylib=%s entries=%d\n"
            % (
                header["pkg_len"],
                header["base"],
                header["toc_off"],
                header["toc_len"],
                header["pyver"],
                header["pylib"],
                len(entries),
            )
        )
        f.write("typecode\tname\toffset\tcompressed_len\tuncompressed_len\tcompressed\n")
        for e in entries:
            f.write(
                "%s\t%s\t%d\t%d\t%d\t%d\n"
                % (
                    e["typecode"],
                    e["name"],
                    e["offset"],
                    e["compressed_len"],
                    e["uncompressed_len"],
                    int(e["compressed"]),
                )
            )


def pretty_version(pyver):
    if 300 <= pyver < 400:
        return "%d.%d" % (pyver // 100, pyver % 100)
    return str(pyver)


def main(argv=None):
    parser = argparse.ArgumentParser(description="解包 PyInstaller onefile exe 的 CArchive / PYZ")
    parser.add_argument("exe", help="PyInstaller 生成的 exe 路径")
    parser.add_argument("-o", "--out", default=None, help="输出目录，默认 _work/extracted")
    parser.add_argument("--print-only", action="store_true", help="只打印归档头与 TOC，不落盘")
    args = parser.parse_args(argv)

    data = open(args.exe, "rb").read()
    header = read_header(data)
    entries = read_entries(data, header)

    print("文件大小 : %d" % len(data))
    print("cookie   : %d" % header["cookie_pos"])
    print("归档基址 : %d (0x%X)" % (header["base"], header["base"]))
    print("TOC      : off=%d len=%d" % (header["toc_off"], header["toc_len"]))
    print("Python   : %s (%s)" % (pretty_version(header["pyver"]), header["pylib"]))
    print("条目数   : %d" % len(entries))

    kinds = {}
    for e in entries:
        kinds[e["typecode"]] = kinds.get(e["typecode"], 0) + 1
    print("typecode : %s" % ", ".join("%s=%d" % kv for kv in sorted(kinds.items())))

    scripts = [e for e in entries if e["typecode"] in ("s", "m", "M")]
    print("脚本条目 :")
    for e in scripts:
        print("  %s  %-42s ulen=%d" % (e["typecode"], e["name"], e["uncompressed_len"]))

    if args.print_only:
        return 0

    out = args.out or os.path.join(os.path.dirname(os.path.abspath(args.exe)), "_work", "extracted")
    pyz_entries = [e for e in entries if e["typecode"] == "z"]
    magic_int = 0
    if pyz_entries:
        blob = entry_bytes(data, header, pyz_entries[0])
        (magic_int,) = struct.unpack("!I", blob[4:8])

    script_dir = os.path.join(out, "scripts")
    file_dir = os.path.join(out, "files")
    pyz_dir = os.path.join(out, "pyz")
    counts = {"scripts": 0, "files": 0, "pyz": 0}

    for e in entries:
        if e["typecode"] == "z":
            continue
        blob = entry_bytes(data, header, e)
        if e["typecode"] in ("s", "m", "M"):
            write_file(os.path.join(script_dir, safe_name(e["name"]) + ".pyc"), pyc_header(magic_int) + blob)
            counts["scripts"] += 1
        else:
            write_file(os.path.join(file_dir, safe_name(e["name"])), blob)
            counts["files"] += 1

    collisions = []
    for e in pyz_entries:
        blob = entry_bytes(data, header, e)
        written, found = unpack_pyz(blob, pyz_dir, magic_int)
        counts["pyz"] += written
        collisions.extend(found)

    write_toc(os.path.join(out, "toc.tsv"), header, entries)

    print("\n输出目录 : %s" % out)
    print("  scripts=%d  files=%d  pyz=%d" % (counts["scripts"], counts["files"], counts["pyz"]))
    print("  TOC     : %s" % os.path.join(out, "toc.tsv"))
    if collisions:
        print("  大小写冲突（Windows 不区分大小写，后到者加 __caseN 后缀）：")
        for first, second in collisions:
            print("    %s  <->  %s" % (first, second))

    entry_name = None
    for e in entries:
        if e["typecode"] == "s" and not e["name"].startswith("pyi") and e["name"] not in (
            "pyiboot01_bootstrap",
        ):
            entry_name = e["name"]
    if entry_name:
        print("\n入口脚本 : scripts/%s.pyc" % entry_name)
        print("下一步   : uncompyle6 -o _work/decomp \"%s\"" % os.path.join(script_dir, entry_name + ".pyc"))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ArchiveError as exc:
        print("解包失败：%s" % exc, file=sys.stderr)
        sys.exit(2)
