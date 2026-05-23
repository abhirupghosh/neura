# Prototype shotgun — storage durability

Shotgun runs persist generated PNGs through `LocalFilesystemImageStorage`,
which writes to `settings.prototype_asset_dir` (`./var/prototype-assets`
by default) and exposes them under `/static/prototypes/<run_id>/v<i>.png`
via FastAPI `StaticFiles`.

## The hazard: ephemeral container filesystems

Railway containers (and most PaaS hosts) reset the local filesystem on
every redeploy. The `prototypes` table rows survive — they live in the
design-system Postgres — but the variant PNGs they reference disappear,
and the `<img>` tags 404. The user sees the row count and feedback UI
but no images. This is the second root cause of [NEURA-532][neura-532].

The frontend now degrades gracefully (a "image unavailable" placeholder
replaces the blank box) but the operator action below is what restores
images across redeploys.

[neura-532]: https://linear.app/platform/issue/NEURA-532

## Operator runbook — Railway Volume

The lowest-touch durable fix is a Railway Volume mounted at the same
path the storage backend writes to. No code changes required; the
storage backend keeps writing to `prototype_asset_dir`, the volume
keeps the bytes across redeploys, the same URL keeps working.

```bash
# One-time: provision the volume and attach to the neura-api service.
# Replace <project-id> / <env-id> if you're not in the default
# neura context.
railway volume create \
  --name prototype-assets \
  --service neura-api \
  --mount-path /app/var/prototype-assets

# Verify it's attached:
railway volume list --service neura-api
```

Then set the prototype-asset directory to that mount path so the storage
backend writes inside the volume. In Infisical (`prod` environment):

```
prototype_asset_dir=/app/var/prototype-assets
```

(The default value `./var/prototype-assets` lands at `/app/var/prototype-assets`
once `WORKDIR /app` resolves; explicit absolute paths are clearer.)

## Volume permission gotcha

**Symptom:** shotgun runs fail with `[Errno 13] Permission denied:
'/app/var/prototype-assets/<run-id>'`. The variants don't render and the
Shotgun panel shows a red error banner.

**Why:** Railway Volumes (and most PaaS bind mounts) are attached as
`root:root` at the mount path, regardless of the image's `USER`
directive. The neura-api container's Dockerfile drops to uid 1000
(`neura`) before the CMD runs, so the first `mkdir` of a per-run
subdirectory under the volume mount returns `EACCES`.

**Fix:** the image uses a runtime entrypoint
(`scripts/docker-entrypoint.sh`) that starts as root, `chown -R`s the
volume mount to `neura:neura`, and then drops privileges via `gosu`
before exec'ing the CMD. Idempotent — re-running on a healthy volume is
a no-op. Tracked under [NEURA-532][neura-532].

**If you add a second volume** (e.g. a future build-artifact cache or
upload directory), apply the same pattern: extend the entrypoint to
`chown` the new mount path. Don't bypass by running the whole container
as root — the CLI tooling (`claude`, `codex`) refuses
`--dangerously-skip-permissions` from uid 0.

## Future: S3 / Cloudflare R2 backend

The `ImageStorage` protocol in `shotgun/storage.py` was designed for
swap. When R2 is provisioned, drop a second class alongside
`LocalFilesystemImageStorage`:

```python
class R2ImageStorage:
    def __init__(self, *, bucket: str, public_base: str, ...): ...
    async def put(self, *, run_id, variant_index, content, content_type): ...
```

It returns absolute URLs (`https://r2.example.com/proto/<id>/v0.png`),
which `rewriteAssetUrl` in `frontend/src/lib/design-system/asset-url.ts`
already passes through untouched. No frontend change required.
