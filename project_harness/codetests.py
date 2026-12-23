# -*- coding: utf-8 -*-
"""项目目录里已有的单元测试：静态解析 + 真跑一遍。

  scan(root)             静态解析：哪些源文件有单测、每条叫什么、在哪个文件第几行
  run(root, test_files)  真跑：pytest 走 --junitxml、PHPUnit 走 --log-junit，
                         两边都吐 JUnit XML，用同一套解析

只认约定内的写法（pytest 的 `test_*` 函数、`Test*` 类里的 `test_*` 方法；PHPUnit 的
`*Test.php` + `function test*`），动态生成的用例、自定义 runner 一律当没有——宁可少列，
也不要列出不存在的测试。
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

PYTHON = "python"
PHP = "php"
LANG_LABELS = {PYTHON: "Python", PHP: "PHP"}

# 扫目录时跳过的：依赖、构建产物、缓存
SKIP_DIRS = {
    ".git", ".hg", ".svn", ".idea", ".vscode", "node_modules", "__pycache__",
    ".venv", "venv", "env", "vendor", "dist", "build", ".tox", ".nox",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", ".eggs", "site-packages",
}
# tempfile.mkdtemp() 的默认名字：tmp + 8 个随机字符。跑测试常会在仓库里留下几个，
# 它们不是代码，扫进去只会多出几个「有单元测试的文件」
_TEMP_DIR = re.compile(r"^tmp[0-9A-Za-z_]{6,10}$")
MAX_FILES = 4000          # 扫这么多文件就停（防止指到盘根）
MAX_DEPTH = 8
MAX_BYTES = 512 * 1024    # 单个文件读这么多就够解析了
MAX_TESTS = 4000
MAX_CASES = 2000
DEFAULT_TIMEOUT = 180
OUTPUT_TAIL = 4000

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class CodeTestError(Exception):
    """可以直接展示给用户的错误（路径不对、没有测试可跑……）。"""


@dataclass
class Runner:
    """探测到的运行器。命令行是前缀，后面再拼目标。"""

    pytest: Optional[List[str]] = None
    phpunit: Optional[List[str]] = None
    python: str = ""
    php: str = ""

    @property
    def any(self) -> bool:
        return bool(self.pytest or self.phpunit)


# ── 扫描 ──────────────────────────────────────────────────


def _walk(base: Path) -> Iterable[str]:
    """项目下的相对路径（posix），跳过依赖和缓存目录。"""
    base_depth = len(base.parts)
    seen = 0
    for current, dirs, files in os.walk(base):
        depth = len(Path(current).parts) - base_depth
        dirs[:] = sorted(
            name for name in dirs
            if name.lower() not in SKIP_DIRS and not name.startswith(".") and not _TEMP_DIR.match(name)
        )
        if depth >= MAX_DEPTH:
            dirs[:] = []
        for name in sorted(files):
            seen += 1
            if seen > MAX_FILES:
                return
            if name.startswith("."):
                continue
            yield (Path(current) / name).relative_to(base).as_posix()


def _lang_of(rel: str) -> str:
    low = rel.lower()
    if low.endswith(".py"):
        return PYTHON
    if low.endswith(".php"):
        return PHP
    return ""


def _is_test_file(rel: str, lang: str) -> bool:
    name = rel.rsplit("/", 1)[-1]
    if lang == PYTHON:
        return name.startswith("test_") or name.endswith("_test.py")
    return name.endswith("Test.php")


def _read(path: Path) -> str:
    try:
        if path.stat().st_size > MAX_BYTES:
            return ""
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


_PY_CLASS = re.compile(
    r"^(?P<indent>[ \t]*)class[ \t]+(?P<name>\w+)[ \t]*(?:\((?P<bases>[^)]*)\))?[ \t]*:"
)
_PY_TEST_DEF = re.compile(r"^(?P<indent>[ \t]*)def[ \t]+(?P<name>test\w*)[ \t]*\(")
_PHP_TEST_FN = re.compile(
    r"^[ \t]*(?:(?:public|protected|private|final|static|abstract)\s+)*function\s+"
    r"(?P<name>test\w*)\s*\(",
    re.IGNORECASE,
)


def parse_tests(path: Path, rel: str, lang: str) -> List[Dict[str, object]]:
    """从一个测试文件里抠出用例：名字、行号、是函数还是类方法。"""
    text = _read(path)
    if not text:
        return []
    found: List[Dict[str, object]] = []
    if lang == PYTHON:
        classes: List[Tuple[int, str]] = []   # (缩进, 类名)；不是 Test* 的类记空串，用来挡掉里面的方法
        for number, line in enumerate(text.splitlines(), 1):
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            match = _PY_CLASS.match(line)
            if match:
                indent = len(match.group("indent").expandtabs(4))
                while classes and classes[-1][0] >= indent:
                    classes.pop()
                name = match.group("name")
                bases = match.group("bases") or ""
                # pytest 认 Test*，unittest 里更常见的是 FooTest / FooTestCase，两种都算
                is_test_class = (
                    name.startswith("Test")
                    or name.endswith("Test")
                    or name.endswith("TestCase")
                    or "TestCase" in bases
                )
                classes.append((indent, name if is_test_class else ""))
                continue
            match = _PY_TEST_DEF.match(line)
            if not match:
                continue
            indent = len(match.group("indent").expandtabs(4))
            owner = ""
            if indent > 0:
                holders = [name for level, name in classes if level < indent and name]
                if not holders:
                    continue          # 普通类里的 test_* 方法，pytest 不会收集
                owner = holders[-1]
            found.append(
                {
                    "name": f"{owner}::{match.group('name')}" if owner else match.group("name"),
                    "file": rel,
                    "line": number,
                    "kind": "method" if owner else "function",
                }
            )
    else:
        for number, line in enumerate(text.splitlines(), 1):
            match = _PHP_TEST_FN.match(line)
            if match:
                found.append(
                    {"name": match.group("name"), "file": rel, "line": number, "kind": "method"}
                )
    return found


_PHP_USE = re.compile(r"^[ \t]*use[ \t]+([\w\\]+)(?:[ \t]+as[ \t]+\w+)?[ \t]*;")


def _php_uses(text: str) -> List[str]:
    return [match.group(1) for match in _PHP_USE.finditer(text)][:60]


def _map_test_file(rel: str, lang: str, text: str, sources: Sequence[str],
                   by_name: Dict[str, List[str]]) -> List[str]:
    """一个测试文件测的是哪几个源文件。

    只认命名约定：`test_storage.py` → `storage.py`、`FooTest.php` → `Foo.php`（按文件名找，
    所以 tests/ 和 src/ 分不分目录都行）。PHP 命名对不上时，再用 `use` 里的类名兜一次。
    不按 import 猜——那会把「引用过」当成「测过」，一眼看过去全是绿的，反而没用。
    """
    hits: List[str] = []

    def add(items: Iterable[str]) -> None:
        for item in items:
            if item not in hits:
                hits.append(item)

    name = rel.rsplit("/", 1)[-1]
    if lang == PYTHON:
        base = name[5:-3] if name.startswith("test_") else name[: -len("_test.py")]
        if base:
            add(by_name.get(f"{base}.py", ()))
    else:
        base = name[: -len("Test.php")]
        if base:
            add(by_name.get(f"{base}.php", ()))
        for used in _php_uses(text) if not hits else ():
            cls = used.rsplit("\\", 1)[-1]
            add(by_name.get(f"{cls}.php", ()))
            if "\\Tests\\" in f"\\{used}":
                # App\Tests\Foo\BarTest 对应 App\Foo\Bar：把 Tests 段去掉再按文件名找
                stripped = re.sub(r"\\Tests\\", "\\\\", "\\" + used).strip("\\")
                add(by_name.get(f"{stripped.rsplit(chr(92), 1)[-1]}.php", ()))
    return hits[:6]


def scan(root) -> Dict[str, object]:
    """扫一遍项目：源文件 ← 测试用例 的映射。不改任何东西，也不起进程。"""
    base = Path(root).expanduser()
    if not base.is_dir():
        raise CodeTestError("项目路径不存在或不是文件夹")

    sources: List[str] = []
    test_files: List[str] = []
    truncated = False
    for rel in _walk(base):
        lang = _lang_of(rel)
        if not lang:
            continue
        if _is_test_file(rel, lang):
            test_files.append(rel)
        else:
            sources.append(rel)
    truncated = len(sources) + len(test_files) >= MAX_FILES

    by_name: Dict[str, List[str]] = {}
    for rel in sources:
        by_name.setdefault(rel.rsplit("/", 1)[-1], []).append(rel)

    tests_by_source: Dict[str, List[Dict[str, object]]] = {}
    files_by_source: Dict[str, List[str]] = {}
    orphans: List[Dict[str, object]] = []
    total_tests = 0
    for rel in test_files:
        lang = _lang_of(rel)
        cases = parse_tests(base / rel, rel, lang)
        if not cases:
            continue
        total_tests += len(cases)
        targets = _map_test_file(rel, lang, _read(base / rel), sources, by_name)
        if not targets:
            orphans.append(
                {"path": rel, "lang": lang, "is_test_file": True, "tests": cases[:200],
                 "test_files": [rel]}
            )
            continue
        for target in targets:
            bucket = tests_by_source.setdefault(target, [])
            if len(bucket) < 200:
                bucket.extend(cases[: max(0, 200 - len(bucket))])
            files_by_source.setdefault(target, []).append(rel)

    files = [
        {
            "path": rel,
            "lang": _lang_of(rel),
            "lang_label": LANG_LABELS.get(_lang_of(rel), ""),
            "tests": tests_by_source[rel],
            "test_files": files_by_source[rel],
            "tested": True,
        }
        for rel in sources
        if rel in tests_by_source
    ]
    files.sort(key=lambda entry: entry["path"])
    untested = sorted(rel for rel in sources if rel not in tests_by_source)

    return {
        "root": str(base),
        "files": files,
        "untested": untested,
        "orphans": orphans,
        "truncated": truncated,
        "totals": {
            "sources": len(sources),
            "test_files": len(test_files),
            "tested": len(files),
            "tests": total_tests,
            "untested": len(untested),
            "orphans": len(orphans),
        },
    }


# ── 运行器探测 ─────────────────────────────────────────────

# 缓存键 = (项目根, 语言, 手填的命令)。手填的路径一改，键就变了，自然重新探测
_PROBED: Dict[Tuple[str, str, str], Optional[List[str]]] = {}


def _probe(cmd: Sequence[str], cwd: Optional[Path] = None, timeout: int = 20) -> bool:
    try:
        done = subprocess.run(
            list(cmd),
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            timeout=timeout,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def _python_exes(base: Optional[Path]) -> List[List[str]]:
    exes: List[List[str]] = []
    if base is not None:
        for rel in (
            ".venv/Scripts/python.exe",
            "venv/Scripts/python.exe",
            ".venv/bin/python",
            "venv/bin/python",
        ):
            candidate = base / rel
            if candidate.exists():
                exes.append([str(candidate)])
    for name in ("python", "python3"):
        found = shutil.which(name)
        if found and [found] not in exes:
            exes.append([found])
    launcher = shutil.which("py")
    if launcher:
        exes.append([launcher, "-3"])
    return exes


def _split_cmd(text: str) -> List[str]:
    """把设置页填的一行命令拆成参数：带空格的路径加引号，也允许后面跟参数（如 `py -3.12`）。"""
    parts = shlex.split(text or "", posix=False)
    return [part.strip().strip('"').strip("'") for part in parts if part.strip()]


def _phpunit_from(parts: List[str], php_exe: str) -> List[str]:
    """把一条 phpunit 路径/命令变成能直接起的命令：.bat 走 cmd，.phar 走 php。"""
    if len(parts) > 1:
        return parts
    low = parts[0].lower()
    if low.endswith(".bat"):
        return ["cmd", "/c", parts[0]]  # .bat 不能直接 CreateProcess
    if low.endswith(".phar") and php_exe:
        return [php_exe, parts[0]]
    return parts


def detect_runners(base, refresh: bool = False, python: str = "", phpunit: str = "") -> Runner:
    """找能用的 pytest / phpunit。探测结果按项目缓存，`refresh=True` 时重新找。

    `python` / `phpunit` 是设置页手填的（空 = 自己找）：先按填的试，不行再回去自动探测，
    所以填错了也不会比不填更糟。
    """
    root = Path(base).expanduser()
    key = str(root.resolve()) if root.exists() else str(root)
    py_hint = _split_cmd(python)
    php_hint = _split_cmd(phpunit)
    runner = Runner()

    if py_hint:
        prefix = [*py_hint, "-m", "pytest"]
        if _probe([*prefix, "--version"], cwd=root):
            runner.pytest = prefix
            runner.python = " ".join(py_hint)

    cache_key = (key, "pytest", " ".join(py_hint))
    cached_py = None if refresh else _PROBED.get(cache_key)
    if not runner.pytest and cached_py:
        runner.pytest = list(cached_py)
        runner.python = cached_py[0]
    elif not runner.pytest and (refresh or cached_py is not None or cache_key not in _PROBED):
        for exe in _python_exes(root):
            prefix = [*exe, "-m", "pytest"]
            if _probe([*prefix, "--version"], cwd=root):
                runner.pytest = prefix
                runner.python = " ".join(exe)
                break
        _PROBED[cache_key] = list(runner.pytest) if runner.pytest else None

    php_exe = shutil.which("php") or ""
    runner.php = php_exe
    if php_hint:
        prefix = _phpunit_from(php_hint, php_exe)
        if _probe([*prefix, "--version"], cwd=root):
            runner.phpunit = prefix
    for rel in ("vendor/bin/phpunit.bat", "vendor/bin/phpunit", "vendor/bin/phpunit.phar"):
        if runner.phpunit:
            break
        candidate = root / rel
        if not candidate.exists():
            continue
        if rel.endswith(".bat"):
            prefix = ["cmd", "/c", str(candidate)]   # .bat 不能直接 CreateProcess
        elif rel.endswith(".phar") and php_exe:
            prefix = [php_exe, str(candidate)]
        else:
            prefix = [str(candidate)]
        if _probe([*prefix, "--version"], cwd=root):
            runner.phpunit = prefix
            break
    if not runner.phpunit:
        found = shutil.which("phpunit")
        if found and _probe([found, "--version"], cwd=root):
            runner.phpunit = [found]
    return runner


def _command_text(parts: Sequence[str]) -> str:
    """把命令参数折成设置页能填的一行；带空格的参数加引号，能被 _split_cmd 拆回来。"""
    return " ".join(f'"{part}"' if any(ch.isspace() for ch in part) else part for part in parts)


def _version_text(cmd: Sequence[str], cwd: Optional[Path] = None, timeout: int = 20) -> str:
    """跑一条探测命令，成功时返回首行输出（版本号）；失败返回空串。"""
    try:
        done = subprocess.run(
            list(cmd),
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            timeout=timeout,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if done.returncode != 0:
        return ""
    lines = [line.strip() for line in (done.stdout or "").splitlines() if line.strip()]
    return lines[0][:80] if lines else ""


def _phpunit_setting_value(runner: Runner) -> str:
    """探测到的 phpunit 命令前缀 → 设置页「PHPUnit 命令」能填的值（去掉 cmd /c 与 php 包装）。"""
    prefix = runner.phpunit or []
    if not prefix:
        return ""
    if len(prefix) == 3 and prefix[0] == "cmd" and prefix[1] == "/c":
        return _command_text([prefix[2]])
    if len(prefix) == 2 and prefix[0] == runner.php and str(prefix[1]).lower().endswith(".phar"):
        return _command_text([prefix[1]])
    if len(prefix) == 1:
        return _command_text([prefix[0]])
    return _command_text(prefix)


def probe_environment(base=None) -> Dict[str, object]:
    """探测本机环境里能用的测试运行器（设置页「自动识别」按钮用）。

    只看环境、不读设置：项目 venv → PATH → py 启动器找带 pytest 的 Python；
    项目 vendor/bin → PATH 找 PHPUnit。返回可直接填进设置的值和版本信息；
    没找到的项是 None。
    """
    root = Path(base).expanduser() if base else Path.cwd()
    if not root.is_dir():
        root = Path.cwd()
    runner = detect_runners(root, refresh=True)

    python = None
    if runner.pytest:
        exe = runner.pytest[:-2]  # 去掉 -m pytest
        python = {
            "command": _command_text(exe),
            "version": _version_text([*exe, "--version"], cwd=root),
            "pytest": _version_text([*runner.pytest, "--version"], cwd=root),
        }

    php = None
    if runner.php:
        php = {"command": runner.php, "version": _version_text([runner.php, "--version"], cwd=root)}

    phpunit = None
    if runner.phpunit:
        phpunit = {
            "command": _phpunit_setting_value(runner),
            "version": _version_text([*runner.phpunit, "--version"], cwd=root),
        }

    return {"python": python, "php": php, "phpunit": phpunit}


# ── 执行 + 结果解析 ────────────────────────────────────────


def _seconds(raw) -> float:
    try:
        return round(float(raw), 2)
    except (TypeError, ValueError):
        return 0.0


def _first_line(text: str, limit: int = 300) -> str:
    for line in (text or "").splitlines():
        line = line.strip()
        if line:
            return line[:limit]
    return ""


def parse_junit(text: str) -> List[Dict[str, object]]:
    """JUnit XML → 用例清单。pytest 和 PHPUnit 都吃这一套。"""
    if not (text or "").strip():
        return []
    try:
        top = ET.fromstring(text)
    except ET.ParseError:
        return []
    cases: List[Dict[str, object]] = []
    for node in top.iter("testcase"):
        status = "passed"
        message = ""
        for child in node:
            tag = child.tag.lower()
            if tag in ("failure", "error", "skipped"):
                status = "skipped" if tag == "skipped" else "failed"
                message = _first_line(child.get("message") or child.text or "")
                break
        classname = node.get("classname") or ""
        name = node.get("name") or ""
        cases.append(
            {
                "name": f"{classname}::{name}" if classname else name,
                "status": status,
                "duration": _seconds(node.get("time")),
                "message": message,
            }
        )
        if len(cases) >= MAX_CASES:
            break
    return cases


def summarize(cases: Sequence[Dict[str, object]]) -> Dict[str, int]:
    summary = {"total": len(cases), "passed": 0, "failed": 0, "skipped": 0}
    for case in cases:
        status = case.get("status")
        if status in summary:
            summary[status] += 1
    return summary


def _tail(text: str) -> str:
    text = (text or "").strip()
    return text[-OUTPUT_TAIL:] if len(text) > OUTPUT_TAIL else text


def _run_one(base: Path, lang: str, targets: List[str], runner: Runner, timeout: int,
             refresh: bool) -> Dict[str, object]:
    if lang == PYTHON:
        if not runner.pytest:
            return {
                "status": "unavailable",
                "lang": lang,
                "message": "没找到 pytest：给项目建个 venv 装上 pytest，或者去设置里指定一个装好 pytest 的 Python",
                "cases": [],
                "summary": summarize([]),
                "command": "",
                "duration": 0.0,
                "output": "",
            }
        prefix = runner.pytest
    else:
        if not runner.phpunit:
            return {
                "status": "unavailable",
                "lang": lang,
                "message": "没找到 phpunit：composer require --dev phpunit/phpunit，或者去设置里指定 phpunit 命令",
                "cases": [],
                "summary": summarize([]),
                "command": "",
                "duration": 0.0,
                "output": "",
            }
        prefix = runner.phpunit

    tempdir = tempfile.mkdtemp(prefix="ph-junit-")
    report = Path(tempdir) / "report.xml"
    if lang == PYTHON:
        cmd = [*prefix, *targets, "-q", "--junitxml", str(report), "-p", "no:cacheprovider"]
    else:
        cmd = [*prefix, *targets, "--log-junit", str(report)]

    started = time.monotonic()
    try:
        done = subprocess.run(
            cmd,
            cwd=str(base),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=_NO_WINDOW,
        )
        code, out, err = done.returncode, done.stdout, done.stderr
    except subprocess.TimeoutExpired as exc:
        shutil.rmtree(tempdir, ignore_errors=True)
        return {
            "status": "timeout",
            "lang": lang,
            "message": f"跑了 {timeout} 秒还没结束，已经掐掉",
            "cases": [],
            "summary": summarize([]),
            "command": _pretty(cmd),
            "duration": round(time.monotonic() - started, 2),
            "output": _tail(f"{exc.stdout or ''}{exc.stderr or ''}"),
        }
    except OSError as exc:
        shutil.rmtree(tempdir, ignore_errors=True)
        return {
            "status": "error",
            "lang": lang,
            "message": f"跑不起来：{exc}",
            "cases": [],
            "summary": summarize([]),
            "command": _pretty(cmd),
            "duration": 0.0,
            "output": "",
        }

    cases: List[Dict[str, object]] = []
    if report.exists():
        try:
            cases = parse_junit(report.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            cases = []
    shutil.rmtree(tempdir, ignore_errors=True)

    summary = summarize(cases)
    if summary["total"] == 0:
        status = "error"
        message = "没收集到用例：" + (_first_line(err) or _first_line(out) or f"退出码 {code}")
    elif summary["failed"] or code != 0:
        status = "failed"
        message = f"{summary['failed']} 条失败" if summary["failed"] else f"退出码 {code}"
    else:
        status = "passed"
        message = f"{summary['total']} 条全部通过"
    return {
        "status": status,
        "lang": lang,
        "message": message,
        "cases": cases,
        "summary": summary,
        "command": _pretty(cmd),
        "duration": round(time.monotonic() - started, 2),
        "output": _tail(f"{out}\n{err}"),
    }


def _pretty(cmd: Sequence[str]) -> str:
    parts = []
    for item in cmd:
        text = str(item)
        parts.append(f'"{text}"' if " " in text else text)
    return " ".join(parts)


def run(base, test_files: Sequence[str], runner: Optional[Runner] = None,
        timeout: int = DEFAULT_TIMEOUT, refresh: bool = False,
        python: str = "", phpunit: str = "") -> Dict[str, object]:
    """跑一组测试文件（相对项目的路径），返回统一的执行结果。"""
    root = Path(base).expanduser()
    if not root.is_dir():
        raise CodeTestError("项目路径不存在或不是文件夹")
    rels = [str(item).replace("\\", "/").strip() for item in test_files if str(item).strip()]
    rels = [rel for rel in rels if (root / rel).exists()]
    if not rels:
        raise CodeTestError("没有可运行的测试文件")

    runner = runner or detect_runners(root, refresh=refresh, python=python, phpunit=phpunit)
    py = [rel for rel in rels if rel.endswith(".py")]
    php = [rel for rel in rels if rel.endswith(".php")]

    parts: List[Dict[str, object]] = []
    for lang, group in ((PYTHON, py), (PHP, php)):
        if group:
            parts.append(_run_one(root, lang, group, runner, timeout, refresh))
    if not parts:
        raise CodeTestError("这些文件不是 pytest 或 PHPUnit 的测试文件")

    cases: List[Dict[str, object]] = []
    for part in parts:
        cases.extend(part["cases"])  # type: ignore[arg-type]
    summary = summarize(cases)
    rank = {"unavailable": 3, "timeout": 3, "error": 2, "failed": 1, "passed": 0}
    worst = max(parts, key=lambda part: rank.get(str(part["status"]), 2))
    return {
        "status": worst["status"],
        "message": "；".join(str(part["message"]) for part in parts if part["message"]),
        "cases": cases,
        "summary": summary,
        "command": " && ".join(str(part["command"]) for part in parts if part["command"]),
        "duration": round(sum(float(part["duration"]) for part in parts), 2),
        "output": _tail("\n".join(str(part["output"]) for part in parts if part["output"])),
        "parts": [
            {"lang": part["lang"], "status": part["status"], "message": part["message"]}
            for part in parts
        ],
    }
