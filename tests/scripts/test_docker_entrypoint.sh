#!/usr/bin/env bash
# Bash-level tests for scripts/docker-entrypoint.sh.
#
# Mocks `gosu`, `chown`, and `id` via a PATH shim. Each mock writes argv
# to a tracker file so we can assert what the entrypoint called. We never
# actually need root or a real docker container.
#
# Usage:
#   tests/scripts/test_docker_entrypoint.sh
#
# Exit 0 if all cases pass, non-zero otherwise.

set -uo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
SCRIPT="$REPO_ROOT/scripts/docker-entrypoint.sh"

[[ -x "$SCRIPT" ]] || {
    echo "fatal: $SCRIPT not found or not executable" >&2
    exit 2
}

ORIG_PATH="$PATH"
FAILS=0
PASSES=0

assert_contains() {
    local label="$1" haystack="$2" needle="$3"
    if [[ "$haystack" == *"$needle"* ]]; then
        echo "  pass: $label"
        PASSES=$((PASSES + 1))
    else
        echo "  FAIL: $label (missing: $needle)"
        echo "        haystack: $haystack"
        FAILS=$((FAILS + 1))
    fi
}

assert_missing() {
    local label="$1" haystack="$2" needle="$3"
    if [[ "$haystack" != *"$needle"* ]]; then
        echo "  pass: $label"
        PASSES=$((PASSES + 1))
    else
        echo "  FAIL: $label (unexpectedly found: $needle)"
        FAILS=$((FAILS + 1))
    fi
}

# ---- Mock harness ----------------------------------------------------------
# Each test creates a fresh case_dir with mock binaries:
#   - id        : prints the value of $MOCK_UID (default 0)
#   - chown     : records argv to $TRACKER, exits 0
#   - gosu      : records argv to $TRACKER then execs the remaining argv
#                 so we can verify the CMD ran with the right args
# PATH is prepended with $case_dir/bin so the mocks win.

setup_case() {
    case_dir="$(mktemp -d)"
    mkdir -p "$case_dir/bin"
    TRACKER="$case_dir/tracker"
    : > "$TRACKER"

    cat > "$case_dir/bin/id" <<'SH'
#!/usr/bin/env bash
# Honour `id -u` only; everything else passthrough.
if [[ "${1:-}" == "-u" ]]; then
    echo "${MOCK_UID:-0}"
    exit 0
fi
exec /usr/bin/id "$@"
SH
    chmod +x "$case_dir/bin/id"

    cat > "$case_dir/bin/chown" <<SH
#!/usr/bin/env bash
echo "chown \$*" >> "$TRACKER"
exit 0
SH
    chmod +x "$case_dir/bin/chown"

    cat > "$case_dir/bin/gosu" <<SH
#!/usr/bin/env bash
echo "gosu \$*" >> "$TRACKER"
# Exec the remaining argv past the user spec so the CMD really runs.
shift  # drop "neura:neura"
exec "\$@"
SH
    chmod +x "$case_dir/bin/gosu"

    export PATH="$case_dir/bin:$ORIG_PATH"
}

teardown_case() {
    export PATH="$ORIG_PATH"
    rm -rf "$case_dir"
}

# ---- Cases -----------------------------------------------------------------

echo
echo "Case 1: running as root, volume dir exists -> bounded chown + gosu"
setup_case
export MOCK_UID=0
volume_dir="$case_dir/vol"
mkdir -p "$volume_dir"
export prototype_asset_dir="$volume_dir"
out="$("$SCRIPT" echo hello-world 2>&1)" || true
tracker="$(cat "$TRACKER")"
assert_contains "chown invoked" "$tracker" "chown neura:neura $volume_dir"
assert_missing "recursive chown not invoked by default" "$tracker" "chown -R"
assert_contains "gosu invoked" "$tracker" "gosu neura:neura"
assert_contains "CMD forwarded by gosu" "$out" "hello-world"
assert_contains "log line: volume_chown start" "$out" "action=start"
assert_contains "log line: volume_chown ok" "$out" "event=volume_chown"
assert_contains "log line: ok action" "$out" "action=ok"
teardown_case

echo
echo "Case 2: running as root, volume dir missing -> chown skipped, gosu still runs"
setup_case
export MOCK_UID=0
export prototype_asset_dir="$case_dir/does-not-exist"
out="$("$SCRIPT" echo hi-missing 2>&1)" || true
tracker="$(cat "$TRACKER")"
assert_missing "chown not invoked" "$tracker" "chown -R"
assert_contains "gosu still invoked" "$tracker" "gosu neura:neura"
assert_contains "CMD forwarded" "$out" "hi-missing"
assert_contains "log line: skipped_missing_dir" "$out" "action=skipped_missing_dir"
teardown_case

echo
echo "Case 3: running as non-root -> chown skipped, no gosu (direct exec)"
setup_case
export MOCK_UID=1000
volume_dir="$case_dir/vol"
mkdir -p "$volume_dir"
export prototype_asset_dir="$volume_dir"
out="$("$SCRIPT" echo non-root-cmd 2>&1)" || true
tracker="$(cat "$TRACKER")"
assert_missing "chown not invoked (non-root)" "$tracker" "chown -R"
assert_missing "gosu not invoked (non-root)" "$tracker" "gosu neura:neura"
assert_contains "CMD ran directly" "$out" "non-root-cmd"
assert_contains "log line: skipped_already_nonroot" "$out" "action=skipped_already_nonroot"
teardown_case

echo
echo "Case 4: CMD args with multiple tokens forwarded correctly"
setup_case
export MOCK_UID=0
volume_dir="$case_dir/vol"
mkdir -p "$volume_dir"
export prototype_asset_dir="$volume_dir"
out="$("$SCRIPT" sh -c 'echo "alpha beta gamma"' 2>&1)" || true
assert_contains "multi-token CMD ran" "$out" "alpha beta gamma"
teardown_case

echo
echo "Case 5: recursive chown remains available behind explicit opt-in"
setup_case
export MOCK_UID=0
export NEURA_RECURSIVE_VOLUME_CHOWN=1
volume_dir="$case_dir/vol"
mkdir -p "$volume_dir"
export prototype_asset_dir="$volume_dir"
out="$("$SCRIPT" echo recursive-opt-in 2>&1)" || true
tracker="$(cat "$TRACKER")"
assert_contains "bounded chown invoked first" "$tracker" "chown neura:neura $volume_dir"
assert_contains "recursive chown invoked when opted in" "$tracker" "chown -R neura:neura $volume_dir"
assert_contains "CMD forwarded" "$out" "recursive-opt-in"
assert_contains "recursive log emitted" "$out" "event=volume_chown_recursive"
unset NEURA_RECURSIVE_VOLUME_CHOWN
teardown_case

# ---- Summary ---------------------------------------------------------------

echo
echo "------------------------------------------------------------"
echo "Passes: $PASSES   Fails: $FAILS"
if [[ "$FAILS" -gt 0 ]]; then
    exit 1
fi
exit 0
