#!/usr/bin/env bash
# docker-entrypoint.sh — fix volume ownership before dropping privileges.
#
# Railway Volumes (and most PaaS bind mounts) attach as root:root at the
# mount path, regardless of what the image's USER directive says. The
# container then tries to mkdir under that path as uid 1000 (neura) and
# the kernel says EACCES.
#
# Fix: enter as root, chown the mount to neura:neura, then drop privileges
# via gosu and exec the original CMD. If we're already running as a
# non-root user (local dev, `docker run --user`) the chown is skipped.
#
# Idempotent — re-running on a healthy volume is a no-op.
#
# See docs/operations/volume-permissions.md for the why.

set -euo pipefail

# Default matches the Railway volume mount path documented in
# src/neura/design_system/docs/shotgun_storage_durability.md.
PROTOTYPE_ASSET_DIR="${prototype_asset_dir:-/app/var/prototype-assets}"
TARGET_USER="neura"
TARGET_GROUP="neura"

log() {
    # Single-line key=value record so Railway log search can pick it up.
    printf 'docker-entrypoint event=%s path=%s uid=%s action=%s\n' \
        "$1" "$PROTOTYPE_ASSET_DIR" "$(id -u)" "$2" >&2
}

current_uid="$(id -u)"

if [[ "$current_uid" -eq 0 ]]; then
    if [[ -d "$PROTOTYPE_ASSET_DIR" ]]; then
        # Recursive chown is safe — the volume only contains files we own
        # semantically (prototype run outputs). Worst case it's a no-op.
        if chown -R "${TARGET_USER}:${TARGET_GROUP}" "$PROTOTYPE_ASSET_DIR"; then
            log volume_chown ok
        else
            log volume_chown failed
            echo "docker-entrypoint: chown failed on $PROTOTYPE_ASSET_DIR" >&2
            exit 1
        fi
    else
        log volume_chown skipped_missing_dir
    fi
else
    # Already non-root — usually local `docker run --user` or a dev shell.
    # We cannot chown, but we also don't need to: the host bind mount is
    # presumably already owned correctly.
    log privilege_drop skipped_already_nonroot
fi

# Drop privileges and exec the CMD. `exec` replaces this shell so signals
# (SIGTERM from Railway) reach uvicorn directly.
if [[ "$current_uid" -eq 0 ]]; then
    log exec_cmd via_gosu
    exec gosu "${TARGET_USER}:${TARGET_GROUP}" "$@"
else
    log exec_cmd direct
    exec "$@"
fi
