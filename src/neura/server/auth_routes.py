"""Authentication routes — login endpoint for NextAuth integration."""

from __future__ import annotations

import structlog
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

logger = structlog.get_logger(__name__)

auth_router = APIRouter(tags=["auth"])


class LoginRequest(BaseModel):
    """Request body for POST /api/auth/login."""

    email: str
    password: str


class LoginResponse(BaseModel):
    """Response body for POST /api/auth/login."""

    id: str
    email: str
    name: str
    role: str
    api_token: str | None


@auth_router.post("/api/auth/login", response_model=LoginResponse)
async def login(body: LoginRequest, request: Request) -> LoginResponse:
    """Authenticate a user by email and password.

    This endpoint does NOT require bearer-token auth (it IS the auth mechanism).
    Called by the NextAuth credentials provider in the frontend.
    """
    from neura.db.models.user import User
    from neura.db.repositories.user_repo import UserRepository

    ctx = getattr(request.app.state, "ctx", None)
    db_pool = getattr(ctx, "db_pool", None) if ctx else None

    if not db_pool:
        raise HTTPException(status_code=503, detail="Database not available")

    user_repo = UserRepository(db=db_pool)
    user = await user_repo.get_by_email(body.email)

    if not user:
        # Run dummy bcrypt to maintain constant time (prevent user enumeration)
        User.hash_password(body.password)
        logger.warning("auth.login_failed", email=body.email)
        raise HTTPException(status_code=401, detail="Invalid credentials")

    if not user.verify_password(body.password):
        logger.warning("auth.login_failed", email=body.email)
        raise HTTPException(status_code=401, detail="Invalid credentials")

    logger.info("auth.login_success", user_id=user.id, email=user.email)
    return LoginResponse(
        id=user.id,
        email=user.email,
        name=user.name,
        role=user.role,
        api_token=user.api_token,
    )
