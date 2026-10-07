from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class DeploymentPlaneSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DEPLOYMENT_PLANE_", extra="ignore")
    # No cron/collector is registered by the foundation.
    COLLECTION_ENABLED: bool = False
