#!/usr/bin/env python3
"""Stdlib-only static AST checks for sOSINT."""
from __future__ import annotations

import ast
import os
import re
import sys

LOCAL_MODULES = frozenset({"feeds", "layout", "watchboard", "tools", "tests"})
ALLOWED_MODULES = sys.stdlib_module_names | LOCAL_MODULES
RUNTIME_FILES = frozenset({"feeds.py", "layout.py", "watchboard.py"})

FORBIDDEN_TLS_NAMES = frozenset({"_create_unverified_context", "CERT_NONE"})
FORBIDDEN_CURSES_ATTRS = frozenset({"A_BLINK", "A_BOLD", "A_REVERSE", "A_STANDOUT"})
FORBIDDEN_SUBPROCESS_ATTRS = frozenset({"run", "Popen", "call", "check_call", "check_output"})
FORBIDDEN_OS_EXEC_ATTRS = frozenset({"system", "popen"})
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+")


def _is_exception_ref(node: ast.expr) -> bool:
    if isinstance(node, ast.Name) and node.id in ("Exception", "BaseException"):
        return True
    if isinstance(node, ast.Tuple):
        return any(_is_exception_ref(elt) for elt in node.elts)
    return False


class _Checker(ast.NodeVisitor):
    def __init__(self, filename: str, *, runtime: bool) -> None:
        self.filename = filename
        self.base = os.path.basename(filename)
        self.runtime = runtime
        self.violations: list[str] = []
        self._fn_stack: list[str] = []
        self._subprocess_aliases: set[str] = set()
        self._os_aliases: set[str] = set()
        self._time_aliases: set[str] = set()
        self._forbidden_subprocess_names: set[str] = set()
        self._urlopen_names: set[str] = set()
        self._sleep_names: set[str] = set()

    def _add(self, lineno: int, rule: str, msg: str) -> None:
        self.violations.append(f"{self.filename}:{lineno}: [{rule}] {msg}")

    def _in_fn(self, target_file: str, fn_name: str) -> bool:
        return self.base == target_file and fn_name in self._fn_stack

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            top = alias.name.split(".", 1)[0]
            if top not in ALLOWED_MODULES:
                self._add(node.lineno, "stdlib-only", f"non-stdlib import '{alias.name}'")
            local_name = alias.asname or top
            if alias.name == "subprocess":
                self._subprocess_aliases.add(local_name)
            elif alias.name == "os":
                self._os_aliases.add(local_name)
            elif alias.name == "time":
                self._time_aliases.add(local_name)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.level > 0:
            return
        module = node.module or ""
        top = module.split(".", 1)[0]
        if top not in ALLOWED_MODULES:
            self._add(node.lineno, "stdlib-only", f"non-stdlib import from '{module}'")
        for alias in node.names:
            local_name = alias.asname or alias.name
            if module == "subprocess" and alias.name in FORBIDDEN_SUBPROCESS_ATTRS:
                self._forbidden_subprocess_names.add(local_name)
            elif module == "os" and alias.name in FORBIDDEN_OS_EXEC_ATTRS:
                self._forbidden_subprocess_names.add(local_name)
            elif module == "urllib.request" and alias.name == "urlopen":
                self._urlopen_names.add(local_name)
            elif module == "time" and alias.name == "sleep":
                self._sleep_names.add(local_name)

    def visit_Name(self, node: ast.Name) -> None:
        if node.id in FORBIDDEN_TLS_NAMES:
            self._add(node.lineno, "no-tls-bypass", f"forbidden TLS setting '{node.id}'")
        if self.runtime and node.id in FORBIDDEN_CURSES_ATTRS:
            self._add(node.lineno, "no-bright-curses", f"forbidden curses attribute '{node.id}'")
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if node.attr in FORBIDDEN_TLS_NAMES:
            self._add(node.lineno, "no-tls-bypass", f"forbidden TLS setting '{node.attr}'")
        if self.runtime and node.attr in FORBIDDEN_CURSES_ATTRS:
            self._add(node.lineno, "no-bright-curses", f"forbidden curses attribute '{node.attr}'")
        self.generic_visit(node)

    def _visit_func(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        if self.runtime:
            args = node.args
            positional = list(args.posonlyargs) + list(args.args)
            defaults = [None] * (len(positional) - len(args.defaults)) + list(args.defaults)
            for arg, default in zip(positional, defaults):
                self._check_version_default(arg, default)
            for arg, default in zip(args.kwonlyargs, args.kw_defaults):
                self._check_version_default(arg, default)
        self._fn_stack.append(node.name)
        self.generic_visit(node)
        self._fn_stack.pop()

    def _check_version_default(self, arg: ast.arg, default: ast.expr | None) -> None:
        if (
            arg.arg == "version"
            and isinstance(default, ast.Constant)
            and isinstance(default.value, str)
            and SEMVER_RE.match(default.value)
        ):
            self._add(
                default.lineno,
                "no-hardcoded-version",
                f"hardcoded version default {default.value!r}; use VERSION",
            )

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_func(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_func(node)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if self.runtime and not self._in_fn("watchboard.py", "_spawn_job"):
            if node.type is None:
                self._add(node.lineno, "no-broad-except", "bare except clause is forbidden")
            elif _is_exception_ref(node.type):
                self._add(
                    node.lineno,
                    "no-broad-except",
                    "broad 'except Exception' is forbidden outside watchboard._spawn_job",
                )
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        if self.runtime:
            func = node.func
            # Subprocess allowlist
            if not (
                self._in_fn("feeds.py", "_run_readonly")
                or self._in_fn("watchboard.py", "_run_macos_fullscreen_script")
            ):
                if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
                    if func.value.id in self._subprocess_aliases and func.attr in FORBIDDEN_SUBPROCESS_ATTRS:
                        self._add(
                            node.lineno,
                            "subprocess-allowlist",
                            f"{func.value.id}.{func.attr} forbidden outside feeds._run_readonly",
                        )
                    elif func.value.id in self._os_aliases and func.attr in FORBIDDEN_OS_EXEC_ATTRS:
                        self._add(
                            node.lineno,
                            "subprocess-allowlist",
                            f"{func.value.id}.{func.attr} forbidden outside feeds._run_readonly",
                        )
                elif isinstance(func, ast.Name) and func.id in self._forbidden_subprocess_names:
                    self._add(
                        node.lineno,
                        "subprocess-allowlist",
                        f"'{func.id}' forbidden outside feeds._run_readonly",
                    )

            # Single HTTP boundary
            if not self._in_fn("feeds.py", "fetch_json"):
                if isinstance(func, ast.Name) and (func.id == "urlopen" or func.id in self._urlopen_names):
                    self._add(
                        node.lineno,
                        "single-http-boundary",
                        "urlopen forbidden outside feeds.fetch_json",
                    )
                elif isinstance(func, ast.Attribute) and func.attr == "urlopen":
                    self._add(
                        node.lineno,
                        "single-http-boundary",
                        "urlopen forbidden outside feeds.fetch_json",
                    )

            # No time.sleep
            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
                if func.value.id in self._time_aliases and func.attr == "sleep":
                    self._add(node.lineno, "no-sleep", f"{func.value.id}.sleep is forbidden in runtime code")
            elif isinstance(func, ast.Name) and func.id in self._sleep_names:
                self._add(node.lineno, "no-sleep", f"'{func.id}' (from time) is forbidden in runtime code")

        self.generic_visit(node)


def check_source(source: str, filename: str, *, runtime: bool) -> list[str]:
    try:
        tree = ast.parse(source, filename=filename)
    except SyntaxError as exc:
        return [f"{filename}:{exc.lineno}: [syntax] {exc.msg}"]
    checker = _Checker(filename, runtime=runtime)
    checker.visit(tree)
    return checker.violations


def _iter_repo_files(root: str) -> list[tuple[str, bool]]:
    targets: list[tuple[str, bool]] = []
    for name in ("feeds.py", "layout.py", "watchboard.py"):
        path = os.path.join(root, name)
        if os.path.isfile(path):
            targets.append((path, True))
    bump = os.path.join(root, "bump-version")
    if os.path.isfile(bump):
        targets.append((bump, False))
    for subdir in ("tools", "tests"):
        folder = os.path.join(root, subdir)
        if not os.path.isdir(folder):
            continue
        for entry in sorted(os.listdir(folder)):
            if entry.endswith(".py"):
                targets.append((os.path.join(folder, entry), False))
    return targets


def check_repo(root: str) -> list[str]:
    violations: list[str] = []
    for path, runtime in _iter_repo_files(root):
        rel = os.path.relpath(path, root)
        with open(path, encoding="utf-8") as handle:
            source = handle.read()
        violations.extend(check_source(source, rel, runtime=runtime))
    return violations


def main() -> int:
    root = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    violations = check_repo(root)
    if violations:
        for item in violations:
            print(item, file=sys.stderr)
        print(f"Found {len(violations)} static check violation(s).", file=sys.stderr)
        return 1
    print("0 static check violations.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
