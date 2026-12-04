# -*- coding: utf-8 -*-
"""确定赋值检查：找出「可能未赋值就被读取」的局部变量 / 模块级全局变量。

为什么需要
----------
这份代码里同一个错误反复出现：某个变量只在 if 的某一支（或某个 else、某个 try）里赋值，
后续却无条件读取。运行时抛 UnboundLocalError，而它发生在 tkinter 回调里，会被 Tk 吞掉，
界面上只表现为「点了一下没反应」。已经踩过四次：世应五行、动爻解说、体用渲染、导出拼装。

算法（保守但可判定的流敏感分析）
--------------------------------
沿语句顺序维护一个「此刻确定已绑定」的名字集合：

* If：两支各自分析；汇合后取交集（分支里赋值、另一支没有 → 不算绑定）；
* For/While：循环体可能一次都不执行，循环后集合回到进入前的状态；
* Try：`else` 只在无异常时执行；汇合后取「try 正常结束」与「每个 except 结束」的交集；
  `finally` 之后再分析；
* With：`as` 名字视为绑定，主体分析后保留；
* 读取（Load）时若名字不在集合里，且不是参数 / 全局声明 / 内置函数 → 记一条。

已知的近似：动态 `globals().get(...)`、`exec`、getattr 反射不做推断，可能漏报；
极少数「循环 + break 保证至少执行一次」会误报。误报用 ALLOWLIST 显式登记。
"""

import ast
import io
import sys

BUILTINS = set(dir(__builtins__)) if isinstance(__builtins__, dict) is False else set(__builtins__)
BUILTINS |= {
    "True",
    "False",
    "None",
}

# 已知会误报的位置：{作用域名: {变量名}}
ALLOWLIST = {}


class Checker:
    def __init__(self, source):
        self.source = source
        self.findings = []

    # ---------------------------------------------------------------- helpers
    def report(self, scope, name, lineno):
        if name in ALLOWLIST.get(scope, set()):
            return
        if name in self.outer:
            return
        self.findings.append((scope, name, lineno))

    @staticmethod
    def all_stores(nodes):
        """收集一个作用域里「任何位置」赋值过的名字（用于闭包/全局解析）。"""
        found = set()
        stack = list(nodes)
        while stack:
            node = stack.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                found.add(node.name)  # 定义本身绑定名字，但不进入其内部
                continue
            if isinstance(node, ast.Lambda):
                continue
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                found.add(node.id)
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    found.add(alias.asname or alias.name.split(".")[0])
                continue
            stack.extend(ast.iter_child_nodes(node))
        return found

    def bind_target(self, node, bound):
        """把赋值目标里的名字加入 bound。"""
        if isinstance(node, ast.Name):
            bound.add(node.id)
        elif isinstance(node, (ast.Tuple, ast.List)):
            for elt in node.elts:
                self.bind_target(elt, bound)
        elif isinstance(node, ast.Starred):
            self.bind_target(node.value, bound)
        # 属性/下标赋值不影响名字集合

    def check_load(self, node, bound, scope):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            if node.id not in bound and node.id not in BUILTINS and node.id not in self.params.get(scope, set()):
                self.report(scope, node.id, node.lineno)

    def scan_loads(self, node, bound, scope):
        """检查一个表达式/语句里读取到的名字（不进入嵌套函数/类/推导式）。"""
        for sub in ast.walk(node):
            if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                continue
            if isinstance(sub, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
                continue
            if isinstance(sub, ast.Name):
                self.check_load(sub, bound, scope)

    # ------------------------------------------------------------------ stmts
    def check_block(self, stmts, bound, scope):
        for stmt in stmts:
            bound = self.check_stmt(stmt, bound, scope)
        return bound

    def check_stmt(self, stmt, bound, scope):
        if isinstance(stmt, ast.Assign):
            self.scan_loads(stmt.value, bound, scope)
            for target in stmt.targets:
                self.bind_target(target, bound)
        elif isinstance(stmt, ast.AnnAssign):
            if stmt.value is not None:
                self.scan_loads(stmt.value, bound, scope)
                self.bind_target(stmt.target, bound)
        elif isinstance(stmt, ast.AugAssign):
            self.scan_loads(stmt.value, bound, scope)
            self.scan_loads(stmt.target, bound, scope)
            self.bind_target(stmt.target, bound)
        elif isinstance(stmt, ast.Expr):
            self.scan_loads(stmt.value, bound, scope)
        elif isinstance(stmt, ast.Return):
            if stmt.value is not None:
                self.scan_loads(stmt.value, bound, scope)
        elif isinstance(stmt, ast.Raise):
            if stmt.exc is not None:
                self.scan_loads(stmt.exc, bound, scope)
        elif isinstance(stmt, ast.Assert):
            self.scan_loads(stmt.test, bound, scope)
            if stmt.msg is not None:
                self.scan_loads(stmt.msg, bound, scope)
        elif isinstance(stmt, ast.Delete):
            for target in stmt.targets:
                self.scan_loads(target, bound, scope)
        elif isinstance(stmt, ast.If):
            self.scan_loads(stmt.test, bound, scope)
            bound_then = self.check_block(stmt.body, set(bound), scope)
            bound_else = self.check_block(stmt.orelse, set(bound), scope) if stmt.orelse else set(bound)
            bound = bound_then & bound_else
        elif isinstance(stmt, ast.For):
            self.scan_loads(stmt.iter, bound, scope)
            inner = set(bound)
            self.bind_target(stmt.target, inner)
            self.check_block(stmt.body, inner, scope)
            self.check_block(stmt.orelse, set(bound), scope)
            bound = set(bound)  # 循环体可能一次都不执行
        elif isinstance(stmt, ast.While):
            self.scan_loads(stmt.test, bound, scope)
            self.check_block(stmt.body, set(bound), scope)
            self.check_block(stmt.orelse, set(bound), scope)
        elif isinstance(stmt, ast.Try):
            self.check_block(stmt.body, set(bound), scope)
            bound_try = self.check_block(stmt.body, set(bound), scope)
            handler_bounds = []
            for handler in stmt.handlers:
                hb = set(bound)
                if handler.name:
                    hb.add(handler.name)
                if handler.type is not None:
                    self.scan_loads(handler.type, hb, scope)
                handler_bounds.append(self.check_block(handler.body, hb, scope))
            if stmt.orelse:
                after = self.check_block(stmt.orelse, bound_try, scope)
            else:
                after = bound_try
            for hb in handler_bounds:
                after = after & hb
            bound = self.check_block(stmt.finalbody, after, scope) if stmt.finalbody else after
        elif isinstance(stmt, ast.With):
            for item in stmt.items:
                self.scan_loads(item.context_expr, bound, scope)
                if item.optional_vars is not None:
                    self.bind_target(item.optional_vars, bound)
            bound = self.check_block(stmt.body, bound, scope)
        elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            # 装饰器/默认值在定义时求值
            for dec in stmt.decorator_list:
                self.scan_loads(dec, bound, scope)
            self.scan_function(stmt, self.outer)
            bound.add(stmt.name)
        elif isinstance(stmt, ast.ClassDef):
            for dec in stmt.decorator_list:
                self.scan_loads(dec, bound, scope)
            for base in stmt.bases:
                self.scan_loads(base, bound, scope)
            bound.add(stmt.name)
        elif isinstance(stmt, (ast.Import, ast.ImportFrom)):
            for alias in stmt.names:
                name = alias.asname or alias.name.split(".")[0]
                bound.add(name)
        elif isinstance(stmt, ast.Global) or isinstance(stmt, ast.Nonlocal):
            # 这些名字的赋值落在别的命名空间，本作用域内按「已声明」处理
            for name in stmt.names:
                bound.add(name)
        else:
            self.scan_loads(stmt, bound, scope)
        return bound

    def scan_function(self, func, outer):
        saved_outer = self.outer
        saved_params = self.params
        params = {a.arg for a in list(func.args.posonlyargs) + list(func.args.args) + list(func.args.kwonlyargs)}
        if func.args.vararg:
            params.add(func.args.vararg.arg)
        if func.args.kwarg:
            params.add(func.args.kwarg.arg)
        # 本作用域的定义：参数 + 外层可解析的名字（全局/闭包）
        self.outer = set(outer) | self.all_stores([func]) | params
        self.params[func.name] = params
        self.check_block(func.body, set(params), func.name)
        self.outer = saved_outer
        self.params = saved_params

    def run(self, tree):
        self.params = {}
        module_names = self.all_stores(tree.body)
        self.outer = set(module_names)
        self.check_block(tree.body, set(), "<module>")
        return self.findings


def analyze(path):
    text = io.open(path, encoding="utf-8").read()
    tree = ast.parse(text)
    checker = Checker(text)
    findings = checker.run(tree)
    return sorted(findings, key=lambda f: (f[2], f[0], f[1]))


def undefined_names(path):
    """只报「在任何可见作用域里都没绑定过」的名字 —— 这类是确定的 NameError。"""
    text = io.open(path, encoding="utf-8").read()
    tree = ast.parse(text)
    problems = []

    def loads_in(body):
        for stmt in body:
            stack = [stmt]
            while stack:
                node = stack.pop()
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                    continue
                if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                    yield node
                stack.extend(ast.iter_child_nodes(node))

    def walk(body, visible, scope):
        local = Checker.all_stores(body)
        here = set(visible) | local
        for node in loads_in(body):
            if node.id in here or node.id in BUILTINS:
                continue
            problems.append((scope, node.id, node.lineno))
        for stmt in body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                params = {
                    a.arg
                    for a in list(stmt.args.posonlyargs) + list(stmt.args.args) + list(stmt.args.kwonlyargs)
                }
                if stmt.args.vararg:
                    params.add(stmt.args.vararg.arg)
                if stmt.args.kwarg:
                    params.add(stmt.args.kwarg.arg)
                walk(stmt.body, here | params, stmt.name)
            elif isinstance(stmt, ast.ClassDef):
                walk(stmt.body, here, stmt.name)

    walk(tree.body, set(), "<module>")
    return sorted(set(problems), key=lambda p: (p[2], p[0], p[1]))


def main(argv=None):
    args = argv if argv is not None else sys.argv[1:]
    undefined_only = "--undefined" in args
    args = [a for a in args if not a.startswith("--")]
    path = args[0] if args else r"D:\pro\meihua-yishu\recovered\meihuayishu.py"

    if undefined_only:
        problems = undefined_names(path)
        print("从未绑定就被读取（确定 NameError）：%d 处\n" % len(problems))
        for scope, name, lineno in problems:
            print("  %4d  %-30s %s" % (lineno, scope, name))
        return 1 if problems else 0

    findings = analyze(path)
    print("可能未绑定的读取：%d 处\n" % len(findings))
    for scope, name, lineno in findings:
        print("  %4d  %-30s %s" % (lineno, scope, name))
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
