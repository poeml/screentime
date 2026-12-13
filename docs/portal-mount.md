# Portal under a URL prefix

The portal may be mounted using Apache mod_wsgi's WSGIScriptAlias /app.
Do not add /app to Django's URLconf: WSGI SCRIPT_NAME carries the mount
prefix, and Django reverse() generates the full URL. The static URL stays
/static/ and must be served by Apache. Self-hosted root mounts remain valid.

The PWA manifest derives its start URL and scope from the dashboard route.
New pairing clients default to https://zeitfarm.de/app; self-hosters pass
--url https://their-host.example[/prefix]. The pairing page prints the
current host and prefix. Older pairing clients default to app.zeitfarm.de
and refuse HTTP redirects; keep that endpoint available until migrated.
Previously paired clients use the configured MQTT broker, not the web
hostname, for time metering.

Add zeitfarm.de to the allowed hosts in the existing web configuration.
Keep the same database, secret, broker and signing socket. Existing sessions
on app.zeitfarm.de do not transfer to the new origin. Validate login, logout,
CSRF, static resources, all controls, PWA manifest and enrollment at the new
mount before retiring the old hostname. Changing the mount requires explicit operator configuration; installing
packages does not relocate an existing portal.

After upgrading, optionally set COOKIE_PATH = "/app/" in settings.toml.
The session, CSRF, language and message cookies then use the portal path.
New session, CSRF and language cookie names avoid collisions with previous
root-path cookies; users must sign in again. Clear old root-scoped cookies
in the browser (or expire them in a controlled migration); a path change
alone does not remove existing cookies. Root-mounted self-hosters omit the
setting. Do not set it while also serving the portal at the root on another host.
