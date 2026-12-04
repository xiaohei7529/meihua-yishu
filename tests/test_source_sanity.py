# -*- coding: utf-8 -*-
"""源码骨架的静态回归测试（不启动 GUI、不联网）。

守两类东西：
1. 汉典接口必须继续走 zdic_api 适配层，不能退回写死 XPath 的老写法；
2. uncompyle6 的 589 处字符串污染不能复现（外层多包双引号、换行写成字面 \\n），
   否则 element_map / element_color_map 会再次让起卦抛 TclError 或 UnboundLocalError。
"""

import ast
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "recovered" / "meihuayishu.py"
TEXT = SOURCE.read_text(encoding="utf-8")
sys.path.insert(0, str(ROOT / "tools"))
import check_unbound  # noqa: E402
TREE = ast.parse(TEXT, filename=str(SOURCE))

STRINGS = [n.value for n in ast.walk(TREE) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def module_dict(name):
    """取模块顶层的 dict 字面量赋值（元素/颜色映射都是纯常量字典）。"""
    for node in TREE.body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == name
            and isinstance(node.value, ast.Dict)
        ):
            pairs = {}
            for key, value in zip(node.value.keys, node.value.values):
                if isinstance(key, ast.Constant) and isinstance(value, ast.Constant):
                    pairs[key.value] = value.value
                else:
                    return None
            return pairs
    return None


def find_function(name):
    for node in ast.walk(TREE):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    return None


class CompilerArtifactGuardTest(unittest.TestCase):
    """反编译产物的两个典型症状必须为零。"""

    def test_no_string_contains_literal_backslash_n(self):
        offenders = [s for s in STRINGS if "\\n" in s]
        self.assertEqual(offenders, [], "字符串里出现了字面 \\n，说明反编译污染回归")

    def test_no_string_is_wrapped_in_extra_double_quotes(self):
        # '"金"' 这类值缺少闭合引号时才会被误判，这里只看「首尾都是双引号且内部还有双引号」的常量
        offenders = [s for s in STRINGS if len(s) > 2 and s[0] == '"' and s[-1] == '"' and '"' in s[1:-1]]
        self.assertEqual(offenders, [], "出现被多包一层双引号的字符串常量")

    def test_sixty_four_hexagram_records_present(self):
        keys = {
            s
            for s in STRINGS
            if re.fullmatch(r"Record \d+", s)
        }
        numbers = sorted(int(k.split()[1]) for k in keys)
        self.assertEqual(numbers, list(range(1, 65)), "六十四卦解说数据缺失或编号断裂")


class ElementMapTest(unittest.TestCase):
    """五行映射：值必须是裸字（'金' 而不是 '\"金\"'），颜色必须是合法 Tk 颜色。"""

    def test_element_map_shape(self):
        mapping = module_dict("element_map")
        self.assertIsNotNone(mapping, "element_map 必须是模块级字典字面量")
        self.assertEqual(
            set(mapping),
            {"乾", "兑", "坤", "艮", "震", "巽", "坎", "离"},
            "八卦名称缺失",
        )
        self.assertEqual(set(mapping.values()), {"金", "木", "水", "火", "土"})

    def test_element_colors_are_valid_hex(self):
        colors = module_dict("element_color_map")
        self.assertIsNotNone(colors, "element_color_map 必须是模块级字典字面量")
        self.assertEqual(set(colors), {"金", "木", "水", "火", "土"})
        for key, value in colors.items():
            self.assertRegex(value, r"^#[0-9A-Fa-f]{6}$", f"{key} 的颜色不是合法 Tk 颜色：{value!r}")


class ZdicDelegationTest(unittest.TestCase):
    """汉典笔画必须继续走适配层，不能退回硬编码 XPath。"""

    def test_imports_adapter(self):
        self.assertIn("from zdic_api import HanziStrokeService", TEXT)

    def test_get_strokes_delegates_to_service(self):
        func = find_function("get_strokes")
        self.assertIsNotNone(func, "get_strokes 函数不存在")
        source = ast.get_source_segment(TEXT, func)
        self.assertIn(".lookup(", source, "get_strokes 应调用 HanziStrokeService.lookup")
        self.assertNotIn("requests.get", source, "get_strokes 不应自己发请求")
        self.assertNotIn("z_bs2", source, "不应再出现旧版 z_bs2 XPath")

    def test_get_strokes_keeps_label9_contract(self):
        func = find_function("get_strokes")
        source = ast.get_source_segment(TEXT, func)
        self.assertIn("label9.config", source, "失败时要继续更新 label9 提示")
        self.assertIn("return None", source, "失败时返回 None，调用方靠这个中断计算")


class AdapterModuleTest(unittest.TestCase):
    """适配层自身的关键契约。"""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / "recovered"))
        import zdic_api

        cls.zdic_api = zdic_api

    def test_base_url_points_to_zdic_and_is_configurable(self):
        self.assertTrue(self.zdic_api.ZDIC_BASE.startswith("https://"))
        self.assertIn("zdic.net", self.zdic_api.ZDIC_BASE)

    def test_headers_look_like_a_browser(self):
        ua = self.zdic_api.DEFAULT_HEADERS["User-Agent"]
        self.assertIn("Mozilla/5.0", ua)
        self.assertIn("Accept-Language", self.zdic_api.DEFAULT_HEADERS)

    def test_has_timeout_and_retry_budget(self):
        self.assertGreater(self.zdic_api.DEFAULT_TIMEOUT, 0)
        self.assertGreaterEqual(self.zdic_api.DEFAULT_RETRIES, 1)


class StrokeQueryBranchTest(unittest.TestCase):
    """「以数或字起卦」里体用分支必须两侧都赋值。

    历史缺陷：`calculate_hexagram_shu_zi` 把整段渲染塞进 `if hexagram_yao0 == "上卦":`，
    `else:` 只写 `body_element_* = lower_element_*`，而这些变量仅在 if 里定义过。
    动爻落在 4~6 爻（体卦在下卦）时抛 UnboundLocalError，被 tkinter 吞掉，
    界面停在上一句话——表现为「输入了字，却提示不是有效数字，卦象不动」。
    """

    def _yao0_branches(self):
        func = find_function("calculate_hexagram_shu_zi")
        self.assertIsNotNone(func, "calculate_hexagram_shu_zi 不存在")
        branches = []
        for node in ast.walk(func):
            if not isinstance(node, ast.If) or not node.orelse:
                continue
            test_src = ast.get_source_segment(TEXT, node.test) or ""
            if "hexagram_yao0" in test_src:
                branches.append(node)
        return func, branches

    @staticmethod
    def _names(nodes, ctx):
        found = set()
        for stmt in nodes:
            for t in ast.walk(stmt):
                if isinstance(t, ast.Name) and isinstance(t.ctx, ctx):
                    found.add(t.id)
        return found

    def test_else_does_not_use_names_defined_only_in_if(self):
        """else 分支读取的变量，不能只在 if 分支里赋值过。

        旧代码正是这样：upper_element_* / lower_element_* 全在 if 里算，
        else 直接拿来用 → 体卦在下卦时 UnboundLocalError。
        """
        func, branches = self._yao0_branches()
        self.assertTrue(branches, "找不到针对 hexagram_yao0 的 if/else 分支")

        for node in branches:
            bound_in_body = self._names(node.body, ast.Store)
            body_ids = {id(n) for stmt in node.body for n in ast.walk(stmt)}
            bound_elsewhere = {
                t.id
                for t in ast.walk(func)
                if isinstance(t, ast.Name) and isinstance(t.ctx, ast.Store) and id(t) not in body_ids
            }
            risky = (self._names(node.orelse, ast.Load) & bound_in_body) - bound_elsewhere
            self.assertEqual(
                sorted(risky),
                [],
                "else 分支用到了只在 if 里赋值的变量（第 %d 行的分支）" % node.lineno,
            )

    def test_render_block_is_not_nested_in_body_use_branch(self):
        """渲染块（含 label9 过程说明）必须在分支之外无条件执行。"""
        func = find_function("calculate_hexagram_shu_zi")
        render_lines = []
        for node in ast.walk(func):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "config":
                seg = ast.get_source_segment(TEXT, node) or ""
                if node.lineno and "process_details" in seg:
                    render_lines.append(node.lineno)
        self.assertTrue(render_lines, "找不到 label9 的过程说明渲染")
        render_line = min(render_lines)
        _func, branches = self._yao0_branches()
        self.assertTrue(branches, "找不到针对 hexagram_yao0 的 if/else 分支")
        for node in branches:
            self.assertLess(
                render_line,
                node.lineno,
                "渲染 %d 行被塞进了 %d 行的体用分支里" % (render_line, node.lineno),
            )


class UnboundNameTest(unittest.TestCase):
    """确定未定义的名字 = 必然 NameError，必须为零。

    真实历史：`get_element` 用了 `element_mapping`（字典其实叫 `element_map`）、
    `copy_shichen_info_to_clipboard` 用了从未存在的 `label_current_shichen_info` / `tree`、
    旧的一份重复 `update_combobox` 用了不存在的 `selected_option_guaxiang`。
    前两处靠「没人调用」侥幸不崩，第三处被同名函数覆盖成了死代码。
    """

    def test_no_undefined_names(self):
        problems = check_unbound.undefined_names(str(SOURCE))
        self.assertEqual(problems, [], "存在从未绑定就被读取的名字：%r" % (problems,))

    def test_callback_exception_is_reported(self):
        """回调异常不能只写 stderr —— 窗口程序里看不见，等于「点了没反应」。"""
        self.assertIn("root.report_callback_exception = _report_callback_exception", TEXT)
        self.assertIn("运行错误.log", TEXT)


if __name__ == "__main__":
    unittest.main(verbosity=2)
