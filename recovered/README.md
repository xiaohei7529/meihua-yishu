# 梅花易数 · 反编译还原 + 汉典接口修复

仓库名：`meihua-yishu`（本地路径 `D:\pro\meihua-yishu`）

## 目录

```
meihua-yishu/
  recovered/
    meihuayishu.py         ← 从 梅花易数.exe 反编译还原并修复后的主程序（原 梅花易数2改.py）
    zdic_api.py            ← 新增：汉典（zdic.net）笔画查询适配层
    app.ico                ← 从原 exe 提取的图标（打包用，与原版一致）
    requirements.txt
    build.ps1              ← 一键重新打包
    汉典接口改动.diff       ← 只含汉典接口那一处改动
    反编译修复总览.diff     ← 反编译原样 → 最终源码 的完整差异
  tests/
    test_zdic_api.py       ← 汉典适配层单测（离线，33 例）
    test_source_sanity.py  ← 源码骨架静态回归（防反编译污染复发）
    test_tools.py          ← 解包器 / 修复器 / diff 产物的测试（18 例）
    fixtures/              ← 新版 / 旧版页面结构快照
  tools/
    unpack_pyinstaller.py       ← 解包 CArchive + PYZ（纯标准库）
    fix_decompiler_strings.py   ← 按字节码常量修 uncompyle6 的字符串污染
    gen_diffs.py                ← 重生成对照 diff（UTF-8 落盘）
    README.md                   ← 四步流水线与踩坑记录
  梅花易数.exe              ← 原始样本，不入库（见下）
  CHANGELOG.md
  README.md
```

> 原始样本 `梅花易数.exe` 未纳入 git：12.5MB 单文件在当前链路上传到 100% 会被服务端 408 掐断。
> 校验值 `SHA-256 = 66AB20AACE74DF2A23C4CA8B538287A4516415B07CADC0B8A9B2984D8FBAB868`、
> `size = 13098123`；放回仓库根目录即可让 `tools/` 与 `tests/test_tools.py` 生效。

原始 exe 保留在仓库根目录 `梅花易数.exe`；重新打包的产物在 `dist/梅花易数.exe`。

## 一、原程序是什么

`梅花易数.exe` 是 **PyInstaller onefile** 打包的 Python 3.6 程序：

| 项 | 值 |
| --- | --- |
| 格式 | PE32+ (x64)，PyInstaller CArchive，magic `MEI\014\013\012\013\016` |
| 归档基址 | `0x47E00`（294400）；TOC 偏移 `12753331`，长度 `50304` |
| 条目 | 1008 个（5 个 `m`、6 个 `s`、64 个 `b`、932 个 `x`、1 个 PYZ） |
| Python | `python36.dll`，pyc magic `0x330d0d0a`（3.6） |
| 入口脚本 | `scripts/梅花易数2改.pyc`，449482 字节 → 反编译 4548 行 |
| 内嵌 PYZ | `PYZ-00.pyz`，419 个模块 |
| 依赖 | `requests`、`lxml`、`beautifulsoup4`、`lunar_python`、`tkinter` |

还原链路：CArchive 解包 → 取入口 pyc → `uncompyle6 3.9.3`（xdis 6.1.8）→ 源码
`py_compile` 通过；随后用字面量比对修掉反编译器的加工产物（见第三节）。

## 二、汉典接口：问题与修复

### 原实现（反编译得到）

```python
def get_strokes(character):
    ur = "https://www.zdic.net/hans/"
    url = ur + requests.utils.quote(character)
    response = requests.get(url)                      # 无 UA / 无超时 / 无重试
    if response.status_code == 200:
        html = etree.HTML(response.text)              # 编码交给 requests 猜
        try:
            strokes = html.xpath('//td[contains(@class, "z_bs2")]'
                                 '//p/span[text()="总笔画"]/following-sibling::text()')[0].strip()
            return int(strokes)
        except IndexError:
            label9.config(text=f"错误：\n无法获取字符'{character}'的笔画数。")
            return
    else:
        label9.config(text=f"错误：\n无法访问汉典网站\n状态码：{response.status_code}")
```

### 为什么必然失败

汉典已改版。实测 `https://www.zdic.net/hans/一`（HTTP 200，123574 字节）：

* `//td[contains(@class,"z_bs2")]` 命中 **0** 个节点，原 XPath 恒返回 `[]`；
* 笔画改放在新结构里：

```html
<div class="meta-row">
  <span class="meta-badge" style="--n:2">部首</span><a class="meta-radical" href="/zd/bs/?bs=一">一</a>
  <span class="meta-badge" style="--n:2">结构</span><span class="meta-value">0</span>
  <span class="meta-badge" style="--n:3">总笔画</span><span class="meta-value">1</span>
</div>
```

所以「以数或字起卦」这一路一直是失败分支，只会提示「无法获取笔画数」。

### 新实现（`zdic_api.HanziStrokeService`）

1. **地址集中**：`zdic_api.ZDIC_BASE`，支持 `ZDIC_BASE` 环境变量覆盖（换镜像 / 代理）。
2. **双结构解析**：新版 `meta-badge["总笔画"] → meta-value` 优先，旧版 `td.z_bs2` 回退，
   再加一层「文本相邻节点」兜底。
3. **请求头 / 超时 / 重试 / Session 复用**：浏览器 UA、`Accept-Language`；默认 8s 超时、
   2 次退避重试；4xx 不重试（429 除外），5xx 重试。
4. **编码正确**：响应头没有 charset 时用 `apparent_encoding`，不让 requests 乱猜。
5. **磁盘缓存** `stroke_cache.json`（exe 同目录，不可写时退到临时目录）：重复查询 0 请求，
   站点故障时已查过的字仍可用。

主程序只剩 5 行委派，界面提示仍交给 `label9`，调用方契约不变：

```python
from zdic_api import HanziStrokeService

_stroke_service = HanziStrokeService()


def get_strokes(character):
    strokes, error = _stroke_service.lookup(character)
    if strokes is None:
        label9.config(text=error)
        return None
    return strokes
```

## 三、反编译产物修复（关键，否则程序会崩）

`uncompyle6` 对部分字符串常量做了错误加工：**外层多包一层双引号**，并把换行写成字面
`\n`（两个字符）。共 **589 处**，集中在 `hexagram_names1~5` 的解说文本和 `element_map` /
`element_color_map`。后果很直接：

* `element_map` 变成 `{'乾': '"金"', ...}` → 五行关系匹配不上，`analyze_element_relationship()`
  返回「未知关系」→ 后续 `wuhang_result_*_1/2` 未赋值 → `UnboundLocalError`；
* `element_color_map` 变成 `'"#FFB600"'` → `Label.config(fg=...)` 触发
  `TclError: unknown color name`；
* 卦辞里的换行变成可见的 `\n` 字样。

修复方法与校验：以 **3.6 字节码里真实存在的字符串常量集合**为准，
只把「去掉外层引号 + 反转义后能命中字节码」的字面量替换回真值，其余一律不动（
`Record N`、地支单字等 76 个 key 因为不在该常量集合的遍历范围内而保持原样，值与字节码一致）。
修复后源码字面量与字节码常量集合的差异仅剩这些 key。

## 四、验证结果

**汉典接口**（`python zdic_api.py 一 木 火 水 鬱 鑫 龘`）：

```
一 1 / 木 4 / 火 4 / 水 4 / 鬱 29 / 鑫 24 / 龘 48
```

**界面路径**（真实 Tk 界面，选「以数或字起卦」，输入「木火」）：

* 取笔画成功：`数位：44`（木4 + 火4），主卦 **震为雷**、互卦 **水山蹇**、
  变卦 **雷泽归妹**、错卦 **巽为风**、综卦 **艮为山**；
* 五行标注与颜色正常：木=绿、水=蓝、土=褐、金=黄，关系文案「体用比和 大吉」「用克体 大凶」正确；
* 二次查询命中缓存，0 网络请求。

**打包环境**（PyInstaller 冻结后自检）：`frozen: True`，HTTPS 经 certifi 正常，
一/木/鬱/龍 均返回正确笔画，`stroke_cache.json` 落在 exe 同目录。

**打包后的 GUI**：`dist\梅花易数.exe` 启动正常，年月日时起卦路径也正常出卦（此前会因
`element_map` 引号问题抛 `TclError`）。

## 五、运行与重新打包

```powershell
python -m pip install -r requirements.txt
python meihuayishu.py            # 直接跑源码

powershell -ExecutionPolicy Bypass -File build.ps1   # 重新打包 dist\梅花易数.exe
```

打包参数：`--onefile --windowed --icon app.ico --noupx`，Python 3.12 + PyInstaller 6.22.3。
原包是 3.6 + PyInstaller 3.x，产物结构与体积不同（19.8MB vs 13MB），行为一致。

## 六、测试

在仓库根目录执行（只用标准库 `unittest`，无第三方测试依赖）：

```powershell
python -m unittest discover -s tests -v      # 33 例，约 0.9s，全程不联网
python -m unittest discover -s tests         # 静默模式，退出码即结果
```

**`tests/test_zdic_api.py`** —— 汉典适配层，HTTP 层用假 `Session` 替换，页面结构用
`tests/fixtures/` 快照：

| 分组 | 覆盖点 |
| --- | --- |
| `ParseStrokesTest` | 新版 `meta-badge` 解析、旧版 `z_bs2` 回退、空白容错、缺字段/非数字/空 HTML 返回 `None` |
| `PageUrlTest` | 默认基址、中文 URL 编码、自定义基址与尾斜杠归一 |
| `LookupTest` | 成功返回、内存缓存命中不重复请求、404/网络异常/改版页的错误文案、空字符提前返回 |
| `RetryTest` | 5xx 重试后成功（2 次请求）、4xx 不重试（1 次请求） |
| `CacheTest` | 落盘内容、跨实例复用（0 新请求）、坏 JSON 容错、原子写不留 `.tmp` |

**`tests/test_source_sanity.py`** —— 直接用 AST 检查源码，防两类回归：

* 汉典调用必须仍走 `zdic_api`（`get_strokes` 里不得出现 `requests.get`、
  `z_bs2`），且保留 `label9` 提示与「失败返回 `None`」的契约；
* 反编译污染不得复发：无字符串含字面 `\n`、无被多包双引号的常量、
  `element_map` 值为裸五行字、`element_color_map` 为合法 `#RRGGBB`、
  六十四卦 `Record 1..64` 连续不缺。

**`tests/test_tools.py`** —— 还原流水线本身：用仓库里的原始 exe 校验 CArchive 头
（基址 `0x47E00`、pyver 306、`pkgLen = cookie 尾 − base`）、TOC 分布
（1008 条：`b=64 m=5 s=6 x=932 z=1`）、入口脚本元数据（`梅花易数2改`，449482 字节）、
PYZ 的 pyc magic；再验字符串修复器的判定与两份 diff 的编码（**不是 UTF-16**）。

联网验收默认跳过，需要时显式开启：

```powershell
$env:ZDIC_LIVE = '1'
python -m unittest tests.test_zdic_api.LiveZdicTest -v
```

## 七、还原流水线（可重放）

四个动作都收敛进 `tools/`，详见 [tools/README.md](../tools/README.md)：

```powershell
python tools/unpack_pyinstaller.py 梅花易数.exe -o _work/extracted   # 1. 解包
uncompyle6 -o _work/decomp "_work/extracted/scripts/梅花易数2改.pyc"  # 2. 反编译
python tools/fix_decompiler_strings.py --pyc ... --source ...        # 3. 报告（--write 落地）
python tools/gen_diffs.py                                           # 4. 重生成对照 diff
```

两个已修掉的坑：

* **TOC 在 cookie 之前**，条目 offset 相对归档起点（`cookie 尾 − pkgLen`），不是相对 cookie；
* PYZ 里有仅大小写不同的 `lunar_python.EightChar`（模块）与 `lunar_python.eightchar`（包），
  Windows 目录不区分大小写会互相覆盖。工具把包写成 `<pkg>/__init__.pyc`，
  419 个条目（364 模块 + 55 包）现已全部落盘无覆盖（此前 `EightChar.pyc` 被 198 字节的
  包 `__init__` 覆盖过）。

## 八、另外发现（未改动）

`https://wannianli.chazhi.net/` 目前 TLS 链不完整，`requests` 报
`SSLCertVerificationError: unable to get local issuer certificate`，
`fetch_chazhi()` 会抛异常，「查询」按钮的黄历部分不可用；
`https://www.huangli999.com/huangli/YYYY_M_D.html` 正常（200）。
