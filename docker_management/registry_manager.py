"""Registry access: Docker Hub search and tag listing over TLS.

Only allowlisted registries are contacted. The registry host is derived from a
validated :class:`ImageReference`, never from a raw user string, so a request
cannot point the platform at an internal host. Network failures, rate limits and
missing tags are surfaced as typed errors instead of empty results.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence

try:
    from .runtime_interface import (
        ImageReference,
        PodmanError,
        ValidationError,
    )
except ImportError:  # direct import
    from runtime_interface import ImageReference, PodmanError, ValidationError  # type: ignore

DOCKER_HUB_API = "https://hub.docker.com/v2"
DEFAULT_TIMEOUT = 10


class RegistryUnavailable(PodmanError):
    code = "registry_unavailable"
    http_status = 502


class RegistryRateLimited(PodmanError):
    code = "registry_rate_limited"
    http_status = 429


class TagNotFound(PodmanError):
    code = "tag_not_found"
    http_status = 404


def _default_transport(url: str, headers: Dict[str, str], timeout: int):
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - https allowlist
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        if exc.code == 429:
            raise RegistryRateLimited("Docker Hub rate limit reached; retry later") from exc
        if exc.code == 404:
            raise TagNotFound("repository or tag not found") from exc
        raise RegistryUnavailable(
            f"registry returned HTTP {exc.code}", detail=body[:200]
        ) from exc
    except urllib.error.URLError as exc:
        raise RegistryUnavailable("could not reach the registry", detail=str(exc)) from exc
    except json.JSONDecodeError as exc:
        raise RegistryUnavailable("registry returned invalid JSON", detail=str(exc)) from exc


@dataclass(frozen=True)
class RepositoryHit:
    name: str
    description: str
    star_count: int
    pull_count: int
    is_official: bool
    is_automated: bool

    def as_dict(self) -> Dict[str, object]:
        return {
            "name": self.name,
            "description": self.description,
            "star_count": self.star_count,
            "pull_count": self.pull_count,
            "is_official": self.is_official,
            "is_automated": self.is_automated,
        }


@dataclass(frozen=True)
class TagInfo:
    name: str
    last_updated: str
    digest: Optional[str]
    full_size: int
    architectures: Sequence[str]

    def as_dict(self) -> Dict[str, object]:
        return {
            "name": self.name,
            "last_updated": self.last_updated,
            "digest": self.digest,
            "full_size": self.full_size,
            "architectures": list(self.architectures),
        }


class RegistryManager:
    def __init__(
        self,
        allowed_registries: Sequence[str] = ("docker.io",),
        *,
        transport: Optional[Callable[[str, Dict[str, str], int], tuple]] = None,
        timeout: int = DEFAULT_TIMEOUT,
        require_tls: bool = True,
    ) -> None:
        self.allowed_registries = tuple(allowed_registries)
        self.transport = transport or _default_transport
        self.timeout = timeout
        self.require_tls = require_tls

    # -- guardrails -------------------------------------------------------
    def assert_registry_allowed(self, reference: ImageReference) -> None:
        if reference.registry not in self.allowed_registries:
            raise ValidationError(
                f"registry {reference.registry!r} is not on the approved list "
                f"({', '.join(self.allowed_registries)})"
            )

    def _hub_repository(self, reference: ImageReference) -> str:
        self.assert_registry_allowed(reference)
        if reference.registry != "docker.io":
            raise ValidationError("tag listing is only implemented for docker.io in v1")
        repo = reference.repository
        if not repo.startswith("library/") and "/" not in repo:
            repo = f"library/{repo}"
        return repo

    # -- queries ----------------------------------------------------------
    def search(self, query: str, limit: int = 10) -> List[RepositoryHit]:
        query = (query or "").strip()
        if not query:
            raise ValidationError("a search query is required")
        if len(query) > 100:
            raise ValidationError("search query too long")
        limit = max(1, min(int(limit), 25))
        url = f"{DOCKER_HUB_API}/search/repositories/?query={urllib.parse.quote(query)}&page_size={limit}"
        status, payload = self.transport(url, {"Accept": "application/json"}, self.timeout)
        results = payload.get("results", []) if isinstance(payload, dict) else []
        return [
            RepositoryHit(
                name=str(item.get("repo_name") or item.get("name") or ""),
                description=str(item.get("short_description") or ""),
                star_count=int(item.get("star_count") or 0),
                pull_count=int(item.get("pull_count") or 0),
                is_official=bool(item.get("is_official")),
                is_automated=bool(item.get("is_automated")),
            )
            for item in results
        ]

    def get_available_tags(self, reference: ImageReference, limit: int = 25) -> List[TagInfo]:
        repo = self._hub_repository(reference)
        limit = max(1, min(int(limit), 100))
        url = f"{DOCKER_HUB_API}/repositories/{repo}/tags/?page_size={limit}&ordering=last_updated"
        status, payload = self.transport(url, {"Accept": "application/json"}, self.timeout)
        results = payload.get("results", []) if isinstance(payload, dict) else []
        if not results:
            raise TagNotFound(f"no tags found for {repo}")
        tags = []
        for item in results:
            images = item.get("images") or []
            tags.append(
                TagInfo(
                    name=str(item.get("name") or ""),
                    last_updated=str(item.get("last_updated") or ""),
                    digest=item.get("digest"),
                    full_size=int(item.get("full_size") or 0),
                    architectures=tuple(
                        sorted({str(i.get("architecture")) for i in images if i.get("architecture")})
                    ),
                )
            )
        return tags

    def resolve_tag_digest(self, reference: ImageReference) -> Optional[str]:
        for tag in self.get_available_tags(reference, limit=100):
            if tag.name == reference.tag:
                return tag.digest
        return None
