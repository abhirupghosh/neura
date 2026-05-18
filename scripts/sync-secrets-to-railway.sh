#!/usr/bin/env bash
# sync-secrets-to-railway.sh
# Reusable Infisical -> Railway secret sync.
#
# Pulls all secrets from the named Infisical environment (default: prod) and
# pushes the matching key+value into one or more Railway services. Idempotent:
# secrets already matching on Railway are skipped, and per-secret/per-service
# decisions are printed as a diff (ADD / UPDATE / SKIP / MISSING-FROM-INFISICAL).
#
# Use --dry-run first. The native Infisical -> Railway integration is the
# preferred long-term mechanism; see docs/operations/infisical-railway-sync.md.
#
# Requires: infisical (logged in), railway (logged in, project linked), jq.

set -euo pipefail

# ------------- defaults ----------------------------------------------------

DEFAULT_SERVICES=("neura-api" "neura-worker" "neura-frontend")
ENV_NAME="prod"
DRY_RUN=0
SERVICES=()

# ------------- helpers -----------------------------------------------------

usage() {
    cat <<'EOF'
sync-secrets-to-railway.sh — sync Infisical secrets into Railway services.

USAGE:
    scripts/sync-secrets-to-railway.sh [--dry-run] [--env=NAME] [--service=NAME]...

OPTIONS:
    --dry-run         Print the diff but do not write to Railway.
    --env=NAME        Infisical environment to read from. Default: prod.
    --service=NAME    Railway service to write to. Repeatable.
                      Default: neura-api, neura-worker, neura-frontend.
    -h, --help        Show this message.

EXAMPLES:
    # Dry-run against all default services
    scripts/sync-secrets-to-railway.sh --dry-run

    # Sync only neura-api
    scripts/sync-secrets-to-railway.sh --service=neura-api

    # Sync staging (only meaningful if staging holds distinct values)
    scripts/sync-secrets-to-railway.sh --env=staging --dry-run

OUTPUT:
    One line per (secret, service) tuple, prefixed with one of:
        ADD     — key missing on Railway, will be set
        UPDATE  — key present but value differs
        SKIP    — value already matches
    Plus zero or more MISSING-FROM-INFISICAL lines for keys that exist
    on Railway but not in the Infisical env (informational; no action).

REQUIREMENTS:
    - infisical CLI logged in (`infisical user get`)
    - railway CLI logged in (`railway whoami`) and linked to the right project
    - jq on PATH

Exit non-zero on the first Railway write failure.
EOF
}

log() { printf '%s\n' "$*" >&2; }
die() { log "error: $*"; exit 1; }

# Parse args
while [[ $# -gt 0 ]]; do
    case "$1" in
        -h|--help)
            usage
            exit 0
            ;;
        --dry-run)
            DRY_RUN=1
            shift
            ;;
        --env=*)
            ENV_NAME="${1#--env=}"
            shift
            ;;
        --env)
            ENV_NAME="${2:?--env requires a value}"
            shift 2
            ;;
        --service=*)
            svc="${1#--service=}"
            [[ -n "$svc" ]] || die "--service requires a non-empty value"
            SERVICES+=("$svc")
            shift
            ;;
        --service)
            svc="${2:?--service requires a value}"
            [[ -n "$svc" ]] || die "--service requires a non-empty value"
            SERVICES+=("$svc")
            shift 2
            ;;
        *)
            die "unknown argument: $1 (try --help)"
            ;;
    esac
done

if [[ ${#SERVICES[@]} -eq 0 ]]; then
    SERVICES=("${DEFAULT_SERVICES[@]}")
fi

# ------------- preflight ---------------------------------------------------

command -v infisical >/dev/null 2>&1 || die "infisical CLI not on PATH"
command -v railway >/dev/null 2>&1 || die "railway CLI not on PATH"
command -v jq >/dev/null 2>&1 || die "jq not on PATH"

if ! infisical user get token >/dev/null 2>&1; then
    die "infisical CLI is not logged in (try 'infisical login')"
fi

if ! railway whoami >/dev/null 2>&1; then
    die "railway CLI is not logged in (try 'railway login')"
fi

# Temp dir for cached JSON dumps.
TMPDIR_SYNC="$(mktemp -d)"
trap 'rm -rf "$TMPDIR_SYNC"' EXIT

# ------------- fetch infisical secrets -------------------------------------

INFISICAL_JSON="$TMPDIR_SYNC/infisical.json"
log "==> fetching Infisical secrets (env=$ENV_NAME)"
if ! infisical secrets --env="$ENV_NAME" --output=json --silent > "$INFISICAL_JSON" 2>"$TMPDIR_SYNC/infisical.err"; then
    cat "$TMPDIR_SYNC/infisical.err" >&2
    die "failed to fetch Infisical secrets"
fi

if ! jq -e 'type == "array"' "$INFISICAL_JSON" >/dev/null 2>&1; then
    die "unexpected Infisical output (not a JSON array)"
fi

infisical_count=$(jq 'length' "$INFISICAL_JSON")
log "    $infisical_count secrets in Infisical/$ENV_NAME"

# ------------- per-service sync --------------------------------------------

TOTAL_ADDED=0
TOTAL_UPDATED=0
TOTAL_SKIPPED=0

if [[ "$DRY_RUN" -eq 1 ]]; then
    log "==> DRY-RUN: no Railway writes will be performed"
fi

for service in "${SERVICES[@]}"; do
    log ""
    log "==> service: $service"

    railway_json="$TMPDIR_SYNC/railway-${service}.json"
    if ! railway variable list --service "$service" --json > "$railway_json" 2>"$TMPDIR_SYNC/railway.err"; then
        cat "$TMPDIR_SYNC/railway.err" >&2
        die "failed to list variables for service '$service' (is it linked?)"
    fi

    if ! jq -e 'type == "object"' "$railway_json" >/dev/null 2>&1; then
        die "unexpected Railway output for $service (not a JSON object)"
    fi

    # Walk Infisical secrets, decide ADD / UPDATE / SKIP.
    while IFS=$'\t' read -r key value; do
        # Existing Railway value (or empty string if absent).
        if jq -e --arg k "$key" 'has($k)' "$railway_json" >/dev/null; then
            existing=$(jq -r --arg k "$key" '.[$k]' "$railway_json")
            if [[ "$existing" == "$value" ]]; then
                printf '%-7s %s :: %s\n' "SKIP" "$service" "$key"
                TOTAL_SKIPPED=$((TOTAL_SKIPPED + 1))
                continue
            fi
            action="UPDATE"
            TOTAL_UPDATED=$((TOTAL_UPDATED + 1))
        else
            action="ADD"
            TOTAL_ADDED=$((TOTAL_ADDED + 1))
        fi

        printf '%-7s %s :: %s\n' "$action" "$service" "$key"

        if [[ "$DRY_RUN" -eq 0 ]]; then
            # Use --stdin to avoid embedding the value in argv (process list leak)
            # and to handle values containing newlines or shell metacharacters.
            if ! printf '%s' "$value" | railway variable set "$key" --service "$service" --stdin --skip-deploys >/dev/null 2>"$TMPDIR_SYNC/set.err"; then
                cat "$TMPDIR_SYNC/set.err" >&2
                die "railway variable set failed for $service :: $key"
            fi
        fi
    done < <(jq -r '.[] | [.secretKey, .secretValue] | @tsv' "$INFISICAL_JSON")

    # Informational: Railway-only keys.
    infisical_keys_file="$TMPDIR_SYNC/infisical-keys.txt"
    jq -r '.[].secretKey' "$INFISICAL_JSON" | sort -u > "$infisical_keys_file"
    while IFS= read -r rk; do
        if ! grep -Fxq -- "$rk" "$infisical_keys_file"; then
            printf '%-22s %s :: %s\n' "MISSING-FROM-INFISICAL" "$service" "$rk"
        fi
    done < <(jq -r 'keys[]' "$railway_json")
done

# ------------- summary -----------------------------------------------------

log ""
log "==> summary"
log "    $TOTAL_ADDED added, $TOTAL_UPDATED updated, $TOTAL_SKIPPED skipped"
if [[ "$DRY_RUN" -eq 1 ]]; then
    log "    (dry-run: no changes were made)"
fi
