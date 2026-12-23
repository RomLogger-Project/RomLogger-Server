#!/bin/sh
# Android display receiver <-> real Server API (synthetic). Usage: run.sh <clean Android checkout>
# DATABASE_URL: disposable PostgreSQL 16 database; it is migrated to head here.
# PYTHON: interpreter with requirements.txt + tests deps (default python3). GRADLE_ARGS: optional.
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
root=$(CDPATH= cd -- "$here/../../.." && pwd)
android=$(CDPATH= cd -- "$1" && pwd)
: "${DATABASE_URL:?disposable database required}"
py=$(command -v "${PYTHON:-python3}")
target="$android/core/src/test/kotlin/io/github/zawa356/romlogger/core/remote/display/LiveDisplayDeliveryE2ETest.kt"
echo "server $(git -C "$root" rev-parse HEAD) / android $(git -C "$android" rev-parse HEAD)"
(cd "$root" && "$py" -m product_v1.migrate upgrade)
trap 'rm -f "$target"' EXIT
cp "$here/LiveDisplayDeliveryE2ETest.kt" "$target"
cd "$android"
# shellcheck disable=SC2086
DISPLAY_E2E_PEER="$py $here/peer.py" ./gradlew ${GRADLE_ARGS:-} :core:test --rerun \
  --tests '*.remote.display.LiveDisplayDeliveryE2ETest' --console=plain
