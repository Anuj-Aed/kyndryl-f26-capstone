"""Fail if Compose images, Docker bases, PortAuth sources, requirements, or actions are not pinned."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHA256 = re.compile(r"^[0-9a-f]{64}$")
COMMIT = re.compile(r"^[0-9a-f]{40}$")
REQUIREMENT = re.compile(r"^[A-Za-z0-9_.-]+(\[[A-Za-z0-9_,.-]+\])?==[A-Za-z0-9_.+!-]+$")
LOCAL_BUILD_IMAGES = {"portauth-odoo:local"}


class PinPolicyError(ValueError):
    """A runtime image or source reference is not reproducibly pinned."""


def validate_image_reference(reference: str, origin: str) -> None:
    if ":latest" in reference or reference.endswith(":latest"):
        raise PinPolicyError(f"{origin}: floating latest tag is not allowed")
    if reference.count("@sha256:") != 1:
        raise PinPolicyError(f"{origin}: image must include an @sha256 digest")
    image, digest = reference.rsplit("@sha256:", 1)
    if not image or not SHA256.fullmatch(digest):
        raise PinPolicyError(f"{origin}: image digest must be 64 lowercase hexadecimal characters")


def _compose_files(root: Path) -> list[Path]:
    patterns = ("docker-compose*.yml", "docker-compose*.yaml", "compose*.yml", "compose*.yaml")
    return sorted({path for pattern in patterns for path in root.glob(pattern)})


def _dockerfiles(root: Path) -> list[Path]:
    return sorted(
        path
        for path in (root / "docker").rglob("*")
        if path.is_file() and (path.name == "Dockerfile" or path.name.endswith(".Dockerfile"))
    )


def _check_compose(root: Path) -> None:
    compose_paths = _compose_files(root)
    compose = (root / "docker-compose.yml").read_text(encoding="utf-8")
    image_count = 0
    source_commit_values: list[tuple[str, str]] = []
    for path in compose_paths:
        text = path.read_text(encoding="utf-8")
        name = str(path.relative_to(root))
        for image in re.findall(r"^\s*image:\s*([^\s#]+)", text, re.MULTILINE):
            if image not in LOCAL_BUILD_IMAGES:
                validate_image_reference(image, name)
            image_count += 1
        source_commit_values += [
            (name, value) for value in re.findall(r"PORTAUTH_SOURCE_COMMIT:\s*(\S+)", text)
        ]
    if not image_count:
        raise PinPolicyError("docker-compose.yml: no images found")
    pinned_commit = re.search(r"^\s*commit:\s*&portauth-commit\s+([0-9a-f]+)\s*$", compose, re.MULTILINE)
    if not pinned_commit or not COMMIT.fullmatch(pinned_commit.group(1)):
        raise PinPolicyError("docker-compose.yml: PortAuth source must use a full 40-character commit")
    if not source_commit_values:
        raise PinPolicyError("docker-compose.yml: PORTAUTH_SOURCE_COMMIT must be passed as *portauth-commit")
    for name, value in source_commit_values:
        if value != "*portauth-commit":
            raise PinPolicyError(f"{name}: PORTAUTH_SOURCE_COMMIT must be *portauth-commit, not {value}")


def _check_dockerfiles(root: Path) -> None:
    dockerfiles = _dockerfiles(root)
    if not dockerfiles:
        raise PinPolicyError("docker/: no Dockerfiles found")
    for path in dockerfiles:
        for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            match = re.match(r"^\s*FROM\s+(?:(?:--platform=\S+)\s+)?(\S+)", line, re.IGNORECASE)
            if match:
                validate_image_reference(match.group(1), f"{path.relative_to(root)}:{line_number}")

    portauth_dockerfiles = 0
    for path in dockerfiles:
        content = path.read_text(encoding="utf-8")
        if "vendor/portauth" not in content:
            continue
        portauth_dockerfiles += 1
        if "ARG PORTAUTH_SOURCE_COMMIT" not in content:
            raise PinPolicyError(
                f"{path.relative_to(root)}: PortAuth build must declare ARG PORTAUTH_SOURCE_COMMIT"
            )
    if not portauth_dockerfiles:
        raise PinPolicyError("docker/: no PortAuth Dockerfiles found")


def _check_source_manifest(root: Path) -> None:
    manifest = root / "docker" / "portauth" / "source.sha256"
    entries: list[str] = []
    for line_number, line in enumerate(manifest.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        match = re.fullmatch(r"([0-9a-f]{64})  (.+)", line)
        if not match:
            raise PinPolicyError(f"{manifest.relative_to(root)}:{line_number}: invalid SHA-256 manifest entry")
        entries.append(match.group(2))
    if not entries or len(entries) != len(set(entries)):
        raise PinPolicyError("docker/portauth/source.sha256: entries must be non-empty and unique")


def _check_requirements(root: Path) -> None:
    requirements = root / "requirements.txt"
    for line_number, line in enumerate(requirements.read_text(encoding="utf-8").splitlines(), start=1):
        if line.strip() and not line.lstrip().startswith("#") and not REQUIREMENT.fullmatch(line.strip()):
            raise PinPolicyError(f"requirements.txt:{line_number}: requirement must be pinned with ==")


def _check_workflows(root: Path) -> None:
    workflows = sorted((root / ".github" / "workflows").glob("*.yml"))
    workflows += sorted((root / ".github" / "workflows").glob("*.yaml"))
    for path in workflows:
        for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            match = re.search(r"\buses:\s*([^\s#]+)", line)
            if match and not match.group(1).startswith("./"):
                reference = match.group(1).rsplit("@", 1)
                if len(reference) != 2 or not re.fullmatch(r"[0-9a-f]{40}", reference[1]):
                    raise PinPolicyError(
                        f"{path.relative_to(root)}:{line_number}: GitHub Actions must be pinned to a full commit SHA"
                    )


def check_repository(root: Path = ROOT) -> None:
    _check_compose(root)
    _check_dockerfiles(root)
    _check_source_manifest(root)
    _check_requirements(root)
    _check_workflows(root)


def main() -> int:
    try:
        check_repository()
    except (OSError, PinPolicyError) as exc:
        print(f"Pin policy failed: {exc}", file=sys.stderr)
        return 1
    print("PASS: Compose images, Docker bases, PortAuth sources, and workflow actions are pinned.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
