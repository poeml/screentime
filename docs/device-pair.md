# Device-initiated pairing (experimental)

Install matching authority/web/client packages (ledger schema 12, portal migration 0010).
Set DEVICE_PAIRING = "1" in /etc/screentime-web/settings.toml and reload
the web application. The feature is off by default; existing long-code
pairing is unaffected.

In Zeitfarm Setup select the local account and start. Authenticate through
PolicyKit. Scan the locally generated QR code, sign in on the phone,
compare the six-digit code, select or create a child (and optionally an existing
device in the same family), and confirm. Alternatively open the portal's
Devices / Connect a new computer and enter the displayed code.
The old long-code workflow remains under the alternative setup option.
The CLI supports screentime-pair --qr --user LOGIN --start --enforce and
prints the link and code. Without --enforce the CLI is in test mode.

The request is valid for ten minutes. The QR contains only a random public
UUID; a separate 256-bit device token is sent only in HTTPS polling requests.
The private key never leaves the computer. The server stores token and CSR
hashes and binds approval to one access and credential generation. Browser
approval uses login and CSRF protection. Device metadata (hostname and local
login) and the short code are visible to signed-in parents with the link
or matching code. Never publish a pairing link/code. A short code is not
sufficient to obtain a certificate. Polling, initiation and manual lookup
are rate-limited in the database.

Before public deployment, test all paths on PostgreSQL, configure Apache
request-size and edge rate limits, and review the threat model and privacy
notice. The six-digit alternative is intentionally short and requires
online rate limits. Expired requests and rate buckets are pruned on new
requests; run screentime-web purge_pair_requests periodically for idle
deployments. Expired requests are retained for one hour to reject late
retries. No automatic retention timer is installed.

The root client preserves its pending token and CSR for ten minutes.
Stopping the wait or a transient error can be resumed by starting the
assistant again with the same account and portal. Stopping the wait does
not cancel an approval on the server. An expired or interrupted approved
enrollment may require explicit revocation before retrying the same device
access. Setup offers connect only, immediate enforcement or explicit test mode.
Update the server before web and clients. See the [parent guide](user-guide.md).
