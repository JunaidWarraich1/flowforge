import json

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    APP_NAME: str = "FlowForge"
    ENVIRONMENT: str = "development"
    ENABLE_CODE_NODE: bool = False
    MAX_CONCURRENT_EXECUTIONS: int = Field(default=20, ge=1)
    MAX_ACTIVE_EXECUTIONS_PER_USER: int = Field(default=5, ge=1)
    EXECUTION_TIMEOUT_SECONDS: int = Field(default=300, ge=1)
    MAX_REQUEST_BODY_BYTES: int = Field(default=1_000_000, ge=1024)
    LOGIN_MAX_ATTEMPTS: int = Field(default=5, ge=1)
    LOGIN_WINDOW_SECONDS: int = Field(default=300, ge=1)
    DATABASE_URL: str

    JWT_SECRET_KEY: str
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    BACKEND_CORS_ORIGINS: list[str] = ["http://localhost:5173", "http://localhost:3000"]

    @field_validator("JWT_SECRET_KEY")
    @classmethod
    def jwt_secret_must_be_strong(cls, v: str) -> str:
        if len(v) < 32 or v.lower().startswith("change-me"):
            raise ValueError("JWT_SECRET_KEY must be at least 32 characters and not a placeholder")
        return v

    @field_validator("BACKEND_CORS_ORIGINS", mode="before")
    @classmethod
    def assemble_cors_origins(cls, v: str | list[str]) -> list[str]:
        if isinstance(v, str):
            v = v.strip()
            if v.startswith("[") and v.endswith("]"):
                try:
                    return json.loads(v)
                except Exception:
                    pass
            return [i.strip() for i in v.split(",") if i.strip()]
        elif isinstance(v, list):
            return v
        return []

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )


settings = Settings()
