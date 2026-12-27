from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT / ".env", env_file_encoding="utf-8", extra="ignore", env_ignore_empty=True
    )

    database_url: str = f"sqlite:///{(ROOT / 'twiggy.db').as_posix()}"
    data_dir: Path = ROOT / "data"
    frontend_dist: Path = ROOT / "frontend" / "dist"

    port: int = 8000
    cookie_secure: bool = False
    session_days: int = 14
    mcp_token_days: int = 90

    # Genie connects to the MCP endpoint over HTTP like any other client.
    mcp_internal_url: str = ""

    gemini_api_key: str = ""
    gemini_models: str = "gemini-3.5-flash-lite,gemini-3.1-flash-lite"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai"
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"
    groq_base_url: str = "https://api.groq.com/openai/v1"
    llm_timeout_seconds: float = 40

    travel_speed_kmph: float = 25
    confirmation_ttl_minutes: int = 10
    high_value_limit: int = 2000

    # Seconds after placement at which the simulator enters each state.
    sim_accepted_after: int = 20
    sim_preparing_after: int = 60
    sim_out_for_delivery_after: int = 150
    sim_delivered_after: int = 270

    @property
    def sqlalchemy_url(self) -> str:
        url = self.database_url.strip()
        for prefix in ("postgresql://", "postgres://"):
            if url.startswith(prefix):
                return "postgresql+psycopg://" + url[len(prefix) :]
        return url

    @property
    def mcp_url(self) -> str:
        return self.mcp_internal_url or f"http://127.0.0.1:{self.port}/mcp"


@lru_cache
def get_settings() -> Settings:
    return Settings()
