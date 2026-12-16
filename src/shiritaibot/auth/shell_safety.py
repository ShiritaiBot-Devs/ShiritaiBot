"""Shell 前缀授权的动作键与匹配资格。无法归类时沿用会话策略。"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from pathlib import PurePosixPath, PureWindowsPath

from shiritaibot.auth.guards import command_touches_sensitive

# 必须按 `可执行文件 + 子命令` 分粒度的 CLI 工具（禁止对裸工具名整工具规则放行）
SUBCOMMAND_TOOLS = frozenset(
    {
        "cargo",
        "docker",
        "gh",
        "git",
        "go",
        "kubectl",
        "npm",
        "pip",
        "pip3",
        "pnpm",
        "ruff",
        "uv",
        "yarn",
    }
)

# 仅白名单内的开发/构建与常见只读命令允许在需审批模式下记成前缀免问规则；
# 其余包装器（bash/env/xargs/timeout/awk/sed/PowerShell 别名等）默认 False。
SAFE_DEV_EXECUTABLES = frozenset(
    {
        "black",
        "cmake",
        "ctest",
        "dotnet",
        "eslint",
        "flake8",
        "gradle",
        "isort",
        "jest",
        "make",
        "mvn",
        "mypy",
        "ninja",
        "prettier",
        "pyright",
        "pytest",
        "tsc",
        "vitest",
    }
)

SAFE_READONLY_EXECUTABLES = frozenset(
    {
        "cat",
        "diff",
        "dir",
        "echo",
        "fd",
        "file",
        "grep",
        "head",
        "ls",
        "pwd",
        "rg",
        "stat",
        "tail",
        "tree",
        "wc",
        "where",
        "which",
    }
)

# `uv run` 中不带参数值的纯布尔开关；遇到带值选项（如 `--with`、`--project`）不适用前缀授权
UV_RUN_BOOL_FLAGS = frozenset(
    {
        "--offline",
        "--frozen",
        "--locked",
        "--no-sync",
        "--no-dev",
        "--isolated",
        "-q",
        "--quiet",
        "-v",
        "--verbose",
    }
)

# 解释器仅允许 `python -m <安全检查模块>`，禁止任意脚本或内联代码进入免问白名单
INTERPRETER_TOOLS = frozenset({"py", "python", "python3", "node"})
SAFE_PYTHON_MODULES = frozenset({"mypy", "pyright", "pytest", "ruff", "unittest"})
UNSAFE_GIT_SUBCOMMANDS = frozenset({"alias", "config", "credential", "daemon", "filter-branch", "submodule"})
# 子命令里会执行命令行给出的程序的开关或二级子命令（含 `=` 取值形式）：不进入前缀免问
UNSAFE_GIT_SUBCOMMAND_ARGS: dict[str, tuple[str, ...]] = {
    "rebase": ("-x", "--exec"),
    "bisect": ("run",),
    "difftool": ("-x", "--extcmd", "-t", "--tool"),
    "mergetool": ("-t", "--tool"),
}
# 会让命令外挂执行任意程序或注入 Git 配置的开关片段，对所有命令按子串匹配，禁止命中前缀放行规则
DANGEROUS_FLAG_FRAGMENTS = (
    "--exec-path",
    "--upload-pack",
    "--receive-pack",
    "--exec-batch",
    "--exec",
    "core.sshcommand",
    "core.fsmonitor",
)
# 会让特定命令写文件或外挂执行程序的开关，按命令名限定，避免把 pytest -x、grep -o、
# git log --pretty 这类日常开关一并拒绝；匹配整个开关或它的 `=` 取值形式
DANGEROUS_FLAG_PREFIXES: dict[str, tuple[str, ...]] = {
    "git": ("--output", "--ext-diff", "--textconv", "--open-files-in-pager"),
    "rg": ("--pre", "--hostname-bin"),
}
# 短开关：命令名到匹配该开关（含紧贴的取值）的正则
DANGEROUS_SHORT_FLAGS: dict[str, tuple[re.Pattern[str], ...]] = {
    "git": (re.compile(r"^-[^-]*O"),),  # git grep -O<程序>：短开关可紧贴要执行的程序名
    "fd": (re.compile(r"^-[xX]"),),  # -x / -X 及紧贴的命令，如 -Xrm
    "tree": (re.compile(r"^-o"),),  # -o 及紧贴的输出文件名
}

_ENV_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*")
_SAFE_TOKEN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
# 可执行文件名额外允许 `.`，以识别 python3.13、build.sh 这类带版本号或扩展名的名字
_EXE_TOKEN = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,31}$")
_SIMPLE_OP_CHARS = frozenset(";&|`<>(){}")


@dataclass(frozen=True, slots=True)
class ShellScanResult:
    """shell 命令词法扫描结果。"""

    action_key: str
    safe_for_rule_grant: bool
    label: str = ""


def _has_compound_syntax(command: str) -> bool:
    """单趟扫描引号/转义之外的复合控制符、重定向、子命令替换与多行语法。"""
    in_single = False
    in_double = False
    escaped = False
    n = len(command)
    for i, ch in enumerate(command):
        if ch in {"\n", "\r", "\x00"}:
            return True
        if escaped:
            escaped = False
            continue
        if in_single:
            if ch == "'":
                in_single = False
            continue
        if in_double:
            if ch == "\\":
                escaped = True
                continue
            if ch == '"':
                in_double = False
                continue
            # 双引号内仍会触发反引号及 $(...) / ${...} 展开
            if ch == "`":
                return True
            if ch == "$" and i + 1 < n and command[i + 1] in {"(", "{"}:
                return True
            continue
        if ch == "\\":
            escaped = True
            continue
        if ch == "'":
            in_single = True
            continue
        if ch == '"':
            in_double = True
            continue
        if ch in _SIMPLE_OP_CHARS:
            return True
        if ch == "$" and i + 1 < n and command[i + 1] in {"(", "{", "'", '"'}:
            return True
        if ch == "#" and (i == 0 or command[i - 1].isspace()):
            return True
    return in_single or in_double or escaped


def _extract_executable(raw_first: str) -> str:
    """从首个原始 token 提取去后缀的规范可执行文件名。"""
    if not raw_first or any(q in raw_first for q in ("'", '"', "$", "`")):
        return ""
    if raw_first.startswith((".", "~")) or ".." in raw_first.replace("\\", "/").split("/"):
        return ""
    name = PureWindowsPath(raw_first).name if "\\" in raw_first else PurePosixPath(raw_first).name
    lowered = name.casefold()
    for suffix in (".exe", ".cmd", ".bat", ".ps1"):
        if lowered.endswith(suffix):
            lowered = lowered[: -len(suffix)]
            break
    # Windows 会忽略文件名结尾的点，`rm.` 这类写法无法可靠归类，按可疑处理
    if lowered.endswith("."):
        return ""
    if _EXE_TOKEN.fullmatch(lowered):
        return lowered
    return ""


def _has_unsafe_flag(exe: str, args: list[str]) -> bool:
    """判断参数里是否含有会让命令写文件、外挂执行程序或注入配置的开关。"""
    lowered = [arg.casefold() for arg in args]
    if any(frag in arg for frag in DANGEROUS_FLAG_FRAGMENTS for arg in lowered):
        return True
    if any(
        arg == prefix or arg.startswith(prefix + "=")
        for prefix in DANGEROUS_FLAG_PREFIXES.get(exe, ())
        for arg in lowered
        if arg.startswith("-")
    ):
        return True
    # 短开关区分大小写：git 的 -O 是 `--open-files-in-pager`，-o 才是别的含义
    return any(
        pattern.match(arg) for pattern in DANGEROUS_SHORT_FLAGS.get(exe, ()) for arg in args
    )


def _first_raw_word(command: str) -> str:
    """读取未做反斜杠剥离的首个空白分隔词，防止 Windows 路径被 shlex 吃掉分隔符。"""
    stripped = command.lstrip()
    out: list[str] = []
    for ch in stripped:
        if ch.isspace():
            break
        out.append(ch)
    return "".join(out)


def _git_subcommand_unsafe(args: list[str]) -> bool:
    """判断 `git` 的参数（首项为子命令）是否不允许进入前缀免问。"""
    if not args:
        return False
    sub = args[0].casefold()
    # `ext::` 远端传输会直接执行命令行里给出的程序，clone/fetch/push/ls-remote 等都可能用到
    if any(arg.startswith("ext::") or "=ext::" in arg for arg in args[1:]):
        return True
    return sub in UNSAFE_GIT_SUBCOMMANDS or any(
        arg == flag or arg.startswith(flag + "=")
        for flag in UNSAFE_GIT_SUBCOMMAND_ARGS.get(sub, ())
        for arg in args[1:]
    )


def scan_shell_command(command: str) -> ShellScanResult:
    """仅简单命令可记住前缀。保留动作键供显式拒绝规则使用。"""
    cmd = command.strip()
    if not cmd:
        return ShellScanResult("", False)

    if command_touches_sensitive(cmd):
        return ShellScanResult("shell:sensitive", False, "")
    if _has_compound_syntax(cmd):
        return ShellScanResult("shell:compound", False)

    raw_first = _first_raw_word(cmd)
    if _ENV_ASSIGN.match(raw_first):
        return ShellScanResult("shell:compound", False)

    try:
        tokens = shlex.split(cmd, posix=True)
    except ValueError:
        return ShellScanResult("shell:compound", False)
    if not tokens:
        return ShellScanResult("", False, "")

    exe = _extract_executable(raw_first)
    if not exe:
        return ShellScanResult("shell:compound", False)

    has_dangerous_flag = _has_unsafe_flag(exe, tokens[1:])

    # 解释器仅允许白名单检查模块（如 python -m pytest），禁止任意脚本或 -c/-e 内联代码
    if exe in INTERPRETER_TOOLS:
        if (
            not has_dangerous_flag
            and exe in {"py", "python", "python3"}
            and len(tokens) >= 3
            and tokens[1] == "-m"
            and _SAFE_TOKEN.fullmatch(tokens[2].casefold())
            and tokens[2].casefold() in SAFE_PYTHON_MODULES
        ):
            mod = tokens[2].casefold()
            return ShellScanResult(f"shell:python:{mod}", True, f"python -m {mod}")
        return ShellScanResult(f"shell:{exe}", False)

    # 子命令 CLI 按具体子命令拆分规则粒度
    if exe in SUBCOMMAND_TOOLS:
        if len(tokens) < 2 or tokens[1].startswith("-"):
            return ShellScanResult(f"shell:{exe}", False)
        sub = tokens[1].casefold()
        if not _SAFE_TOKEN.fullmatch(sub):
            return ShellScanResult(f"shell:{exe}", False)
        if has_dangerous_flag:
            return ShellScanResult(f"shell:{exe}:{sub}", False)
        if exe == "git" and _git_subcommand_unsafe(tokens[1:]):
            return ShellScanResult(f"shell:git:{sub}", False)
        if exe == "uv" and sub == "run":
            target_tok = ""
            target_index = 0
            for idx in range(2, len(tokens)):
                tok = tokens[idx]
                if tok in UV_RUN_BOOL_FLAGS:
                    continue
                if tok == "--":
                    target_index = idx + 1
                    target_tok = tokens[target_index] if target_index < len(tokens) else ""
                    break
                if tok.startswith("-"):
                    # 防止 `--with pytest bash ...` 类带值选项把参数值伪装成目标命令
                    return ShellScanResult("shell:uv:run", False)
                target_index = idx
                target_tok = tok
                break
            target_exe = _extract_executable(target_tok)
            if target_exe not in (SAFE_DEV_EXECUTABLES | SAFE_READONLY_EXECUTABLES | SUBCOMMAND_TOOLS):
                return ShellScanResult("shell:uv:run", False)
            # 目标命令自身的开关与子命令同样要过一遍检查，例如 `uv run rg --pre`
            target_args = tokens[target_index + 1 :]
            if _has_unsafe_flag(target_exe, target_args) or (
                target_exe == "git" and _git_subcommand_unsafe(target_args)
            ):
                return ShellScanResult("shell:uv:run", False)
            return ShellScanResult(f"shell:uv:run:{target_exe}", True, f"uv run {target_exe}")
        if exe in {"npm", "pnpm", "yarn"} and sub == "run":
            if len(tokens) < 3 or tokens[2].startswith("-"):
                return ShellScanResult(f"shell:{exe}:run", False)
            script = tokens[2].casefold()
            if not _SAFE_TOKEN.fullmatch(script):
                return ShellScanResult(f"shell:{exe}:run", False)
            return ShellScanResult(f"shell:{exe}:run:{script}", True, f"{exe} run {script}")
        return ShellScanResult(f"shell:{exe}:{sub}", True, f"{exe} {sub}")

    if has_dangerous_flag:
        return ShellScanResult(f"shell:{exe}", False)
    if exe in SAFE_READONLY_EXECUTABLES or exe in SAFE_DEV_EXECUTABLES:
        return ShellScanResult(f"shell:{exe}", True, exe)
    return ShellScanResult(f"shell:{exe}", False)


def action_prefix_matches(action_key: str, prefix: str) -> bool:
    """按冒号分段精确或前缀匹配 `action_key`，避免 `git:s` 误命中 `git:status`。"""
    if not action_key or not prefix:
        return False
    return action_key == prefix or action_key.startswith(prefix + ":")
