"""Settings, read from environment variables. No secrets are stored in code."""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def _split(value: str) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


@dataclass
class Settings:
    database_url: str = field(default_factory=lambda: os.getenv("DATABASE_URL", "sqlite:///kumbukumbu.db"))
    # Groups the system may read. Anything else is refused at the door.
    allowlist: list[str] = field(default_factory=lambda: _split(os.getenv("KUMBUKUMBU_ALLOWLIST", "")))
    admin_token: str = field(default_factory=lambda: os.getenv("KUMBUKUMBU_ADMIN_TOKEN", ""))
    anthropic_model: str = field(default_factory=lambda: os.getenv("KUMBUKUMBU_MODEL", "claude-sonnet-5-5"))
    anthropic_key: str = field(default_factory=lambda: os.getenv("ANTHROPIC_API_KEY", ""))
    # Sending is off until a person switches it on. Drafting always works.
    sending: str = field(default_factory=lambda: os.getenv("KUMBUKUMBU_SENDING", "off"))
    review_threshold: float = field(default_factory=lambda: float(os.getenv("KUMBUKUMBU_REVIEW_THRESHOLD", "0.6")))


def get_settings() -> Settings:
    return Settings()
