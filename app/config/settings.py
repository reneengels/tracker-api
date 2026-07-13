"""
File: settings.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from functools import lru_cache
from typing import Annotated

from fastapi import Depends
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """
    Configurações da aplicação.
    Carrega automaticamente variáveis do arquivo .env
    Imutável e thread-safe.
    """

    # Application
    APP_NAME: str = "FastAPI Template"
    APP_VERSION: str = "1.0.0"
    DEBUG: bool = False
    LOG_LEVEL: str = "INFO"  # DEBUG, INFO, WARNING, ERROR, CRITICAL

    # Server
    HOST: str = "localhost"
    PORT: int = 8000
    WORKERS: int = 1

    # MCP server (Processo B, ticket 07) — same image, separate entrypoint
    # (mcp_main.py) and port from the REST+WebSocket API above.
    MCP_PORT: int = 8001

    # CORS
    CORS_ORIGINS: list[str] = ["http://localhost:3000", "http://localhost:8080"]

    # Database
    DATABASE_URL: str = (
        "postgresql+asyncpg://tracker:tracker@localhost:5432/tracker"
    )

    # Auth (JWT)
    SECRET_KEY: str = "change-me-in-production"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        frozen=True,  # Torna as settings imutáveis
        extra="ignore",  # Ignora variáveis extras no .env
    )


@lru_cache
def get_settings() -> Settings:
    """
    Retorna instância singleton de Settings.
    Thread-safe devido ao lru_cache.
    Carrega o .env apenas uma vez.

    Returns:
        Settings: Instância única de configurações.
    """
    return Settings()


# Instância global para imports diretos (startup, config inicial)
settings = get_settings()

# Type alias para dependency injection (routers, services, testes)
SettingsDep = Annotated[Settings, Depends(get_settings)]
