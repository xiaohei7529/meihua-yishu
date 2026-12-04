# -*- coding: utf-8 -*-
"""汉典（zdic.net）笔画查询适配层。

原程序直接在界面回调里写死了抓取逻辑：

    ur = "https://www.zdic.net/hans/"
    url = ur + requests.utils.quote(character)
    response = requests.get(url)                      # 没有 UA / 超时 / 重试
    html = etree.HTML(response.text)                  # 编码靠猜
    strokes = html.xpath('//td[contains(@class, "z_bs2")]//p/span[text()="总笔画"]'
                         '/following-sibling::text()')[0].strip()

汉典已改版：`z_bs2` 表格结构消失，改为 `meta-row` + `meta-badge` / `meta-value`，
因此原来的 XPath 恒为空列表，查询一定失败。本模块把接口收敛成一处可维护的实现：

* 新版页面结构解析（meta-badge「总笔画」→ meta-value），旧版 z_bs2 结构作为兼容回退；
* 浏览器 UA / Accept-Language / Referer，避免被站点直接拒绝；
* 明确的超时、重试、Session 复用，并按响应头正确解码（不再让 requests 猜编码）；
* 本地磁盘缓存（stroke_cache.json），重复查询零请求，站点异常时仍可离线出结果；
* 统一返回 (笔画数, 错误信息)，把界面提示留给调用方，不再在解析层直接改 label。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
from typing import Optional, Tuple

import requests
from lxml import etree

# ----------------------------------------------------------------------------
# 接口地址：只在这里配置。ZDIC_BASE 可用环境变量覆盖，方便换镜像 / 代理前缀。
# ----------------------------------------------------------------------------
ZDIC_BASE = os.environ.get("ZDIC_BASE", "https://www.zdic.net").rstrip("/")
ZDIC_HANS_PATH = "/hans/"

DEFAULT_TIMEOUT = 8.0          # 单次请求超时（秒）
DEFAULT_RETRIES = 2            # 失败重试次数（不含首次）
RETRY_BACKOFF = 0.8            # 重试退避基数（秒）

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Cache-Control": "no-cache",
}

# 新版页面：<span class="meta-badge" style="--n:3">总笔画</span><span class="meta-value">1</span>
XPATH_STROKES_V2 = (
    '//span[contains(@class, "meta-badge") and normalize-space(string(.))="总笔画"]'
    '/following-sibling::span[contains(@class, "meta-value")][1]/text()'
)
# 旧版页面：<td class="z_bs2"><p><span>总笔画</span>1</p></td>
XPATH_STROKES_V1 = (
    '//td[contains(@class, "z_bs2")]//p/span[text()="总笔画"]/following-sibling::text()'
)


def _cache_dir() -> str:
    """缓存目录：优先程序所在目录，不可写时退回临时目录。"""
    if getattr(sys, "frozen", False):
        base = os.path.dirname(os.path.abspath(sys.executable))
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    if not os.access(base, os.W_OK):
        base = tempfile.gettempdir()
    return base


class HanziStrokeService:
    """汉字笔画查询服务（默认数据源：汉典）。"""

    def __init__(
        self,
        base: str = ZDIC_BASE,
        timeout: float = DEFAULT_TIMEOUT,
        retries: int = DEFAULT_RETRIES,
        cache_path: Optional[str] = None,
        session: Optional[requests.Session] = None,
        use_cache: bool = True,
    ) -> None:
        self.base = base.rstrip("/")
        self.timeout = timeout
        self.retries = max(0, int(retries))
        self.use_cache = use_cache
        self.cache_path = cache_path or os.path.join(_cache_dir(), "stroke_cache.json")
        self.session = session or self._build_session()
        self._lock = threading.Lock()
        self._cache = self._load_cache()

    # ---------------------------------------------------------------- session
    @staticmethod
    def _build_session() -> requests.Session:
        s = requests.Session()
        s.headers.update(DEFAULT_HEADERS)
        return s

    # ------------------------------------------------------------------ cache
    def _load_cache(self) -> dict:
        if not self.use_cache:
            return {}
        try:
            with open(self.cache_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return {str(k): int(v) for k, v in data.items() if str(v).isdigit()}
        except (OSError, ValueError):
            pass
        return {}

    def _save_cache(self) -> None:
        if not self.use_cache:
            return
        try:
            tmp = self.cache_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._cache, f, ensure_ascii=False, indent=0, sort_keys=True)
            os.replace(tmp, self.cache_path)
        except OSError:
            pass  # 缓存写不进去不影响主流程

    # ------------------------------------------------------------------ fetch
    def page_url(self, character: str) -> str:
        return self.base + ZDIC_HANS_PATH + requests.utils.quote(character, safe="")

    def _get(self, url: str) -> requests.Response:
        last_error: Optional[Exception] = None
        for attempt in range(self.retries + 1):
            try:
                resp = self.session.get(url, timeout=self.timeout)
                if resp.status_code == 200:
                    if "charset" not in resp.headers.get("Content-Type", "").lower():
                        resp.encoding = resp.apparent_encoding or "utf-8"
                    return resp
                # 4xx 不重试（除了 429），5xx 才重试
                if 400 <= resp.status_code < 500 and resp.status_code != 429:
                    return resp
                last_error = requests.HTTPError("HTTP %d" % resp.status_code)
            except requests.RequestException as exc:
                last_error = exc
            if attempt < self.retries:
                time.sleep(RETRY_BACKOFF * (attempt + 1))
        raise last_error if last_error else requests.RequestException("未知网络错误")

    # ------------------------------------------------------------------ parse
    @staticmethod
    def parse_strokes(html_text: str) -> Optional[int]:
        """从页面 HTML 里取「总笔画」，新版结构优先，旧版结构回退。"""
        tree = etree.HTML(html_text)
        if tree is None:
            return None
        for xpath in (XPATH_STROKES_V2, XPATH_STROKES_V1):
            try:
                nodes = tree.xpath(xpath)
            except etree.XPathError:
                nodes = []
            for node in nodes:
                value = str(node).strip()
                if value.isdigit():
                    return int(value)
        # 兜底：结构再变动时，用文本紧邻关系兜一下
        for node in tree.xpath('//*[normalize-space(string(.))="总笔画"]'):
            nxt = node.getnext()
            while nxt is not None:
                text = (nxt.text or "").strip() if not isinstance(nxt, str) else nxt.strip()
                if text.isdigit():
                    return int(text)
                if text:
                    break
                nxt = nxt.getnext() if hasattr(nxt, "getnext") else None
        return None

    # ----------------------------------------------------------------- lookup
    def lookup(self, character: str) -> Tuple[Optional[int], Optional[str]]:
        """返回 (笔画数, 错误信息)。成功时错误信息为 None。"""
        character = (character or "").strip()
        if not character:
            return None, "错误：\n查询字符为空。"

        with self._lock:
            if character in self._cache:
                return self._cache[character], None

        url = self.page_url(character)
        try:
            resp = self._get(url)
        except requests.RequestException as exc:
            return None, "错误：\n无法访问汉典网站\n{0}".format(type(exc).__name__ + ": " + str(exc))

        if resp.status_code != 200:
            return None, "错误：\n无法访问汉典网站\n状态码：{0}".format(resp.status_code)

        strokes = self.parse_strokes(resp.text)
        if strokes is None:
            return None, "错误：\n无法获取字符'{0}'的笔画数。\n（汉典页面结构可能已变更）".format(character)

        with self._lock:
            self._cache[character] = strokes
        self._save_cache()
        return strokes, None

    # -------------------------------------------------------------- 自定义接口
    def warm_up(self, characters) -> None:
        """批量预热缓存（可选）。"""
        for ch in characters:
            self.lookup(ch)


def strokes_of(character: str) -> Optional[int]:
    """便捷函数：模块级单例查询。"""
    global _default_service
    try:
        _default_service
    except NameError:
        _default_service = HanziStrokeService()
    return _default_service.lookup(character)[0]


_default_service: Optional[HanziStrokeService] = None


if __name__ == "__main__":
    service = HanziStrokeService()
    for ch in (sys.argv[1:] or ["一", "木", "火", "水", "鬱", "鑫"]):
        n, err = service.lookup(ch)
        print("{0}\t{1}".format(ch, n if n is not None else err))
