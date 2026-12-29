# SPDX-License-Identifier: GPL-3.0-or-later
"""Read the same non-executable configuration in WSGI and management commands."""
import os
import tomllib
from pathlib import Path

DEFAULT_CONFIG = Path("/etc/screentime-web/settings.toml")
KEYS = {
    "SECRET", "ALLOWED_HOSTS", "HTTPS", "HSTS_SECONDS", "TRUST_PROXY",
    "DB_NAME", "DB_USER", "DB_PASSWORD", "DB_HOST", "DB_PORT",
    "LEDGER", "STATIC_ROOT", "TIME_ZONE", "COOKIE_PATH", "DEVICE_PAIRING", "PROJECT_URL", "IMPRINT_URL", "PRIVACY_URL",
    "AUTHORITY", "MQTT_HOST", "MQTT_PORT", "MQTT_CA", "MQTT_CERT", "MQTT_KEY", "PAIR_SOCKET",
}


def load():
    explicit = os.environ.get("SCREENTIME_WEB_CONFIG")
    values = {}
    if explicit != "":
        path = Path(explicit) if explicit is not None else DEFAULT_CONFIG
        try:
            with path.open("rb") as handle:
                raw = tomllib.load(handle)
        except FileNotFoundError:
            if explicit is not None:
                raise RuntimeError(f"Web configuration not found: {path}") from None
        except (OSError, ValueError):
            raise RuntimeError(f"Cannot read web configuration: {path}") from None
        else:
            for key, value in raw.items():
                if key not in KEYS or not isinstance(value, str):
                    raise RuntimeError(f"Invalid web configuration key or value type: {key}")
                values[key] = value
    # Retain environment-only deployments. Explicit variables win.
    for key in KEYS:
        name = "SCREENTIME_WEB_" + key
        if name in os.environ:
            values[key] = os.environ[name]
    return values
