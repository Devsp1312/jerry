"""Configuration read from JERRY_* environment variables."""

from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


class ConfigError(ValueError):
    """Raised when the environment holds an invalid or unsafe configuration."""


def _bool(value: str | None, default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _int(env: Mapping[str, str], key: str, default: int) -> int:
    raw = env.get(key)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{key} must be an integer") from exc


def _float(env: Mapping[str, str], key: str, default: float) -> float:
    raw = env.get(key)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigError(f"{key} must be a number") from exc


def _is_loopback(host: str) -> bool:
    if host in LOOPBACK_HOSTS:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@dataclass(frozen=True)
class Settings:
    db_path: Path = Path("data/jerry.db")
    host: str = "127.0.0.1"
    port: int = 8787
    api_token: str | None = None
    disable_auth: bool = False
    timezone: str = "America/New_York"
    default_currency: str = "USD"
    confidence_threshold: float = 0.6
    max_input_chars: int = 50_000

    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen3.5:9b"
    ollama_num_ctx: int = 8192
    ollama_keep_alive: str = "10m"
    ollama_timeout_s: float = 120.0
    ollama_allow_nonlocal: bool = False

    web_lookup_enabled: bool = False

    imap_host: str | None = None
    imap_port: int = 993
    imap_user: str | None = None
    imap_password: str | None = None
    imap_folder: str = "Receipts"
    imap_lookback_days: int = 30
    imap_poll_interval_s: int = 300

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        e = os.environ if env is None else env
        defaults = cls()

        def s(key: str, default: str | None) -> str | None:
            raw = e.get(f"JERRY_{key}")
            return default if raw is None or raw.strip() == "" else raw.strip()

        def i(key: str, default: int) -> int:
            return _int(e, f"JERRY_{key}", default)

        host = s("HOST", defaults.host) or defaults.host
        if not _is_loopback(host):
            raise ConfigError(
                "JERRY_HOST must be a loopback address; expose the service with "
                "`tailscale serve` instead of binding to a network interface"
            )

        ollama_url = s("OLLAMA_URL", defaults.ollama_url) or defaults.ollama_url
        allow_nonlocal = _bool(e.get("JERRY_OLLAMA_ALLOW_NONLOCAL"), False)
        ollama_host = urlparse(ollama_url).hostname or ""
        if not allow_nonlocal and not _is_loopback(ollama_host):
            raise ConfigError(
                "JERRY_OLLAMA_URL must point at this machine (the model is local only); "
                "set JERRY_OLLAMA_ALLOW_NONLOCAL=1 only for a trusted tailnet host"
            )

        timezone = s("TIMEZONE", defaults.timezone) or defaults.timezone
        try:
            ZoneInfo(timezone)
        except Exception as exc:  # noqa: BLE001 - zoneinfo raises several types
            raise ConfigError(f"JERRY_TIMEZONE {timezone!r} is not a valid IANA zone") from exc

        threshold = _float(e, "JERRY_CONFIDENCE_THRESHOLD", defaults.confidence_threshold)
        if not 0.0 <= threshold <= 1.0:
            raise ConfigError("JERRY_CONFIDENCE_THRESHOLD must be between 0 and 1")

        return cls(
            db_path=Path(s("DB_PATH", str(defaults.db_path)) or defaults.db_path),
            host=host,
            port=i("PORT", defaults.port),
            api_token=s("API_TOKEN", None),
            disable_auth=_bool(e.get("JERRY_DISABLE_AUTH"), False),
            timezone=timezone,
            default_currency=(s("DEFAULT_CURRENCY", defaults.default_currency) or "USD").upper(),
            confidence_threshold=threshold,
            max_input_chars=i("MAX_INPUT_CHARS", defaults.max_input_chars),
            ollama_url=ollama_url.rstrip("/"),
            ollama_model=s("OLLAMA_MODEL", defaults.ollama_model) or defaults.ollama_model,
            ollama_num_ctx=i("OLLAMA_NUM_CTX", defaults.ollama_num_ctx),
            ollama_keep_alive=s("OLLAMA_KEEP_ALIVE", defaults.ollama_keep_alive)
            or defaults.ollama_keep_alive,
            ollama_timeout_s=_float(e, "JERRY_OLLAMA_TIMEOUT_S", defaults.ollama_timeout_s),
            ollama_allow_nonlocal=allow_nonlocal,
            web_lookup_enabled=_bool(e.get("JERRY_WEB_LOOKUP_ENABLED"), False),
            imap_host=s("IMAP_HOST", None),
            imap_port=i("IMAP_PORT", defaults.imap_port),
            imap_user=s("IMAP_USER", None),
            imap_password=e.get("JERRY_IMAP_PASSWORD") or None,
            imap_folder=s("IMAP_FOLDER", defaults.imap_folder) or defaults.imap_folder,
            imap_lookback_days=i("IMAP_LOOKBACK_DAYS", defaults.imap_lookback_days),
            imap_poll_interval_s=i("IMAP_POLL_INTERVAL_S", defaults.imap_poll_interval_s),
        )
