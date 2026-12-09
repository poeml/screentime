# SPDX-License-Identifier: GPL-3.0-or-later
import os
# Never read or test against the installed site's configuration.
os.environ.update(SCREENTIME_WEB_CONFIG="", SCREENTIME_WEB_AUTHORITY="local",
                  SCREENTIME_WEB_SECRET="test-only-not-a-deployment-secret",
                  SCREENTIME_WEB_HTTPS="0", SCREENTIME_WEB_TRUST_PROXY="0",
                  SCREENTIME_WEB_ALLOWED_HOSTS="localhost,127.0.0.1,testserver")
from .settings import *  # noqa: F403
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
