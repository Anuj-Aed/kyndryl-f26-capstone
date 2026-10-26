#!/usr/bin/env bash
set -euo pipefail

readonly PORTAUTH_REPOSITORY="https://github.com/kyndryl-open-source/aiagent-portable-authorization.git"
readonly PORTAUTH_COMMIT="53328ce3a28e958316da378c9d97dbccdb974234"

repository_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
checkout_dir="${repository_root}/vendor/portauth"

if [[ -L "${checkout_dir}" ]]; then
  echo "Refusing to use symbolic link: ${checkout_dir}" >&2
  exit 1
fi

if [[ -e "${checkout_dir}" && ! -d "${checkout_dir}/.git" ]]; then
  if [[ ! -d "${checkout_dir}" ]] ||
    find "${checkout_dir}" -mindepth 1 -print -quit | grep -q .; then
    echo "Refusing to replace non-empty non-Git path: ${checkout_dir}" >&2
    exit 1
  fi
fi

if [[ ! -d "${checkout_dir}/.git" ]]; then
  mkdir -p "${checkout_dir}"
  git -C "${checkout_dir}" init --quiet
  git -C "${checkout_dir}" remote add origin "${PORTAUTH_REPOSITORY}"
fi

origin_url="$(git -C "${checkout_dir}" remote get-url origin)"
if [[ "${origin_url}" != "${PORTAUTH_REPOSITORY}" ]]; then
  echo "Refusing to use unexpected PortAuth origin: ${origin_url}" >&2
  exit 1
fi

if [[ -n "$(git -C "${checkout_dir}" status --porcelain --untracked-files=all)" ]]; then
  echo "Refusing to overwrite local changes in ${checkout_dir}" >&2
  exit 1
fi

if ! git -C "${checkout_dir}" cat-file -e "${PORTAUTH_COMMIT}^{commit}" 2>/dev/null; then
  git -C "${checkout_dir}" fetch --depth 1 origin "${PORTAUTH_COMMIT}"
fi

# The manifest hashes LF content and the files are copied into Linux images,
# so never let a Windows autocrlf setting rewrite the checkout.
git -C "${checkout_dir}" config core.autocrlf false
git -C "${checkout_dir}" checkout --quiet --detach "${PORTAUTH_COMMIT}"
# Rewrite every file from the index: an earlier checkout made with autocrlf=true
# left CRLF copies that `git status` considers clean.
git -C "${checkout_dir}" checkout-index --all --force

actual_commit="$(git -C "${checkout_dir}" rev-parse HEAD)"
if [[ "${actual_commit}" != "${PORTAUTH_COMMIT}" ]]; then
  echo "PortAuth checkout verification failed: expected ${PORTAUTH_COMMIT}, got ${actual_commit}" >&2
  exit 1
fi

(
  cd "${repository_root}"
  ./docker/portauth/verify-source.sh >/dev/null
)

echo "PortAuth is pinned at ${actual_commit}."
