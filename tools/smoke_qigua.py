# -*- coding: utf-8 -*-
"""界面级冒烟：不进入 mainloop，直接驱动「以数或字起卦」跑一批输入。

为什么需要它
------------
起卦逻辑写在 tkinter 回调里，单元测试碰不到；而回调里的异常会被 Tk 吞掉，
界面上只表现为「点了没反应」。这个脚本把回调直接调起来，异常能冒到退出码。

用法（需要有桌面会话，因为会创建真实 Tk 窗口）：
    python tools/smoke_qigua.py
    python tools/smoke_qigua.py --screenshot _work/qigua.png

判定：任一输入抛异常或没算出主卦，退出码为 1。
"""

import argparse
import io
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RECOVERED = os.path.join(ROOT, "recovered")
SOURCE = os.path.join(RECOVERED, "meihuayishu.py")

# 覆盖：单字（不同笔画数）、多字、空格分隔数字、三位数、四位数、空输入、非法字符
CASES = ["祐", "木", "火", "水", "一", "龍", "祐木", "3 5", "1 2 3", "1234", "", "abc"]

EXPECTED_ERROR_PREFIX = {"": "请输入数字或汉字", "abc": "输入内容包含非法字符"}


def load_app():
    """把主程序 exec 进独立命名空间，并把 mainloop 换成空操作。"""
    sys.path.insert(0, RECOVERED)
    os.chdir(RECOVERED)
    text = io.open(SOURCE, encoding="utf-8").read()
    if "\nroot.mainloop()" not in text:
        raise SystemExit("主程序结构变化：没找到 root.mainloop()，请先更新本脚本")
    text = text.replace("\nroot.mainloop()", "\npass  # mainloop disabled by smoke_qigua", 1)
    ns = {"__name__": "smoke", "__file__": SOURCE}
    exec(compile(text, SOURCE, "exec"), ns)
    return ns


def main(argv=None):
    parser = argparse.ArgumentParser(description="以数或字起卦的界面级冒烟")
    parser.add_argument("--screenshot", default=None, help="把最后一次结果截到这个路径")
    args = parser.parse_args(argv)
    if args.screenshot:
        # load_app() 会 chdir 到 recovered/，先把相对路径固定成绝对路径
        args.screenshot = os.path.abspath(args.screenshot)

    ns = load_app()
    root = ns["root"]
    root.deiconify()
    root.update()
    ns["qiguafangshi_selection"].set("以数或字起卦")

    label9 = ns["label9"]
    entry = ns["text_entry"]
    main_gua = ns["frame1_frame1_label5"]
    bian_gua = ns["frame1_frame2_label3"]

    failures = 0
    print("%-7s %-6s %-30s %s" % ("输入", "结果", "label9 首行", "主卦 / 变卦"))
    for text in CASES:
        entry.delete("1.0", "end")
        entry.insert("1.0", text)
        label9.config(text="")
        main_gua.config(text="")
        bian_gua.config(text="")
        try:
            ns["calculate_hexagram_start"]()
        except Exception as exc:  # noqa: BLE001 - 冒烟就是要抓全部
            failures += 1
            print("%-7r %-6s %s: %s" % (text, "EXC", type(exc).__name__, exc))
            continue
        root.update()
        first = label9.cget("text").split("\n")[0]
        expected = EXPECTED_ERROR_PREFIX.get(text)
        if expected:
            ok = first.startswith(expected)
        else:
            ok = bool(main_gua.cget("text")) and first.startswith(("数字", "数位"))
        if not ok:
            failures += 1
        print(
            "%-7r %-6s %-30s %s"
            % (text, "OK" if ok else "FAIL", first[:28], main_gua.cget("text") + " / " + bian_gua.cget("text"))
        )

    if args.screenshot:
        try:
            from PIL import ImageGrab
        except ImportError:
            print("提示：装了 Pillow 才能截图", file=sys.stderr)
        else:
            x, y = root.winfo_rootx(), root.winfo_rooty()
            w, h = root.winfo_width(), root.winfo_height()
            ImageGrab.grab(bbox=(x, y, x + w, y + h)).save(args.screenshot)
            print("截图已保存：%s" % args.screenshot)

    root.destroy()
    print("失败用例：%d" % failures)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
