#!/usr/bin/env bash
# Build a platform-specific, hash-verified offline bundle for the laptop installer.
set -euo pipefail
umask 077
root="$(git rev-parse --show-toplevel)"
bundle="${1:-$root/dist/employee-cli}"
[[ ! -e "$bundle" ]] || { echo 'Refusing to overwrite an existing bundle.' >&2; exit 1; }
mkdir -p "$bundle/wheels"
bundle="$(cd "$bundle" && pwd)"
cp "$root/employee-cli/requirements.lock" "$bundle/requirements.lock"
uv build --wheel "$root/employee-cli" --out-dir "$bundle/wheels"
uv run --no-project --with pip==26.0.1 python -m pip download \
  --only-binary=:all: --require-hashes --no-deps \
  -r "$bundle/requirements.lock" -d "$bundle/wheels"
uv run --no-project python - "$bundle" <<'PY'
import hashlib
import pathlib
import sys

bundle = pathlib.Path(sys.argv[1])
wheel, = bundle.glob("wheels/neura_employee-*.whl")
digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
with (bundle / "requirements.lock").open("a") as lock:
    lock.write(f"\nneura-employee==0.1.0 --hash=sha256:{digest}\n")
digest = hashlib.sha256((bundle / "requirements.lock").read_bytes()).hexdigest()
(bundle / "requirements.lock.sha256").write_text(digest + "\n")
print("Approved release digest must be delivered independently: " + digest)
PY
