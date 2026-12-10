from __future__ import annotations

import os

import sentry_sdk
from sentry_sdk.integrations.google_genai import GoogleGenAIIntegration

from . import __version__
from .config import env


def init_sentry() -> bool:
    dsn = env("SENTRY_DSN")
    if not dsn:
        return False
    sentry_sdk.init(
        dsn=dsn,
        traces_sample_rate=1.0,
        environment=env("SENTRY_ENVIRONMENT", "development"),
        release=env("SENTRY_RELEASE", f"tracetriage@{__version__}"),
        data_collection={
            "gen_ai": {"inputs": True, "outputs": True},
        },
        disabled_integrations=[GoogleGenAIIntegration],
    )
    return True


def sentry_enabled() -> bool:
    return bool(env("SENTRY_DSN") or os.environ.get("SENTRY_DSN"))
