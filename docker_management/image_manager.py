"""Image management: local listing, search, inspect, pull, build, remove.

Everything goes through the typed Podman adapter, so image operations inherit the
same allowlist, timeout, output bound and rootless requirement as the rest of the
container layer. References are fully qualified before use
(``docker.io/library/nginx:1.27``) so short-name resolution can never pick an
unexpected registry.

Ownership: this manager is constructed for one tenant identity, whose Podman
storage is private. Local image search therefore only ever sees that tenant's
storage. Removing an image is refused while a container still references it, and
never touches another tenant's storage because there is none reachable from here.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, List, Optional, Sequence

try:
    from .registry_manager import RegistryManager
    from .runtime_interface import (
        CommandResult,
        ImageInfo,
        ImageReference,
        Job,
        JobError,
        NotFound,
        PodmanError,
        PodmanUnavailable,
        PolicyViolation,
        ValidationError,
    )
    from .workspace_manager import WorkspaceManager
except ImportError:  # direct import
    from registry_manager import RegistryManager  # type: ignore
    from runtime_interface import (  # type: ignore
        CommandResult,
        ImageInfo,
        ImageReference,
        Job,
        JobError,
        NotFound,
        PodmanError,
        PodmanUnavailable,
        PolicyViolation,
        ValidationError,
    )
    from workspace_manager import WorkspaceManager  # type: ignore


def _parse_time(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    text = value.replace("Z", "+00:00")
    for fmt in (None,):
        try:
            parsed = datetime.fromisoformat(text)
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    for pattern in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S %z", "%Y-%m-%d %H:%M:%S"):
        try:
            parsed = datetime.strptime(value, pattern)
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


@dataclass
class ImageManager:
    runtime: object
    owner_id: str
    tenant_id: str
    registry: RegistryManager
    workspace: WorkspaceManager
    jobs: Dict[str, Job] = field(default_factory=dict)
    _owned: Dict[str, str] = field(default_factory=dict)  # reference -> image id

    # -- helpers ----------------------------------------------------------
    def _json(self, result: CommandResult) -> object:
        if not result.ok:
            raise PodmanError(
                "podman command failed",
                detail=(result.stderr or result.stdout)[:400],
            )
        try:
            return json.loads(result.stdout or "[]")
        except json.JSONDecodeError as exc:
            raise PodmanError("podman returned unparsable JSON", detail=str(exc)) from exc

    def _image_rows(self) -> List[Dict[str, object]]:
        payload = self._json(self.runtime.run(["image", "ls", "--format", "json"]))
        if isinstance(payload, dict):
            payload = payload.get("images", [])
        return list(payload or [])

    # -- local listing ----------------------------------------------------
    def list_images(self) -> List[ImageInfo]:
        images: List[ImageInfo] = []
        for row in self._image_rows():
            reference = self._reference_from_row(row)
            images.append(
                ImageInfo(
                    image_id=str(row.get("Id") or row.get("ID") or ""),
                    reference=reference,
                    digest=(row.get("Digest") or None),
                    size_bytes=int(row.get("Size") or 0),
                    created_at=_parse_time(row.get("CreatedAt") or row.get("Created")),
                    architecture=row.get("Architecture") or None,
                    owner_id=self.owner_id,
                    repository=str(row.get("Repository") or ""),
                    tag=str(row.get("Tag") or ""),
                )
            )
        return images

    def _reference_from_row(self, row: Dict[str, object]) -> str:
        repository = str(row.get("Repository") or "")
        tag = str(row.get("Tag") or "")
        if repository in ("", "<none>"):
            return str(row.get("Id") or row.get("ID") or "")
        return f"{repository}:{tag}" if tag and tag != "<none>" else repository

    def search_local_images(self, query: str) -> List[ImageInfo]:
        needle = (query or "").lower().strip()
        if not needle:
            raise ValidationError("a search term is required")
        return [
            image
            for image in self.list_images()
            if needle in image.reference.lower() or needle in image.image_id.lower()
        ]

    def inspect_image(self, reference: str) -> Dict[str, object]:
        parsed = ImageReference.parse(reference)
        result = self.runtime.run(
            ["image", "inspect", "--format", "json", str(parsed)]
        )
        if not result.ok:
            if "no such" in (result.stderr or "").lower():
                raise NotFound("image not found")
            raise PodmanError("image inspect failed", detail=result.stderr[:300])
        payload = self._json(result)
        record = payload[0] if isinstance(payload, list) and payload else payload
        if not isinstance(record, dict):
            raise PodmanError("unexpected image inspect payload")
        digests = record.get("Digests") or []
        return {
            "reference": str(parsed),
            "image_id": str(record.get("Id") or ""),
            "digest": digests[0] if digests else None,
            "size_bytes": int(record.get("Size") or 0),
            "created_at": record.get("Created"),
            "architecture": record.get("Architecture"),
            "os": record.get("Os"),
            "labels": (record.get("Labels") or {}),
            "owner_id": self.owner_id,
        }

    def image_exists(self, reference: str) -> bool:
        parsed = ImageReference.parse(reference)
        result = self.runtime.run(["image", "exists", str(parsed)])
        return result.ok

    # -- mutation ---------------------------------------------------------
    def remove_image(self, reference: str, *, force: bool = False) -> Dict[str, object]:
        parsed = ImageReference.parse(reference)
        dependents = self.containers_using(str(parsed))
        if dependents:
            raise PolicyViolation(
                "image is still referenced by containers; remove them first",
                detail=",".join(dependents),
            )
        args = ["image", "rm"]
        if force:
            args.append("--force")
        args.append(str(parsed))
        result = self.runtime.run(args)
        if not result.ok:
            if "no such" in (result.stderr or "").lower():
                raise NotFound("image not found")
            raise PodmanError("image remove failed", detail=result.stderr[:300])
        self._owned.pop(str(parsed), None)
        return {"removed": str(parsed), "output": result.stdout.strip()[:400]}

    def containers_using(self, reference: str) -> List[str]:
        result = self.runtime.run(
            ["ps", "--all", "--format", "json", "--filter", f"ancestor={reference}"]
        )
        if not result.ok:
            return []
        try:
            rows = json.loads(result.stdout or "[]")
        except json.JSONDecodeError:
            return []
        return [str(row.get("Id") or row.get("ID") or "") for row in rows or []]

    # -- pull -------------------------------------------------------------
    def pull_image(self, reference: str, *, timeout: float = 300.0) -> Job:
        parsed = ImageReference.parse(reference)
        self.registry.assert_registry_allowed(parsed)
        if not parsed.tag and not parsed.digest:
            raise ValidationError("pulling requires an explicit tag or digest")
        job = Job(
            job_id=f"job-{uuid.uuid4()}",
            kind="pull",
            owner_id=self.owner_id,
            state="running",
            started_at=datetime.now(timezone.utc),
        )
        job.progress.append(f"pulling {parsed}")
        self.jobs[job.job_id] = job
        result = self.runtime.run(["pull", str(parsed)], timeout=timeout)
        job.finished_at = datetime.now(timezone.utc)
        if result.ok:
            job.state = "succeeded"
            job.progress.extend(
                line for line in result.stdout.splitlines() if line.strip()
            )
            job.result = {"reference": str(parsed), "simulated": result.simulated}
            self._owned[str(parsed)] = str(parsed)
        else:
            job.state = "failed"
            job.error = (result.stderr or result.stdout)[-4000:]
            job.progress.append(job.error)
        return job

    def get_pull_status(self, job_id: str) -> Dict[str, object]:
        job = self.jobs.get(job_id)
        if job is None or job.kind != "pull":
            raise NotFound("pull job not found")
        return job.as_dict()

    # -- build ------------------------------------------------------------
    def build_image(
        self,
        dockerfile_path: str,
        tag: str,
        context_dir: str,
        *,
        build_args: Optional[Dict[str, str]] = None,
        timeout: float = 600.0,
        network: str = "none",
    ) -> Job:
        if network not in ("none",):
            raise PolicyViolation("builds run without network access in the trusted lab policy")
        parsed_tag = ImageReference.parse(tag)
        self.registry.assert_registry_allowed(parsed_tag)
        if not parsed_tag.tag:
            raise ValidationError("the build tag must include an explicit tag")
        # The build context must be inside the owner's workspace.
        context = self.workspace.resolve(self.owner_id, context_dir, must_exist=True)
        dockerfile = self.workspace.resolve(self.owner_id, dockerfile_path, must_exist=True)
        if context not in dockerfile.parents and dockerfile.parent != context:
            raise ValidationError("the Dockerfile must live inside the build context")
        job = Job(
            job_id=f"job-{uuid.uuid4()}",
            kind="build",
            owner_id=self.owner_id,
            state="running",
            started_at=datetime.now(timezone.utc),
        )
        self.jobs[job.job_id] = job
        args = [
            "build",
            "--file", str(dockerfile),
            "--tag", str(parsed_tag),
            "--network", network,
            "--pull=false",
        ]
        for key, value in (build_args or {}).items():
            if any(hint in key.upper() for hint in ("PASSWORD", "TOKEN", "SECRET", "KEY")):
                raise PolicyViolation("secret build arguments are not accepted; use a secret mount")
            args.extend(["--build-arg", f"{key}={value}"])
        args.append(str(context))
        result = self.runtime.run(args, timeout=timeout)
        job.finished_at = datetime.now(timezone.utc)
        if result.ok:
            job.state = "succeeded"
            job.progress.extend(line for line in result.stdout.splitlines() if line.strip())
            job.result = {"reference": str(parsed_tag), "simulated": result.simulated}
            self._owned[str(parsed_tag)] = str(parsed_tag)
        else:
            job.state = "failed"
            job.error = (result.stderr or result.stdout)[-4000:]
            job.progress.append(job.error)
        return job

    def get_build_status(self, job_id: str) -> Dict[str, object]:
        job = self.jobs.get(job_id)
        if job is None or job.kind != "build":
            raise NotFound("build job not found")
        return job.as_dict()

    def stream_build_logs(self, job_id: str, offset: int = 0, limit: int = 200) -> Dict[str, object]:
        job = self.jobs.get(job_id)
        if job is None or job.kind != "build":
            raise NotFound("build job not found")
        lines = job.progress[offset : offset + limit]
        return {
            "job_id": job_id,
            "state": job.state,
            "offset": offset,
            "next_offset": offset + len(lines),
            "lines": lines,
        }

    def cancel_job(self, job_id: str) -> Dict[str, object]:
        job = self.jobs.get(job_id)
        if job is None:
            raise NotFound("job not found")
        if job.state in ("succeeded", "failed"):
            raise JobError("job already finished")
        job.cancelled = True
        job.state = "cancelled"
        job.finished_at = datetime.now(timezone.utc)
        return job.as_dict()

    # -- registry passthrough --------------------------------------------
    def search_dockerhub(self, query: str, limit: int = 10) -> List[Dict[str, object]]:
        return [hit.as_dict() for hit in self.registry.search(query, limit=limit)]

    def get_available_tags(self, reference: str, limit: int = 25) -> List[Dict[str, object]]:
        parsed = ImageReference.parse(reference)
        return [tag.as_dict() for tag in self.registry.get_available_tags(parsed, limit=limit)]


def format_job(job: Job) -> str:
    return (
        f"{job.kind} {job.job_id} {job.state}"
        + (f" error={job.error}" if job.error else "")
    )
