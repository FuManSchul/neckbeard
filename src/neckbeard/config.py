"""Configuration: environment variables, optionally overridden by ~/.config/neckbeard/config.toml."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)

DEFAULT_MODEL = "claude-opus-5-5"
DEFAULT_USER_AGENT = "linux:neckbeard:v0.1.0 (by /u/unknown)"


def _config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "neckbeard"


def _cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "neckbeard"


CONFIG_FILE = _config_dir() / "config.toml"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", populate_by_name=True)

    # Anthropic: either an API key, or a browser login (`neckbeard login`, which runs `ant auth login`).
    # An API key wins when both are present. With neither set, the SDK uses the active `ant` profile.
    anthropic_api_key: str | None = Field(default=None, validation_alias="ANTHROPIC_API_KEY")
    anthropic_profile: str | None = Field(default=None, validation_alias="ANTHROPIC_PROFILE")
    model: str = Field(default=DEFAULT_MODEL, validation_alias="NECKBEARD_MODEL")
    triage_model: str | None = Field(default=None, validation_alias="NECKBEARD_TRIAGE_MODEL")

    # Reddit (official OAuth API, app-only / client_credentials)
    reddit_client_id: str | None = Field(default=None, validation_alias="REDDIT_CLIENT_ID")
    reddit_client_secret: str | None = Field(default=None, validation_alias="REDDIT_CLIENT_SECRET")
    reddit_user_agent: str = Field(default=DEFAULT_USER_AGENT, validation_alias="REDDIT_USER_AGENT")

    # Serper (https://serper.dev): Google results for `site:reddit.com` queries. This is how threads are found.
    serper_api_key: str | None = Field(default=None, validation_alias="SERPER_API_KEY")

    # NSFW (18+) posts are excluded unless enabled here or per query (--nsfw / allow_nsfw).
    # Quarantined subreddits are always excluded.
    allow_nsfw: bool = Field(default=False, validation_alias="NECKBEARD_ALLOW_NSFW")

    # Read threads from the Arctic Shift archive when the official API is unavailable or fails.
    archive_enabled: bool = Field(default=True, validation_alias="NECKBEARD_ARCHIVE")

    cache_dir: Path = Field(default_factory=_cache_dir, validation_alias="NECKBEARD_CACHE_DIR")
    cache_enabled: bool = Field(default=True, validation_alias="NECKBEARD_CACHE")

    @property
    def reddit_configured(self) -> bool:
        return bool(self.reddit_client_id and self.reddit_client_secret)

    @property
    def effective_triage_model(self) -> str:
        return self.triage_model or self.model

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        # Precedence: explicit kwargs > environment > config.toml
        return (init_settings, env_settings, TomlConfigSettingsSource(settings_cls, toml_file=CONFIG_FILE))


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
