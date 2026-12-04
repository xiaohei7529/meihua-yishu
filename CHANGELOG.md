# 更新日志

本项目从 `梅花易数.exe` 反编译还原而来，因此 v1.0.0 即首个入库版本。
原始样本本身不入库（见下），仓库根目录以外的还原产物、测试与工具均可直接使用。

## 未发布

### 变更

- **原始样本移出仓库**：`梅花易数.exe` 是 12.5MB 单文件，在当前链路上传到 100% 后会被
  服务端以 `HTTP 408` 掐断（多次重试、直连与代理均如此），故改为单独分发并加入 `.gitignore`。
  校验值记录为 `SHA-256 = 66AB20AA…B868`、`size = 13098123`；`tests/test_tools.py` 增加
  `test_sample_identity` 校验指纹，样本缺失时相关用例自动 `skip` 而不是失败。

### 新增

- **`tools/` 还原流水线**（可重放，`tools/README.md` 有完整四步与踩坑记录）：
  - `unpack_pyinstaller.py`：解 CArchive + PYZ，纯标准库，输出 `scripts/ files/ pyz/ toc.tsv`；
  - `fix_decompiler_strings.py`：以字节码字符串常量为基准修 uncompyle6 的污染，
    默认只报告，`--write` 才落盘，退出码可进 CI；
  - `gen_diffs.py`：重生成两份对照 diff，UTF-8 落盘，`--check` 只比对。
- **`tests/test_tools.py`**（18 例）：用仓库内的原始 exe 校验归档头
  （基址 `0x47E00`、`pkgLen = cookie 尾 − base`）、TOC 分布（1008 条）、
  入口脚本元数据、PYZ 的 pyc magic，以及两份 diff 必须是 UTF-8 文本。

### 修复

- **清掉「确定未定义」的名字，并让回调异常不再静默**：
  - `get_element` 用了不存在的 `element_mapping`（真实字典叫 `element_map`）；
  - `copy_shichen_info_to_clipboard` 引用 `label_current_shichen_info` 与 `tree`，两个名字全文件都没有定义，
    且该函数没有任何按钮/事件/调用绑定 → 删除；
  - 旧的一份 `update_combobox` 用了不存在的 `selected_option_guaxiang`，而它在 1.4k 行后被同名函数
    覆盖、`trace` 绑定发生在覆盖之后 → 属于死代码，删除；
  - 新增 `root.report_callback_exception` 钩子：Tk 默认只把回调异常打到 stderr，打包成窗口程序后
    stderr 不可见（正是「点了一下没反应」的根源），现改为写 `运行错误.log` 并弹窗提示。
- **新增 `tools/check_unbound.py`**：流敏感的「确定赋值」检查器。
  `--undefined` 只报「任何可见作用域都没绑定过」的名字（必然 NameError），当前为 0 处；
  默认模式会报「只在某个分支里赋值、上下文却无条件读取」的候选（保守分析，含少量误报）。
- **「导出信息」点了没反应**：三处同源缺陷（都是「变量只在某个 if 分支里赋值」）：
  - `search_guaxing_info` 里**应爻五行的取值被嵌在 `position_index == 1` 的 else 里**，
    世爻不在初爻时 `wuhang_yingyao` 从未赋值 → `UnboundLocalError`，整个导出中断；
  - `search_guaxing_info2` 里**动爻解说链被塞进 `else`**（只有初爻才执行），
    动爻在 2~6 爻时 `text_fadongyao_description` 未定义；
  - `info_save` 的「主卦为空就先起卦」只在 if 分支里算，拼装写在 else 里，起卦后不进入拼装。

  三处都按「渲染/取值无条件、分支只做选择」重排；世应改成 `{爻位: 标签}` 映射后各取各的；
  动爻解说加空串兜底；导出改为写绝对路径，并在「未勾选完成打开」或自动打开失败时用
  `messagebox` 告知文件位置（以前成功后完全没有可见反馈）。
- **五行结果默认值**：`wuhang_result_*1/2` 原先只在「非未知关系」时赋值、后面无条件使用，
  现改为带默认值的成对赋值（当前 `element_map` 修好后走不到未知关系，属于预防）。
- **「以数或字起卦」在体卦为下卦时静默失效**（输入「祐」提示「输入内容不是有效数字」）：
  `calculate_hexagram_shu_zi` 把整段渲染塞进了 `if hexagram_yao0 == "上卦":`，
  而 `else:` 只写 `body_element_* = lower_element_*` —— 这些 `upper_/lower_element_*`
  仅在 if 分支里算过，于是动爻落在 4~6 爻（体卦在下卦）时抛 `UnboundLocalError`，
  被 tkinter 回调吞掉，界面停在上一条提示。
  叠加第二处：`if len(numbers) >= 4 / == 3 / else` 的 `else` 对「1~2 个数字」的输入
  （单字就是这一类）无条件写「输入内容不是有效数字」且不 return，所以单字起卦必现该提示。
  现按 `update_hexagram_label` 的正确结构重排：体/用标记改成两个独立 if、渲染块无条件执行、
  末尾 if/else 只负责选体用；并给空输入补了「请输入数字或汉字」。
  验证：祐 → 数字 9 → 主卦 乾为天、变卦 泽天夬（此前必崩）。
- 解包器把 PYZ 里的「包」和「仅大小写不同的模块」写到同一路径，Windows 下互相覆盖：
  `lunar_python.EightChar`（4349 字节模块）曾被 198 字节的 `eightchar` 包 `__init__` 覆盖。
  现按 `ispkg` 落成 `<pkg>/__init__.pyc`，419 个条目（364 模块 + 55 包）全部保留；
  若仍有冲突则加 `__caseN` 后缀并打印告警。

### 测试

- `tests/test_source_sanity.py` 增加 `StrokeQueryBranchTest`：用 AST 检查
  「else 分支不得读取只在 if 里赋值的变量」「渲染块不得嵌在体用分支里」，
  对修复前的快照会准确报出 10 个未定义变量。
- 新增 `tools/smoke_qigua.py`：界面级冒烟，把 `calculate_hexagram_start` 直接调起来跑
 12 组输入（单字/多字/空格分隔/三位/四位/空/非法字符），异常与漏出卦都算失败。
- 新增 `tools/smoke_export.py`：导出 + 动爻解说 + 世应五行的冒烟，覆盖 6 个动爻位、
  两种导出模式（自动打开 / 仅提示），导出写系统临时目录，跑完清理。

## v1.0.0 — 2026-12-04

### 新增

- **源码还原**：解包 PyInstaller onefile（Python 3.6）CArchive，取入口脚本 `梅花易数2改.pyc`，
  经 `uncompyle6 3.9.3` 还原为 4548 行 `recovered/meihuayishu.py`。
- **汉典（zdic.net）笔画适配层** `recovered/zdic_api.py`：
  - 新版 `meta-badge["总笔画"] → meta-value` 结构解析，旧版 `td.z_bs2` 结构回退，
    再加一层文本相邻节点兜底；
  - 浏览器 UA / `Accept-Language`、8s 超时、2 次退避重试、Session 复用；
  - 按响应头解码，缺 charset 时用 `apparent_encoding`；
  - `stroke_cache.json` 磁盘缓存（程序同目录，不可写退临时目录）；
  - 接口基址集中于 `ZDIC_BASE`，支持同名环境变量覆盖。
- **测试**：`tests/` 下 33 个用例，覆盖结构解析、URL 编码、错误文案、重试策略、
  缓存落盘与损坏容错，以及源码骨架的静态回归；联网验收用 `ZDIC_LIVE=1` 显式开启。
- **工程化**：`recovered/build.ps1` 一键重打包、`recovered/requirements.txt`、
  `.gitignore`、本文件。

### 修复

- **汉典接口失效**：原 `get_strokes()` 依赖改版前的 `td.z_bs2` XPath，实测命中 0 节点，
  「以数或字起卦」恒失败。改版后笔画位于 `meta-row` 的 `meta-badge` + `meta-value`，
  现按新结构解析并保留旧结构回退。
- **反编译产物污染（589 处）**：`uncompyle6` 给部分字符串常量多包了一层双引号、
  并把换行写成字面 `\n`。导致：
  - `element_map` 值变成 `'"金"'` → 五行关系恒为「未知关系」→ `UnboundLocalError`；
  - `element_color_map` 值变成 `'"#FFB600"'` → `TclError: unknown color name`；
  - 卦辞换行显示成 `\n` 字样。

  以 3.6 字节码常量集合为基准逐条校正，只替换「去引号 + 反转义后能命中字节码」的字面量。

### 已知问题

- `https://wannianli.chazhi.net/` TLS 链不完整，`fetch_chazhi()` 会抛
  `SSLCertVerificationError`，「查询」按钮的黄历部分不可用；
  `huangli999.com` 一侧正常（HTTP 200）。暂未改动。
- 重新打包产物由 Python 3.12 + PyInstaller 6.22.3 生成（19.8MB），
  与原包（3.6 + PyInstaller 3.x，13MB）结构和体积不同，行为一致。

### 验证

- 汉典单测（离线 33 例，联网 1 例）全通过。
- 界面路径：「以数或字起卦」输入「木火」→ 数位 44、主卦 震为雷、互卦 水山蹇、
  变卦 雷泽归妹、错卦 巽为风、综卦 艮为山，五行标注与配色正常。
- 打包成品 `dist/梅花易数.exe` 冷启动正常出窗，年月日时起卦与以数或字起卦均正常。
