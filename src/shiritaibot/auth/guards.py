"""敏感文件、数据目录边界与 shell 命令的统一权限守卫。"""

from __future__ import annotations

import asyncio
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

from shiritaibot.core import Context, PublicError, session_dir

# 数据目录（app.home）下禁止外泄的框架内部文件
SENSITIVE_FILES = frozenset(
    {
        "config.toml",
        "master.key",
        "web.token",
        "state.sqlite3",
        "state.sqlite3-shm",
        "state.sqlite3-wal",
    }
)
# 数据目录下的框架内部目录
SENSITIVE_DIRS = frozenset({"logs", "memory-profiles"})

# 机器任意位置都视为敏感的文件与目录
UNIVERSAL_SENSITIVE_FILES = SENSITIVE_FILES | frozenset(
    {
        ".credentials",
        ".env",
        ".git-credentials",
        ".netrc",
        ".npmrc",
        ".pgpass",
        ".pypirc",
        ".claude.json",
        ".vault-token",
    }
)
UNIVERSAL_SENSITIVE_DIRS = frozenset({".git", ".ssh", ".aws", ".azure", ".gnupg", ".kube"})
HOME_INTERNAL_DIRS = SENSITIVE_DIRS | frozenset({"profiles"})

# workspace 相对路径保护名单（保持严格的读/发文件限制）
WORKSPACE_PROTECTED_PARTS = UNIVERSAL_SENSITIVE_FILES | UNIVERSAL_SENSITIVE_DIRS | HOME_INTERNAL_DIRS

# 含凭据/状态的文件或目录特征；普通策略下 shell 命中时触发敏感资源守卫
SENSITIVE_FILE = re.compile(
    r"config\.toml|master\.key|web\.token|\.credentials|state\.sqlite3|state-pre-cleanup-"
    r"|\.git-credentials|\.npmrc|\.netrc|\.pypirc|\.pgpass|\.claude\.json|\.vault-token"
    r"|\.docker[\\/]config\.json|\.codex[\\/]auth\.json|\.gemini[\\/]oauth_creds\.json"
    r"|\.cargo[\\/]credentials|\.m2[\\/]settings\.xml"
    r"|\.config[\\/](?:gh[\\/]hosts\.yml|rclone[\\/]rclone\.conf|glab-cli[\\/]config\.yml|gcloud[\\/])"
    r"|profiles[\\/]"
    r"|(?:^|[\s/'\"`\\=<(:|;&])(?:memory-profiles|\.ssh|\.aws|\.azure|\.gnupg|\.kube)(?=$|[\\/\s'\"`|;&])"
    r"|(?:^|[\s/'\"`\\=<(:|;&])\.env(?:\.[^\s/'\"`\\;|&)]+)?(?=$|[\s'\"`\\;|&)])",
    re.I,
)


def _path_parts(path: Path) -> tuple[str, ...]:
    """返回去掉根目录/盘符锚点后的路径分段。"""
    parts = path.parts
    return parts[1:] if path.anchor and parts else parts


def _is_windows_unsafe(part: str) -> bool:
    if os.name != "nt":
        return False
    if ":" in part:
        return True
    isreserved = getattr(os.path, "isreserved", None)
    return bool(isreserved(part)) if isreserved is not None else Path(part).is_reserved()


def _part_sensitive(part: str, protected: frozenset[str]) -> bool:
    lowered = part.casefold()
    return (
        lowered in protected
        or lowered.startswith("state-pre-cleanup-")
        or lowered.startswith(".env.")
        or _is_windows_unsafe(part)
    )


def command_touches_sensitive(command: str) -> str:
    """检查 shell 命令是否触及受保护的凭据或状态文件，命中返回守卫码。"""
    return "sensitive_file" if SENSITIVE_FILE.search(command) else ""


def is_sensitive_relative(relative: Path) -> str:
    """检查相对 workspace 的路径是否命中敏感文件/目录规则。"""
    if SENSITIVE_FILE.search(relative.as_posix() + "/"):
        return "sensitive_file"
    for part in _path_parts(relative):
        if _part_sensitive(part, WORKSPACE_PROTECTED_PARTS):
            return "sensitive_file"
    return ""


def is_sensitive_path(
    path: Path,
    *,
    home: Path | None,
    workspace: Path | None = None,
) -> str:
    """检查路径是否触及通用敏感资源或数据目录边界。

    调用方必须显式传入 ``home=app.home``；仅当调用方自身已先校验完数据目录隔离
    时才可显式传 ``home=None``，避免遗漏 ``data_home`` 保护而退化为纯文件名匹配。
    """
    # 先对绝对路径做词法归约，防止未 resolve 的 `..` 绕过 workspace/home 边界判定
    normalized = Path(os.path.normpath(path)) if path.is_absolute() else path
    ws = workspace.expanduser().resolve() if workspace is not None else None
    if ws is not None:
        try:
            rel_ws = normalized.relative_to(ws)
        except ValueError:
            rel_ws = None
        if rel_ws is not None and is_sensitive_relative(rel_ws):
            return "sensitive_file"
    if home is not None:
        resolved_home = home.expanduser().resolve()
        try:
            rel_home = normalized.relative_to(resolved_home)
        except ValueError:
            rel_home = None
        if rel_home is not None:
            if ws is None or not normalized.is_relative_to(ws):
                return "data_home"
    universal = UNIVERSAL_SENSITIVE_FILES | UNIVERSAL_SENSITIVE_DIRS
    # 同时扫描原始路径与归约后路径，拦截类似 `.ssh/../foo` 的写法
    for candidate in (path, normalized):
        for part in _path_parts(candidate):
            if _part_sensitive(part, universal):
                return "sensitive_file"
    return ""


def is_sensitive(home: Path, path: Path) -> bool:
    """判断路径是否指向数据目录内部敏感文件，或系统级敏感文件/目录。"""
    resolved_home = home.resolve()
    resolved_path = path.resolve()
    if resolved_path.is_relative_to(resolved_home):
        parts = resolved_path.relative_to(resolved_home).parts
        if parts and (
            (len(parts) == 1 and parts[0].casefold() in SENSITIVE_FILES)
            or parts[0].casefold() in HOME_INTERNAL_DIRS
        ):
            return True
    # 上方已用 resolved_home 校验数据目录内部敏感文件，同时放行允许发送的 workspaces/files/plugin_data。
    return bool(is_sensitive_path(resolved_path, home=None))


@dataclass(frozen=True, slots=True)
class FileAccess:
    """工具共享的路径授权。文件格式、大小、设备类型和打开后的完整性由读写方检查。"""

    full_access: bool = False

    def protected_name(self, path: Path) -> bool:
        if self.full_access:
            return any(_is_windows_unsafe(part) for part in _path_parts(path))
        return bool(is_sensitive_relative(path))

    def workspace_denied(self, root: Path, path: Path) -> bool:
        return not path.is_relative_to(root) or self.protected_name(path.relative_to(root))

    def outside(self, path: Path, roots: tuple[Path, ...] | list[Path]) -> bool:
        return not any(path.is_relative_to(root.resolve()) for root in roots)

    def sensitive(self, home: Path, path: Path) -> bool:
        return is_sensitive(home, path)

    def probe_denied(self, path: Path, workspace: Path, home: Path) -> bool:
        if self.full_access and path.resolve().is_relative_to(workspace.resolve()):
            return self.protected_name(path)
        return bool(is_sensitive_path(path, home=home, workspace=workspace))

    def request_denied(self, workspace: Path, value: str) -> bool:
        """只读预览先做词法检查，实际 I/O 前还须验证解析后的文件身份。"""
        root = workspace.absolute()
        raw = root / value
        return self.workspace_denied(root, raw) or self.workspace_denied(root, Path(os.path.normpath(raw)))

    def workspace_path(self, workspace: Path, value: str, error: str = "tools.fileRead.denied") -> Path:
        root = workspace.absolute()
        if root.resolve() != root:
            raise PublicError("tools.workspaceRedirected")
        raw = root / value
        if self.request_denied(root, value):
            raise PublicError(error)
        path = raw.resolve()
        if self.workspace_denied(root, path):
            raise PublicError(error)
        return path

    def listable(self, item: os.DirEntry[str]) -> bool:
        return not (
            self.protected_name(Path(item.name)) or item.is_symlink() or os.path.isjunction(item.path)
        )

    def read_regular(
        self, path: Path, limit: int, *, denied: str = "tools.fileRead.denied",
        too_large: str = "tools.fileRead.tooLarge", allow_links: bool = False,
    ) -> bytes:
        """在实际打开时复核普通文件、硬链接和文件替换。大小限制对所有策略生效。"""
        flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            info = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(info.st_mode)
                or (not allow_links and info.st_nlink != 1)
                or path.resolve() != path
                or not os.path.samestat(info, path.stat())
            ):
                raise PublicError(denied)
            if info.st_size > limit:
                raise PublicError(too_large)
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise PublicError(too_large)
        return data

    def probe_path(self, value: str, workspace: Path, home: Path) -> Path:
        if workspace.resolve() != workspace.absolute():
            raise ValueError("session workspace has been redirected")
        raw = workspace / Path(value).expanduser()
        path = raw.resolve()
        if self.probe_denied(raw, workspace, home) or self.probe_denied(path, workspace, home):
            raise ValueError("path points to a protected sensitive file")
        if self.outside(path, (Path.home(), workspace)):
            raise ValueError("path outside home and session workspace")
        return path


@dataclass(frozen=True, slots=True)
class SessionFiles:
    """绑定调用会话的文件服务。工具只提交路径，目录边界和链接策略由此处统一实施。"""

    home: Path
    ctx: Context

    @property
    def workspace(self) -> Path:
        if self.ctx.collaborative:
            root = self.home.resolve() / "workspaces" / "team"
            if root.resolve() != root:
                raise PublicError("tools.workspaceRedirected")
            return root
        return session_dir(self.home, "workspaces", self.ctx.session)

    @property
    def downloads(self) -> Path:
        if self.ctx.collaborative:
            return self.workspace
        return session_dir(self.home, "files", self.ctx.session)

    @property
    def access(self) -> FileAccess:
        return self.ctx.access.files

    async def read_bytes(self, value: str, *, limit: int = 20 * 1024 * 1024) -> bytes:
        def read() -> bytes:
            return self.access.read_regular(self.access.workspace_path(self.workspace, value), limit)

        return await asyncio.to_thread(read)

    def _sensitive(self, path: Path) -> bool:
        if self.ctx.full_access and any(
            path.is_relative_to(root.absolute()) and root.resolve() == root.absolute()
            for root in (self.workspace, self.downloads)
        ):
            return self.access.protected_name(path)
        return self.access.sensitive(self.home, path)

    def install_path(self, value: str) -> Path:
        path = (self.workspace / Path(value).expanduser()).resolve()
        if self._sensitive(path):
            raise PublicError("skills.sensitiveFile")
        return path

    def import_path(self, value: str) -> Path:
        path = (self.workspace.resolve() / Path(value).expanduser()).resolve()
        if self.ctx.collaborative:
            path = self.access.workspace_path(self.workspace, value, "knowledge.tools.importPath")
            if path.is_file() and path.stat().st_nlink != 1:
                raise PublicError("knowledge.tools.importPath")
        if self._sensitive(path) or self.access.outside(path, (self.workspace, self.downloads)):
            raise PublicError("knowledge.tools.importPath")
        if not path.is_file():
            raise PublicError("knowledge.tools.fileMissing")
        return path

    def attachment(self, value: str, limit: int) -> tuple[Path, bytes]:
        roots = [self.workspace, self.downloads]
        account = self.ctx.access.account_agent and not self.ctx.collaborative
        if account:
            roots.append(self.home / "plugin_data")
        else:
            roots = [root for root in roots if root.resolve() == root.absolute()]
            if not roots:
                raise PublicError("tools.qq.sendSessionPathDenied")
        path = (roots[0] / value).resolve()
        if self.access.outside(path, roots):
            raise PublicError("tools.qq.sendPathDenied" if account else "tools.qq.sendSessionPathDenied")
        if self._sensitive(path):
            raise PublicError("tools.qq.sensitiveFile")
        try:
            return path, self.access.read_regular(
                path, limit, denied="tools.qq.sendSessionPathDenied",
                too_large="tools.qq.fileTooLarge30", allow_links=account,
            )
        except OSError:
            raise PublicError("tools.qq.fileMissing") from None
