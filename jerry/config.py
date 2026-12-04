"""Configuration read from JERRY_* environment variables."""

from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from .currency import supported_default

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


TAILSCALE_CGNAT = ipaddress.ip_network("100.64.0.0/10")
TAILNET_SUFFIX = ".ts.net"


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


def _is_tailscale_host(host: str) -> bool:
    if host.endswith(TAILNET_SUFFIX) and len(host) > len(TAILNET_SUFFIX):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.version == 4 and address in TAILSCALE_CGNAT


def validate_searxng_url(raw: str) -> str:
    """Return the normalized SearXNG base URL, or raise ConfigError if it is not private.

    Only loopback, Tailscale (100.64.0.0/10) and *.ts.net hosts are accepted, so a
    mistyped or malicious setting can never point the lookup at the public internet.
    """
    value = raw.strip()
    try:
        parsed = urlparse(value)
        host = (parsed.hostname or "").lower().rstrip(".")
        parsed.port  # noqa: B018 - raises ValueError on a malformed port
    except ValueError as exc:
        raise ConfigError("JERRY_SEARXNG_URL is not a valid URL") from exc
    if parsed.scheme not in {"http", "https"} or not host:
        raise ConfigError("JERRY_SEARXNG_URL must be an http(s) URL such as http://127.0.0.1:8888")
    if parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.params:
        raise ConfigError("JERRY_SEARXNG_URL must be a plain base URL without credentials or query")
    if not (_is_loopback(host) or _is_tailscale_host(host)):
        raise ConfigError(
            "JERRY_SEARXNG_URL must point at loopback, a Tailscale address (100.64.0.0/10) "
            "or a *.ts.net host; the lookup is never sent to the public internet"
        )
    return value.rstrip("/")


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
    max_extract_chars: int = 6_000
    max_extract_lines: int = 45
    extract_budget_s: float = 130.0

    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen3.5:9b"
    ollama_num_ctx: int = 8192
    ollama_keep_alive: str = "10m"
    ollama_timeout_s: float = 120.0
    ollama_allow_nonlocal: bool = False

    web_lookup_enabled: bool = False
    searxng_url: str | None = None
    searxng_timeout_s: float = 10.0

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

        searxng_url = s("SEARXNG_URL", None)
        if searxng_url is not None:
            searxng_url = validate_searxng_url(searxng_url)
        searxng_timeout = _float(e, "JERRY_SEARXNG_TIMEOUT_S", defaults.searxng_timeout_s)
        if searxng_timeout <= 0:
            raise ConfigError("JERRY_SEARXNG_TIMEOUT_S must be positive")
        lookup_flag = e.get("JERRY_WEB_LOOKUP_ENABLED")
        web_lookup_enabled = _bool(lookup_flag, searxng_url is not None)

        return cls(
            db_path=Path(s("DB_PATH", str(defaults.db_path)) or defaults.db_path),
            host=host,
            port=i("PORT", defaults.port),
            api_token=s("API_TOKEN", None),
            disable_auth=_bool(e.get("JERRY_DISABLE_AUTH"), False),
            timezone=timezone,
            default_currency=supported_default(s("DEFAULT_CURRENCY", defaults.default_currency)),
            confidence_threshold=threshold,
            max_input_chars=i("MAX_INPUT_CHARS", defaults.max_input_chars),
            max_extract_chars=i("MAX_EXTRACT_CHARS", defaults.max_extract_chars),
            max_extract_lines=i("MAX_EXTRACT_LINES", defaults.max_extract_lines),
            extract_budget_s=_float(e, "JERRY_EXTRACT_BUDGET_S", defaults.extract_budget_s),
            ollama_url=ollama_url.rstrip("/"),
            ollama_model=s("OLLAMA_MODEL", defaults.ollama_model) or defaults.ollama_model,
            ollama_num_ctx=i("OLLAMA_NUM_CTX", defaults.ollama_num_ctx),
            ollama_keep_alive=s("OLLAMA_KEEP_ALIVE", defaults.ollama_keep_alive)
            or defaults.ollama_keep_alive,
            ollama_timeout_s=_float(e, "JERRY_OLLAMA_TIMEOUT_S", defaults.ollama_timeout_s),
            ollama_allow_nonlocal=allow_nonlocal,
            web_lookup_enabled=web_lookup_enabled,
            searxng_url=searxng_url,
            searxng_timeout_s=searxng_timeout,
            imap_host=s("IMAP_HOST", None),
            imap_port=i("IMAP_PORT", defaults.imap_port),
            imap_user=s("IMAP_USER", None),
            imap_password=e.get("JERRY_IMAP_PASSWORD") or None,
            imap_folder=s("IMAP_FOLDER", defaults.imap_folder) or defaults.imap_folder,
            imap_lookback_days=i("IMAP_LOOKBACK_DAYS", defaults.imap_lookback_days),
            imap_poll_interval_s=i("IMAP_POLL_INTERVAL_S", defaults.imap_poll_interval_s),
        )
