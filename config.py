"""Settings and secrets.

Values are read from Streamlit secrets (.streamlit/secrets.toml) first, then from
environment variables or a local .env file.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()


def _streamlit_secrets():
    try:
        import streamlit as st

        return st.secrets
    except Exception:
        return None


def get_secret(name: str, default=None):
    secrets = _streamlit_secrets()
    try:
        if secrets is not None and name in secrets:
            return secrets[name]
    except Exception:
        # No secrets.toml present: fall back to environment variables.
        pass
    return os.environ.get(name, default)


def get_service_account_info():
    """Service account credentials from secrets as a dict, or None to use a JSON key file."""
    secrets = _streamlit_secrets()
    try:
        if secrets is not None and "gcp_service_account" in secrets:
            return dict(secrets["gcp_service_account"])
    except Exception:
        pass
    return None


def local_timezone() -> ZoneInfo:
    return ZoneInfo(str(get_secret("TIMEZONE", "Asia/Colombo")))


def to_local(value: datetime | None) -> datetime | None:
    """A stored UTC time in the department's time zone."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(local_timezone())


def configure_logging():
    logging.basicConfig(
        level=str(get_secret("LOG_LEVEL", "INFO")).upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
