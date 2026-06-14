"""Public, origin-isolated document share service (``share.neura.abhirupghosh.com``).

A minimal standalone ASGI app — separate Railway service, separate domain —
whose only job is to serve ``public`` hosted documents (rendered + sanitized)
with no authentication. Running it on its own origin means user-uploaded HTML
can never reach the main Neura app's cookies or session, even if a script
slipped past sanitization + CSP.

It shares the main app's Postgres (read-only access to ``documents``) and S3
bucket, but mounts none of the main app's routes. Deploy with the root
``Dockerfile`` and start command ``uvicorn neura.share.app:app`` +
``NEURA_SKIP_ALEMBIC=1`` (it owns no migrations).
"""

from __future__ import annotations
