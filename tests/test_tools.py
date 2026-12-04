# -*- coding: utf-8 -*-
"""还原流水线本身的测试：解包器对着原始 exe 跑，diff 产物校验编码。

依赖两样输入：
  梅花易数.exe      原始样本（12.5MB，不入库；缺失时相关用例自动跳过）
  recovered/*.diff  已提交的对照差异

样本校验：SHA-256 = 66AB20AACE74DF2A23C4CA8B538287A4516415B07CADC0B8A9B2984D8FBAB868
"""

import hashlib
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXE = ROOT / "梅花易数.exe"
TOOLS = ROOT / "tools"

SAMPLE_SHA256 = "66AB20AACE74DF2A23C4CA8B538287A4516415B07CADC0B8A9B2984D8FBAB868"
SAMPLE_SIZE = 13098123

sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(ROOT / "recovered"))

import unpack_pyinstaller as up  # noqa: E402
import fix_decompiler_strings as fixer  # noqa: E402

requires_sample = unittest.skipUnless(
    EXE.exists(), "仓库里没有原始样本 梅花易数.exe（不入库），跳过需要它的用例"
)


@requires_sample
class ArchiveHeaderTest(unittest.TestCase):
    """CArchive 头部与 TOC 的关键事实。"""

    @classmethod
    def setUpClass(cls):
        cls.data = EXE.read_bytes()
        cls.header = up.read_header(cls.data)
        cls.entries = up.read_entries(cls.data, cls.header)

    def test_sample_identity(self):
        self.assertEqual(len(self.data), SAMPLE_SIZE)
        self.assertEqual(hashlib.sha256(self.data).hexdigest().upper(), SAMPLE_SHA256)

    def test_cookie_and_base(self):
        h = self.header
        self.assertEqual(h["base"], 0x47E00)
        # 归档起点 = cookie 尾 − pkgLen
        self.assertEqual(h["base"], h["cookie_pos"] + up.COOKIE_SIZE - h["pkg_len"])
        # TOC 紧贴在 cookie 之前（不是之后），其偏移相对归档起点
        self.assertEqual(h["base"] + h["toc_off"], h["cookie_pos"] - h["toc_len"])
        self.assertLess(h["base"], h["cookie_pos"])

    def test_python_version_and_library(self):
        self.assertEqual(self.header["pyver"], 306)
        self.assertEqual(self.header["pylib"], "python36.dll")

    def test_entry_histogram(self):
        counts = {}
        for e in self.entries:
            counts[e["typecode"]] = counts.get(e["typecode"], 0) + 1
        self.assertEqual(len(self.entries), 1008)
        self.assertEqual(counts, {"b": 64, "m": 5, "s": 6, "x": 932, "z": 1})

    def test_entry_script_metadata(self):
        scripts = [e for e in self.entries if e["typecode"] == "s" and e["name"] == "梅花易数2改"]
        self.assertEqual(len(scripts), 1, "入口脚本应唯一")
        entry = scripts[0]
        self.assertEqual(entry["uncompressed_len"], 449482)
        self.assertTrue(entry["compressed"])

    def test_pyz_carries_py36_magic(self):
        pyz = [e for e in self.entries if e["typecode"] == "z"]
        self.assertEqual(len(pyz), 1)
        blob = up.entry_bytes(self.data, self.header, pyz[0])
        self.assertEqual(blob[:4], up.PYZ_MAGIC)
        (magic_int,) = struct.unpack("!I", blob[4:8])
        self.assertEqual(magic_int, 0x330D0D0A, "应为 Python 3.6 的 pyc magic")

    def test_entry_payload_is_readable(self):
        entry = [e for e in self.entries if e["name"] == "梅花易数2改"][0]
        blob = up.entry_bytes(self.data, self.header, entry)
        self.assertEqual(len(blob), 449482)
        # marshal 序列化的 code object：'c'，最高位是 FLAG_REF（0x80）
        self.assertEqual(blob[0] & 0x7F, ord("c"))


class HelperTest(unittest.TestCase):
    """解包器里的纯函数。"""

    def test_pyc_header_shape(self):
        head = up.pyc_header(0x330D0D0A)
        self.assertEqual(len(head), 12)
        self.assertEqual(struct.unpack("!I", head[:4])[0], 0x330D0D0A)

    def test_safe_name_strips_windows_illegal_chars(self):
        self.assertEqual(up.safe_name('a<b>c:d"e|f?g*h'), "a_b_c_d_e_f_g_h")

    def test_pretty_version(self):
        self.assertEqual(up.pretty_version(306), "3.6")
        self.assertEqual(up.pretty_version(312), "3.12")


class StringFixerTest(unittest.TestCase):
    """字符串修复器的判定与边界。"""

    def test_unescape_known_sequences(self):
        self.assertEqual(fixer.unescape("a\\nb"), "a\nb")
        self.assertEqual(fixer.unescape("a\\tb"), "a\tb")
        self.assertEqual(fixer.unescape('a\\"b'), 'a"b')
        self.assertEqual(fixer.unescape("a\\\\b"), "a\\b")

    def test_unescape_keeps_unknown_escapes(self):
        self.assertEqual(fixer.unescape("re:\\S+"), "re:\\S+")

    def test_strip_wrapping_quotes(self):
        self.assertEqual(fixer.strip_wrapping_quotes('"金"'), ("金", True))
        self.assertEqual(fixer.strip_wrapping_quotes("金"), ("金", False))
        self.assertEqual(fixer.strip_wrapping_quotes('""'), ("", True))
        self.assertEqual(fixer.strip_wrapping_quotes('"'), ('"', False))

    def test_finds_quoted_and_escaped_artifact(self):
        # 反编译污染的典型形态：外层多一层双引号 + 换行写成字面 \n
        source = 'x = \'"井卦\\n象辞"\'\n'
        bytecode_strings = {"井卦\n象辞"}
        edits = fixer.find_edits(source, bytecode_strings)
        self.assertEqual(len(edits), 1)
        self.assertEqual(edits[0][2], "井卦\n象辞")
        self.assertEqual(fixer.apply_edits(source, edits), "x = '井卦\\n象辞'\n")

    def test_ignores_legitimate_literal(self):
        source = "x = '金'\n"
        self.assertEqual(fixer.find_edits(source, {"金"}), [])

    def test_ignores_unknown_literal(self):
        source = "x = 'Record 1'\n"
        self.assertEqual(fixer.find_edits(source, {"金"}), [])


class DiffArtifactTest(unittest.TestCase):
    """两份对照 diff 必须是可 diff 的 UTF-8 文本（曾因 PowerShell 重定向变成 UTF-16）。"""

    FILES = ("recovered/汉典接口改动.diff", "recovered/反编译修复总览.diff")

    def test_diffs_are_utf8_text(self):
        """关键是「不是 UTF-16」：曾因 PowerShell 的 > 重定向变成 UTF-16LE 被 git 判成二进制。

        内容行里允许出现 \\r —— 被 diff 的 meihuayishu.py 是 uncompyle6 在 Windows 上产出的
        CRLF 文件，保持原样才让「反编译原样 → 最终源码」这份证据有意义。
        """
        for rel in self.FILES:
            path = ROOT / rel
            self.assertTrue(path.exists(), rel)
            raw = path.read_bytes()
            self.assertFalse(raw.startswith(b"\xff\xfe"), "%s 是 UTF-16LE" % rel)
            self.assertFalse(raw.startswith(b"\xfe\xff"), "%s 是 UTF-16BE" % rel)
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), "%s 带 BOM" % rel)
            self.assertNotIn(b"\x00", raw, "%s 含 NUL 字节" % rel)
            text = raw.decode("utf-8")  # 解不开就会抛
            self.assertTrue(text.startswith("diff --git "), rel)
            self.assertIn("\n@@ ", text, rel)
            # git 自己生成的行（文件头/hunk 头）必须是 LF，不能整文件被转成 CRLF
            self.assertFalse(text.splitlines(True)[0].endswith("\r\n"), "%s 首行被转成 CRLF" % rel)

    def test_interface_diff_only_touches_get_strokes(self):
        text = (ROOT / self.FILES[0]).read_text(encoding="utf-8")
        self.assertEqual(text.count("\n@@ "), 1, "接口改动应只有一个 hunk")
        self.assertIn("def get_strokes", text)
        self.assertIn("HanziStrokeService", text)
        self.assertIn("z_bs2", text)  # 被删除的旧 XPath 出现在 - 行里

    def test_generator_jobs_reference_real_paths(self):
        sys.path.insert(0, str(TOOLS))
        import gen_diffs

        for older, _newer, _out, _optional in gen_diffs.JOBS:
            self.assertEqual(older, gen_diffs.RAW_DECOMPILED)
        self.assertEqual(gen_diffs.FINAL_SOURCE, "recovered/meihuayishu.py")


if __name__ == "__main__":
    unittest.main(verbosity=2)
