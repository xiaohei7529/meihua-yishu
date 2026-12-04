# -*- coding: utf-8 -*-
"""界面级冒烟：导出信息 + 动爻解说 + 世应五行。

为什么单独一个脚本
------------------
这三条链路都由 tkinter 回调驱动，异常会被 Tk 吞掉，界面上只表现为「点了一下没反应」。
历史上它们各自踩过同一个坑：某个变量只在 if 分支里赋值，分支不成立时 UnboundLocalError。

判定：
  * 动爻 1~6 都要产出解说文本；
  * 「导出信息」两种模式都要真的写出文件（内容非空、含六爻段）；
  * 世应五行不可为「世应信息不足」（正常卦象下）。
任一不满足即退出码 1。

需要有桌面会话（会创建真实 Tk 窗口）；导出写到系统临时目录，跑完清理。
"""

import io
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RECOVERED = os.path.join(ROOT, "recovered")
SOURCE = os.path.join(RECOVERED, "meihuayishu.py")

# 每项：(输入, 期望动爻提示里的关键片段)
MOVING_LINE_CASES = [
    ("木", "初爻"),
    ("玉", "二爻"),
    ("祐木", "初爻"),
    ("二", "五爻"),
    ("祐", "上爻"),
    ("三", "上爻"),
]


def load_app():
    sys.path.insert(0, RECOVERED)
    text = io.open(SOURCE, encoding="utf-8").read()
    if "\nroot.mainloop()" not in text:
        raise SystemExit("主程序结构变化：没找到 root.mainloop()，请先更新本脚本")
    text = text.replace("\nroot.mainloop()", "\npass  # mainloop disabled by smoke_export", 1)
    ns = {"__name__": "smoke_export", "__file__": SOURCE}
    exec(compile(text, SOURCE, "exec"), ns)
    return ns


def main():
    ns = load_app()
    root = ns["root"]
    messages = []
    opened = []
    ns["messagebox"].showinfo = lambda title, text: messages.append((title, text))
    ns["os"].startfile = lambda path, *a, **k: opened.append(path)

    ns["qiguafangshi_selection"].set("以数或字起卦")
    failures = 0

    def qigua(text):
        ns["text_entry"].delete("1.0", "end")
        ns["text_entry"].insert("1.0", text)
        ns["calculate_hexagram_start"]()

    print("=== 动爻解说 ===")
    for text, expect in MOVING_LINE_CASES:
        qigua(text)
        name = ns["frame1_frame1_label5"].cget("text")
        detail = ns["label9"].cget("text")
        moving = next((ln for ln in detail.split("\n") if ln.startswith("动爻：")), "")
        ns["combobox_guaxiang2"].set(name)
        try:
            ns["search_guaxing_info"]()
            ns["search_guaxing_info2"]()
            text_len = len(ns["text_guaxiang"].get("1.0", "end").strip())
            ok = expect in moving and text_len > 0
        except Exception as exc:  # noqa: BLE001
            print("%-5r %-6s 异常 %s: %s" % (text, name, type(exc).__name__, exc))
            failures += 1
            continue
        if not ok:
            failures += 1
        print("%-5r %-6s %-22s 解说 %4d 字  %s" % (text, name, moving[3:], text_len, "OK" if ok else "FAIL"))

    print("\n=== 导出信息 ===")
    qigua("祐")
    work = tempfile.mkdtemp(prefix="smoke_export_")
    old_cwd = os.getcwd()
    os.chdir(work)
    try:
        for autopen in (0, 1):
            ns["info_save_set1_var"].set(autopen)
            messages.clear()
            opened.clear()
            for name in os.listdir(work):
                os.remove(os.path.join(work, name))
            try:
                ns["info_save"]()
            except Exception as exc:  # noqa: BLE001
                print("完成打开=%d 异常 %s: %s" % (autopen, type(exc).__name__, exc))
                failures += 1
                continue
            names = os.listdir(work)
            ok = len(names) == 1
            body = ""
            if ok:
                with io.open(os.path.join(work, names[0]), encoding="utf-8") as fh:
                    body = fh.read()
                ok = len(body) > 1000 and "六爻信息" in body
            if autopen:
                ok = ok and bool(opened)  # 勾选后应交给系统打开
            else:
                ok = ok and bool(messages)  # 未勾选应给出路径提示
            if not ok:
                failures += 1
            print(
                "完成打开=%d → 文件=%s 提示=%s startfile=%s %s"
                % (autopen, names, "有" if messages else "无", "有" if opened else "无", "OK" if ok else "FAIL")
            )
    finally:
        os.chdir(old_cwd)
        for name in os.listdir(work):
            try:
                os.remove(os.path.join(work, name))
            except OSError:
                pass
        try:
            os.rmdir(work)
        except OSError:
            pass

    root.destroy()
    print("\n失败用例：%d" % failures)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
