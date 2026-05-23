#!/usr/bin/env bash
# Clone production Railway Postgres into a non-production preview Postgres.
#
# This script reads DATABASE_PUBLIC_URL from the source and target Railway
# Postgres services, then pg_dump/pg_restore's the source into the target.
# It refuses to restore into production or into the same database URL.

set -euo pipefail

PROJECT_ID="${RAILWAY_PROJECT_ID:-8d9d7787-150f-449f-b5b7-df10a367fc41}"
SOURCE_ENV="production"
SOURCE_POSTGRES_SERVICE="Postgres"
TARGET_ENV=""
TARGET_POSTGRES_SERVICE="Postgres"
DRY_RUN=0
YES=0
KEEP_DUMP=0
RUN_MIGRATIONS=1
ALEMBIC_CONFIG="src/neura/db/migrations/alembic.ini"

usage() {
    cat <<'EOF'
seed-preview-postgres-from-production.sh - clone production Postgres into a preview Postgres.

USAGE:
    scripts/seed-preview-postgres-from-production.sh --preview-env=ENV [options]

OPTIONS:
    --preview-env=ENV          Required. Railway preview environment name or id to restore into.
    --project=PROJECT_ID       Railway project id. Defaults to neura.
    --source-env=ENV           Source environment. Defaults to production.
    --source-service=NAME      Source Postgres service. Defaults to Postgres.
    --target-service=NAME      Target Postgres service. Defaults to Postgres.
    --alembic-config=PATH      Alembic config to apply after restore.
                               Defaults to src/neura/db/migrations/alembic.ini.
    --skip-migrations          Restore data only; do not apply Alembic head.
    --dry-run                  Resolve and validate inputs, but do not dump or restore.
    --yes                      Skip the interactive confirmation prompt.
    --keep-dump                Keep the temporary pg_dump file for debugging.
    -h, --help                 Show this help.

REQUIREMENTS:
    - railway CLI authenticated to Neura Railway
    - jq
    - pg_dump, pg_restore, and psql from postgresql-client
    - uv, unless --skip-migrations is used
    - DATABASE_PUBLIC_URL enabled on both source and target Postgres services

SAFETY:
    The target environment must not be production. The source and target
    DATABASE_PUBLIC_URL values must be different. The restore uses --clean and
    will replace the preview database contents. By default, the current branch's
    Alembic migrations are applied to the preview database after restore.
EOF
}

log() { printf '%s\n' "$*" >&2; }
die() { log "error: $*"; exit 1; }

while [[ $# -gt 0 ]]; do
    case "$1" in
        -h|--help)
            usage
            exit 0
            ;;
        --preview-env=*)
            TARGET_ENV="${1#--preview-env=}"
            shift
            ;;
        --preview-env)
            TARGET_ENV="${2:?--preview-env requires a value}"
            shift 2
            ;;
        --project=*)
            PROJECT_ID="${1#--project=}"
            shift
            ;;
        --project)
            PROJECT_ID="${2:?--project requires a value}"
            shift 2
            ;;
        --source-env=*)
            SOURCE_ENV="${1#--source-env=}"
            shift
            ;;
        --source-env)
            SOURCE_ENV="${2:?--source-env requires a value}"
            shift 2
            ;;
        --source-service=*)
            SOURCE_POSTGRES_SERVICE="${1#--source-service=}"
            shift
            ;;
        --source-service)
            SOURCE_POSTGRES_SERVICE="${2:?--source-service requires a value}"
            shift 2
            ;;
        --target-service=*)
            TARGET_POSTGRES_SERVICE="${1#--target-service=}"
            shift
            ;;
        --target-service)
            TARGET_POSTGRES_SERVICE="${2:?--target-service requires a value}"
            shift 2
            ;;
        --alembic-config=*)
            ALEMBIC_CONFIG="${1#--alembic-config=}"
            shift
            ;;
        --alembic-config)
            ALEMBIC_CONFIG="${2:?--alembic-config requires a value}"
            shift 2
            ;;
        --skip-migrations)
            RUN_MIGRATIONS=0
            shift
            ;;
        --dry-run)
            DRY_RUN=1
            shift
            ;;
        --yes)
            YES=1
            shift
            ;;
        --keep-dump)
            KEEP_DUMP=1
            shift
            ;;
        *)
            die "unknown argument: $1 (try --help)"
            ;;
    esac
done

[[ -n "$TARGET_ENV" ]] || die "--preview-env is required"

case "$TARGET_ENV" in
    production|prod|d4efa663-0f44-45e0-9d10-17fa82745f6c)
        die "refusing to restore into production"
        ;;
esac

if [[ "$TARGET_ENV" == "$SOURCE_ENV" ]]; then
    die "source and target environments must differ"
fi

command -v railway >/dev/null 2>&1 || die "railway CLI not on PATH"
command -v jq >/dev/null 2>&1 || die "jq not on PATH"
command -v pg_dump >/dev/null 2>&1 || die "pg_dump not on PATH"
command -v pg_restore >/dev/null 2>&1 || die "pg_restore not on PATH"
command -v psql >/dev/null 2>&1 || die "psql not on PATH"
if [[ "$RUN_MIGRATIONS" -eq 1 ]]; then
    command -v uv >/dev/null 2>&1 || die "uv not on PATH; install uv or pass --skip-migrations"
    [[ -f "$ALEMBIC_CONFIG" ]] || die "Alembic config not found: $ALEMBIC_CONFIG"
fi

TMPDIR_SEED="$(mktemp -d)"
cleanup() {
    if [[ "$KEEP_DUMP" -eq 1 ]]; then
        log "kept dump directory: $TMPDIR_SEED"
    else
        rm -rf "$TMPDIR_SEED"
    fi
}
trap cleanup EXIT

railway_vars() {
    local env_name="$1"
    local service_name="$2"
    local output_file="$3"

    if ! railway variable list \
        --project "$PROJECT_ID" \
        --environment "$env_name" \
        --service "$service_name" \
        --json > "$output_file" 2>"$TMPDIR_SEED/railway.err"; then
        cat "$TMPDIR_SEED/railway.err" >&2
        die "failed to read variables for $service_name in $env_name"
    fi

    jq -e 'type == "object"' "$output_file" >/dev/null \
        || die "unexpected Railway variable payload for $service_name in $env_name"
}

public_database_url() {
    local file="$1"
    jq -r '.DATABASE_PUBLIC_URL // empty' "$file"
}

environment_name() {
    local file="$1"
    jq -r '.RAILWAY_ENVIRONMENT_NAME // empty' "$file"
}

log "==> resolving Railway Postgres variables"
source_json="$TMPDIR_SEED/source-postgres.json"
target_json="$TMPDIR_SEED/target-postgres.json"
railway_vars "$SOURCE_ENV" "$SOURCE_POSTGRES_SERVICE" "$source_json"
railway_vars "$TARGET_ENV" "$TARGET_POSTGRES_SERVICE" "$target_json"

source_url="$(public_database_url "$source_json")"
target_url="$(public_database_url "$target_json")"
target_env_name="$(environment_name "$target_json")"

[[ -n "$source_url" ]] || die "$SOURCE_ENV/$SOURCE_POSTGRES_SERVICE is missing DATABASE_PUBLIC_URL"
[[ -n "$target_url" ]] || die "$TARGET_ENV/$TARGET_POSTGRES_SERVICE is missing DATABASE_PUBLIC_URL"
[[ "$source_url" != "$target_url" ]] || die "source and target database URLs are identical"

case "$target_env_name" in
    production|prod)
        die "target Railway environment resolved to production"
        ;;
esac

log "    source: $SOURCE_ENV/$SOURCE_POSTGRES_SERVICE"
log "    target: ${target_env_name:-$TARGET_ENV}/$TARGET_POSTGRES_SERVICE"
log "    restore mode: replace target preview database contents"
if [[ "$RUN_MIGRATIONS" -eq 1 ]]; then
    log "    migration mode: apply Alembic head from $ALEMBIC_CONFIG"
else
    log "    migration mode: skipped"
fi

if [[ "$DRY_RUN" -eq 1 ]]; then
    log "==> dry-run complete; no dump or restore performed"
    exit 0
fi

if [[ "$YES" -ne 1 ]]; then
    printf 'This will replace data in preview environment "%s". Continue? [y/N] ' "${target_env_name:-$TARGET_ENV}" >&2
    read -r answer
    case "$answer" in
        y|Y|yes|YES) ;;
        *) die "aborted" ;;
    esac
fi

dump_file="$TMPDIR_SEED/production.dump"

log "==> checking target connectivity"
psql "$target_url" -v ON_ERROR_STOP=1 -c 'select 1' >/dev/null

log "==> dumping production Postgres"
pg_dump \
    --format=custom \
    --no-owner \
    --no-acl \
    --file "$dump_file" \
    "$source_url"

log "==> restoring into preview Postgres"
pg_restore \
    --clean \
    --if-exists \
    --no-owner \
    --no-acl \
    --single-transaction \
    --dbname "$target_url" \
    "$dump_file"

if [[ "$RUN_MIGRATIONS" -eq 1 ]]; then
    log "==> applying branch Alembic migrations to preview Postgres"
    DATABASE_URL="$target_url" DATABASE_DIALECT=postgres \
        uv run alembic -c "$ALEMBIC_CONFIG" upgrade head
fi

log "==> verifying preview database"
psql "$target_url" -v ON_ERROR_STOP=1 -c 'select 1' >/dev/null
log "done"
