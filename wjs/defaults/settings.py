"""
Default WJS settings.

For details on how to use this, see
https://gitlab.sissamedialab.it/wjs/specs/-/wikis/setup-janeway#set-settings
"""

import os
from pathlib import Path

from core.janeway_global_settings import REST_FRAMEWORK as _CORE_REST_FRAMEWORK
from core.janeway_global_settings import STATIC_URL, TEMPLATES
from django.urls import reverse_lazy
from django.utils.translation import gettext_lazy as _

INSTALLED_APPS = [
    "wjs.jcom_profile",
    "easy_select2",
    "rosetta",
    "django_fsm",
    "model_utils",
    "django_bootstrap5",
    "hijack.contrib.admin",
    "django_filters",
    "django_q",
    "wjs.themes",
    "wjs.advanced_admin",
    "rest_framework.authtoken",
    "drf_spectacular",
    # Ships Swagger UI's and Redoc's assets as local static files, so that the docs pages do not
    # load unpinned third-party JavaScript from a CDN (see SPECTACULAR_SETTINGS' "SIDECAR" values).
    "drf_spectacular_sidecar",
]

try:
    import wjs_mgmt_cmds

    INSTALLED_APPS.append(
        "wjs_mgmt_cmds",
    )
except ImportError:
    pass

try:
    import wjs.user_search

    INSTALLED_APPS.append(
        "wjs.user_search",
    )
except ImportError:
    pass

REST_FRAMEWORK = {
    **_CORE_REST_FRAMEWORK,
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    # wjs_review's URLs name their path parameter "pk" (e.g. "article/<int:pk>/zip/"); keep the
    # generated schema's path parameter named "pk" to match, instead of DRF's default of coercing
    # it to "id".
    "SCHEMA_COERCE_PATH_PK": False,
}

SPECTACULAR_SETTINGS = {
    "TITLE": "WJS Review API",
    "DESCRIPTION": "Internal API for WJS Review production and collaboration data.",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    # Serve Swagger UI's and Redoc's assets from drf-spectacular-sidecar's own static files.
    # drf-spectacular's defaults point at "https://cdn.jsdelivr.net/npm/<pkg>@latest": unpinned,
    # unverified third-party JavaScript, loaded on the journal's own origin on an authenticated
    # page. "SIDECAR" replaces those URLs with local, version-pinned static assets.
    "SWAGGER_UI_DIST": "SIDECAR",
    "SWAGGER_UI_FAVICON_HREF": "SIDECAR",
    "REDOC_DIST": "SIDECAR",
}

REDIS_CACHE_URL = os.environ.get("REDIS_CACHE_URL", "redis://localhost:6379/1")
REDIS_QCLUSTER_URL = os.environ.get("REDIS_QCLUSTER_URL", "redis://localhost:6379/10")
# TODO: parametrize CHANNEL_LAYERS redis CONFIG?

ASGI_APPLICATION = "wjs.channels.asgi.application"
CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {
            "hosts": [("127.0.0.1", 6379)],
        },
    },
}

# This is the default redirect if no other sites are found.
DEFAULT_HOST = "https://www.example.org"
EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
DEFAULT_FROM_EMAIL = "default@default.it"

LOGIN_REDIRECT_URL = reverse_lazy("core_edit_profile")
LOGIN_URL = "/login/"

# CATCHA_TYPE should be either 'simple_math', 'recaptcha' or 'hcaptcha' to enable captcha
# fields, otherwise disabled
CAPTCHA_TYPE = "simple_math"

# If using recaptcha complete the following
RECAPTCHA_PRIVATE_KEY = ""
RECAPTCHA_PUBLIC_KEY = ""

# If using hcaptcha complete the following:
HCAPTCHA_SITEKEY = ""
HCAPTCHA_SECRET = ""

# ORCID Settings
ENABLE_ORCID = False
ORCID_API_URL = "http://pub.orcid.org/v1.2_rc7/"
ORCID_URL = "https://orcid.org/oauth/authorize"
ORCID_TOKEN_URL = "https://pub.orcid.org/oauth/token"
ORCID_CLIENT_SECRET = ""
ORCID_CLIENT_ID = ""

# Default Langague
LANGUAGE_CODE = "en"


def ugettext(s):
    """Let Django statically translate the verbose names of the languages using the standard i18n solution."""
    return s


LANGUAGES = (
    ("en", ugettext("English")),
    ("en-us", ugettext("English (US)")),
    ("fr", ugettext("French")),
    ("de", ugettext("German")),
    ("nl", ugettext("Dutch")),
    ("cy", ugettext("Welsh")),
    ("es", ugettext("Spanish")),
    ("pt", ugettext("Portughese")),
)

MODELTRANSLATION_DEFAULT_LANGUAGE = "en"
MODELTRANSLATION_PREPOPULATE_LANGUAGE = "en"

MODELTRANSLATION_FALLBACK_LANGUAGES = {
    "default": ("en", "es", "pt"),
    "es": ("pt", "en"),
    "pt": ("es", "en"),
}


URL_CONFIG = "domain"  # path or domain

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": "janeway",
        "USER": "postgres",
        "PASSWORD": "",
        "HOST": "",
        "PORT": "",
    },
}

# OIDC Settings
ENABLE_OIDC = False
OIDC_SERVICE_NAME = "OIDC Service Name"
OIDC_RP_CLIENT_ID = ""
OIDC_RP_CLIENT_SECRET = ""
OIDC_RP_SIGN_ALGO = "RS256"
OIDC_OP_AUTHORIZATION_ENDPOINT = ""
OIDC_OP_TOKEN_ENDPOINT = ""
OIDC_OP_USER_ENDPOINT = ""
OIDC_OP_JWKS_ENDPOINT = ""

ENABLE_FULL_TEXT_SEARCH = False  # Read the docs before enabling full text

# Model used for indexing full text files
CORE_FILETEXT_MODEL = "core.FileText"  # Use "core.PGFileText" for Postgres

DEBUG = True

MIDDLEWARE = ()
CORE_PRIVACY_MIDDLEWARE_ALLOWED_URLS = [
    "/profile/",
    "/logout/",
]

RESET_PASSWORD_SUBJECT = "Reset password"  # noqa: S105
RESET_PASSWORD_BODY = """Dear {} {}, please add your password to complete
the registration process before first login: click here {}
"""  # noqa: S105

# Functions that check if a just-submitted article might have issues
# that would require EO attention before editor assigment
WJS_REVIEW_CHECK_FUNCTIONS = {
    None: (
        "plugins.wjs_review.events.checks.always_accept",
        "plugins.wjs_review.events.checks.check_blacklisted_authors",
        # Must stay after check_blacklisted_authors, so that the blacklist AC is still evaluated on held papers.
        "plugins.wjs_review.events.checks.hold_iop_submission_for_eo_check",
    ),
}

# Functions that determine which editor is assigned to an article
WJS_ARTICLE_ASSIGNMENT_FUNCTIONS = {
    None: "plugins.wjs_review.events.assignment.default_assign_editors_to_articles",
    "JCOM": "plugins.wjs_review.events.assignment.jcom_assign_editors_to_articles",
    "JCOMAL": "plugins.wjs_review.events.assignment.jcom_assign_editors_to_articles",
}

WJS_ARTICLE_EO_ASSIGNMENT_FUNCTIONS = {
    None: "plugins.wjs_review.events.assignment.get_select_eo_by_workload",
}

# Functions that check if a just-accepted article might have issues
# that would prevent a typesetter from taking it in charge
WJS_REVIEW_READY_FOR_TYP_CHECK_FUNCTIONS = {
    None: ("plugins.wjs_review.events.checks_after_acceptance.always_pass",),
    "JCOM": ("plugins.wjs_review.events.checks_after_acceptance.always_pass",),
    "JCOMAL": ("plugins.wjs_review.events.checks_after_acceptance.always_pass",),
    "JCAP": ("plugins.wjs_review.events.checks_after_acceptance.jcap_production_readiness_not_confirmed",),
}

# Per-journal functions that send an article's production export zip (metadata XML + linked
# files) to the publisher, once the article is accepted and ready for the typesetter. Journals
# with no entry here have no publisher integration: nothing happens (no zip built, no message
# logged) -- there is no sensible default.
WJS_REVIEW_ACCEPTANCE_ZIP_SEND_FUNCTIONS = {
    "JCAP": "plugins.wjs_review.metadata_export.publishers.send_zip_to_iop",
}

# Per-journal functions that send an article's publication bundle to the publisher (wjs/specs#3192).
# A journal listed here takes the "publication bundle" path when the EO finishes publication (and when the
# galleys of a published article are regenerated via the API): WJS asks jcomassistant for the bundle
# (/api/v2/iop_bundle) instead of the `expected_galleys`, saves PDF and XML as galleys, stores the rest of the
# bundle as a "Publication bundle" file, and sends the full bundle to the publisher; a failed send fails the
# whole publication. Journals with no entry here are not affected; there is deliberately no `None` (default) key.
WJS_REVIEW_PUBLICATION_BUNDLE_SEND_FUNCTIONS = {
    "JCAP": "plugins.wjs_review.metadata_export.publishers.send_publication_bundle_to_iop",
}

# Per-journal SFTP endpoint for delivering the production export zip (wjs/specs#2972).
# JCAP points at IOP's real server: host, username and host_key are not secrets, so they are set here.
# The credentials (private_key_path/password) are empty here and must be supplied by an instance's own
# settings override -- never committed here, nor stored in a per-article/per-journal DB field an admin
# could redirect. An instance that must not deliver to IOP (e.g. wjs-test, which will use its own SFTP
# server, wjs/specs#3159) must override host/username/host_key as well, not only the credentials.
# private_key_path takes precedence over password when both are set.
# host_key pins the server's public host key ("<key-type> <base64>"): when set, it is the only key trusted
# for that endpoint; when empty, the known_hosts of the OS user running the process is used. To collect it:
#   1. list the key types the server offers, and pick one (prefer ssh-ed25519, then ecdsa, then ssh-rsa):
#        ssh-keyscan -p <port> <host> 2>/dev/null
#   2. compute its fingerprint and check it against the one the publisher gives you out-of-band (on AWS
#      Transfer Family: AWS console, server details, "Host key") -- ssh-keyscan trusts whoever answers,
#      so without this check pinning buys nothing:
#        ssh-keyscan -p <port> -t ed25519 <host> 2>/dev/null | ssh-keygen -lf -
#   3. drop the leading hostname and use the rest as the value (same value whatever the port):
#        ssh-keyscan -p <port> -t ed25519 <host> 2>/dev/null | cut -d' ' -f2-
# An unparseable value fails the send before connecting; if the server rotates its key, the connection is
# rejected (bad host key) until host_key is updated by repeating the steps above.
# atomic_rename (default True) uploads to a temp name and posix_rename()s it to the final one; IOP's server
# (AWS Transfer Family) forbids rename, so JCAP writes the final name directly -- IOP does not process
# interrupted uploads.
WJS_REVIEW_IOP_SFTP = {
    "JCAP": {
        "host": "sftp.ioppublishing.org",
        "port": 22,
        "username": "partner-sissa",
        "private_key_path": "",
        "password": "",
        "host_key": "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAACAQDMngTFg/kHt6rSBxJL8gb1xQoxu87OJQwH9U12s/L9GUjktrEosJpKbacc72gC/KBgwEgSf2ed+wY/JjPY3GDavqEPcOczzarKRoBEfscvgOiFyJF08MCWc6CHtSkCiyYF+V1uTYhq9+JZORFN+JmnUf09hnbfuf+FvwbJ2wj757T+izY81/aKyn/J50/zvAqkhIVEwtTT44Nl6H3VccGZeeb7tO3V6yJopHtiMhgctTVZ/7wSg/svWQFLLFIVn2GJaaStp39c2aplcRaNDTwZZQp2MiZIFSeSL435V/fXsPxxaVnl+4qfbEymT+WMlb23lGJ2WEs31IAxqoE/jVFLvVYWUAQcWqcsAwh4IuLLEgPIL8Jb3eZqtaRxEK7sYp506S5QQvQ8F6wbo6rQ2QnyKwZ4sQVCBGYRgN+rOk3aJXqU+Ik8d2NYmDYdRksvgVeDemDYhQRv6ApP5y2SYndckRZFnNk81LL6d/bowS75aTSH9BosDkTSFk92DqtUVeAfjEh7BhRcyrkwId2mOoHnoXOOoYxl3AxK6LLnPuVVCUASrY6hnk98y6Ow2Ql90Jv0e3JMAxhIWi3VYlqE8jkId6Sfaqp8jSOCgCloA4UO1UyIjlYpSe5hVwV3KNTgl0hwCLlFDKSCKjHezuuli26IvgPnLM2pXuQeGuzOuXeAvw==",
        "atomic_rename": False,
        "remote_paths": {
            "accepted-articles": "partner-sissa/jcap/accepted-articles",
            "final-files": "partner-sissa/jcap/final-files",
        },
    },
}

# Email addresses that must receive the notification when an article is published.
# https://gitlab.sissamedialab.it/wjs/specs/-/issues/1705
# Only journals listed here have the "social" features enabled (see WJS_JOURNALS_WITH_SOCIAL_MEDIA_FILES):
# there is deliberately no `None` (default) key.
WJS_ARTICLE_PUBLISHED_SOCIAL_NOTIFICATION_EMAILS = {
    "JCOM": ("jsocial@sissamedialab.it",),
    "JCOMAL": ("jsocial@sissamedialab.it",),
}

# Press email addresses that must receive the notification when an article is published.
# https://gitlab.sissamedialab.it/wjs/specs/-/issues/1705
WJS_ARTICLE_WITHDRAWN_PRESS_NOTIFICATION_EMAILS = {
    None: ("jnews@sissamedialab.it",),
    "JCOM": ("jnews@sissamedialab.it",),
    "JCOMAL": ("jnews@sissamedialab.it",),
}
# Press email enabled flag
WJS_ARTICLE_WITHDRAWN_PRESS_NOTIFICATION_ENABLED = {
    None: False,
    "JCOM": True,
    "JCOMAL": False,
}

# Whether the corresponding author and the editor-in-charge are prevented from writing to each other while the paper
# is Rejected, Not suitable or Under appeal (they can still write to EO). Keyed by journal code; journals not listed
# use the `None` key.
# https://gitlab.sissamedialab.it/wjs/specs/-/issues/3413
WJS_REVIEW_BLOCK_AUTHOR_EDITOR_MESSAGES_ON_CLOSED_PAPERS = {
    None: True,
    "JCOM": False,
    "JCOMAL": False,
}

# Digest of the papers accepted since the previous digest, sent to the press office on fixed weekdays.
# Journals not listed here get no digest. Weekdays follow Python's date.weekday(): Monday=0 ... Sunday=6.
# https://gitlab.sissamedialab.it/wjs/specs/-/issues/1099
WJS_ACCEPTED_PAPERS_PRESS_DIGEST = {
    "JCOM": {"recipients": ("jnews@sissamedialab.it",), "weekdays": (4,)},
    "JCAP": {"recipients": ("jnews@sissamedialab.it", "liciaverde@gmail.com"), "weekdays": (2, 4)},
    "JSTAT": {"recipients": ("jnews@sissamedialab.it",), "weekdays": (2, 4)},
}

TEMPLATES[0]["OPTIONS"]["context_processors"].append("wjs.jcom_profile.context_processors.date_format")
TEMPLATES[0]["OPTIONS"]["context_processors"].append("wjs.themes.context_processors.wjs_themes_version")
# TODO: drop this when going to production
# (ATM wjs_review plugin is installed only in development instances; see specs#1132)
try:
    import plugins.wjs_review
except ImportError:
    pass
else:
    TEMPLATES[0]["OPTIONS"]["context_processors"].append("plugins.wjs_review.context_processors.visibility_flags")

INSTALLATION_BASE_THEME = "material"
SELECT2_USE_BUNDLED_JQUERY = False

TIME_ZONE = "Europe/Rome"

# SETTINGS_MODULE is used by rosetta to find the po files
SETTINGS_MODULE = "core.settings"

# Line-length of the edited PO file.
# Set this to 0 to mimic makemessage’s --no-wrap option.
# https://django-rosetta.readthedocs.io/settings.html
ROSETTA_POFILE_WRAP_WIDTH = 0

# Fall-backs if there is no date format specified for the active language
DATE_FORMAT = "M d, Y"
DATETIME_FORMAT = "M d, Y H:i:s"
DATETIME_FORMAT_NO_SECONDS = "M d, Y H:i"
TIME_FORMAT_NO_SECONDS = "H:i"
DATE_FORMAT_STRFTIME = "%d %M"

DATE_FORMATS = {
    "en": "M d, Y",
    "es": "d b Y",
    "pt": "d b Y",
}
DATETIME_FORMATS = {
    "en": "M d, Y H:i:s",
    "es": "d b Y H:i:s",
    "pt": "d b Y H:i:s",
}


WJS_NEWSLETTER_TOKEN_SALT = "CHANGEME"

# Http auth to access munin graphs (specs#486)
WJS_MUNIN_AUTH = ("username", "password")


# MariaDB connection to import data from wjapp
# (one dictionary for each journal: WJAPP_JCOM_... WJAPP_JCOMAL_... etc.)
WJAPP_JCOM_IMPORT_CONNECTION_PARAMS = {
    "user": "",
    "password": "",
    "host": "",
    "database": "",
}
WJAPP_JCOMAL_IMPORT_CONNECTION_PARAMS = {
    "user": "",
    "password": "",
    "host": "",
    "database": "",
}
WJAPP_JCAP_IMPORT_CONNECTION_PARAMS = {
    "user": "",
    "password": "",
    "host": "",
    "database": "",
}

# http wjapp login data to import files from wjapp
# (one dictionary for each journal: WJAPP_JCOM_... WJAPP_JCOMAL_... etc.)
WJAPP_JCOM_IMPORT_LOGIN_PARAMS = {
    "username": "",
    "password": "",
    "login_base_url": "",
    "http_ba_username": "",
    "http_ba_password": "",
}
WJAPP_JCOMAL_IMPORT_LOGIN_PARAMS = {
    "username": "",
    "password": "",
    "login_base_url": "",
    "http_ba_username": "",
    "http_ba_password": "",
}

# base url for files import from wjapp (one for journal)
WJAPP_JCOM_BASE_URL = "https://old.wjapp.it/jcom/common/archiveFile?filePath="
WJAPP_JCOMAL_BASE_URL = "https://old.wjapp.it/jcomal/common/archiveFile?filePath="


# JCAP settings for import files from the filesystem
WJAPP_JCAP_IMPORT_ARCHIVE_CURRENT = ""
WJAPP_JCAP_IMPORT_ARCHIVE_OLD = ""
WJAPP_JCAP_IMPORT_ARCHIVE_CURRENT_DEDUP = ""
WJAPP_JCAP_IMPORT_ARCHIVE_OLD_DEDUP = ""
WJAPP_JCAP_IMPORT_DEDUP_SCRIPT = ""

# Jp-SGP bridge (issue #2949): lets a logged-in WJS user be redirected to Jp's "myPayments"
# form and lets Jp resolve the request's WJS account to its SGP code via the
# services/getSGPcodfpf.jsp endpoint. No cookie is set by WJS: it relies entirely on the
# browser's existing WJS session cookie, which is already present on the request that
# reaches Jp (WJS and Jp live under the same domain in production). Jp is expected to
# forward that session cookie on its own server-to-server call back to
# services/getSGPcodfpf.jsp, which authenticates the caller from it (see
# jpbridge/views_sgp.py, jpbridge/views_mypayments.py).

# Jp base URL to redirect to, and the path prefix Jp must call
# services/getSGPcodfpf.jsp back under, as one (url, service_prefix) tuple per journal code
# (jpbridge/views_mypayments.py, jpbridge/views_fake_jp.py - see resolve_service_prefix() in
# jpbridge/logic.py). JCOM and JCOMAL never have payments/Jp. The prefix is needed because JCAP,
# JINST, JSTAT and JHEP can all be served by this same Janeway deployment (different domains, same
# process), so a single fixed value can't tell one journal's callback apart from another's.
#
# Override in a test deployment's local settings for that environment's own convention - e.g. on
# griffo/wjs-test, Jp always calls back under one fixed "test-wjs" prefix regardless of which
# journal is being tested (there's no real per-journal Jp instance there), so every entry there
# would use "test-wjs" instead of the journal's own prefix; "test-jcap" etc. is also a valid
# convention if a test instance does distinguish per journal.
#
# For local testing without any real Jp instance, point the url at jpbridge/views_fake_jp.py's
# FakeJpView instead, e.g. ("http://jcap.local:8000/fake-jp/", "test-jcap") - this simulates the
# Jp side of the flow end-to-end (forwards the session cookie, calls back
# services/getSGPcodfpf.jsp) without needing a real Jp deployment.
WJS_JP_URLS = {
    "JCOM": None,
    "JCOMAL": None,
    "JQuant": None,
    "JCAP": ("https://jcap.sissa.it/jp/intro", "jcap"),
    "JINST": ("https://jinst.sissa.it/jp/intro", "jinst"),
    "JSTAT": ("https://jstat.sissa.it/jp/intro", "jstat"),
    "JHEP": ("https://jhep.sissa.it/jp/intro", "jhep"),
}

# MariaDB connection to the external "pagamenti" database that holds the `spedizioni` table
# (used to check that a user's SGP code has been notified) and the `all_users` table
# (used by the import_sgp_correspondence management command).
PROD_DB_PAG_CONNECTION_PARAMS = {
    "user": "",
    "password": "",
    "host": "",
    "database": "",
    # Short, since this is checked on every editor/reviewer page load (see
    # jpbridge/logic.py::can_access_my_payments) - fail fast rather than hang the page if this
    # external DB is unreachable.
    "connect_timeout": 3,
}

NO_NOTIFICATION = False

ENABLE_FULL_TEXT_SEARCH = True
CORE_FILETEXT_MODEL = "core.PGFileText"

# Override to dev email address to test newsletter on actual email client
WJS_NEWSLETTER_TEST_RECIPIENT = ""

HIJACK_USERS_ENABLED = True
HIJACK_PERMISSION_CHECK = "wjs.jcom_profile.permissions.hijack_eo_and_admins_only"

# PROPHY SETTINGS
PROPHY_ORGANIZATION = "SISSA"

# prophy upload
PROPHY_API_KEY = ""
PROPHY_URL = "https://www.prophy.ai/api/external/proposal/"

# JWT token
PROPHY_JWT_SUB = "SISSA"
PROPHY_JWT_URL = "https://www.prophy.ai/api/auth/api-jwt-login/?token="
PROPHY_JWT_KEY = ""

# prophy author page
PROPHY_AUTH = "https://www.prophy.ai/author/"

# How many days are considered "too far in the future" when postponing a review request
REVIEW_REQUEST_DATE_DUE_MAX_THRESHOLD = 30

# Refs. specs #648 (#1159) #1158
# Default timedelta in days when the Editor sets the "acceptance" due-date for review-assignment invitation: see journal setting default_review_acceptance_days
#
# Min and max timedelta in days when the Editor sets the acceptance_due_date for the AssignToReviewer form
DEFAULT_ACCEPTANCE_DUE_DATE_MIN = 1
DEFAULT_ACCEPTANCE_DUE_DATE_MAX = 12

# refs #584
DEFAULT_REVIEW_DUE_DATE_DAYS = 21
DEFAULT_REVIEW_DUE_DATE_MIN = 0
DEFAULT_REVIEW_DUE_DATE_MAX = 28


TYPESETTING_ASSIGNMENT_DEFAULT_DUE_DAYS = 3

# When the last reminder has been sent (e.g. REVIEWER_SHOULD_WRITE_REVIEW_2) and the following number of days
# have passed, a reviewer (for instance) is considered "late". This can effect the "attention conditions".
WJS_REMINDER_LATE_AFTER = 3

Q_CLUSTER = {
    "name": "wjs-janeway",
    "label": "Task WJS",
    "workers": 1,
    "sync": True,
    "redis": REDIS_QCLUSTER_URL,
    "retry": 330,
    "timeout": 300,
}

# NB: do not change the cache backend:
# we use `django_cache.delete_pattern()` that only works with Redis!
# See
# - specs#2416
# - https://gitlab.sissamedialab.it/wjs/wjs-profile-project/-/merge_requests/1270#note_60214
CACHES = {
    "default": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": REDIS_CACHE_URL,
        "OPTIONS": {
            "CLIENT_CLASS": "django_redis.client.DefaultClient",
        },
    },
}

# Seconds to keep role-for-article entries in Redis cache (15 days).
ROLE_FOR_ARTICLE_CACHE_TTL = 1296000
# Cache key version for role-for-article Redis entries.
ROLE_FOR_ARTICLE_CACHE_VER = 1

LOCALE_PATHS = [Path(__file__).parents[1] / "locale"]

PROOFING_ASSIGNMENT_MIN_DUE_DAYS = 3
PROOFING_ASSIGNMENT_MAX_DUE_DAYS = 7

JCOMASSISTANT_URL = "http://wjs-services.ud.sissamedialab.it:1234/api/v2/"
YAKUNIN_URL = "http://wjs-services.ud.sissamedialab.it:1235/"

# Extra configuration to be added to the .ini file sent to yakunin
# for the compilation of submitted files.
# See also kwargs used in yakunin.archive.
YAKUNIN_CONFIG = """
timeout_compilation = 131
"""

PROCESS_BODY_FUNCTION = {
    None: "wjs.jcom_profile.import_utils._process_body_wjapp",
    "JQuant": "wjs.jcom_profile.import_utils._process_body_jquant",
}

# Useful in development: set this to the path of a file that mimics what Jcomassistant would generate.
# See TypesetterTestsGalleyGeneration._mock_jcom_assistant_client()
JCOMASSISTANT_MOCK_FILE = ""

# While the test-galley generation of the latest sources is running, the typesetter cannot upload new sources.
# After this many minutes we assume that the generation died without reporting (see
# ArticleWorkflow.galley_generation_in_progress()). Keep it above Q_CLUSTER["timeout"] (and some queueing time).
WJS_GALLEY_GENERATION_STALE_AFTER_MINUTES = 15

# Useful in development: set this to the path of a file mimicking files for typesetting uploaded by the author.
WJS_TYPESET_REVISION_MOCK_FILE = ""

# Override the default bootstrap5 css as we customize it, and the css below will include all the bootstrap5 css plus
# our own customizations
# We might have an issue if we want to customize this per journal, but I would leave as an issue as it has a low impact
# for now as it's just the dashboard css
BOOTSTRAP5 = {
    "css_url": "/static/wjs-bootstrap/css/base.css",
    "hyphenate_attribute_prefixes": ["data", "hx", "aria"],
}

# The list of journals that supports multiple languages and needs base english for display on the website
WJS_JOURNALS_WITH_ENGLISH_CONTENT = ["JCOMAL"]

# Journals whose publisher must give a green light before the EO can publish a paper
# (wjs/specs#2914): the EO records it with the "Publisher confirmed paper is publishable" action
# (ArticleWorkflow.production_flag_iop_ready) and BeginPublication refuses to start without it.
WJS_JOURNALS_REQUIRING_PUBLISHER_CONFIRMATION = ["JCAP"]

# The list of journals for which the "send short description and image for social media" feature is enabled
# and the "social" email notification is sent on publication.
# Kept linked to WJS_ARTICLE_PUBLISHED_SOCIAL_NOTIFICATION_EMAILS (refs wjs/specs#3016).
WJS_JOURNALS_WITH_SOCIAL_MEDIA_FILES = list(WJS_ARTICLE_PUBLISHED_SOCIAL_NOTIFICATION_EMAILS.keys())

# Associating each journal with Its custom Review Form
WJS_REVIEW_CUSTOM_REPORT_FORMS = {
    None: "plugins.wjs_review.forms.JCOMReportForm",
    "JCOM": "plugins.wjs_review.forms.JCOMReportForm",
    "JCOMAL": "plugins.wjs_review.forms.JCOMReportForm",
    "JCAP": "plugins.wjs_review.forms.JCAPReportForm",
    "JQuant": "plugins.wjs_review.forms.JQuantReportForm",
}

# (x,y) position of the watermark
WATERMARK_X_POSITION = 10
WATERMARK_Y_POSITION = 720

CORE_THEMES = [
    "OLH",
    "material",
    "clean",
    "wjs-bootstrap",
]

WJS_ARTICLE_LANGUAGES = {
    None: [("eng", _("English"))],
    "JCOM": [
        (
            "eng",
            _("English"),
        ),
        ("deu", _("German")),
        ("fra", _("French")),
        ("spa", _("Spanish")),
        ("por", _("Portuguese")),
        ("ita", _("Italian")),
    ],
    "JCOMAL": [("spa", _("Spanish")), ("por", _("Portuguese"))],
}

WJS_ARTICLE_KEYWORDS_LIMITS = {
    None: {
        "min": 1,
        "max": 3,
    },
}

WJS_ALLOW_DIRECTOR_HIJACKING = False
"""
Allow directors to hijack other users.
"""

WJS_ALLOW_HIJACK_SU_ACCOUNTS = True
"""
Allow EO to hijack superusers.
"""

WJS_USE_WJS_SUBMISSION = {
    None: True,
    "JCOM": True,
    "JCOMAL": True,
}
"""
Use custom submission/revision process or the standard one.
"""

ISSUE_TRACKER_URLS = {
    "wjs-help": "https://gitlab.sissamedialab.it/wjs/wjs-help/-/issues/",
    "rogne": "https://gitlab.sissamedialab.it/calderan/rogne/-/issues/",
    "post-production": "https://gitlab.sissamedialab.it/calderan/pipicor/-/issues/",
}
"""
URLs of the issue trackers used for the "Open Issue" button in actions section.
"""

PROFILE_FIELDS = {
    None: (
        "first_name",
        "middle_name",
        "last_name",
        "year_of_birth",
        "email",
        "gender",
        "profession",
        "biography",
        "alternative_email",
        "personal_interest",
        "publication_alert",
        "records_arxiv",
        "records_inspire",
        "records_scix",
        "facebook",
        "twitter",
        "linkedin",
        "records_other",
    ),
    "JCAP": (
        "first_name",
        "middle_name",
        "last_name",
        "year_of_birth",
        "email",
        "gender",
        "career_stage",
        "alternative_email",
        "personal_interest",
        "records_arxiv",
        "records_inspire",
        "records_scix",
        "records_other",
    ),
    "JCOM": (
        "first_name",
        "middle_name",
        "last_name",
        "year_of_birth",
        "email",
        "gender",
        "profession",
        "biography",
        "alternative_email",
        "personal_interest",
        "publication_alert",
        "facebook",
        "twitter",
        "linkedin",
        "records_other",
    ),
    "JCOMAL": (
        "first_name",
        "middle_name",
        "last_name",
        "year_of_birth",
        "email",
        "gender",
        "profession",
        "biography",
        "alternative_email",
        "personal_interest",
        "publication_alert",
        "facebook",
        "twitter",
        "linkedin",
        "records_other",
    ),
    "JQuant": (
        "first_name",
        "middle_name",
        "last_name",
        "year_of_birth",
        "email",
        "gender",
        "alternative_email",
        "personal_interest",
        "records_arxiv",
        "records_inspire",
        "linkedin",
        "records_other",
    ),
}

TINYMCE_JS_URL = f"{STATIC_URL}/tinymce/tinymce.min.js"


SUBMISSION_ARTICLE_LANGUAGES = WJS_ARTICLE_LANGUAGES
SUBMISSION_ENABLE_FREE_KEYWORD = False

SUBMISSION_UNIQUENESS_CHECK = {
    None: "plugins.wjs_review.unique_check.check_article_uniqueness_by_submission_status_and_section_in_all_journals_combined",  # noqa: E501
}

# Access mode code corrections (errata/addenda) are published with. JCAP, JSTAT and JINST publish them as "Free to
# read", all other journals as open access; licence and copyright are always those of the original article. This dict
# fully replaces wjs-submission's default (no merging), so the `None` fallback is repeated here too.
SUBMISSION_CORRECTION_ACCESS_MODE_CODE = {
    None: "open-access",
    "JCAP": "free-to-read",
    "JSTAT": "free-to-read",
    "JINST": "free-to-read",
}

# Overrides wjs-submission's DEFAULT_CORRESPONDENCE_AUTHOR_VALIDATION_FUNCTION: injection point for journals
# whose rules the required-fields dict below (SUBMISSION_CORRESPONDENCE_AUTHOR_REQUIRED_FIELDS) cannot express.
# Signature: `validation(user, journal) -> bool`.
# At present all the functions listed here just evaluate that dict; JCAP and JCOM/JCOMAL still have their own so
# that one journal can be given different logic without refactoring.
# Step 4 always lists the labels of the dict: a journal injecting its own logic should adjust its dict entry too.
#
# This dict fully replaces the default defined in wjs-submission (no merging), so the `None` fallback is repeated.
SUBMISSION_CORRESPONDENCE_AUTHOR_VALIDATION_FUNCTION = {
    "JCAP": "wjs.jcom_profile.account_validation.jcap_correspondence_author_validation",
    "JCOM": "wjs.jcom_profile.account_validation.jcom_correspondence_author_validation",
    "JCOMAL": "wjs.jcom_profile.account_validation.jcom_correspondence_author_validation",
    None: "plugins.wjs_submission.account_validation.default_correspondence_author_validation",
}

# OpenTelemetry tracing
# ---------------------
# Disabled by default; enable per-environment with OTEL_PERFORMANCE_TRACING_ENABLED=true
# and/or OTEL_ERROR_TRACING_ENABLED=true.
# All journals report under a single service name. Setup lives in
# wjs/jcom_profile/tracing.py (called from wjs/channels/asgi.py); Jaeger runs via the
# repo-root docker-compose-jaeger.yml. Defaults are imported from tracing.py so the
# settings layer and the asgi-time setup cannot drift.
from wjs.jcom_profile.tracing import (
    DEFAULT_OTLP_ENDPOINT,
    DEFAULT_SAMPLER_RATIO,
    DEFAULT_SERVICE_NAME,
)

OTEL_PERFORMANCE_TRACING_ENABLED = os.environ.get("OTEL_PERFORMANCE_TRACING_ENABLED", "false")
OTEL_ERROR_TRACING_ENABLED = os.environ.get("OTEL_ERROR_TRACING_ENABLED", "false")
OTEL_SERVICE_NAME = os.environ.get("OTEL_SERVICE_NAME", DEFAULT_SERVICE_NAME)
OTEL_EXPORTER_OTLP_ENDPOINT = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", DEFAULT_OTLP_ENDPOINT)
OTEL_TRACES_SAMPLER_RATIO = os.environ.get("OTEL_TRACES_SAMPLER_RATIO", DEFAULT_SAMPLER_RATIO)

OTEL_ERROR_TRACING_CAPTURE_LOCALS = os.environ.get("OTEL_ERROR_TRACING_CAPTURE_LOCALS", "true")

# When error tracing captures locals, append the middleware that enriches error spans.
from wjs.jcom_profile.tracing import (  # noqa: E402
    capture_locals_enabled as _otel_capture_locals_enabled,
)
from wjs.jcom_profile.tracing import (
    error_tracing_enabled as _otel_error_tracing_enabled,
)

if _otel_error_tracing_enabled() and _otel_capture_locals_enabled():
    MIDDLEWARE = tuple(MIDDLEWARE) + ("wjs.jcom_profile.tracing.OTelErrorLocalsMiddleware",)

# Required profile fields of a correspondence author per journal, with the public labels shown in submission
# step 4. The entry format (label, paths, allowed, profile) and its evaluation rules are documented in
# `wjs.jcom_profile.constants.ProfileRequiredFieldEntry`.
# JCOM/JCOMAL/JCAP need JCOMProfile fields (profession, biography, records_*), which wjs-submission must not
# depend on (see wjs-submission-project#30). Fully replaces the default (no merging): repeat the `None` entry.
from wjs.jcom_profile.constants import (  # noqa: E402
    PROFESSIONAL_LINKS_GROUP_HELP,
    PROFESSIONAL_LINKS_LABEL,
    PROFESSIONS,
    ProfileHint,
    ProfileRequiredFieldEntry,
)

# Keep the `jcomprofile.*` paths first: a user without a JCOMProfile must raise (as the former JCAP validator did)
# instead of passing thanks to a social handle.
# Each journal lists only the link fields it shows (see `PROFILE_FIELDS`), so a value in a field the journal hides
# never makes an author eligible. The check in `wjs/jcom_profile/checks.py` keeps rules and `PROFILE_FIELDS` aligned.
_JCOM_PROFESSIONAL_LINKS_ENTRY: ProfileRequiredFieldEntry = {
    "label": PROFESSIONAL_LINKS_LABEL,
    "paths": [
        "jcomprofile.records_other",
        "facebook",
        "twitter",
        "linkedin",
    ],
    "profile": {
        "section": "core_edit_profile_additional",
        "group_help": PROFESSIONAL_LINKS_GROUP_HELP,
        "fields": [
            "records_other",
            "facebook",
            "twitter",
            "linkedin",
        ],
    },
}
_JCAP_PROFESSIONAL_LINKS_ENTRY: ProfileRequiredFieldEntry = {
    "label": PROFESSIONAL_LINKS_LABEL,
    "paths": [
        "jcomprofile.records_scix",
        "jcomprofile.records_inspire",
        "jcomprofile.records_arxiv",
        "jcomprofile.records_other",
    ],
    "profile": {
        "section": "core_edit_profile_additional",
        "group_help": PROFESSIONAL_LINKS_GROUP_HELP,
        "fields": [
            "records_scix",
            "records_inspire",
            "records_arxiv",
            "records_other",
        ],
    },
}
_NAME_ENTRY: ProfileRequiredFieldEntry = {
    "label": _("Name"),
    "paths": ["last_name", "first_name"],
    "profile": {"section": "core_edit_profile", "fields": ["first_name", "last_name"]},
}
_EMAIL_ENTRY: ProfileRequiredFieldEntry = {
    "label": _("Email"),
    "paths": ["email"],
    "profile": {"section": "core_edit_profile_email", "fields": ["email"]},
}
_ACTIVE_ENTRY: ProfileRequiredFieldEntry = {"label": _("Active account"), "paths": ["is_active"]}
_AFFILIATION_PROFILE: ProfileHint = {"section": "core_edit_profile_affiliations", "fields": []}
_JCOM_REQUIRED_FIELDS: list[ProfileRequiredFieldEntry] = [
    _ACTIVE_ENTRY,
    _NAME_ENTRY,
    _EMAIL_ENTRY,
    {
        "label": _("Profession"),
        "paths": ["jcomprofile.profession"],
        "allowed": [choice[0] for choice in PROFESSIONS],
        "profile": {"section": "core_edit_profile", "fields": ["profession"]},
    },
    {
        "label": _("Biography"),
        "paths": ["biography"],
        "profile": {"section": "core_edit_profile", "fields": ["biography"]},
    },
    _JCOM_PROFESSIONAL_LINKS_ENTRY,
]
SUBMISSION_CORRESPONDENCE_AUTHOR_REQUIRED_FIELDS: dict[str | None, list[ProfileRequiredFieldEntry]] = {
    "JCOM": _JCOM_REQUIRED_FIELDS,
    "JCOMAL": _JCOM_REQUIRED_FIELDS,
    "JCAP": [
        _ACTIVE_ENTRY,
        {
            "label": _("First name"),
            "paths": ["first_name"],
            "profile": {"section": "core_edit_profile", "fields": ["first_name"]},
        },
        _EMAIL_ENTRY,
        {"label": _("Affiliation"), "paths": ["affiliation"], "profile": _AFFILIATION_PROFILE},
        _JCAP_PROFESSIONAL_LINKS_ENTRY,
    ],
    None: [
        _ACTIVE_ENTRY,
        _NAME_ENTRY,
        _EMAIL_ENTRY,
        {"label": _("Affiliation"), "paths": ["institution"], "profile": _AFFILIATION_PROFILE},
    ],
}
