"""Dockerfile / Containerfile CRUD inside an owner's workspace.

Only files inside the authenticated owner's workspace can be created, read,
updated or deleted. Names and relative paths are validated, content size is
bounded, and every file gets an internal id that is independent of its display
name (display names are never used for authorisation).

The manager does **not** claim that parsing a Dockerfile makes it safe: any
``RUN`` instruction executes code during a build. Build policy lives in
:mod:`image_manager` (trusted lab mode) and, for untrusted code, the brief's
requirement is a dedicated per-tenant QEMU/KVM worker VM, which is out of scope
for this module and documented in the README.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, List, Optional

try:
    from .runtime_interface import NotFound, ValidationError
    from .workspace_manager import PROJECT_RE, WorkspaceManager, json_dump, json_load, safe_filename
except ImportError:  # direct import
    from runtime_interface import NotFound, ValidationError  # type: ignore
    from workspace_manager import (  # type: ignore
        PROJECT_RE,
        WorkspaceManager,
        json_dump,
        json_load,
        safe_filename,
    )

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
INSTRUCTION_RE = re.compile(r"^\s*([A-Za-z]+)\b")
MAX_CONTENT_BYTES = 256 * 1024
META_DIR = ".chmod777"
META_FILE = "dockerfiles.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class DockerfileRecord:
    internal_id: str
    owner_id: str
    project: str
    name: str
    relative_path: str
    bytes: int
    created_at: str
    updated_at: str
    version: int = 1

    def as_dict(self) -> Dict[str, object]:
        return {
            "internal_id": self.internal_id,
            "owner_id": self.owner_id,
            "project": self.project,
            "name": self.name,
            "relative_path": self.relative_path,
            "bytes": self.bytes,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "version": self.version,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, object]) -> "DockerfileRecord":
        return cls(
            internal_id=str(data["internal_id"]),
            owner_id=str(data["owner_id"]),
            project=str(data["project"]),
            name=str(data["name"]),
            relative_path=str(data["relative_path"]),
            bytes=int(data["bytes"]),  # type: ignore[arg-type]
            created_at=str(data["created_at"]),
            updated_at=str(data["updated_at"]),
            version=int(data.get("version", 1)),  # type: ignore[arg-type]
        )


class DockerfileManager:
    def __init__(self, workspace: WorkspaceManager) -> None:
        self.workspace = workspace

    # -- validation -------------------------------------------------------
    @staticmethod
    def validate_content(content: str) -> Dict[str, object]:
        if not isinstance(content, str) or not content.strip():
            raise ValidationError("Dockerfile content is required")
        encoded = content.encode("utf-8")
        if len(encoded) > MAX_CONTENT_BYTES:
            raise ValidationError("Dockerfile content is too large")
        if "\x00" in content:
            raise ValidationError("Dockerfile content contains a NUL byte")
        instructions: List[str] = []
        for line in content.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            match = INSTRUCTION_RE.match(stripped)
            if match:
                instructions.append(match.group(1).upper())
        if not instructions:
            raise ValidationError("Dockerfile has no instructions")
        if "FROM" not in instructions:
            raise ValidationError("Dockerfile must contain a FROM instruction")
        if instructions[0] != "FROM":
            raise ValidationError("the first Dockerfile instruction must be FROM")
        return {
            "instructions": instructions,
            "bytes": len(encoded),
            "stages": instructions.count("FROM"),
        }

    # -- metadata store ---------------------------------------------------
    def _meta_path(self, owner_id: str):
        return self.workspace.owner_root(owner_id) / META_DIR / META_FILE

    def _load(self, owner_id: str) -> Dict[str, DockerfileRecord]:
        raw = json_load(self._meta_path(owner_id))
        return {
            key: DockerfileRecord.from_dict(value)
            for key, value in (raw.get("records") or {}).items()
        }

    def _save(self, owner_id: str, records: Dict[str, DockerfileRecord]) -> None:
        json_dump(
            self._meta_path(owner_id),
            {"records": {k: v.as_dict() for k, v in records.items()}},
        )

    # -- CRUD -------------------------------------------------------------
    def create_dockerfile(
        self,
        owner_id: str,
        name: str,
        content: str,
        project: str = "default",
        relative_path: Optional[str] = None,
    ) -> DockerfileRecord:
        safe_filename(name)
        if not PROJECT_RE.match(project or ""):
            raise ValidationError("invalid project name")
        self.validate_content(content)
        records = self._load(owner_id)
        for record in records.values():
            if record.project == project and record.name == name:
                raise ValidationError("a Dockerfile with that name already exists in this project")
        filename = relative_path or name
        path = f"{project}/{filename}"
        self.workspace.write_file(owner_id, path, content)
        now = _now()
        record = DockerfileRecord(
            internal_id=f"df-{uuid.uuid4()}",
            owner_id=owner_id,
            project=project,
            name=name,
            relative_path=path,
            bytes=len(content.encode("utf-8")),
            created_at=now,
            updated_at=now,
        )
        records[record.internal_id] = record
        self._save(owner_id, records)
        return record

    def list_dockerfiles(self, owner_id: str, project: Optional[str] = None) -> List[DockerfileRecord]:
        records = list(self._load(owner_id).values())
        if project:
            records = [r for r in records if r.project == project]
        return sorted(records, key=lambda r: (r.project, r.name))

    def _get(self, owner_id: str, internal_id: str) -> DockerfileRecord:
        record = self._load(owner_id).get(internal_id)
        if record is None:
            raise NotFound("Dockerfile not found")
        return record

    def read_dockerfile(self, owner_id: str, internal_id: str) -> Dict[str, object]:
        record = self._get(owner_id, internal_id)
        content = self.workspace.read_file(owner_id, record.relative_path)
        return {**record.as_dict(), "content": content}

    def update_dockerfile(self, owner_id: str, internal_id: str, content: str) -> DockerfileRecord:
        self.validate_content(content)
        records = self._load(owner_id)
        record = records.get(internal_id)
        if record is None:
            raise NotFound("Dockerfile not found")
        self.workspace.write_file(owner_id, record.relative_path, content)
        record.bytes = len(content.encode("utf-8"))
        record.updated_at = _now()
        record.version += 1
        records[internal_id] = record
        self._save(owner_id, records)
        return record

    def delete_dockerfile(self, owner_id: str, internal_id: str) -> bool:
        records = self._load(owner_id)
        record = records.pop(internal_id, None)
        if record is None:
            raise NotFound("Dockerfile not found")
        try:
            self.workspace.delete_file(owner_id, record.relative_path)
        except NotFound:
            pass
        self._save(owner_id, records)
        return True

    def build_context(self, owner_id: str, internal_id: str) -> Dict[str, object]:
        """Describe the approved build context for a Dockerfile."""
        record = self._get(owner_id, internal_id)
        root = self.workspace.resolve(owner_id, record.project)
        files = [
            row
            for row in self.workspace.list_files(owner_id, record.project)
            if row["kind"] == "file"
        ]
        return {
            "internal_id": record.internal_id,
            "dockerfile": record.relative_path,
            "context_dir": str(root),
            "files": len(files),
            "bytes": sum(int(f["bytes"]) for f in files),
        }
