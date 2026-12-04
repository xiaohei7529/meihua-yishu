# -*- coding: utf-8 -*-
"""汉字笔画（汉典）适配层的离线单元测试。

不联网：页面结构用 tests/fixtures 下的 HTML 快照，HTTP 层用假响应替换。
联网验收单独放在 LiveZdicTest，需显式设置 ZDIC_LIVE=1 才执行。

运行：
    python -m unittest discover -s tests -v
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RECOVERED = ROOT / "recovered"
FIXTURES = Path(__file__).resolve().parent / "fixtures"

sys.path.insert(0, str(RECOVERED))
import zdic_api  # noqa: E402


def read_fixture(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


class FakeResponse:
    """最小化的 requests.Response 替身：只提供 lookup() 用到的字段。"""

    def __init__(self, status_code=200, text="", headers=None):
        self.status_code = status_code
        self.text = text
        self.headers = headers if headers is not None else {"Content-Type": "text/html; charset=utf-8"}
        self.encoding = "utf-8"
        self.apparent_encoding = "utf-8"


class FakeSession:
    """替身 Session：按队列返回响应，并记录实际发出的请求（含重试）。"""

    def __init__(self, responses):
        self.responses = list(responses)
        self.urls = []

    def get(self, url, timeout=None):
        self.urls.append(url)
        if not self.responses:
            raise AssertionError("意外请求（队列已空）：%s" % url)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class FakeService(zdic_api.HanziStrokeService):
    """把 HTTP 层换成假 Session，_get() 的重试逻辑保持原样跑。"""

    def __init__(self, responses, **kwargs):
        self.fake = FakeSession(responses)
        kwargs.setdefault("use_cache", False)
        kwargs.setdefault("retries", 0)
        kwargs.setdefault("cache_path", os.path.join(tempfile.mkdtemp(), "cache.json"))
        super().__init__(session=self.fake, **kwargs)

    @property
    def requested(self):
        return self.fake.urls


class ParseStrokesTest(unittest.TestCase):
    """结构解析：新版优先、旧版回退、未知结构返回 None。"""

    def test_parses_current_layout(self):
        html = read_fixture("zdic_new.html")
        self.assertEqual(zdic_api.HanziStrokeService.parse_strokes(html), 1)

    def test_parses_legacy_layout(self):
        html = read_fixture("zdic_legacy.html")
        self.assertEqual(zdic_api.HanziStrokeService.parse_strokes(html), 6)

    def test_tolerates_surrounding_whitespace(self):
        html = (
            '<span class="meta-badge" style="--n:3">\n  总笔画 \n</span>'
            '<span class="meta-value">\n 7 </span>'
        )
        self.assertEqual(zdic_api.HanziStrokeService.parse_strokes(html), 7)

    def test_returns_none_when_field_missing(self):
        html = '<div class="meta-row"><span class="meta-badge">部首</span><span class="meta-value">木</span></div>'
        self.assertIsNone(zdic_api.HanziStrokeService.parse_strokes(html))

    def test_returns_none_for_non_html(self):
        self.assertIsNone(zdic_api.HanziStrokeService.parse_strokes(""))
        self.assertIsNone(zdic_api.HanziStrokeService.parse_strokes("not html at all"))

    def test_ignores_non_numeric_value(self):
        html = '<span class="meta-badge">总笔画</span><span class="meta-value">待考</span>'
        self.assertIsNone(zdic_api.HanziStrokeService.parse_strokes(html))


class PageUrlTest(unittest.TestCase):
    """接口地址：基址可配置，字符做 URL 编码。"""

    def test_default_base_is_zdic(self):
        self.assertEqual(zdic_api.ZDIC_BASE, "https://www.zdic.net")

    def test_encodes_chinese_character(self):
        svc = zdic_api.HanziStrokeService(use_cache=False)
        self.assertEqual(svc.page_url("木"), "https://www.zdic.net/hans/%E6%9C%A8")

    def test_custom_base_and_trailing_slash(self):
        svc = zdic_api.HanziStrokeService(base="https://mirror.example.com/", use_cache=False)
        self.assertEqual(svc.page_url("火"), "https://mirror.example.com/hans/%E7%81%AB")


class LookupTest(unittest.TestCase):
    """lookup() 的返回契约与错误文案（主程序靠它更新 label9）。"""

    def test_success_returns_strokes(self):
        svc = FakeService([FakeResponse(200, read_fixture("zdic_new.html"))])
        strokes, error = svc.lookup("一")
        self.assertEqual(strokes, 1)
        self.assertIsNone(error)
        self.assertEqual(len(svc.requested), 1)

    def test_second_lookup_uses_memory_cache(self):
        svc = FakeService([FakeResponse(200, read_fixture("zdic_new.html"))])
        svc.lookup("一")
        strokes, error = svc.lookup("一")
        self.assertEqual((strokes, error), (1, None))
        self.assertEqual(len(svc.requested), 1, "重复查询不应再发请求")

    def test_http_error_message_has_status_code(self):
        svc = FakeService([FakeResponse(404, "not found")])
        strokes, error = svc.lookup("龘")
        self.assertIsNone(strokes)
        self.assertIn("404", error)

    def test_network_exception_is_reported(self):
        svc = FakeService([zdic_api.requests.ConnectionError("boom")])
        strokes, error = svc.lookup("木")
        self.assertIsNone(strokes)
        self.assertIn("无法访问汉典网站", error)
        self.assertIn("ConnectionError", error)

    def test_structure_change_is_reported(self):
        svc = FakeService([FakeResponse(200, "<html><body>改版了</body></html>")])
        strokes, error = svc.lookup("火")
        self.assertIsNone(strokes)
        self.assertIn("页面结构", error)

    def test_empty_character_is_rejected(self):
        svc = FakeService([])
        strokes, error = svc.lookup("   ")
        self.assertIsNone(strokes)
        self.assertIn("为空", error)
        self.assertEqual(svc.requested, [])

    def test_error_text_is_user_facing(self):
        svc = FakeService([FakeResponse(500, "")])
        _, error = svc.lookup("水")
        self.assertTrue(error.startswith("错误："), error)


class RetryTest(unittest.TestCase):
    """重试只针对 429/5xx 与网络异常，4xx 直接返回。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def service(self, responses):
        return FakeService(
            responses,
            retries=2,
            cache_path=os.path.join(self.tmp, "cache.json"),
        )

    def test_retries_5xx_then_succeeds(self):
        svc = self.service([FakeResponse(503, ""), FakeResponse(200, read_fixture("zdic_new.html"))])
        strokes, error = svc.lookup("一")
        self.assertEqual((strokes, error), (1, None))
        self.assertEqual(len(svc.requested), 2)

    def test_does_not_retry_404(self):
        svc = self.service([FakeResponse(404, "")])
        _, error = svc.lookup("一")
        self.assertIn("404", error)
        self.assertEqual(len(svc.requested), 1)


class CacheTest(unittest.TestCase):
    """缓存：落盘、跨实例复用、坏文件不致命。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.cache_path = os.path.join(self.tmp, "stroke_cache.json")

    def test_persists_and_reloads_without_network(self):
        first = FakeService(
            [FakeResponse(200, read_fixture("zdic_new.html"))],
            cache_path=self.cache_path,
            use_cache=True,
        )
        self.assertEqual(first.lookup("一")[0], 1)
        self.assertTrue(os.path.exists(self.cache_path))

        with open(self.cache_path, encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"一": 1})

        second = FakeService([], cache_path=self.cache_path, use_cache=True)
        self.assertEqual(second.lookup("一"), (1, None))
        self.assertEqual(second.requested, [])

    def test_corrupted_cache_file_is_ignored(self):
        with open(self.cache_path, "w", encoding="utf-8") as f:
            f.write("{ not json")
        svc = FakeService(
            [FakeResponse(200, read_fixture("zdic_legacy.html"))],
            cache_path=self.cache_path,
            use_cache=True,
        )
        self.assertEqual(svc.lookup("一")[0], 6)

    def test_writes_atomically_without_leftovers(self):
        svc = FakeService(
            [FakeResponse(200, read_fixture("zdic_new.html"))],
            cache_path=self.cache_path,
            use_cache=True,
        )
        svc.lookup("一")
        self.assertEqual(sorted(os.listdir(self.tmp)), ["stroke_cache.json"])


class LiveZdicTest(unittest.TestCase):
    """联网验收：默认跳过，ZDIC_LIVE=1 时执行。"""

    @unittest.skipUnless(os.environ.get("ZDIC_LIVE") == "1", "设置 ZDIC_LIVE=1 才跑联网测试")
    def test_real_lookup(self):
        svc = zdic_api.HanziStrokeService(use_cache=False)
        for char, expected in (("一", 1), ("木", 4), ("鬱", 29), ("龘", 48)):
            with self.subTest(char=char):
                self.assertEqual(svc.lookup(char), (expected, None))


if __name__ == "__main__":
    unittest.main(verbosity=2)
