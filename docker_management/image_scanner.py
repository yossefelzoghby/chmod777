"""Image vulnerability scanning through an approved scanner (Trivy).

What this module guarantees:

* the scan is recorded with the image **digest**, the scan time and the age of
  the scanner's vulnerability database, so a stale database is visible rather
  than implied to be current;
* a configurable deny policy refuses images with disallowed findings;
* an exception is possible only through an audited admin approval, and it names
  the digest it applies to (a re-pulled tag with a new digest is re-evaluated);
* if a scan is required and the scanner is unavailable, the result is
  ``unavailable`` and the policy fails closed;
* a clean scan is never presented as proof that an image is safe. The scanner's
  own limits are documented in the README.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional, Sequence

try:
    from .runtime_interface import PodmanError, ValidationError, utcnow
except ImportError:  # direct import
    from runtime_interface import PodmanError, ValidationError, utcnow  # type: ignore

SEVERITIES = ("CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN")


class ScanUnavailable(PodmanError):
    code = "scanner_unavailable"
    http_status = 503


@dataclass
class ScanReport:
    image_reference: str
    digest: Optional[str]
    scanned_at: datetime
    db_updated_at: Optional[datetime]
    severities: Dict[str, int]
    findings: List[Dict[str, str]]
    scanner_version: str = ""
    available: bool = True
    detail: str = ""

    @property
    def db_age_hours(self) -> Optional[float]:
        if not self.db_updated_at:
            return None
        return (self.scanned_at - self.db_updated_at).total_seconds() / 3600.0

    def as_dict(self) -> Dict[str, object]:
        return {
            "image_reference": self.image_reference,
            "digest": self.digest,
            "scanned_at": self.scanned_at.isoformat(),
            "db_updated_at": self.db_updated_at.isoformat() if self.db_updated_at else None,
            "db_age_hours": round(self.db_age_hours, 2) if self.db_age_hours is not None else None,
            "severities": dict(self.severities),
            "findings": list(self.findings[:50]),
            "finding_count": len(self.findings),
            "scanner_version": self.scanner_version,
            "available": self.available,
            "detail": self.detail,
            "caveat": "a scan does not prove an image is safe",
        }


def _parse_time(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    text = str(value).replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


class TrivyScanner:
    """Runs ``trivy image --format json`` with an allowlisted argv."""

    ALLOWED_ARGS = frozenset(
        {
            "image",
            "--format",
            "--quiet",
            "--severity",
            "--scanners",
            "--no-progress",
            "--timeout",
            "--exit-code",
        }
    )

    def __init__(
        self,
        binary: str = "/usr/bin/trivy",
        *,
        timeout: int = 300,
        runner: Optional[Callable[[Sequence[str]], subprocess.CompletedProcess]] = None,
        max_db_age_hours: float = 72.0,
    ) -> None:
        self.binary = binary
        self.timeout = timeout
        self.runner = runner
        self.max_db_age_hours = max_db_age_hours

    def _run(self, argv: Sequence[str]) -> subprocess.CompletedProcess:
        if self.runner is not None:
            return self.runner(argv)
        binary = shutil.which(self.binary)
        if binary is None:
            raise ScanUnavailable("the vulnerability scanner is not installed on this host")
        return subprocess.run(  # noqa: S603 - fixed binary, argv list, shell=False
            [binary, *argv],
            shell=False,
            capture_output=True,
            timeout=self.timeout,
            check=False,
            env={"PATH": "/usr/local/bin:/usr/bin:/bin"},
        )

    def scan(self, image_reference: str, digest: Optional[str] = None) -> ScanReport:
        if not image_reference or image_reference.startswith("-"):
            raise ValidationError("a valid image reference is required")
        argv = [
            "image",
            "--format", "json",
            "--quiet",
            "--no-progress",
            "--timeout", f"{self.timeout}s",
            image_reference,
        ]
        started = utcnow()
        try:
            completed = self._run(argv)
        except ScanUnavailable:
            return ScanReport(
                image_reference=image_reference,
                digest=digest,
                scanned_at=started,
                db_updated_at=None,
                severities={},
                findings=[],
                available=False,
                detail="scanner unavailable",
            )
        except subprocess.TimeoutExpired:
            return ScanReport(
                image_reference=image_reference,
                digest=digest,
                scanned_at=started,
                db_updated_at=None,
                severities={},
                findings=[],
                available=False,
                detail="scanner timed out",
            )
        if completed.returncode not in (0, 1):
            return ScanReport(
                image_reference=image_reference,
                digest=digest,
                scanned_at=started,
                db_updated_at=None,
                severities={},
                findings=[],
                available=False,
                detail=(completed.stderr or b"").decode("utf-8", "replace")[:300],
            )
        try:
            payload = json.loads((completed.stdout or b"{}").decode("utf-8", "replace"))
        except json.JSONDecodeError as exc:
            return ScanReport(
                image_reference=image_reference,
                digest=digest,
                scanned_at=started,
                db_updated_at=None,
                severities={},
                findings=[],
                available=False,
                detail=f"unparsable scanner output: {exc}",
            )
        severities = {severity: 0 for severity in SEVERITIES}
        findings: List[Dict[str, str]] = []
        metadata = payload.get("Metadata", {}) if isinstance(payload, dict) else {}
        for result in payload.get("Results", []) if isinstance(payload, dict) else []:
            for vuln in result.get("Vulnerabilities", []) or []:
                severity = str(vuln.get("Severity") or "UNKNOWN").upper()
                severities[severity] = severities.get(severity, 0) + 1
                findings.append(
                    {
                        "id": str(vuln.get("VulnerabilityID") or ""),
                        "package": str(vuln.get("PkgName") or ""),
                        "installed": str(vuln.get("InstalledVersion") or ""),
                        "fixed_in": str(vuln.get("FixedVersion") or ""),
                        "severity": severity,
                        "title": str(vuln.get("Title") or "")[:200],
                    }
                )
        return ScanReport(
            image_reference=image_reference,
            digest=metadata.get("RepoDigests", [None])[0] if metadata.get("RepoDigests") else digest,
            scanned_at=started,
            db_updated_at=_parse_time(metadata.get("CreatedAt")),
            severities=severities,
            findings=findings,
            scanner_version=str(metadata.get("Version") or ""),
        )


@dataclass
class ScanDecision:
    allowed: bool
    reason: str
    denied_findings: List[Dict[str, str]] = field(default_factory=list)

    def as_dict(self) -> Dict[str, object]:
        return {
            "allowed": self.allowed,
            "reason": self.reason,
            "denied_findings": self.denied_findings[:20],
        }


class ScanPolicy:
    """Deny policy plus audited admin exceptions."""

    def __init__(
        self,
        deny_severities: Sequence[str] = ("CRITICAL",),
        *,
        require_scan: bool = True,
        max_db_age_hours: float = 72.0,
        fail_closed: bool = True,
    ) -> None:
        self.deny_severities = tuple(s.upper() for s in deny_severities)
        self.require_scan = require_scan
        self.max_db_age_hours = max_db_age_hours
        self.fail_closed = fail_closed
        self._exceptions: Dict[str, Dict[str, object]] = {}
        self._audit: List[Dict[str, object]] = []

    def evaluate(self, report: ScanReport) -> ScanDecision:
        if not report.available:
            if self.require_scan and self.fail_closed:
                return ScanDecision(False, f"scan required but unavailable: {report.detail}")
            return ScanDecision(True, "scan unavailable, policy does not require it")
        age = report.db_age_hours
        if age is not None and age > self.max_db_age_hours:
            if self.require_scan and self.fail_closed:
                return ScanDecision(
                    False,
                    f"scanner database is stale ({age:.1f}h old, limit {self.max_db_age_hours}h)",
                )
        denied = [
            finding
            for finding in report.findings
            if finding["severity"] in self.deny_severities
        ]
        if denied:
            key = self._key(report)
            exception = self._exceptions.get(key)
            if exception:
                return ScanDecision(
                    True, f"denied findings covered by audited admin exception {exception['id']}"
                )
            return ScanDecision(
                False,
                f"{len(denied)} finding(s) at denied severity {', '.join(self.deny_severities)}",
                denied_findings=denied,
            )
        return ScanDecision(True, "no findings at denied severity")

    def approve_exception(
        self, report: ScanReport, actor_role: str, actor_id: str, reason: str
    ) -> Dict[str, object]:
        if actor_role != "admin":
            raise ValidationError("only an admin may approve a scan exception")
        if not reason:
            raise ValidationError("a scan exception requires a written reason")
        exception = {
            "id": f"scanexc-{len(self._exceptions) + 1}",
            "image_reference": report.image_reference,
            "digest": report.digest,
            "actor_id": actor_id,
            "reason": reason,
            "approved_at": utcnow().isoformat(),
            "findings": [f["id"] for f in report.findings][:50],
        }
        self._exceptions[self._key(report)] = exception
        self._audit.append({"action": "approve_exception", **exception})
        return exception

    def exceptions(self) -> List[Dict[str, object]]:
        return list(self._exceptions.values())

    def audit_records(self) -> List[Dict[str, object]]:
        return list(self._audit)

    @staticmethod
    def _key(report: ScanReport) -> str:
        return report.digest or report.image_reference


def rescan_required(previous: ScanReport, current_digest: Optional[str]) -> bool:
    """A new tag digest invalidates an earlier scan."""
    return bool(current_digest) and previous.digest != current_digest
