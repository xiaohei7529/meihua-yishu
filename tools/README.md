# tools —— 反编译还原流水线

三个脚本把「从 exe 回到可维护源码」这件事做成可重放的动作；另有一个界面级冒烟脚本。
默认都在仓库根目录执行。

```
tools/
  unpack_pyinstaller.py      解包 PyInstaller onefile（CArchive + PYZ）
  fix_decompiler_strings.py  修 uncompyle6 的字符串污染（以字节码常量为基准）
  gen_diffs.py               重新生成两份对照 diff（UTF-8 落盘）
  check_unbound.py           流敏感「确定赋值」检查：找未绑定就读的名字
  smoke_qigua.py             界面级冒烟：直接驱动「以数或字起卦」跑一批输入
  smoke_export.py            界面级冒烟：导出信息 + 动爻解说 + 世应五行
```

## 依赖

```powershell
python -m pip install xdis uncompyle6
```

`unpack_pyinstaller.py` 只用标准库；后两个里只有 `fix_decompiler_strings.py` 需要 `xdis`
（读 3.6 的 pyc）；`uncompyle6` 是第 2 步的反编译器本身。

## 四步流水线

### 1. 解包

```powershell
python tools/unpack_pyinstaller.py 梅花易数.exe -o _work/extracted
```

输出：

```
_work/extracted/
  scripts/   入口脚本与 pyimod* 引导脚本（已补 pyc 头）
  files/     dll / pyd / 数据文件
  pyz/       内嵌 PYZ 展开（包写成 <pkg>/__init__.pyc）
  toc.tsv    完整 TOC（typecode、偏移、压缩前后长度）——复现与审计用
```

`--print-only` 只打印归档头与 TOC，不落盘。

经验值（本仓库的 exe）：归档基址 `0x47E00`、TOC `off=12753331 len=50304`、
Python 3.6、1008 条目（`b=64 m=5 s=6 x=932 z=1`）、入口脚本 `scripts/梅花易数2改.pyc`（449482 字节）。

两个容易踩的点：

* **TOC 在 cookie 之前**，条目 offset 相对归档起点（= cookie 尾 − pkgLen）；
* PYZ 里存在仅大小写不同的模块（`lunar_python.EightChar` 与 `lunar_python.eightchar`），
  Windows 不区分大小写会互相覆盖。脚本把包写成 `<pkg>/__init__.pyc`，并在仍有冲突时
  给后到者加 `__caseN` 后缀并打印出来。

### 2. 反编译

```powershell
uncompyle6 -o _work/decomp "_work/extracted/scripts/梅花易数2改.pyc"
```

产出 `_work/decomp/梅花易数2改.py`（本仓库为 4548 行）。

### 3. 修字符串污染

```powershell
# 先看报告（默认不写文件）
python tools/fix_decompiler_strings.py --pyc "_work/extracted/scripts/梅花易数2改.pyc" `
    --source _work/decomp/梅花易数2改.py

# 确认后写入
python tools/fix_decompiler_strings.py --pyc ... --source ... --write
```

判定逻辑：用 `xdis` 收集字节码里真实存在的字符串常量作为基准，只把「去掉外层双引号 +
反转义后能命中基准」的字面量替换回真值；其余（`Record 1`、地支单字等字典 key）不动。

退出码可直接用于 CI：`0` 无污染、`1` 存在可修复污染、`2` 输入不可用。
本仓库最终源码跑出来是 `可修复污染 0 / 其余未匹配 76`（那 76 个是字典 key，与字节码一致）。

### 4. 重生成对照 diff

```powershell
python tools/gen_diffs.py          # 写入 recovered/*.diff
python tools/gen_diffs.py --check  # 只比较，有差异退出码 1
```

为什么要用脚本而不是 `git diff > x.diff`：Windows PowerShell 5.1 的重定向默认写 **UTF-16LE**，
git 会把结果判成二进制。脚本用 `subprocess` 抓 stdout 字节、以 UTF-8 落盘，并关掉
`core.quotepath` 让中文路径可读。

## 验证这几位还能用

```powershell
python -m unittest discover -s tests -v      # test_tools.py 会用仓库里的 exe 跑一遍
python tools/gen_diffs.py --check            # 生成结果应与已提交的 diff 逐字节一致
python tools/check_unbound.py --undefined    # 确定 NameError，应为 0
python tools/smoke_qigua.py                  # 起卦冒烟（需要桌面会话）
python tools/smoke_export.py                 # 导出/动爻/世应冒烟（需要桌面会话）
```

`tests/test_tools.py` 固定了本 exe 的归档头、条目分布、入口脚本元数据，以及两份 diff
必须是「无 BOM 的 UTF-8 文本」——最后这条挡的是上面那个 UTF-16 回归。

## 界面级冒烟 `smoke_qigua.py`

起卦逻辑写在 tkinter 回调里，单元测试碰不到；而回调抛异常会被 Tk 吞掉，界面上只表现为
「点了没反应」。这个脚本把 `calculate_hexagram_start` 直接调起来跑 12 组输入
（单字、多字、空格分隔、三位、四位、空、非法字符），任一抛异常或算不出主卦即非零退出。

```powershell
python tools/smoke_qigua.py
python tools/smoke_qigua.py --screenshot _work/qigua.png   # 顺手截最后一张界面
```

它需要真实桌面（会创建 Tk 窗口），所以不进 `unittest`；`--screenshot` 依赖 Pillow。

## 静态检查 `check_unbound.py`

这份代码最顽固的 bug 形状：变量只在 if 的某一支（或某个 else / 某个 try）里赋值，后面无条件读取。
运行时 `UnboundLocalError` 发生在 tkinter 回调里，被 Tk 吞掉 → 界面「点了没反应」。
已经踩过五次（世应五行、动爻解说、体用渲染、导出拼装、死代码里的未定义名）。

脚本做的是流敏感「确定赋值」分析：沿语句维护「此刻确定已绑定」的集合，
`If` 汇合取两支交集、`For/While` 循环后回退、`Try` 取 try 正常结束与各 handler 结束的交集。

```powershell
python tools/check_unbound.py --undefined   # 只报「任何作用域都没绑定过」→ 必然 NameError，应为 0
python tools/check_unbound.py               # 报「可能未绑定」候选，保守分析，含少量误报
```

`--undefined` 已经是 `tests/test_source_sanity.py` 里的断言（必须为 0）；默认模式当前还有一批
历史候选（多为「条件赋值 + 前置分支保证」或循环变量），没有逐条改，但有了
`root.report_callback_exception` 兜底后，真触发时会弹窗 + 写 `运行错误.log`，不再是静默失败。

## 界面级冒烟 `smoke_export.py`

「导出信息」这条链路牵出过三个同源缺陷（变量只在某个 `if` 分支里赋值）：
世应五行里的 `wuhang_yingyao`、动爻解说里的 `text_fadongyao_description`、
以及 `info_save` 的「先起卦」分支不进入后续拼装。这个脚本把三条都盯住：

* 动爻 1~6 各取一个输入，要求 `text_guaxiang` 有解说文本；
* 导出两种模式各跑一次：勾选「完成打开」→ 应交给系统打开；未勾选 → 应弹提示给出路径；
* 导出的文件必须存在、内容 >1000 字且含「六爻信息」段。

导出写到系统临时目录，跑完自动清理；`messagebox` 与 `os.startfile` 被替换成记录器，不会真的弹窗或开记事本。

## 行尾说明

`uncompyle6` 在 Windows 上产出的 `meihuayishu.py` 是 **CRLF**，仓库里保持原样不动：
它是「反编译原样」这一侧的参照物，改行尾会让 `反编译修复总览.diff` 变成整文件全红，
证据价值就没了。因此两份 diff 的内容行里带 `\r` 属正常，`git` 自己生成的
文件头与 hunk 头仍是 LF；`tests/test_tools.py` 只断言「不是 UTF-16 / 无 NUL / 首行非 CRLF」。
