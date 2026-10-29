"""Fail if Compose images, Docker bases, or PortAuth sources are not pinned."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHA256 = re.compile(r"^[0-9a-f]{64}$")
COMMIT = re.compile(r"^[0-9a-f]{40}$")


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


def check_repository(root: Path = ROOT) -> None:
    compose = (root / "docker-compose.yml").read_text(encoding="utf-8")
    compose_images = re.findall(r"^\s*image:\s*([^\s#]+)", compose, re.MULTILINE)
    if not compose_images:
        raise PinPolicyError("docker-compose.yml: no images found")
    for image in compose_images:
        validate_image_reference(image, "docker-compose.yml")

    dockerfiles = sorted(path for path in (root / "docker").rglob("*")
                         if path.is_file() and (path.name == "Dockerfile" or path.name.endswith(".Dockerfile")))
    if not dockerfiles:
        raise PinPolicyError("docker/: no Dockerfiles found")
    for path in dockerfiles:
        for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            match = re.match(r"^\s*FROM\s+(?:(?:--platform=\S+)\s+)?(\S+)", line, re.IGNORECASE)
            if match:
                validate_image_reference(match.group(1), f"{path.relative_to(root)}:{line_number}")

    pinned_commit = re.search(r"^\s*commit:\s*&portauth-commit\s+([0-9a-f]+)\s*$", compose, re.MULTILINE)
    if not pinned_commit or not COMMIT.fullmatch(pinned_commit.group(1)):
        raise PinPolicyError("docker-compose.yml: PortAuth source must use a full 40-character commit")
    if not re.search(r"PORTAUTH_SOURCE_COMMIT:\s*\*portauth-commit\b", compose):
        raise PinPolicyError("docker-compose.yml: both PortAuth builds must consume the pinned source commit")

    dockerfiles_using_source = 0
    for path in dockerfiles:
        content = path.read_text(encoding="utf-8")
        if "ARG PORTAUTH_SOURCE_COMMIT" in content:
            dockerfiles_using_source += 1
            if 'org.opencontainers.image.revision="${PORTAUTH_SOURCE_COMMIT}"' not in content:
                raise PinPolicyError(f"{path.relative_to(root)}: missing pinned source revision label")
    if dockerfiles_using_source < 2:
        raise PinPolicyError("PortAuth issuer and engine must consume the pinned source commit")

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
