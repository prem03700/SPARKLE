"""Confined filesystem access for an approved workspace.

Threat model: a model (or injected content) controls every path string and may have planted
symlinks inside the workspace. String checks on paths are not enough (TOCTOU, symlink swaps), so:

* Paths are *relative*, validated lexically (no absolute, no `..`, no NUL/backslash, deny-list).
* Every component is opened with `dir_fd` + `O_NOFOLLOW`, starting from the workspace root fd.
  A symlink anywhere on the path fails the open; nothing is ever resolved by string.
* Files are opened `O_NOFOLLOW` and must be regular (no FIFOs/devices/sockets).
* Writes are atomic: temp file in the same directory + fsync + rename/link.
* Raw host paths never appear in errors or results.
"""

from __future__ import annotations

import contextlib
import errno
import fnmatch
import hashlib
import os
import stat
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from sparkle.execution.errors import ToolFailure, ValidationFailed, WorkspaceViolation

DEFAULT_DENY = (
    ".git",
    ".ssh",
    ".gnupg",
    ".config",
    ".local",
    ".cache",
    ".azure",
    ".gcloud",
    ".terraform.d",
    ".aws",
    ".kube",
    ".docker",
    ".netrc",
    ".npmrc",
    ".pypirc",
    ".env",
    ".env.*",
    "id_rsa*",
    "id_ed25519*",
    "id_ecdsa*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "credentials*",
    ".sparkle-tmp-*",
)
_FORBIDDEN_ROOTS = {
    "/",
    "/home",
    "/etc",
    "/usr",
    "/bin",
    "/sbin",
    "/lib",
    "/lib64",
    "/var",
    "/proc",
    "/sys",
    "/dev",
    "/boot",
    "/root",
    "/opt",
    "/tmp",
    "/run",
    "/mnt",
    "/media",
    "/srv",
}
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
_MAX_PATH = 1024
_MAX_COMPONENT = 255


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Workspace:
    def __init__(
        self,
        root: Path | str,
        workspace_id: str,
        *,
        max_file_bytes: int = 5_242_880,
        max_list_entries: int = 1000,
        deny_patterns: tuple[str, ...] = DEFAULT_DENY,
    ):
        resolved = Path(root).expanduser().resolve(strict=True)
        if not resolved.is_dir():
            raise ValidationFailed("workspace root must be a directory")
        if str(resolved) in _FORBIDDEN_ROOTS or resolved == Path.home().resolve():
            raise ValidationFailed("workspace root is too broad to be approved")
        self.workspace_id = workspace_id
        self.root = resolved
        self.max_file_bytes = max_file_bytes
        self.max_list_entries = max_list_entries
        self._deny = tuple(p.lower() for p in deny_patterns)

    # ------------------------------------------------------------------ validation
    def _denied(self, name: str) -> bool:
        lowered = name.lower()
        return any(fnmatch.fnmatchcase(lowered, pattern) for pattern in self._deny)

    def parts(self, rel: Any, *, allow_root: bool = False) -> tuple[str, ...]:
        if not isinstance(rel, str):
            raise ValidationFailed("path must be a string")
        if len(rel) > _MAX_PATH or "\x00" in rel or "\\" in rel:
            raise WorkspaceViolation("path is not acceptable")
        if rel.startswith(("/", "~")):
            raise WorkspaceViolation("absolute paths are not allowed")
        out: list[str] = []
        for part in rel.split("/"):
            if part in ("", "."):
                continue
            if part == "..":
                raise WorkspaceViolation("path traversal is not allowed")
            if len(part) > _MAX_COMPONENT:
                raise WorkspaceViolation("path component too long")
            if self._denied(part):
                raise WorkspaceViolation("path is protected by workspace policy")
            out.append(part)
        if not out and not allow_root:
            raise ValidationFailed("a file or directory path is required")
        return tuple(out)

    # ------------------------------------------------------------------ plumbing
    @staticmethod
    def _map(exc: OSError) -> Exception:
        code = exc.errno
        if code in (errno.ELOOP, errno.ENOTDIR, errno.EXDEV):
            return WorkspaceViolation("path crosses a non-directory or symbolic link")
        if code == errno.ENOENT:
            return ToolFailure("not found", code="NOT_FOUND")
        if code == errno.EEXIST:
            return ToolFailure("already exists", code="ALREADY_EXISTS")
        if code == errno.ENOTEMPTY:
            return ToolFailure("directory not empty", code="DIRECTORY_NOT_EMPTY")
        if code == errno.EISDIR:
            return ToolFailure("not a regular file", code="NOT_A_FILE")
        if code in (errno.EACCES, errno.EPERM):
            return ToolFailure(
                "permission denied by the operating system", code="PERMISSION_DENIED"
            )
        if code in (errno.ENOSPC, errno.EDQUOT):
            return ToolFailure("no space left", code="NO_SPACE")
        return ToolFailure("input/output error", code="IO_ERROR")

    @contextlib.contextmanager
    def _io(self) -> Iterator[None]:
        try:
            yield
        except OSError as exc:
            raise self._map(exc) from None

    @contextlib.contextmanager
    def _dir(self, parts: tuple[str, ...], *, create: bool = False) -> Iterator[int]:
        fds: list[int] = []
        try:
            fd = os.open(self.root, _DIR_FLAGS)
            fds.append(fd)
            for name in parts:
                try:
                    nfd = os.open(name, _DIR_FLAGS, dir_fd=fd)
                except FileNotFoundError:
                    if not create:
                        raise
                    os.mkdir(name, 0o755, dir_fd=fd)
                    nfd = os.open(name, _DIR_FLAGS, dir_fd=fd)
                fds.append(nfd)
                fd = nfd
            yield fd
        finally:
            for opened in reversed(fds):
                with contextlib.suppress(OSError):
                    os.close(opened)

    def _lstat(self, dfd: int, name: str) -> os.stat_result | None:
        try:
            return os.stat(name, dir_fd=dfd, follow_symlinks=False)
        except FileNotFoundError:
            return None

    def _read_regular(self, dfd: int, name: str) -> bytes:
        fd = os.open(name, _FILE_FLAGS, dir_fd=dfd)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise ToolFailure("not a regular file", code="NOT_A_FILE")
            if info.st_size > self.max_file_bytes:
                raise ToolFailure("file exceeds the size limit", code="FILE_TOO_LARGE")
            chunks, remaining = [], info.st_size
            while remaining > 0:
                block = os.read(fd, min(remaining, 1 << 20))
                if not block:
                    break
                chunks.append(block)
                remaining -= len(block)
            return b"".join(chunks)
        finally:
            os.close(fd)

    # ------------------------------------------------------------------ operations
    def read_text(self, rel: str, max_bytes: int = 1_048_576) -> dict[str, Any]:
        parts = self.parts(rel)
        with self._io(), self._dir(parts[:-1]) as dfd:
            data = self._read_regular(dfd, parts[-1])
        truncated = len(data) > max_bytes
        window = data[:max_bytes]
        try:
            text = window.decode("utf-8", errors="ignore" if truncated else "strict")
        except UnicodeDecodeError:
            raise ToolFailure("file is not valid UTF-8 text", code="NOT_TEXT") from None
        return {"content": text, "size": len(data), "sha256": _sha(data), "truncated": truncated}

    def write_text(
        self,
        rel: str,
        content: str,
        *,
        overwrite: bool = True,
        create_parents: bool = True,
        expected_sha256: str | None = None,
    ) -> dict[str, Any]:
        parts = self.parts(rel)
        data = content.encode("utf-8")
        if len(data) > self.max_file_bytes:
            raise ToolFailure("content exceeds the size limit", code="FILE_TOO_LARGE")
        name = parts[-1]
        tmp = f".sparkle-tmp-{uuid.uuid4().hex}"
        with self._io(), self._dir(parts[:-1], create=create_parents) as dfd:
            existing = self._lstat(dfd, name)
            mode = 0o644
            if existing is not None:
                if stat.S_ISLNK(existing.st_mode):
                    raise WorkspaceViolation("refusing to write through a symbolic link")
                if not stat.S_ISREG(existing.st_mode):
                    raise ToolFailure("target is not a regular file", code="NOT_A_FILE")
                if not overwrite:
                    raise ToolFailure("already exists", code="ALREADY_EXISTS")
                mode = stat.S_IMODE(existing.st_mode)
            if expected_sha256 is not None:
                current = self._read_regular(dfd, name) if existing is not None else None
                if current is None or _sha(current) != expected_sha256:
                    raise ToolFailure("file changed since it was read", code="PRECONDITION_FAILED")
            fd = os.open(
                tmp,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                0o600,
                dir_fd=dfd,
            )
            try:
                try:
                    view = memoryview(data)
                    while view:
                        view = view[os.write(fd, view) :]
                    os.fchmod(fd, mode)
                    os.fsync(fd)
                finally:
                    os.close(fd)
                if overwrite:
                    os.rename(tmp, name, src_dir_fd=dfd, dst_dir_fd=dfd)
                else:
                    os.link(tmp, name, src_dir_fd=dfd, dst_dir_fd=dfd, follow_symlinks=False)
                    os.unlink(tmp, dir_fd=dfd)
                os.fsync(dfd)
            except BaseException:
                with contextlib.suppress(OSError):
                    os.unlink(tmp, dir_fd=dfd)
                raise
        return {"created": existing is None, "bytes_written": len(data), "sha256": _sha(data)}

    def edit_text(
        self,
        rel: str,
        old_text: str,
        new_text: str,
        *,
        replace_all: bool = False,
        expected_sha256: str | None = None,
    ) -> dict[str, Any]:
        if not old_text:
            raise ValidationFailed("old_text must not be empty")
        current = self.read_text(rel, max_bytes=self.max_file_bytes)
        if expected_sha256 is not None and current["sha256"] != expected_sha256:
            raise ToolFailure("file changed since it was read", code="PRECONDITION_FAILED")
        count = current["content"].count(old_text)
        if count == 0:
            raise ToolFailure("text to replace was not found", code="NO_MATCH")
        if count > 1 and not replace_all:
            raise ToolFailure("text to replace is ambiguous", code="AMBIGUOUS_MATCH")
        updated = current["content"].replace(old_text, new_text)
        result = self.write_text(
            rel, updated, overwrite=True, create_parents=False, expected_sha256=current["sha256"]
        )
        return {
            "replacements": count if replace_all else 1,
            "sha256": result["sha256"],
            "bytes_written": result["bytes_written"],
        }

    def list_dir(self, rel: str = "", max_entries: int | None = None) -> dict[str, Any]:
        parts = self.parts(rel, allow_root=True)
        cap = min(max_entries or self.max_list_entries, self.max_list_entries)
        entries: list[dict[str, Any]] = []
        truncated = False
        with self._io(), self._dir(parts) as dfd:
            with os.scandir(dfd) as scan:
                listing = sorted(scan, key=lambda e: e.name)
            for entry in listing:
                if self._denied(entry.name):
                    continue
                if len(entries) >= cap:
                    truncated = True
                    break
                info = entry.stat(follow_symlinks=False)
                kind = (
                    "symlink"
                    if stat.S_ISLNK(info.st_mode)
                    else "dir"
                    if stat.S_ISDIR(info.st_mode)
                    else "file"
                    if stat.S_ISREG(info.st_mode)
                    else "other"
                )
                entries.append(
                    {
                        "name": entry.name,
                        "type": kind,
                        "size": info.st_size if kind == "file" else 0,
                    }
                )
        return {"entries": entries, "truncated": truncated}

    def make_dir(self, rel: str) -> dict[str, Any]:
        parts = self.parts(rel)
        with self._io(), self._dir(parts[:-1], create=True) as dfd:
            existed = self._lstat(dfd, parts[-1])
            if existed is None:
                os.mkdir(parts[-1], 0o755, dir_fd=dfd)
            elif not stat.S_ISDIR(existed.st_mode):
                raise ToolFailure("a non-directory exists at that path", code="ALREADY_EXISTS")
        return {"created": existed is None}

    def move(self, src: str, dst: str) -> dict[str, Any]:
        s_parts, d_parts = self.parts(src), self.parts(dst)
        with (
            self._io(),
            self._dir(s_parts[:-1]) as sfd,
            self._dir(d_parts[:-1], create=True) as dfd,
        ):
            info = self._lstat(sfd, s_parts[-1])
            if info is None:
                raise ToolFailure("not found", code="NOT_FOUND")
            if stat.S_ISLNK(info.st_mode):
                raise WorkspaceViolation("refusing to move a symbolic link")
            if self._lstat(dfd, d_parts[-1]) is not None:
                raise ToolFailure("destination already exists", code="ALREADY_EXISTS")
            if stat.S_ISDIR(info.st_mode):
                os.rename(s_parts[-1], d_parts[-1], src_dir_fd=sfd, dst_dir_fd=dfd)
            elif stat.S_ISREG(info.st_mode):
                # link+unlink is atomic and cannot overwrite (unlike rename)
                os.link(
                    s_parts[-1], d_parts[-1], src_dir_fd=sfd, dst_dir_fd=dfd, follow_symlinks=False
                )
                os.unlink(s_parts[-1], dir_fd=sfd)
            else:
                raise ToolFailure("only files and directories can be moved", code="NOT_A_FILE")
        return {"moved": True}

    def delete(self, rel: str, *, ok_if_missing: bool = False) -> dict[str, Any]:
        parts = self.parts(rel)
        with self._io(), self._dir(parts[:-1]) as dfd:
            info = self._lstat(dfd, parts[-1])
            if info is None:
                if ok_if_missing:
                    return {"deleted": False}
                raise ToolFailure("not found", code="NOT_FOUND")
            if stat.S_ISDIR(info.st_mode):
                os.rmdir(parts[-1], dir_fd=dfd)  # empty directories only; never recursive
            else:
                os.unlink(parts[-1], dir_fd=dfd)  # a symlink is unlinked itself, never followed
        return {"deleted": True}

    # ------------------------------------------------------------------ bulk (read-only)
    def iter_files(
        self, *, max_depth: int = 32, max_entries: int = 20000
    ) -> Iterator[tuple[tuple[str, ...], int]]:
        """Yield (parts, size) for regular files. Skips symlinks, specials and denied names."""
        seen = 0

        def walk(
            dfd: int, prefix: tuple[str, ...], depth: int
        ) -> Iterator[tuple[tuple[str, ...], int]]:
            nonlocal seen
            with os.scandir(dfd) as scan:
                listing = sorted(scan, key=lambda e: e.name)
            for entry in listing:
                if self._denied(entry.name):
                    continue
                seen += 1
                if seen > max_entries:
                    raise ToolFailure("too many entries", code="TOO_MANY_ENTRIES")
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISREG(info.st_mode):
                    yield prefix + (entry.name,), info.st_size
                elif stat.S_ISDIR(info.st_mode) and depth < max_depth:
                    child = os.open(entry.name, _DIR_FLAGS, dir_fd=dfd)
                    try:
                        yield from walk(child, prefix + (entry.name,), depth + 1)
                    finally:
                        os.close(child)

        with self._io(), self._dir(()) as root_fd:
            yield from walk(root_fd, (), 0)

    def snapshot_to(
        self, dest: Path, *, max_files: int = 2000, max_bytes: int = 32 << 20
    ) -> dict[str, int]:
        """Copy a filtered, symlink-free read-only view of the workspace into `dest`.

        Denied names (secrets, .git, keys) are never copied, so a sandbox that mounts the
        snapshot cannot see them. Bounded by file count and total bytes.
        """
        files = total = 0
        for parts, size in self.iter_files():
            files += 1
            total += size
            if files > max_files or total > max_bytes:
                raise ToolFailure(
                    "workspace too large to expose to the sandbox", code="SNAPSHOT_TOO_LARGE"
                )
            with self._io(), self._dir(parts[:-1]) as dfd:
                data = self._read_regular(dfd, parts[-1])
            target = dest.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        return {"files": files, "bytes": total}
