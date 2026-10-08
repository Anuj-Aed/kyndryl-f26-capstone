#!/bin/sh
set -eu

manifest="docker/portauth/source.sha256"
temporary_dir="$(mktemp -d)"
trap 'rm -rf "${temporary_dir}"' EXIT

{
  find vendor/portauth/portauth-issuer/src \
    vendor/portauth/portauth-engine/src \
    vendor/portauth/portauth-db/migrations \
    vendor/portauth/opa/policies \
    -type f -print
  printf '%s\n' \
    vendor/portauth/portauth-issuer/package.json \
    vendor/portauth/portauth-issuer/package-lock.json \
    vendor/portauth/portauth-engine/package.json \
    vendor/portauth/portauth-engine/package-lock.json
} | LC_ALL=C sort >"${temporary_dir}/actual-files"

sed 's/^[0-9a-f]\{64\}  //' "${manifest}" |
  LC_ALL=C sort >"${temporary_dir}/manifest-files"

if ! diff -u "${temporary_dir}/manifest-files" "${temporary_dir}/actual-files"; then
  echo "PortAuth source file list does not match ${manifest}." >&2
  exit 1
fi

if command -v sha256sum >/dev/null 2>&1; then
  sha256sum -c "${manifest}"
elif command -v shasum >/dev/null 2>&1; then
  shasum -a 256 -c "${manifest}"
else
  echo "PortAuth source verification requires sha256sum or shasum." >&2
  exit 1
fi
