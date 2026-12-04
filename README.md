# 梅花易数 · 反编译还原 + 汉典接口修复

一个用 **tkinter** 写的梅花易数桌面程序：年月日时起卦、以数或字起卦、六十四卦解说、六爻/六神、小六壬、黄历查询，单文件 Python。

原始 exe 的源代码丢失后，本仓库从 `梅花易数.exe`（PyInstaller onefile，Python 3.6）把源码还原回来，修好了两处硬伤，并把整条还原链路做成了可重放的脚本。

## 这个仓库里有什么

| 路径 | 说明 |
| --- | --- |
| `recovered/meihuayishu.py` | 还原并修复后的主程序，4548 行 |
| `recovered/zdic_api.py` | 汉典（zdic.net）笔画查询适配层 |
| `recovered/build.ps1` | 一键重新打包单文件 exe |
| `recovered/*.diff` | 「反编译原样 → 最终源码」与「仅汉典接口改动」两份对照 |
| `tools/` | 还原流水线：解包 / 修字符串污染 / 重生成 diff |
| `tests/` | 51 例测试（离线 50 + 联网 1，默认跳过） |
| `CHANGELOG.md` | 改动记录 |

> **原始样本 `梅花易数.exe` 不在仓库里。** 它是 12.5MB 的单文件可执行体，在当前链路
> 上跑到 100% 后会被服务端以 408 掐断，因此改为单独分发、`.gitignore` 排除。
> 校验值：`SHA-256 = 66AB20AACE74DF2A23C4CA8B538287A4516415B07CADC0B8A9B2984D8FBAB868`，`size = 13098123` 字节。
> 拿到样本放回仓库根目录后，`tools/` 与 `tests/test_tools.py` 会自动启用（缺失时相关用例跳过）。

## 两处修了什么

**1. 汉典接口失效。** 原代码抓 `https://www.zdic.net/hans/{字}` 后套 `//td[contains(@class,"z_bs2")]` 的 XPath，汉典改版后该结构已不存在，命中 0 节点 —— 「以数或字起卦」恒失败。现按新版 `meta-badge["总笔画"] → meta-value` 解析，旧结构回退，另加浏览器 UA、超时、退避重试、磁盘缓存（`stroke_cache.json`），接口基址可用 `ZDIC_BASE` 覆盖。

**2. 反编译产物污染（589 处）。** `uncompyle6` 给部分字符串常量多包了一层双引号并把换行写成字面 `\n`，导致 `element_map` 变成 `{'乾': '"金"'}`（五行关系恒为「未知关系」→ `UnboundLocalError`）、颜色变成 `'"#FFB600"'`（Tk `unknown color name`）。以字节码常量集合为基准逐条校正。

## 快速开始

```powershell
python -m pip install -r recovered/requirements.txt

python recovered/meihuayishu.py            # 直接运行
python -m unittest discover -s tests -v    # 跑测试（不需要 GUI）
```

重新打包：

```powershell
powershell -ExecutionPolicy Bypass -File recovered/build.ps1   # 产出 dist\梅花易数.exe
```

## 从 exe 重放整条还原链路

```powershell
python -m pip install xdis uncompyle6

python tools/unpack_pyinstaller.py 梅花易数.exe -o _work/extracted
uncompyle6 -o _work/decomp "_work/extracted/scripts/梅花易数2改.pyc"
python tools/fix_decompiler_strings.py --pyc "_work/extracted/scripts/梅花易数2改.pyc" `
    --source _work/decomp/梅花易数2改.py --write
python tools/gen_diffs.py
```

细节（归档结构、两个踩坑点、行尾处理）见 [recovered/README.md](recovered/README.md) 与 [tools/README.md](tools/README.md)。

## 验证过的行为

* 汉典：`一1 木4 火4 水4 鬱29 鑫24 龘48`；
* 界面「以数或字起卦」输入「木火」→ 数位 44、主卦 震为雷、互卦 水山蹇、变卦 雷泽归妹、错卦 巽为风、综卦 艮为山，五行标注与配色正常；
* 打包产物冷启动出窗正常，年月日时起卦与以数或字起卦均可用。

## 已知问题

`https://wannianli.chazhi.net/`（黄历数据源之一）TLS 链不完整，`fetch_chazhi()` 会抛 `SSLCertVerificationError`，「查询」按钮的黄历部分不可用；`huangli999.com` 一侧正常。未改动。
