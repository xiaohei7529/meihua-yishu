# -*- coding: utf-8 -*-
"""修复 uncompyle6 反编译产物里的字符串污染，并用字节码常量做校验。

问题现象
--------
对 Python 3.6 的 pyc，uncompyle6 会把一部分字符串常量加工成：

    源码里            →  '..."井卦：...\\n《象辞》..."'      （多一层双引号 + 换行被写成字面 \n）
    字节码里真实的值  →   '井卦：...\n《象辞》...'            （真换行）

于是 element_map 变成 {'乾': '"金"'}，五行关系永远匹配不上；element_color_map 变成
'\"#FFB600\"'，Tk 直接 `unknown color name`；卦辞里的换行也变成可见的 \n 字样。

修复策略
--------
不做正则替换（容易误伤），而是：

1. 用 xdis 载入原始 pyc，递归收集**字节码里真实存在的字符串常量集合**（基准）；
2. 用 ast 取源码里每个字符串字面量的精确字节区间（ast 的 col_offset 是 UTF-8 字节偏移）；
3. 只处理「常量不在基准集合里」的节点：去掉外层双引号 + 反转义后若命中基准集合，
   就认定是加工产物，按字节区间替换成 repr(真值)；
4. 其余（例如字典 key 'Record 1'、地支单字）一概不动。

用法
----
    # 只看报告（默认，不改文件）
    python tools/fix_decompiler_strings.py --pyc _work/extracted/scripts/梅花易数2改.pyc \
        --source recovered/meihuayishu.py

    # 真正写入
    python tools/fix_decompiler_strings.py --pyc ... --source ... --write

退出码：0 = 没有可修复的污染；1 = 存在可修复污染（配合 --write 可修）；2 = 输入不可用。
"""

import argparse
import ast
import io
import sys

try:
    from xdis import load_module
except ImportError:  # pragma: no cover - 依赖缺失时给出可执行的提示
    print("需要 xdis：python -m pip install xdis", file=sys.stderr)
    raise SystemExit(2)

ESCAPES = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    '"': '"',
    "\\": "\\",
}


def collect_bytecode_strings(pyc_path):
    _version, _ts, _magic, code, _pypy, _size, _sip = load_module(pyc_path, get_code=True)
    found = set()

    def walk(co):
        for const in co.co_consts:
            if isinstance(const, str):
                found.add(const)
            elif hasattr(const, "co_consts"):
                walk(const)

    walk(code)
    return found


def unescape(text):
    """只还原 Python 字面量里最常见的几种转义，避免 codecs 把非 ASCII 打散。"""
    out = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            nxt = text[i + 1]
            if nxt in ESCAPES:
                out.append(ESCAPES[nxt])
                i += 2
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def strip_wrapping_quotes(value):
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        return value[1:-1], True
    return value, False


def find_edits(source_text, bytecode_strings):
    """返回 [(start_byte, end_byte, corrected_value, original_value)]。"""
    data = source_text.encode("utf-8")
    line_starts = [0]
    for idx, byte in enumerate(data):
        if byte == 0x0A:
            line_starts.append(idx + 1)

    def offset(line, col):
        return line_starts[line - 1] + col

    tree = ast.parse(source_text)
    edits = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
            continue
        value = node.value
        if value in bytecode_strings:
            continue
        inner, had_quotes = strip_wrapping_quotes(value)
        candidate = unescape(inner)
        if candidate not in bytecode_strings:
            continue
        edits.append(
            (
                offset(node.lineno, node.col_offset),
                offset(node.end_lineno, node.end_col_offset),
                candidate,
                value,
                had_quotes,
            )
        )
    return edits


def report_unresolved(source_text, bytecode_strings):
    """列出「不在基准集合、也无法还原」的常量，便于人工确认它们是良性的。"""
    tree = ast.parse(source_text)
    leftovers = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            value = node.value
            if value in bytecode_strings:
                continue
            inner, _ = strip_wrapping_quotes(value)
            if unescape(inner) in bytecode_strings:
                continue
            leftovers.append(value)
    return sorted(set(leftovers))


def apply_edits(source_text, edits):
    data = source_text.encode("utf-8")
    for start, end, corrected, _original, _quoted in sorted(edits, key=lambda e: e[0], reverse=True):
        data = data[:start] + repr(corrected).encode("utf-8") + data[end:]
    return data.decode("utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description="修复 uncompyle6 的字符串污染（以字节码常量为基准）")
    parser.add_argument("--pyc", required=True, help="原始 pyc（uncompyle6 的输入）")
    parser.add_argument("--source", required=True, help="反编译得到的 .py")
    parser.add_argument("--write", action="store_true", help="实际写回文件（默认只报告）")
    parser.add_argument("--verbose", action="store_true", help="打印每条修复的前后取值")
    args = parser.parse_args(argv)

    try:
        bytecode_strings = collect_bytecode_strings(args.pyc)
        source_text = io.open(args.source, "r", encoding="utf-8", newline="").read()
    except (OSError, ValueError) as exc:
        print("输入不可用：%s" % exc, file=sys.stderr)
        return 2

    edits = find_edits(source_text, bytecode_strings)
    leftovers = report_unresolved(source_text, bytecode_strings)

    print("字节码字符串常量 : %d" % len(bytecode_strings))
    print("源码可修复污染   : %d" % len(edits))
    print("其余未匹配常量   : %d（多为字典 key，需人工确认良性）" % len(leftovers))

    if args.verbose:
        for _s, _e, corrected, original, quoted in edits[:20]:
            print("  %s  %r -> %r" % ("引号+转义" if quoted else "转义", original[:40], corrected[:40]))
        if len(edits) > 20:
            print("  ... 其余 %d 条略" % (len(edits) - 20))
        for value in leftovers[:20]:
            print("  未匹配: %r" % (value[:60],))

    if not edits:
        print("结论：无需修复")
        return 0

    if not args.write:
        print("结论：存在可修复污染，加 --write 写入")
        return 1

    fixed = apply_edits(source_text, edits)
    io.open(args.source, "w", encoding="utf-8", newline="").write(fixed)
    print("已写入 %s" % args.source)

    remaining = find_edits(io.open(args.source, encoding="utf-8").read(), bytecode_strings)
    print("复查：剩余可修复污染 %d" % len(remaining))
    return 0 if not remaining else 1


if __name__ == "__main__":
    sys.exit(main())
