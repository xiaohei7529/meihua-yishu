# -*- coding: utf-8 -*-
"""重新生成仓库里两份差异文件（UTF-8，直接落盘，不经 PowerShell 重定向）。

    反编译修复总览.diff  = 反编译原样  →  最终源码（含字符串污染修复 + 汉典接口改动）
    汉典接口改动.diff    = 反编译原样  →  仅改接口的中间版本

后者依赖一个中间产物 `_work/meihuayishu.before_fix.py`（反编译原样 + 仅替换 get_strokes），
若该文件不存在就只生成总览 diff 并给出提示。

注意：Windows PowerShell 5.1 的 `>` 默认写 UTF-16LE，git 会把 diff 判成二进制，
所以这里用 subprocess 抓 stdout 字节再以 UTF-8 落盘，并关掉 quotepath 让中文路径可读。

用法：
    python tools/gen_diffs.py            # 默认写到 recovered/
    python tools/gen_diffs.py --check    # 只比较，不写；有差异则退出码 1
"""

import argparse
import os
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

RAW_DECOMPILED = "_work/decomp/梅花易数2改.py"
INTERFACE_ONLY = "_work/meihuayishu.before_fix.py"
FINAL_SOURCE = "recovered/meihuayishu.py"

JOBS = [
    (RAW_DECOMPILED, INTERFACE_ONLY, "recovered/汉典接口改动.diff", True),
    (RAW_DECOMPILED, FINAL_SOURCE, "recovered/反编译修复总览.diff", False),
]


def git_diff(older, newer):
    proc = subprocess.run(
        ["git", "-c", "core.quotepath=false", "diff", "--no-index", "--no-color", older, newer],
        cwd=REPO,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if proc.returncode not in (0, 1):  # --no-index：1 表示有差异，属正常
        raise RuntimeError(proc.stderr.decode("utf-8", "replace").strip() or "git diff 失败")
    return proc.stdout.decode("utf-8", "replace")


def main(argv=None):
    parser = argparse.ArgumentParser(description="重新生成反编译对照 diff（UTF-8）")
    parser.add_argument("--check", action="store_true", help="只检查是否有差异，不写文件")
    args = parser.parse_args(argv)

    changed = 0
    for older, newer, out_rel, optional in JOBS:
        older_abs = os.path.join(REPO, older)
        newer_abs = os.path.join(REPO, newer)
        if not os.path.exists(older_abs) or not os.path.exists(newer_abs):
            if optional:
                print("跳过 %s（缺少 %s）" % (out_rel, newer if not os.path.exists(newer_abs) else older))
                continue
            print("缺少输入：%s 或 %s" % (older, newer), file=sys.stderr)
            return 2

        text = git_diff(older, newer)
        out_abs = os.path.join(REPO, out_rel)

        if args.check:
            old = ""
            if os.path.exists(out_abs):
                with open(out_abs, encoding="utf-8", newline="") as f:
                    old = f.read()
            same = old == text
            print("%-34s %s" % (out_rel, "一致" if same else "需要更新"))
            if not same:
                changed += 1
            continue

        with open(out_abs, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        print("%-34s %6d bytes  %5d lines" % (out_rel, len(text.encode("utf-8")), text.count("\n")))

    if args.check:
        return 1 if changed else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
