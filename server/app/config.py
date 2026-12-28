import os
import secrets
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, SecretStr


class Settings(BaseModel):
    host: str = "127.0.0.1"
    port: int = Field(8000, ge=1, le=65535)
    serve_dashboard: bool = False
    local_demo_access: bool = False
    environment: Literal["development", "test", "production"] = "development"
    runtime_dir: Path = Path(".runtime")
    database_url: str = ""
    jwt_secret: SecretStr = Field(default_factory=lambda: SecretStr(secrets.token_urlsafe(48)), min_length=32)
    jwt_algorithm: Literal["HS256"] = "HS256"
    jwt_issuer: str = "agenttrust"
    jwt_audience: str = "agents"
    jwt_minutes: int = Field(15, gt=0)
    challenge_seconds: int = Field(60, gt=0)
    offer_seconds: int = Field(10, gt=0)
    execution_seconds: int = Field(60, gt=0)
    enrollment_seconds: int = Field(300, gt=0, le=3600)
    auth_per_minute: int = Field(120, gt=0)
    operator_login_per_minute: int = Field(10, gt=0)
    operator_session_seconds: int = Field(4 * 60 * 60, gt=0)
    operator_username: str = Field("operator", min_length=1, max_length=128)
    operator_password: SecretStr | None = None
    operator_password_hash: SecretStr | None = None
    admin_email: str | None = None
    admin_full_name: str = Field("Administrator", min_length=2, max_length=120)
    admin_password: SecretStr | None = None
    admin_password_hash: SecretStr | None = None
    operator_token: SecretStr = Field(default_factory=lambda: SecretStr(secrets.token_urlsafe(48)), min_length=32)
    heartbeat_seconds: float = Field(1, gt=0, le=5)
    recovery_enabled: bool = False
    recovery_heartbeat_seconds: float = Field(6, ge=1, le=60)
    recovery_research_limit: int = Field(2, ge=0, le=5)
    recovery_review_limit: int = Field(2, ge=0, le=5)
    recovery_total_limit: int = Field(3, ge=0, le=10)
    recovery_seconds: int = Field(180, ge=1, le=900)
    default_trust: int = Field(50, ge=0, le=100)
    min_discovery_trust: int = Field(30, ge=0, le=100)
    reward: int = Field(5, ge=0)
    invalid_penalty: int = Field(-10, le=0)
    timeout_penalty: int = Field(-3, le=0)
    abuse_penalty: int = Field(0, le=0)

    @classmethod
    def from_env(cls) -> "Settings":
        return cls.model_validate({
            key: value for key in cls.model_fields
            if (value := os.getenv(key.upper()))
        })
