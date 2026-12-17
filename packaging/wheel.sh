#!/bin/sh
# Builds the package with the build system uv.lock pins, by hash:
#
#   packaging/wheel.sh [what `uv build` takes, e.g. --wheel --out-dir dist]
#
# A bare `uv build` takes the newest hatchling there is, at that moment. Every
# release is built with this: PyPI's files, the Mac app and the image.
set -eu
cd "$(dirname "$0")/.."
pins=$(mktemp)
trap 'rm -f "$pins"' EXIT
uv export --quiet --frozen --only-group build --no-emit-project --format requirements-txt >"$pins"
uv build --build-constraints "$pins" --require-hashes "$@"
