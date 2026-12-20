"""Environment variables, filled in by compose.

Sign-up, session, original-on-demand and retention values are defaults here: a value changed in
Admin › Settings wins (settings.py). For everything else this module is the only place to set it.
"""

import os


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


def _env_or(name: str, default: str) -> str:
    """Returns the default for an empty value too.

    compose passes `${X:-}` as an empty string, and the default should live in one place, here.
    """
    return os.environ.get(name) or default


DATABASE_URL = _env("SERGO_DATABASE_URL", "postgresql+psycopg://sergo:sergo@localhost:5432/sergo")
# Connection pool limit of one process. All api replicas and processors together must stay
# within Postgres max_connections (100).
DB_POOL = int(_env("SERGO_DB_POOL", "20"))
DB_POOL_OVERFLOW = int(_env("SERGO_DB_POOL_OVERFLOW", "10"))

# Sign-up, for installs that cannot use OIDC to let a second person in.
# off: no sign-up screen. approval: sign in after an admin approves. open: sign in right away.
# The default is off so that upgrading does not change behavior: whoever turns it on chooses.
SIGNUP_MODES = ("off", "approval", "open")
SIGNUP = _env("SERGO_SIGNUP", "off").lower()
if SIGNUP not in SIGNUP_MODES:
    raise SystemExit(f"SERGO_SIGNUP is {' | '.join(SIGNUP_MODES)} — got {SIGNUP!r}")

# People search (GET /people, used to pick someone when adding a manager).
# directory: matches part of a name or username, for installs where people know each other.
# exact: only a whole username matches, so that on a public server with open sign-up nobody can
# list the members by trying one letter at a time.
PEOPLE_SEARCH_MODES = ("directory", "exact")
PEOPLE_SEARCH = _env_or("SERGO_PEOPLE_SEARCH", "directory").lower()
if PEOPLE_SEARCH not in PEOPLE_SEARCH_MODES:
    raise SystemExit(f"SERGO_PEOPLE_SEARCH is {' | '.join(PEOPLE_SEARCH_MODES)}"
                     f" — got {PEOPLE_SEARCH!r}")

SESSION_TTL_HOURS = int(_env_or("SERGO_SESSION_TTL_HOURS", "12"))

# Mail, for password reset and for confirming the email address at sign-up. Only SMTP is
# supported: every sending service and company mail server accepts it, so switching is an env
# change. With HOST empty there is no mail and neither feature exists.
SMTP_HOST = _env("SERGO_SMTP_HOST", "")
SMTP_PORT = int(_env_or("SERGO_SMTP_PORT", "587"))
SMTP_USERNAME = _env("SERGO_SMTP_USERNAME", "")
SMTP_PASSWORD = _env("SERGO_SMTP_PASSWORD", "")
# starttls: 587. tls: 465 (TLS from the start). none: a relay on the same network, or Mailpit.
SMTP_SECURITY_MODES = ("starttls", "tls", "none")
SMTP_SECURITY = _env_or("SERGO_SMTP_SECURITY", "starttls").lower()
MAIL_FROM = _env("SERGO_MAIL_FROM", "")  # "Sergo <no-reply@example.org>"
# The console address that links in mail point to (for a sub-path, include the trailing /). It is
# not built from the request's Host header: a forged Host would make the reset link point to
# someone else's server.
PUBLIC_URL = _env("SERGO_PUBLIC_URL", "")
if SMTP_HOST:
    if SMTP_SECURITY not in SMTP_SECURITY_MODES:
        raise SystemExit(f"SERGO_SMTP_SECURITY is {' | '.join(SMTP_SECURITY_MODES)}"
                         f" — got {SMTP_SECURITY!r}")
    missing = [n for n, v in (("SERGO_MAIL_FROM", MAIL_FROM), ("SERGO_PUBLIC_URL", PUBLIC_URL))
               if not v]
    if missing:
        raise SystemExit(f"SERGO_SMTP_HOST is set, so {' and '.join(missing)} must be too")

# GitHub and Google sign-in: the id and secret of the OAuth app made at each provider. Only a
# provider with both gets a button on the sign-in screen. The return address is built from
# PUBLIC_URL, so that must be set too.
OAUTH_CLIENTS = {
    p: (_env(f"SERGO_OAUTH_{p.upper()}_CLIENT_ID", ""),
        _env(f"SERGO_OAUTH_{p.upper()}_CLIENT_SECRET", ""))
    for p in ("github", "google")
}
OAUTH_PROVIDERS = tuple(p for p, (cid, secret) in OAUTH_CLIENTS.items() if cid and secret)
# Development and tests only: ask a fake provider (sergo.fake_oauth) instead. Empty means the
# real GitHub and Google.
OAUTH_FAKE_URL = _env("SERGO_OAUTH_FAKE_URL", "").rstrip("/")
if OAUTH_PROVIDERS and not PUBLIC_URL:
    raise SystemExit("GitHub or Google sign-in is set up, so SERGO_PUBLIC_URL must be too —"
                     " it's where the provider sends people back")
# Mail and OAuth append paths to it, so keep exactly one trailing /.
if PUBLIC_URL:
    PUBLIC_URL = PUBLIC_URL.rstrip("/") + "/"

# Addresses of the terms of service and the privacy policy. The sign-up screen links to them next
# to the consent text; when empty, the text is not shown either. Each operator points to its own
# documents: the public service to /terms/ and /privacy/ on its site, a self-hosted install to
# whatever it publishes.
TERMS_URL = _env("SERGO_TERMS_URL", "")
# Address of the user documentation (with the trailing /). The console's Docs link and the help
# links on each screen go to pages under it. Empty means no links: an internal install that
# cannot reach outside leaves it empty or points to a copy hosted inside.
DOCS_URL = _env("SERGO_DOCS_URL", "").strip()
if DOCS_URL:
    DOCS_URL = DOCS_URL.rstrip("/") + "/"
PRIVACY_URL = _env("SERGO_PRIVACY_URL", "")

# Email confirmation at sign-up. Applies only when mail is set up. A value changed in Admin ›
# Settings wins.
VERIFY_EMAIL = _env("SERGO_VERIFY_EMAIL", "true").lower() in ("1", "true", "yes")

# How people sign in. password: sign up and sign in with a password. email: with a code (or link)
# sent by email, and for an unknown address that code creates the account. email applies only
# when mail is set up; otherwise sign-in falls back to password.
SIGN_IN_MODES = ("password", "email")
SIGN_IN = _env_or("SERGO_SIGN_IN", "password").lower()
if SIGN_IN not in SIGN_IN_MODES:
    raise SystemExit(f"SERGO_SIGN_IN is {' | '.join(SIGN_IN_MODES)} — got {SIGN_IN!r}")

# Whether sign-up requires a name. On by default because people in a company install find each
# other by name. Turn it off where the barrier should be low, such as a public demo.
REQUIRE_NAME = _env_or("SERGO_REQUIRE_NAME", "true").lower() in ("1", "true", "yes")

# Rate limits, written as "count/period" (s, m, h); 0 turns one off. Counters live in process
# memory. The defaults are generous so that a normal install never hits them; only failed
# sign-ins are a security matter and are tight. A public server narrows them in .env.
RATE_LOGIN = _env_or("SERGO_RATE_LOGIN", "10/15m")  # failed sign-ins, per IP and username
RATE_SIGNUP = _env_or("SERGO_RATE_SIGNUP", "20/1h")  # sign-ups, per IP (an office shares one IP)
RATE_KEY_IP = _env_or("SERGO_RATE_KEY_IP", "300/1m")  # key requests (REST, MCP), per key and IP
RATE_KEY = _env_or("SERGO_RATE_KEY", "0")  # one key in total, for a key many share (public demo)
RATE_SEARCH = _env_or("SERGO_RATE_SEARCH", "300/1m")  # session searches, per person, not admins
RATE_UPLOAD = _env_or("SERGO_RATE_UPLOAD", "600/1m")  # session uploads, per person, not admins
RATE_PEOPLE = _env_or("SERGO_RATE_PEOPLE", "300/1m")  # people search, per person, not admins
RATE_MAIL = _env_or("SERGO_RATE_MAIL", "5/1h")  # mail sent, per recipient (protects their inbox)
RATE_OAUTH = _env_or("SERGO_RATE_OAUTH", "30/1m")  # OAuth sign-in starts, per IP (each adds a row)
# Password reset and code requests, per IP. Sign-up mail is counted by RATE_SIGNUP.
RATE_MAIL_IP = _env_or("SERGO_RATE_MAIL_IP", "20/1h")
# Front proxies whose X-Forwarded-For is trusted: private ranges (the compose network, a proxy on
# the same machine). Reading from the right, the first address not in this list is the client
# (uvicorn forwarded_allow_ips). Never "*": that trusts the leftmost value, which the client can
# forge.
TRUSTED_PROXIES = _env_or("SERGO_TRUSTED_PROXIES",
                          "127.0.0.1,::1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,fc00::/7")

# Upload limits in MB: one file, and the total stored per person (0 = no total). They exist
# because with open sign-up anyone could fill the disk. The console's nginx
# client_max_body_size (1g) must be larger than the file limit.
MAX_FILE_MB = int(_env("SERGO_MAX_FILE_MB", "100"))
USER_STORAGE_MB = int(_env("SERGO_USER_STORAGE_MB", "1024"))

# Whether the document screen loads the Original pane on entry or only when asked.
# The default loads it: someone who came to see the original should not have to click again.
# When on, the file comes down only after "Load original". The whole file is transferred, so the
# extra click pays off on installs with many large scans or on metered connections.
ORIGINAL_ON_DEMAND = _env("SERGO_ORIGINAL_ON_DEMAND", "false").lower() in ("1", "true", "yes")


# Trash: after the retention period, housekeeping deletes for good.
TRASH_RETENTION_DAYS = int(_env_or("SERGO_TRASH_RETENTION_DAYS", "30"))

# Credits: the display unit (a currency sign or an abstract unit, no conversion) and the margin
# (%) added to model cost. Failed processing is not charged, and the margin covers that cost.
CREDIT_UNITS = ("$", "₩", "€", "cr")
CREDIT_UNIT = _env_or("SERGO_CREDIT_UNIT", "$")
CREDIT_MARGIN = int(_env_or("SERGO_CREDIT_MARGIN", "15"))
# Credits a new account gets once, when it becomes active (open sign-up, or an admin approving it),
# in the display unit. 0 gives none: without it only admins hand out credits.
SIGNUP_CREDIT = float(_env_or("SERGO_SIGNUP_CREDIT", "0"))
# Housekeeping (housekeeping.py) prunes the audit log periodically. 0 keeps it forever, which is
# the default: shortening it is an explicit choice.
AUDIT_RETENTION_DAYS = int(_env_or("SERGO_AUDIT_RETENTION_DAYS", "0"))

# Name of the index definition used for search. Empty means the only definition; with several,
# it must be set.
SEARCH_INDEX = _env("SERGO_SEARCH_INDEX", "")

# First default of the OpenSearch address. A connection made in Admin › Search index wins
# (opensearch.py).
OPENSEARCH_URL = _env("SEARCH_OPENSEARCH_URL", "")

# The api runs sync, which carries chunk changes to the vectors and the index, at this interval
# (indexes.py).
SYNC_EVERY_SECONDS = float(_env("SERGO_SYNC_EVERY_SECONDS", "10"))
# sync does not maintain the df statistics that BM25 uses. They are recounted when this many hours
# have passed or the chunk count has changed by more than 10% (housekeeping checks, through
# indexes.refresh_df_stats).
DF_STATS_HOURS = float(_env("SERGO_DF_STATS_HOURS", "24"))
