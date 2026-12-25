"""Per-owner Dockerfile workspace with path and archive safety.

Every path that comes from a request is treated as hostile. The rules:

* paths are relative to the owner's workspace root and are canonicalised;
* absolute paths, ``..`` segments, NUL bytes and symlinked parents are rejected;
* a resolved path must still sit under the owner's root after
  ``Path.resolve()``, which is what catches symlink escapes;
* quotas: per-file size, total size, file count, and archive entry count;
* archives are inspected entry by entry before anything is written: absolute
  names, ``..``, symlinks, hard links, device/FIFO entries and oversized
  entries are all rejected, and extraction is bounded.

Nothing here trusts a caller-supplied owner id; the caller passes the owner id it
derived from the authenticated session.
"""

from __future__ import annotations

import io
import json
import os
import re
import tarfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional

try:
    from .runtime_interface import (
        Conflict,
        NotFound,
        PolicyViolation,
        QuotaExceeded,
        ValidationError,
    )
except ImportError:  # direct import
    from runtime_interface import (  # type: ignore
        Conflict,
        NotFound,
        PolicyViolation,
        QuotaExceeded,
        ValidationError,
    )

OWNER_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
PROJECT_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


@dataclass(frozen=True)
class WorkspaceLimits:
    max_file_bytes: int = 512 * 1024
    max_total_bytes: int = 20 * 1024 * 1024
    max_files: int = 200
    max_archive_entries: int = 2000
    max_archive_bytes: int = 200 * 1024 * 1024


class WorkspaceManager:
    def __init__(self, root: str, limits: Optional[WorkspaceLimits] = None) -> None:
        self.root = Path(root).resolve()
        self.limits = limits or WorkspaceLimits()

    # -- owner roots ------------------------------------------------------
    def owner_root(self, owner_id: str) -> Path:
        if not OWNER_ID_RE.match(owner_id or ""):
            raise ValidationError("invalid owner id")
        path = (self.root / owner_id).resolve()
        if self.root not in path.parents and path != self.root:
            raise PolicyViolation("owner directory escapes the workspace root")
        return path

    def ensure_owner_root(self, owner_id: str) -> Path:
        path = self.owner_root(owner_id)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def resolve(self, owner_id: str, relative_path: str, *, must_exist: bool = False) -> Path:
        if not relative_path or relative_path in (".", "/"):
            raise ValidationError("a relative path inside the owner workspace is required")
        if "\x00" in relative_path:
            raise ValidationError("path contains a NUL byte")
        lowered = relative_path.lower()
        if any(token in lowered for token in ("%2e", "%2f", "%5c", "%00")):
            raise PolicyViolation(
                "percent-encoded path separators are not accepted (double-decoding guard)"
            )
        candidate = Path(relative_path)
        if candidate.is_absolute():
            raise PolicyViolation("absolute paths are not accepted")
        if any(part == ".." for part in candidate.parts):
            raise PolicyViolation("path traversal is not accepted")
        owner_root = self.owner_root(owner_id)
        resolved = (owner_root / candidate).resolve()
        if resolved != owner_root and owner_root not in resolved.parents:
            raise PolicyViolation("path escapes the owner workspace")
        if must_exist and not resolved.exists():
            raise NotFound("file not found")
        return resolved

    # -- files ------------------------------------------------------------
    def write_file(self, owner_id: str, relative_path: str, content: str, *, overwrite: bool = True) -> Dict[str, object]:
        data = content.encode("utf-8")
        if len(data) > self.limits.max_file_bytes:
            raise QuotaExceeded(
                f"file exceeds the {self.limits.max_file_bytes} byte limit for a single file"
            )
        target = self.resolve(owner_id, relative_path)
        if target.exists() and not overwrite:
            raise Conflict("file already exists")
        self._check_quota(owner_id, extra_bytes=len(data))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return {"path": str(target.relative_to(self.owner_root(owner_id))), "bytes": len(data)}

    def read_file(self, owner_id: str, relative_path: str) -> str:
        target = self.resolve(owner_id, relative_path, must_exist=True)
        if not target.is_file():
            raise ValidationError("path is not a regular file")
        if target.stat().st_size > self.limits.max_file_bytes:
            raise QuotaExceeded("file exceeds the readable size limit")
        return target.read_text(encoding="utf-8")

    def delete_file(self, owner_id: str, relative_path: str) -> bool:
        target = self.resolve(owner_id, relative_path, must_exist=True)
        if target.is_dir():
            raise ValidationError("refusing to delete a directory through the file API")
        target.unlink()
        return True

    def list_files(self, owner_id: str, project: Optional[str] = None) -> List[Dict[str, object]]:
        base = self.owner_root(owner_id)
        if project:
            base = self.resolve(owner_id, project)
        if not base.exists():
            return []
        rows = []
        for path in sorted(base.rglob("*")):
            if path.is_symlink():
                rows.append({"path": str(path.relative_to(self.owner_root(owner_id))), "kind": "symlink", "bytes": 0})
                continue
            if path.is_file():
                rows.append(
                    {
                        "path": str(path.relative_to(self.owner_root(owner_id))),
                        "kind": "file",
                        "bytes": path.stat().st_size,
                    }
                )
        return rows

    def usage(self, owner_id: str) -> Dict[str, int]:
        files = 0
        total = 0
        for path in self.owner_root(owner_id).rglob("*"):
            if path.is_file() and not path.is_symlink():
                files += 1
                total += path.stat().st_size
        return {"files": files, "bytes": total}

    def _check_quota(self, owner_id: str, *, extra_bytes: int = 0, extra_files: int = 0) -> None:
        usage = self.usage(owner_id)
        if usage["bytes"] + extra_bytes > self.limits.max_total_bytes:
            raise QuotaExceeded("owner workspace byte quota exceeded")
        if usage["files"] + extra_files > self.limits.max_files:
            raise QuotaExceeded("owner workspace file-count quota exceeded")

    # -- archives ---------------------------------------------------------
    def inspect_archive(self, data: bytes, *, archive_format: str = "tar") -> List[Dict[str, object]]:
        entries: List[Dict[str, object]] = []
        if archive_format == "tar":
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as archive:
                for member in archive.getmembers():
                    self._validate_member(member.name)
                    if member.issym() or member.islnk():
                        raise PolicyViolation(f"archive member {member.name!r} is a link")
                    if not (member.isfile() or member.isdir()):
                        raise PolicyViolation(
                            f"archive member {member.name!r} is not a regular file or directory"
                        )
                    if member.size > self.limits.max_file_bytes:
                        raise QuotaExceeded(f"archive member {member.name!r} is too large")
                    entries.append({"name": member.name, "bytes": member.size, "kind": "dir" if member.isdir() else "file"})
        elif archive_format == "zip":
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                for info in archive.infolist():
                    self._validate_member(info.filename)
                    mode = (info.external_attr >> 16) & 0o170000
                    if mode == 0o120000:
                        raise PolicyViolation(f"archive member {info.filename!r} is a symlink")
                    if mode and mode not in (0o100000, 0o040000):
                        raise PolicyViolation(f"archive member {info.filename!r} is a special file")
                    if info.file_size > self.limits.max_file_bytes:
                        raise QuotaExceeded(f"archive member {info.filename!r} is too large")
                    entries.append(
                        {
                            "name": info.filename,
                            "bytes": info.file_size,
                            "kind": "dir" if info.is_dir() else "file",
                        }
                    )
        else:
            raise ValidationError("archive_format must be tar or zip")
        if len(entries) > self.limits.max_archive_entries:
            raise QuotaExceeded("archive contains too many entries")
        total = sum(int(e["bytes"]) for e in entries)
        if total > self.limits.max_archive_bytes:
            raise QuotaExceeded("archive is larger than the extraction limit")
        return entries

    @staticmethod
    def _validate_member(name: str) -> None:
        if not name or name.startswith("/") or name.startswith("\\"):
            raise PolicyViolation("archive member has an absolute path")
        if "\x00" in name:
            raise ValidationError("archive member name contains a NUL byte")
        parts = Path(name).parts
        if any(part == ".." for part in parts):
            raise PolicyViolation("archive member escapes the extraction directory")

    def extract_archive(
        self,
        owner_id: str,
        project: str,
        data: bytes,
        *,
        archive_format: str = "tar",
    ) -> Dict[str, object]:
        """Validate, then extract a build context under ``project/``."""
        if not PROJECT_RE.match(project or ""):
            raise ValidationError("invalid project name")
        entries = self.inspect_archive(data, archive_format=archive_format)
        self._check_quota(
            owner_id,
            extra_bytes=sum(int(e["bytes"]) for e in entries),
            extra_files=sum(1 for e in entries if e["kind"] == "file"),
        )
        destination = self.resolve(owner_id, project)
        destination.mkdir(parents=True, exist_ok=True)
        written = []
        if archive_format == "tar":
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as archive:
                for member in archive.getmembers():
                    if member.isdir():
                        self.resolve(owner_id, f"{project}/{member.name}").mkdir(parents=True, exist_ok=True)
                        continue
                    extracted = archive.extractfile(member)
                    if extracted is None:
                        continue
                    target = self.resolve(owner_id, f"{project}/{member.name}")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(extracted.read())
                    written.append(str(target.relative_to(self.owner_root(owner_id))))
        else:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                for info in archive.infolist():
                    if info.is_dir():
                        self.resolve(owner_id, f"{project}/{info.filename}").mkdir(parents=True, exist_ok=True)
                        continue
                    target = self.resolve(owner_id, f"{project}/{info.filename}")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(archive.read(info))
                    written.append(str(target.relative_to(self.owner_root(owner_id))))
        return {"project": project, "entries": len(entries), "written": written}


def json_dump(path: Path, payload: Dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def json_load(path: Path) -> Dict[str, object]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def safe_filename(name: str) -> str:
    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$", name or ""):
        raise ValidationError("invalid file name")
    if name in (".", ".."):
        raise ValidationError("invalid file name")
    return name


def ensure_within(path: Path, root: Path) -> Path:
    resolved = path.resolve()
    if resolved != root and root not in resolved.parents:
        raise PolicyViolation("path escapes the allowed root")
    return resolved


def cleanup_empty_dirs(root: Path) -> Iterable[str]:
    removed = []
    for path in sorted(root.rglob("*"), reverse=True):
        if path.is_dir() and not any(path.iterdir()):
            path.rmdir()
            removed.append(str(path))
    return removed
