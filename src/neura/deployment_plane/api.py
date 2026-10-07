"""Authenticated advisory API. HTTP receipts are always operator-reported."""

from __future__ import annotations

import hmac
from collections.abc import Callable, Coroutine
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import AwareDatetime

from neura.config import get_settings
from neura.db.repositories.deployment_plane_repo import (
    DeploymentPlaneRepository,
    PlaneAccessDeniedError,
    PlaneNotFoundError,
    ReceiptConflictError,
)
from neura.db.repositories.user_repo import UserRepository
from neura.deployment_plane.models import (
    ConfigRecord,
    DeploymentPlaneConfig,
    ObservationInput,
    ObservationPage,
    ObservationRecord,
    PlaneSnapshot,
    ProducerIdentity,
    ReleaseDetail,
    ReleaseInput,
    ReleasePage,
    ReleaseRecord,
)
from neura.deployment_plane.provenance import (
    AssessmentPage,
    AssessmentRecord,
    DeploymentProvenanceRepository,
    EvaluationInput,
    RegistrationInput,
    RegistrationPage,
    RegistrationRecord,
)
from neura.server.api_auth import get_rate_limiter

_bearer = HTTPBearer(auto_error=False)


class PlaneRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def bounded_handler(request: Request) -> Response:
            # Bound bytes before JSON decoding, including chunked requests.
            body = bytearray()
            async for chunk in request.stream():
                body.extend(chunk)
                if len(body) > 65536:
                    raise HTTPException(413, "Deployment plane payload exceeds 64 KiB")
            request._body = bytes(body)
            try:
                return await handler(request)
            except PlaneAccessDeniedError as exc:
                raise HTTPException(404, "Project or resource not found") from exc
            except PlaneNotFoundError as exc:
                raise HTTPException(404, "Resource not found") from exc
            except ReceiptConflictError as exc:
                raise HTTPException(409, "Receipt identity already has different content") from exc
            except RequestValidationError:
                return JSONResponse(status_code=422, content={"detail": "Invalid plane payload"})
            except ValueError as exc:
                raise HTTPException(422, "Invalid deployment plane input") from exc

        return bounded_handler


def plane_repository(request: Request) -> DeploymentPlaneRepository:
    ctx = getattr(request.app.state, "ctx", None)
    db = getattr(ctx, "db_pool", None)
    if db is None or not db.pool:
        raise HTTPException(503, "Deployment history database unavailable")
    return DeploymentPlaneRepository(db)


async def plane_actor(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> str:
    if credentials is None:
        raise HTTPException(401, "Authenticated identity required")
    repo = plane_repository(request)
    users = UserRepository(repo._db)
    settings = get_settings()
    token = credentials.credentials
    if not token.isascii() or len(token) > 512:
        raise HTTPException(401, "Invalid identity")
    shared = settings.API_AUTH_TOKEN
    user = None
    if shared and hmac.compare_digest(token, shared):
        key = settings.PROXY_IDENTITY_SIGNING_KEY
        signed_id = request.headers.get("x-user-id", "")
        signature = request.headers.get("x-user-id-signature", "")
        if not key or key == shared or not signed_id or len(signed_id) > 36:
            raise HTTPException(401, "Dedicated signed identity required")
        expected = hmac.new(key.encode(), signed_id.encode(), "sha256").hexdigest()
        if not signature.isascii() or not hmac.compare_digest(expected, signature):
            raise HTTPException(401, "Invalid signed identity")
        # No email adoption, user creation, forwarded-role trust or missing-DB fallback.
        user = await users.get_by_id(signed_id)
        if user is None:
            user = await users.get_by_auth_user_id(signed_id)
        if request.headers.get("x-user-is-active", "true").lower() in {"false", "0", "no"}:
            raise HTTPException(403, "Inactive identity")
    else:
        user = await users.get_by_api_token(token)
    if user is None or not user.is_active:
        raise HTTPException(401, "Invalid identity")
    if not get_rate_limiter().is_allowed(f"deployment-plane:{user.id}"):
        raise HTTPException(429, "Rate limit exceeded")
    request.state.user = user
    return user.id


async def plane_member(
    project_id: str,
    actor: Annotated[str, Depends(plane_actor)],
    repo: Annotated[DeploymentPlaneRepository, Depends(plane_repository)],
) -> str:
    await repo.authorize(project_id, actor)
    return actor


Actor = Annotated[str, Depends(plane_member)]
Repo = Annotated[DeploymentPlaneRepository, Depends(plane_repository)]
Limit = Annotated[int, Query(ge=1, le=100)]
Before = Annotated[int | None, Query(ge=1)]

deployment_plane_router = APIRouter(
    prefix="/api/projects/{project_id}/deployment-plane",
    tags=["deployment-plane"],
    route_class=PlaneRoute,
)


@deployment_plane_router.post("/registrations", response_model=RegistrationRecord)
async def register_definition(
    project_id: str, actor: Actor, repo: Repo, value: RegistrationInput
) -> RegistrationRecord:
    return await DeploymentProvenanceRepository(repo._db).register_definition(
        project_id, actor, value
    )


@deployment_plane_router.get("/registrations", response_model=RegistrationPage)
async def registrations(
    project_id: str,
    actor: Actor,
    repo: Repo,
    limit: Limit = 50,
    before: Before = None,
    known_at: AwareDatetime | None = None,
) -> RegistrationPage:
    return await DeploymentProvenanceRepository(repo._db).list_registrations(
        project_id, actor, limit=limit, before=before, known_at=known_at
    )


@deployment_plane_router.post("/releases/{release_id}/assessments", response_model=AssessmentRecord)
async def assess_release(
    project_id: str, actor: Actor, repo: Repo, release_id: UUID, value: EvaluationInput
) -> AssessmentRecord:
    return await DeploymentProvenanceRepository(repo._db).assess_release(
        project_id, actor, release_id, value
    )


@deployment_plane_router.get("/assessments", response_model=AssessmentPage)
async def assessments(
    project_id: str,
    actor: Actor,
    repo: Repo,
    release_id: UUID | None = None,
    limit: Limit = 50,
    before: Before = None,
    known_at: AwareDatetime | None = None,
    as_of: AwareDatetime | None = None,
) -> AssessmentPage:
    return await DeploymentProvenanceRepository(repo._db).list_assessments(
        project_id,
        actor,
        release_id=release_id,
        limit=limit,
        before=before,
        known_at=known_at,
        as_of=as_of,
    )


@deployment_plane_router.get("/snapshot", response_model=PlaneSnapshot)
async def snapshot(
    project_id: str,
    actor: Actor,
    repo: Repo,
    known_at: AwareDatetime | None = None,
    as_of: AwareDatetime | None = None,
) -> PlaneSnapshot:
    return PlaneSnapshot(
        config=await repo.get_config(project_id, actor, known_at=known_at),
        releases=await repo.list_releases(project_id, actor, known_at=known_at),
        observations=await repo.list_observations(
            project_id, actor, known_at=known_at, as_of=as_of
        ),
    )


@deployment_plane_router.get("/releases", response_model=ReleasePage)
async def list_releases(
    project_id: str,
    actor: Actor,
    repo: Repo,
    limit: Limit = 50,
    before: Before = None,
    known_at: AwareDatetime | None = None,
) -> ReleasePage:
    return await repo.list_releases(
        project_id, actor, limit=limit, before=before, known_at=known_at
    )


@deployment_plane_router.post("/releases", response_model=ReleaseRecord, status_code=201)
async def create_release(
    project_id: str,
    payload: ReleaseInput,
    actor: Actor,
    repo: Repo,
) -> ReleaseRecord:
    return await repo.create_release(project_id, actor, payload)


@deployment_plane_router.get("/releases/{release_id}", response_model=ReleaseDetail)
async def release_detail(
    project_id: str,
    release_id: UUID,
    actor: Actor,
    repo: Repo,
    known_at: AwareDatetime | None = None,
    as_of: AwareDatetime | None = None,
) -> ReleaseDetail:
    return ReleaseDetail(
        release=await repo.get_release(project_id, actor, release_id, known_at=known_at),
        observations=await repo.list_observations(
            project_id, actor, release_id=release_id, known_at=known_at, as_of=as_of
        ),
    )


@deployment_plane_router.get("/releases/{release_id}/history", response_model=ObservationPage)
async def release_history(
    project_id: str,
    release_id: UUID,
    actor: Actor,
    repo: Repo,
    limit: Limit = 50,
    before: Before = None,
    known_at: AwareDatetime | None = None,
    as_of: AwareDatetime | None = None,
) -> ObservationPage:
    return await repo.list_observations(
        project_id,
        actor,
        release_id=release_id,
        limit=limit,
        before=before,
        known_at=known_at,
        as_of=as_of,
    )


@deployment_plane_router.get("/observations", response_model=ObservationPage)
async def observations(
    project_id: str,
    actor: Actor,
    repo: Repo,
    release_id: UUID | None = None,
    limit: Limit = 50,
    before: Before = None,
    known_at: AwareDatetime | None = None,
    as_of: AwareDatetime | None = None,
) -> ObservationPage:
    return await repo.list_observations(
        project_id,
        actor,
        release_id=release_id,
        limit=limit,
        before=before,
        known_at=known_at,
        as_of=as_of,
    )


@deployment_plane_router.post("/observations", response_model=ObservationRecord, status_code=201)
async def append_observation(
    project_id: str,
    payload: ObservationInput,
    actor: Actor,
    repo: Repo,
) -> ObservationRecord:
    return await repo.append_observation(
        project_id,
        actor,
        payload,
        producer=ProducerIdentity(
            producer_id=f"operator:{actor}", trust="operator_reported", actor_user_id=actor
        ),
    )


@deployment_plane_router.get("/config", response_model=ConfigRecord)
async def get_config(
    project_id: str,
    actor: Actor,
    repo: Repo,
    known_at: AwareDatetime | None = None,
) -> ConfigRecord:
    return await repo.get_config(project_id, actor, known_at=known_at)


@deployment_plane_router.put("/config", response_model=ConfigRecord)
async def append_config(
    project_id: str,
    payload: DeploymentPlaneConfig,
    actor: Actor,
    repo: Repo,
) -> ConfigRecord:
    return await repo.append_config(project_id, actor, payload)
