#!/usr/bin/env bash
# Bash-level tests for scripts/sync-secrets-to-railway.sh.
#
# Uses PATH-prepended mock binaries that record argv to a tracker file and
# return canned JSON. No real network, no real Infisical/Railway calls.
#
# Usage:
#   tests/scripts/test_sync_secrets_to_railway.sh
#
# Exit 0 if all cases pass, non-zero otherwise.

set -uo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
SCRIPT="$REPO_ROOT/scripts/sync-secrets-to-railway.sh"

[[ -x "$SCRIPT" ]] || { echo "fatal: $SCRIPT not found or not executable" >&2; exit 2; }

ORIG_PATH="$PATH"
FAILS=0
PASSES=0

assert() {
    local label="$1" actual="$2" expected="$3"
    if [[ "$actual" == "$expected" ]]; then
        echo "  pass: $label"
        PASSES=$((PASSES + 1))
    else
        echo "  FAIL: $label"
        echo "        expected: $expected"
        echo "        actual:   $actual"
        FAILS=$((FAILS + 1))
    fi
}

assert_contains() {
    local label="$1" haystack="$2" needle="$3"
    if [[ "$haystack" == *"$needle"* ]]; then
        echo "  pass: $label"
        PASSES=$((PASSES + 1))
    else
        echo "  FAIL: $label (missing: $needle)"
        FAILS=$((FAILS + 1))
    fi
}

# ---- Mock harness ----------------------------------------------------------
# Each test creates a fresh `case_dir` with mock `infisical` and `railway`
# binaries. The mocks read fixtures from $FAKE_DIR and write argv to
# $FAKE_TRACKER. These env vars are exported before invoking the script.

setup_case() {
    case_dir="$(mktemp -d)"
    mkdir -p "$case_dir/bin"

    # Fixtures
    cat > "$case_dir/infisical.json" <<'JSON'
[
  {"secretKey": "FOO", "secretValue": "foo-value"},
  {"secretKey": "BAR", "secretValue": "bar-value"},
  {"secretKey": "BAZ", "secretValue": "baz-value"}
]
JSON

    # neura-api Railway state:
    #   FOO matches  -> SKIP
    #   BAR differs  -> UPDATE
    #   BAZ absent   -> ADD
    #   EXTRA absent on Infisical -> MISSING-FROM-INFISICAL
    cat > "$case_dir/railway-neura-api.json" <<'JSON'
{
  "FOO": "foo-value",
  "BAR": "bar-old-value",
  "EXTRA": "extra-value"
}
JSON

    # Mock infisical
    cat > "$case_dir/bin/infisical" <<'MOCK'
#!/usr/bin/env bash
echo "infisical $*" >> "$FAKE_TRACKER"
case "${1:-}" in
    user)   exit 0 ;;
    secrets) cat "$FAKE_DIR/infisical.json"; exit 0 ;;
    *) echo "unexpected infisical args: $*" >&2; exit 99 ;;
esac
MOCK
    chmod +x "$case_dir/bin/infisical"

    # Mock railway
    cat > "$case_dir/bin/railway" <<'MOCK'
#!/usr/bin/env bash
echo "railway $*" >> "$FAKE_TRACKER"
case "${1:-}" in
    whoami) echo "Logged in as test@example.com"; exit 0 ;;
    variable|variables)
        cmd="$1"
        shift
        subcmd="${1:-list}"
        wants_set=0
        if [[ "$subcmd" == "set" ]]; then wants_set=1; fi

        svc=""
        for ((i=1; i<=$#; i++)); do
            if [[ "${!i}" == "--service" ]]; then
                next=$((i+1))
                svc="${!next}"
            fi
        done

        if [[ "$wants_set" -eq 1 ]]; then
            # Drain stdin so callers using --stdin can write without SIGPIPE.
            cat >/dev/null 2>&1 || true
            echo "set ok"
            exit 0
        fi

        fixture="$FAKE_DIR/railway-${svc}.json"
        if [[ -f "$fixture" ]]; then
            cat "$fixture"
            exit 0
        fi
        echo "{}"  # unknown service -> empty
        exit 0
        ;;
    *) echo "unexpected railway args: $*" >&2; exit 99 ;;
esac
MOCK
    chmod +x "$case_dir/bin/railway"

    export FAKE_DIR="$case_dir"
    export FAKE_TRACKER="$case_dir/tracker.log"
    : > "$FAKE_TRACKER"
    export PATH="$case_dir/bin:$ORIG_PATH"
}

teardown_case() {
    rm -rf "$case_dir"
    unset FAKE_DIR FAKE_TRACKER
    export PATH="$ORIG_PATH"
}

echo "=== test_sync_secrets_to_railway ==="

# --- Case 1: --dry-run produces a diff but does NOT call `railway variable set`.
echo
echo "case: --dry-run produces a diff but does not write"
setup_case
output=$("$SCRIPT" --dry-run --service=neura-api 2>&1)
exit_code=$?
assert "exit 0 on dry-run" "$exit_code" "0"
assert_contains "ADD line for BAZ" "$output" "ADD     neura-api :: BAZ"
assert_contains "UPDATE line for BAR" "$output" "UPDATE  neura-api :: BAR"
assert_contains "SKIP line for FOO" "$output" "SKIP    neura-api :: FOO"
assert_contains "MISSING-FROM-INFISICAL for EXTRA" "$output" "MISSING-FROM-INFISICAL neura-api :: EXTRA"
if grep -q 'railway variable set ' "$FAKE_TRACKER" 2>/dev/null; then
    echo "  FAIL: dry-run invoked railway variable set"
    FAILS=$((FAILS + 1))
else
    echo "  pass: dry-run did not call railway variable set"
    PASSES=$((PASSES + 1))
fi
teardown_case

# --- Case 2: live run writes exactly the ADD + UPDATE keys.
echo
echo "case: live run writes for ADD and UPDATE, not for SKIP"
setup_case
output=$("$SCRIPT" --service=neura-api 2>&1)
exit_code=$?
assert "exit 0 on live run" "$exit_code" "0"
set_calls=$(grep -c 'railway variable set ' "$FAKE_TRACKER" || true)
assert "two railway set calls" "$set_calls" "2"
tracker_text="$(cat "$FAKE_TRACKER")"
assert_contains "BAZ set call" "$tracker_text" "railway variable set BAZ --service neura-api"
assert_contains "BAR set call" "$tracker_text" "railway variable set BAR --service neura-api"
assert_contains "summary added=1"  "$output" "1 added"
assert_contains "summary updated=1" "$output" "1 updated"
assert_contains "summary skipped=1" "$output" "1 skipped"
teardown_case

# --- Case 3: empty --service= value is rejected.
echo
echo "case: empty --service= exits non-zero"
setup_case
"$SCRIPT" --dry-run --service= >/dev/null 2>&1
exit_code=$?
if [[ "$exit_code" -ne 0 ]]; then
    echo "  pass: empty --service= rejected (exit $exit_code)"
    PASSES=$((PASSES + 1))
else
    echo "  FAIL: empty --service= accepted (exit 0)"
    FAILS=$((FAILS + 1))
fi
teardown_case

# --- Case 4: --help exits 0 and prints USAGE.
echo
echo "case: --help works"
output=$("$SCRIPT" --help 2>&1)
exit_code=$?
assert "help exit 0" "$exit_code" "0"
assert_contains "help banner mentions USAGE" "$output" "USAGE:"
assert_contains "help mentions --dry-run" "$output" "--dry-run"

# ---- Summary ---------------------------------------------------------------

echo
echo "=== results: $PASSES passed, $FAILS failed ==="
[[ "$FAILS" -eq 0 ]] || exit 1
exit 0
