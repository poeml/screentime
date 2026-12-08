# SPDX-License-Identifier: GPL-3.0-or-later
import os
os.environ.setdefault("SCREENTIME_WEB_SECRET", "test-only-not-a-deployment-secret")
from .settings import *  # noqa: F403
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
