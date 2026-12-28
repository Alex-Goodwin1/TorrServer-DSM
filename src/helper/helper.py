#!/usr/bin/env python3

import base64
import grp
import hashlib
import html
import json
import os
import platform
import pwd
import re
import shutil
import subprocess
import sys
import time
import threading
import ssl
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse, urlsplit, quote


# The helper is only reachable through DSM nginx (see nginx/TorrServer.conf),
# which proxies to 127.0.0.1. It must never listen on a public interface: it
# has no authentication of its own.
HOST = "127.0.0.1"
HELPER_PORT = 42777

MAX_POST_BYTES = 64 * 1024
USERNAME_MAX_LENGTH = 64
MAX_ACCOUNTS = 20

# TORRSERVER_DSM_VAR exists for the test suite; DSM never sets it.
PACKAGE_VAR = os.environ.get("TORRSERVER_DSM_VAR") or "/var/packages/TorrServer/var"
TORRSERVER_BIN = "/var/packages/TorrServer/target/bin/TorrServer"
# The one log of the package: TorrServer, the start/stop scripts, the Helper
# and certificate-helper all append to it. The Helper rotates it by size.
TORRSERVER_LOG = os.path.join(PACKAGE_VAR, "TorrServer.log")

LOG_FILES = {
    "TorrServer.log": TORRSERVER_LOG,
    "TorrServer.log.1": TORRSERVER_LOG + ".1",
    "TorrServer.log.2": TORRSERVER_LOG + ".2",
}
LOG_MAX_SIZE = 2 * 1024 * 1024
LOG_BACKUP_COUNT = 2

PORT_FILE = os.path.join(PACKAGE_VAR, "torrserver.port")
AUTH_FILE = os.path.join(PACKAGE_VAR, "torrserver.auth")
ACCS_FILE = os.path.join(PACKAGE_VAR, "accs.db")
TORRSERVER_DIR_FILE = os.path.join(PACKAGE_VAR, "torrserver.dir")
# Cache directory chosen while TorrServer was not running; applied by
# pending_cache_loop() as soon as the API answers.
CACHE_PENDING_FILE = os.path.join(PACKAGE_VAR, "cache.pending")
FUSE_FILE = os.path.join(PACKAGE_VAR, "torrserver.fuse")
HTTPS_FILE = os.path.join(PACKAGE_VAR, "torrserver.https")
HTTPS_PORT_FILE = os.path.join(PACKAGE_VAR, "torrserver.https.port")
FORCE_HTTPS_FILE = os.path.join(PACKAGE_VAR, "torrserver.force.https")
HTTP_MEDIA_FILE = os.path.join(PACKAGE_VAR, "torrserver.http.media")
PLEX_SCAN_FILE = os.path.join(PACKAGE_VAR, "torrserver.plex.scan")
PLEX_URL_FILE = os.path.join(PACKAGE_VAR, "torrserver.plex.url")
PLEX_TOKEN_FILE = os.path.join(PACKAGE_VAR, "torrserver.plex.token")
PLEX_SECTION_FILE = os.path.join(PACKAGE_VAR, "torrserver.plex.section")
PLEX_ON_ADD_FILE = os.path.join(PACKAGE_VAR, "torrserver.plex.onadd")
PLEX_ON_REMOVE_FILE = os.path.join(PACKAGE_VAR, "torrserver.plex.onremove")
PLEX_DEFAULT_URL = "http://127.0.0.1:32400"
PROXY_URL_FILE = os.path.join(PACKAGE_VAR, "torrserver.proxy.url")
HTTPS_ONLY_FILE = os.path.join(PACKAGE_VAR, "torrserver.https.only")

HELPER_DIR = os.path.dirname(os.path.abspath(__file__))
STATUS_LOGO_FILE = os.path.join(HELPER_DIR, "torrserver-status.png")

RESTART_SCRIPT = "/var/packages/TorrServer/scripts/restart-torrserver"
TORRSERVER_SETTINGS = os.path.join(PACKAGE_VAR, "settings.json")
TORRENT_PORT_PATTERN = re.compile(r'("PeersListenPort"\s*:\s*)(\d+)')
RESTART_LOCK = os.path.join(PACKAGE_VAR, "restart.lock")
RESTART_MIN_SECONDS = 3
RESTART_GIVE_UP_SECONDS = 90
RESTART_STATE = {"started": None}

LOCALE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "locales")
LANGUAGE_FILE = os.path.join(PACKAGE_VAR, "helper.language")
SUPPORTED_LANGUAGES = ("en", "ru", "lt", "pl", "uk")
LANGUAGE_NAMES = {
    "en": "English",
    "ru": "Русский",
    "lt": "Lietuvių",
    "pl": "Polski",
    "uk": "Українська",
}


# ---------------------------------------------------------------------------
# Authentication
#
# nginx proxies /webman/3rdparty/TorrServer/helper/ to this server WITHOUT any
# DSM login check, so the helper must verify the DSM session itself. It asks
# DSM's own authenticate.cgi (the documented way for third-party CGIs) who the
# caller is and only serves DSM administrators. Everything fails closed.
# ---------------------------------------------------------------------------
AUTH_CGI_PATHS = (
    "/usr/syno/synoman/webman/modules/authenticate.cgi",
    "/usr/syno/synoman/webman/authenticate.cgi",
)
ADMIN_GROUP = "administrators"
AUTH_CACHE_SECONDS = 15
AUTH_DENIED_CACHE_SECONDS = 2
AUTH_CACHE_MAX = 256

# The DSM desktop passes its CSRF token (SynoToken) in the iframe URL; it is
# kept in a cookie scoped to the helper so later links and form posts carry it.
TOKEN_COOKIE = "TorrServerSynoToken"
TOKEN_COOKIE_PATH = "/webman/3rdparty/TorrServer/"
TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_\-+/=.]{1,256}$")
USER_PATTERN = re.compile(r"^[\w.@\\ -]{1,128}$")

_AUTH_CACHE = {}
_AUTH_CACHE_LOCK = threading.Lock()


def auth_log(message):
    try:
        print("helper-auth: {}".format(message), file=sys.stderr, flush=True)
    except Exception:
        pass


def parse_cgi_user(output):
    """Extract the user name printed by authenticate.cgi."""
    text = (output or "").replace("\r\n", "\n").strip()

    if not text:
        return ""

    # Some builds print CGI headers first.
    first = text.split("\n", 1)[0]
    if ":" in first and "\n\n" in text:
        text = text.split("\n\n", 1)[1].strip()

    line = text.split("\n", 1)[0].strip()
    return line if USER_PATTERN.match(line) else ""


def run_authenticate_cgi(cookie, token, remote_addr, host):
    """Return ``(user, reason)``; user is "" when the session is not valid."""
    reason = "authenticate.cgi not found"

    for path in AUTH_CGI_PATHS:
        if not os.access(path, os.X_OK):
            continue

        env = {
            "PATH": "/usr/syno/bin:/usr/syno/sbin:/usr/bin:/usr/sbin:/bin:/sbin",
            "HTTP_COOKIE": cookie,
            "REMOTE_ADDR": remote_addr,
            "HTTP_HOST": host,
            "REQUEST_METHOD": "GET",
            "SERVER_PROTOCOL": "HTTP/1.1",
        }
        if token:
            env["HTTP_X_SYNO_TOKEN"] = token

        try:
            result = subprocess.run(
                [path],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=5,
                universal_newlines=True,
            )
        except Exception as e:
            reason = "{} failed: {}".format(os.path.basename(path), e)
            continue

        user = parse_cgi_user(result.stdout)
        if user:
            return user, ""

        reason = "{} rc={} returned no user (stdout {} bytes, stderr {} bytes)".format(
            path, result.returncode, len(result.stdout or ""), len(result.stderr or "")
        )

    return "", reason


def is_dsm_admin(username):
    """True when *username* belongs to the DSM administrators group.

    DSM user names are case-insensitive: authenticate.cgi may print "Vlad"
    while the account is stored as "vlad", so both spellings are tried.
    """
    try:
        group = grp.getgrnam(ADMIN_GROUP)
    except KeyError:
        return False

    wanted = username.lower()

    if any(member.lower() == wanted for member in group.gr_mem):
        return True

    entry = None
    system_name = username

    for candidate in dict.fromkeys((username, wanted)):
        try:
            entry = pwd.getpwnam(candidate)
            system_name = candidate
            break
        except KeyError:
            continue

    if entry is None:
        return False

    if entry.pw_gid == group.gr_gid:
        return True

    try:
        return group.gr_gid in os.getgrouplist(system_name, entry.pw_gid)
    except OSError:
        return False


def check_dsm_session(cookie, token, remote_addr, host=""):
    """Return ``(admin_user, reason)``; admin_user is "" when access is denied."""
    if not cookie:
        return "", "no session cookie"

    key = hashlib.sha256(
        "\0".join((cookie, token, remote_addr)).encode("utf-8", "replace")
    ).hexdigest()
    now = time.monotonic()

    with _AUTH_CACHE_LOCK:
        cached = _AUTH_CACHE.get(key)
        if cached and cached[0] > now:
            return cached[1], cached[2]

    user, reason = run_authenticate_cgi(cookie, token, remote_addr, host)

    if user and not is_dsm_admin(user):
        reason = "user '{}' is not a DSM administrator".format(user)
        user = ""

    lifetime = AUTH_CACHE_SECONDS if user else AUTH_DENIED_CACHE_SECONDS

    with _AUTH_CACHE_LOCK:
        if len(_AUTH_CACHE) >= AUTH_CACHE_MAX:
            for stale in [k for k, v in _AUTH_CACHE.items() if v[0] <= now]:
                _AUTH_CACHE.pop(stale, None)
            if len(_AUTH_CACHE) >= AUTH_CACHE_MAX:
                _AUTH_CACHE.clear()
        _AUTH_CACHE[key] = (now + lifetime, user, reason)

    return user, reason


def get_language():
    value = read_file(LANGUAGE_FILE, "en").strip().lower()
    return value if value in SUPPORTED_LANGUAGES else "en"


def set_language(language):
    language = str(language or "").strip().lower()
    if language not in SUPPORTED_LANGUAGES:
        return False
    write_file(LANGUAGE_FILE, language)
    return True


def load_locale(language=None):
    language = language or get_language()
    path = os.path.join(LOCALE_DIR, language + ".json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


_HTML_TOKEN_RE = re.compile(
    r"(<script\b[^>]*>)(.*?)(</script>)"      # 1-3: script open / body / close
    r"|<style\b.*?</style>"                   # style: never translated
    r"|<(pre|td|span|div)\b[^>]*\btranslate=\"no\"[^>]*>.*?</\4>"   # 4: data (log lines, paths)
    r"|<!--.*?-->"                             # comments: never translated
    r"|<[^>]+>",                               # any other tag
    re.S | re.I,
)
_TRANSLATABLE_ATTR_RE = re.compile(
    r"""(\b(?:placeholder|title|alt|aria-label)\s*=\s*)("[^"]*"|'[^']*')""",
    re.I,
)


CARD_ICONS = {
    "status": '<rect x="3" y="3" width="7" height="9" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/>'
              '<rect x="14" y="12" width="7" height="9" rx="1.5"/><rect x="3" y="16" width="7" height="5" rx="1.5"/>',
    "settings": '<path d="M4 7h10M18 7h2M4 17h2M10 17h10"/><circle cx="16" cy="7" r="2"/><circle cx="8" cy="17" r="2"/>',
    "logs": '<path d="M6 3h9l4 4v14H6z"/><path d="M15 3v4h4M9 12h7M9 16h7"/>',
    "server": '<rect x="3" y="4" width="18" height="7" rx="2"/><rect x="3" y="13" width="18" height="7" rx="2"/>'
              '<path d="M7 7.5h.01M7 16.5h.01"/>',
    "cpu": '<rect x="6" y="6" width="12" height="12" rx="2"/><rect x="9.5" y="9.5" width="5" height="5"/>'
           '<path d="M9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3"/>',
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/>',
    "key": '<circle cx="8" cy="15" r="4"/><path d="M10.8 12.2L20 3M17 6l3 3M14.5 8.5l2 2"/>',
    "lock": '<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
    "globe": '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.5 2.4 3.8 5.4 3.8 9s-1.3 6.6-3.8 9c-2.5-2.4-3.8-5.4-3.8-9S9.5 5.4 12 3z"/>',
    "shield": '<path d="M12 3l8 3v6c0 4.5-3.2 8.2-8 9-4.8-.8-8-4.5-8-9V6z"/><path d="M9 12l2 2 4-4"/>',
}


def inline_icons(content):
    """Replace data-icon markers by inline SVG, drawn in the text colour."""
    def draw(match):
        name = match.group(2)
        return '{}><svg viewBox="0 0 24 24" aria-hidden="true">{}</svg>'.format(
            match.group(1), CARD_ICONS[name])
    return re.sub(r'(<span class="(?:metric|side)-icon[^"]*") data-icon="([a-z]+)">', draw, content)


def localize_html(content):
    """Translate English source strings in rendered HTML.

    Locale files use the English text as key. Only text that is meant for the
    reader is translated:

    * text nodes,
    * the placeholder / title / alt / aria-label attributes,
    * string literals inside <script> (the key must start right after a quote).

    Text from outside (log lines, folder names) is wrapped in an element with
    translate="no" and is never changed: a key such as "Start" must not turn
    "Starting" into "Запуститьing" or a folder called "Status" into "Статус".

    Everything else (``value``, ``href``, ``id``, ``onclick``, identifiers in
    scripts, CSS, ``data:`` URIs) is left untouched, so form values typed by
    the user, paths and embedded images can never be altered by a translation.
    """
    content = inline_icons(content)
    translations = {
        source: str(translated)
        for source, translated in load_locale().items()
        if source and source != str(translated)
    }
    if not translations:
        return content

    ordered = sorted(translations, key=len, reverse=True)

    # Keys that contain markup (e.g. <b>..</b>) span several tokens, so they
    # are applied to the whole document first. They are full sentences, so an
    # accidental match elsewhere is not a practical concern.
    for source in ordered:
        if "<" in source:
            content = content.replace(source, translations[source])

    plain = [source for source in ordered if "<" not in source]
    if not plain:
        return content

    text_re = re.compile("|".join(re.escape(source) for source in plain))
    script_re = re.compile(
        "(?<=['\"])(?:" + "|".join(re.escape(source) for source in plain) + ")"
    )

    def translate_text(text):
        return text_re.sub(lambda m: translations[m.group(0)], text)

    def translate_script(text):
        return script_re.sub(lambda m: translations[m.group(0)], text)

    def translate_tag(tag):
        return _TRANSLATABLE_ATTR_RE.sub(
            lambda m: m.group(1) + translate_text(m.group(2)), tag
        )

    parts = []
    position = 0

    for match in _HTML_TOKEN_RE.finditer(content):
        parts.append(translate_text(content[position:match.start()]))

        token = match.group(0)

        if match.group(1) is not None:
            parts.append(match.group(1))
            parts.append(translate_script(match.group(2)))
            parts.append(match.group(3))
        elif match.group(4) is not None:
            parts.append(token)          # marked translate="no": shown as it is
        elif token.startswith("<") and not re.match(r"<(?:style|!--)", token, re.I):
            parts.append(translate_tag(token))
        else:
            parts.append(token)

        position = match.end()

    parts.append(translate_text(content[position:]))
    return "".join(parts)


def language_selector():
    current = get_language()
    options = []
    for code in SUPPORTED_LANGUAGES:
        selected = " selected" if code == current else ""
        options.append(
            '<option value="{}"{}>{}</option>'.format(
                code, selected, html.escape(LANGUAGE_NAMES[code])
            )
        )

    return """
<div class="settings-card language-card">
    <div class="settings-card-body">
        <form method="post" action="./language">
            <div class="form-row">
                <label for="language"><span class="metric-icon" data-icon="globe"></span><span>Language</span></label>
                <select id="language" name="language" onchange="this.form.submit()">
                    {}
                </select>
            </div>
        </form>
    </div>
</div>
""".format("".join(options))


def read_file(path, default=""):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return default


def write_file(path, value, mode=None):
    """Atomically replace *path*. *mode* (e.g. 0o600) is applied at creation."""
    tmp = path + ".tmp"

    try:
        os.unlink(tmp)
    except OSError:
        pass

    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    fd = os.open(tmp, flags, 0o644 if mode is None else mode)

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(value)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_dsm_version_file():
    for path in ("/etc.defaults/VERSION", "/etc/VERSION"):
        try:
            data = {}

            with open(path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()

                    if "=" in line:
                        key, value = line.split("=", 1)
                        data[key.strip()] = value.strip().strip('"')

            if data:
                return data

        except Exception:
            pass

    return {}


def get_dsm_version():
    data = read_dsm_version_file()
    version = data.get("productversion", "")
    build = data.get("buildnumber", "")

    if not version:
        return "Unknown"

    return "{}-{}".format(version, build) if build else version


def get_nas_model():
    model = read_file("/proc/sys/kernel/syno_hw_version", "").strip()

    if model:
        return model

    data = read_dsm_version_file()

    return (
        data.get("modelname", "").strip()
        or data.get("unique", "").strip()
        or "Unknown"
    )


def get_cpu_model():
    hardware = ""

    try:
        with open("/proc/cpuinfo", "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if ":" not in line:
                    continue

                key, value = line.split(":", 1)
                key = key.strip().lower()
                value = value.strip()

                if key == "model name" and value:
                    return value

                if key == "hardware" and value:
                    hardware = value

    except Exception:
        pass

    if hardware:
        return hardware

    try:
        value = platform.processor().strip()
        if value and not value.isdigit():
            return value
    except Exception:
        pass

    return "Unknown"


def get_cpu_cores():
    try:
        return os.cpu_count() or 1
    except Exception:
        return 1


def get_memory_text(path="/proc/meminfo"):
    """RAM as "used / total GB", or "-" when it cannot be read."""
    try:
        values = {}
        with open(path, encoding="utf-8") as f:
            for line in f:
                name, _, rest = line.partition(":")
                parts = rest.split()
                if parts and parts[0].isdigit():
                    values[name] = int(parts[0])
        total = values["MemTotal"]
        used = total - values.get("MemAvailable", values.get("MemFree", 0))
        gb = 1024.0 * 1024.0
        return "{:.1f} / {:.1f} GB".format(used / gb, total / gb)
    except (OSError, KeyError, ValueError):
        return "-"


def get_architecture():
    try:
        return platform.machine()
    except Exception:
        return "Unknown"


def get_torrserver_version():
    try:
        result = subprocess.run(
            [TORRSERVER_BIN, "--version"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=5,
        )

        output = result.stdout.strip()

        if output:
            return output

    except Exception:
        pass

    return "Unknown"


def get_port():
    port = 8090

    value = read_file(PORT_FILE, "")

    if value.isdigit():
        number = int(value)

        if 1 <= number <= 65535:
            port = number

    return port


def get_running_ports():
    result = {
        "http": None,
        "https": None,
        "ssl": False,
        "force_https": False,
        "https_only": False,
    }

    try:
        pid_result = subprocess.run(
            ["pidof", "TorrServer"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=3,
        )

        pids = pid_result.stdout.strip().split()
        if not pids:
            return result

        for pid in pids:
            try:
                with open("/proc/{}/cmdline".format(pid), "rb") as f:
                    raw_args = f.read().split(b"\0")

                args = [
                    item.decode("utf-8", errors="replace")
                    for item in raw_args
                    if item
                ]

                if not args:
                    continue

                executable = args[0]
                if not executable.endswith("/TorrServer"):
                    continue

                for index, arg in enumerate(args):
                    if arg == "-p" and index + 1 < len(args):
                        value = args[index + 1]
                        if value.isdigit():
                            port = int(value)
                            if 1 <= port <= 65535:
                                result["http"] = port

                    elif arg == "--ssl":
                        result["ssl"] = True

                    elif arg == "--sslport" and index + 1 < len(args):
                        value = args[index + 1]
                        if value.isdigit():
                            port = int(value)
                            if 1 <= port <= 65535:
                                result["https"] = port

                    elif arg == "--force-https":
                        result["force_https"] = True

                    elif arg == "--https-only":
                        result["https_only"] = True

                return result

            except (OSError, IOError):
                continue

    except Exception:
        pass

    return result


def get_auth_enabled():
    return read_file(AUTH_FILE, "0") == "1" and os.path.isfile(ACCS_FILE)


def get_https_enabled():
    return read_file(HTTPS_FILE, "0") == "1"


def get_https_port():
    port = 8091

    value = read_file(HTTPS_PORT_FILE, "")

    if value.isdigit():
        number = int(value)

        if 1 <= number <= 65535:
            port = number

    return port


def get_force_https():
    return read_file(FORCE_HTTPS_FILE, "0") == "1"


def get_http_media():
    return read_file(HTTP_MEDIA_FILE, "0") == "1"


PLEX_SECTION_PATTERN = re.compile(r"^[0-9]{1,6}$")
PLEX_MAX_SECTIONS = 10
PLEX_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_\-]{8,128}$")
PLEX_URL_PATTERN = re.compile(r"^https?://[A-Za-z0-9.\-]+(:[0-9]{1,5})?$")


def normalize_plex_url(value):
    """``http(s)://host[:port]`` without a trailing slash, or "" when invalid."""
    value = (value or "").strip().rstrip("/")
    return value if PLEX_URL_PATTERN.match(value) else ""


def normalize_proxy_url(value):
    """The address of TorrServer behind a reverse proxy: ``http(s)://host[:port][/path]``
    without a trailing slash, or "" when it is empty or not usable."""
    value = (value or "").strip()
    if not value or len(value) > 200 or re.search(r"[\s\"'<>\\]", value):
        return ""
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return ""
    if parts.username or parts.password or parts.query or parts.fragment:
        return ""
    try:
        parts.port
    except ValueError:
        return ""
    return value.rstrip("/")


def get_proxy_url():
    return normalize_proxy_url(read_file(PROXY_URL_FILE, ""))


def normalize_plex_sections(value):
    """"6, 7;6" -> "6,7": the library IDs once each, or "" when something is not a number."""
    parts = [part for part in re.split(r"[,;\s]+", (value or "").strip()) if part]
    sections = []
    for part in parts:
        if not PLEX_SECTION_PATTERN.match(part):
            return ""
        if part not in sections:
            sections.append(part)
    if not sections or len(sections) > PLEX_MAX_SECTIONS:
        return ""
    return ",".join(sections)


def get_plex_settings():
    """The Plex scan settings. ``active`` means FUSE and the option are on. The
    library IDs are optional: without them every library is scanned."""
    url = normalize_plex_url(read_file(PLEX_URL_FILE, PLEX_DEFAULT_URL)) or PLEX_DEFAULT_URL
    token = read_file(PLEX_TOKEN_FILE, "")
    section = read_file(PLEX_SECTION_FILE, "")
    scan = read_file(PLEX_SCAN_FILE, "0") == "1" and read_file(FUSE_FILE, "0") == "1"
    return {
        "scan": scan,
        "url": url,
        "token": token,
        "section": section,
        "on_add": read_file(PLEX_ON_ADD_FILE, "1") == "1",
        "on_remove": read_file(PLEX_ON_REMOVE_FILE, "1") == "1",
        "active": bool(scan and token),
    }


def get_https_only():
    return read_file(HTTPS_ONLY_FILE, "0") == "1"


def is_torrserver_running():
    try:
        result = subprocess.run(
            ["pidof", "TorrServer"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=3,
        )

        return bool(result.stdout.strip())

    except Exception:
        return False


def get_status():
    return "Running" if is_torrserver_running() else "Stopped"


def get_torrserver_uptime():
    try:
        result = subprocess.run(
            ["pidof", "TorrServer"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=3,
        )
        pids = result.stdout.strip().split()
        if not pids:
            return "Stopped"

        with open("/proc/{}/stat".format(pids[0]), "r", encoding="utf-8") as f:
            stat_data = f.read().split()

        start_ticks = int(stat_data[21])

        with open("/proc/uptime", "r", encoding="utf-8") as f:
            system_uptime = float(f.read().split()[0])

        clock_ticks = os.sysconf(os.sysconf_names["SC_CLK_TCK"])
        elapsed = max(0, int(system_uptime - (start_ticks / clock_ticks)))

        days = elapsed // 86400
        hours = (elapsed % 86400) // 3600
        minutes = (elapsed % 3600) // 60

        if days:
            return "{}d {}h {}m".format(days, hours, minutes)
        if hours:
            return "{}h {}m".format(hours, minutes)
        return "{}m".format(minutes)

    except Exception:
        return "Unknown"


# The message is built from three fixed sentences around the folder and the
# share, so that each part has its own translation and the user sees which
# shared folder needs the permission.
NOT_WRITABLE_A = "The TorrServer service user cannot write to "
NOT_WRITABLE_B = ". Give the TorrServer user Read/Write permission on the shared folder "
NOT_WRITABLE_C = " (in DSM: Control Panel → Shared Folder → Edit → Permissions → System internal user)."


def share_of(path):
    """/volume1/docker/PlexTorr -> docker (the shared folder that holds it)."""
    parts = [p for p in path.split("/") if p]
    return parts[1] if len(parts) >= 2 else (parts[0] if parts else path)


def not_writable_message(path):
    return NOT_WRITABLE_A + path + NOT_WRITABLE_B + share_of(path) + NOT_WRITABLE_C


SUBDIRECTORIES = ("Cache", "FUSE")


def prepare_directory_directly(torrserver_dir):
    """Create Cache and FUSE as the service user, without root.

    Returns True when both exist and are writable, False when root is needed
    (the service user may not write there). Raises ValueError for a problem
    that root would not fix either.
    """
    for name in SUBDIRECTORIES:
        path = os.path.join(torrserver_dir, name)

        if os.path.islink(path):
            raise ValueError(
                "TorrServer subdirectory must not be a symbolic link: {}".format(path)
            )

        if os.path.exists(path):
            if not os.path.isdir(path):
                raise ValueError(
                    "TorrServer subdirectory is not a directory: {}".format(path)
                )

            if not os.access(path, os.W_OK | os.X_OK):
                return False

            continue

        try:
            os.mkdir(path, 0o755)
        except PermissionError:
            return False
        except FileExistsError:
            continue
        except OSError as e:
            raise ValueError("Failed to create TorrServer subdirectory: {} ({})".format(path, e))

    return True


def prepare_torrserver_directory(torrserver_dir):
    if not torrserver_dir:
        return False, "Choose the TorrServer directory with the Browse button"

    # The package runs as its own unprivileged user, so the share has to grant
    # it access (the usual DSM way). No root is involved.
    try:
        if prepare_directory_directly(torrserver_dir):
            return True, ""
    except ValueError as e:
        return False, str(e)

    return False, not_writable_message(torrserver_dir)


def restart_torrserver():
    """
    Restart the TorrServer process; no root and no sudo are involved.

    restart-torrserver stops the TorrServer binary and starts it again with
    the saved settings. The helper keeps running, so it is not touched, and
    its pid is handed over so the package pid file stays correct. The script
    gets its own session and finishes after this request is answered.
    """

    if not os.path.isfile(RESTART_SCRIPT):
        return False, "Restart script not found"

    environment = dict(os.environ)
    environment["TORRSERVER_HELPER_PID"] = str(os.getpid())

    try:
        process = subprocess.Popen(
            ["/bin/sh", RESTART_SCRIPT],
            env=environment,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )

        if process.pid <= 0:
            return False, "Failed to start restart script"

        RESTART_STATE["started"] = time.monotonic()
        return True, "Restarting..."

    except Exception as e:
        return False, str(e)


def restart_finished():
    """True once a restart started by this helper is over and TorrServer runs.

    The script takes its lock right after it starts, so a short grace period
    keeps the "no lock yet" moment from looking like "finished".
    """
    started = RESTART_STATE["started"]

    if started is None:
        return True

    if time.monotonic() - started < RESTART_MIN_SECONDS:
        return False

    if os.path.isdir(RESTART_LOCK):
        return False

    return is_torrserver_running()


def last_problem_lines(count=3, width=220):
    """The last lines of the log.

    That is where TorrServer's own start-up errors end up (for example a port
    that is already taken), so the status page can say why it is stopped.
    """
    try:
        with open(TORRSERVER_LOG, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            handle.seek(max(0, handle.tell() - 16384))
            text = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return []

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return [line[:width] for line in lines[-count:]]


def low_torrent_port():
    """The port for incoming torrent connections when it is one this package
    cannot open, else None. Ports below 1024 need root, and the package runs
    without it: TorrServer then stops right after the start."""
    try:
        with open(TORRSERVER_SETTINGS, "r", encoding="utf-8") as f:
            match = TORRENT_PORT_PATTERN.search(f.read())
    except OSError:
        return None

    if match and 0 < int(match.group(2)) < 1024:
        return int(match.group(2))

    return None


def reset_torrent_port():
    """Put the torrent port back to 0 (TorrServer picks a free one). The old
    settings stay next to the file as settings.json.bak. Returns (ok, message)."""
    try:
        with open(TORRSERVER_SETTINGS, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError as e:
        return False, "Unable to read TorrServer settings: {}".format(e)

    changed, count = TORRENT_PORT_PATTERN.subn(r"\g<1>0", text)

    if not count:
        return False, "The torrent port is not in the TorrServer settings"

    try:
        write_file(TORRSERVER_SETTINGS + ".bak", text)
        write_file(TORRSERVER_SETTINGS, changed)
    except OSError as e:
        return False, "Unable to write settings: {}".format(e)

    return True, "The torrent port is reset"


def low_port_notice_html():
    port = low_torrent_port()

    if port is None:
        return ""

    return (
        '<div class="stopped-info">'
        '<div class="status-subtitle">The torrent port in the TorrServer settings is below 1024, '
        'so TorrServer cannot start: ports below 1024 need root, and this package runs without it.</div>'
        '<div class="status-subtitle">Port in the settings: {}</div>'
        '<form method="post" action="./fix-port"><button type="submit">'
        'Reset the port to automatic and start</button></form>'
        '</div>'
    ).format(port)


def stopped_info_html():
    notice = low_port_notice_html()
    lines = last_problem_lines()
    if not lines:
        return notice

    return notice + (
        '<div class="stopped-info">'
        '<div class="status-subtitle">Last lines of the log:</div><pre translate="no">{}</pre>'
        '</div>'
    ).format(html.escape("\n".join(lines)))


START_ACTION = (
    '        <div class="web-ui-action">'
    '<form method="post" action="./restart"><button type="submit">Start</button></form>'
    '</div>\n'
)


def restart_in_progress():
    """True while a restart started by this helper is still running.

    Gives up after RESTART_GIVE_UP_SECONDS, so a TorrServer that never comes
    back is shown as stopped instead of restarting forever.
    """
    started = RESTART_STATE["started"]

    if started is None:
        return False

    if time.monotonic() - started > RESTART_GIVE_UP_SECONDS or restart_finished():
        RESTART_STATE["started"] = None
        return False

    return True


def get_api_auth_header():
    if not get_auth_enabled():
        return None

    try:
        with open(ACCS_FILE, "r", encoding="utf-8") as f:
            accounts = json.load(f)

        if not accounts:
            return None

        username, password = next(iter(accounts.items()))
        token = base64.b64encode(
            ("{}:{}".format(username, password)).encode("utf-8")
        ).decode("ascii")
        return "Basic {}".format(token)

    except Exception:
        return None


def get_torrserver_dir():
    return read_file(TORRSERVER_DIR_FILE, "")


def get_cache_dir(torrserver_dir=None):
    root = get_torrserver_dir() if torrserver_dir is None else torrserver_dir
    if not root:
        return ""
    return os.path.join(root.rstrip("/"), "Cache")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow redirects: urllib would turn a redirected POST into a GET
    and we would mistake the HTML answer for success."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _local_tls_context():
    # Loopback only: TorrServer's own (self-signed or DSM) certificate cannot
    # match 127.0.0.1, so verification is intentionally disabled here.
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


def torrserver_request(payload, http_port=None, path="/settings"):
    """POST *payload* to a running TorrServer endpoint (``/settings`` by default).

    Tries HTTP first (the running instance may still be HTTP although the
    saved flags already say HTTPS), then HTTPS. Returns
    ``(ok, data_or_error, reachable)``; *reachable* is False only when no
    endpoint could be contacted at all (TorrServer is not running).
    """
    http_port = get_port() if http_port is None else int(http_port)
    https_port = get_https_port()

    endpoints = [("http://127.0.0.1:{}{}".format(http_port, path), None)]
    if https_port != http_port:
        endpoints.append((
            "https://127.0.0.1:{}{}".format(https_port, path),
            _local_tls_context(),
        ))

    body = json.dumps(payload).encode("utf-8")
    auth_header = get_api_auth_header()
    last_error = None
    reachable = False

    for url, context in endpoints:
        request = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        if auth_header:
            request.add_header("Authorization", auth_header)

        handlers = [_NoRedirect()]
        if context is not None:
            handlers.append(urllib.request.HTTPSHandler(context=context))
        opener = urllib.request.build_opener(*handlers)

        try:
            with opener.open(request, timeout=5) as response:
                raw = response.read().decode("utf-8", errors="replace")

            reachable = True

            if not raw.strip():
                return True, {}, True

            try:
                return True, json.loads(raw), True
            except ValueError:
                last_error = "unexpected response from TorrServer"

        except urllib.error.HTTPError as e:
            # The server answered (e.g. 401, or a redirect to HTTPS).
            reachable = True
            last_error = "HTTP Error {}: {}".format(e.code, e.reason)
        except Exception as e:
            last_error = str(e)

    return False, last_error or "request failed", reachable


def _find_key(data, name):
    lowered = name.lower()
    for key in data:
        if str(key).lower() == lowered:
            return key
    return None


def set_cache_path(cache_path, port=None):
    """Apply the cache directory to the running TorrServer.

    Returns ``(status, message)`` where status is ``"applied"``, ``"pending"``
    (TorrServer is not running; applied automatically once it is) or
    ``"error"``.
    """
    # TorrServer's "set" replaces the whole settings object, so read the
    # current settings, change one field and send everything back. Sending a
    # partial object would reset every other TorrServer setting.
    ok, data, reachable = torrserver_request({"action": "get"}, port)

    if not ok:
        if not reachable:
            write_file(CACHE_PENDING_FILE, cache_path)
            return "pending", "TorrServer is not running"

        return "error", "Unable to read TorrServer settings: {}".format(data)

    if not isinstance(data, dict) or not data:
        return "error", "TorrServer returned empty settings"

    key = _find_key(data, "TorrentsSavePath") or "TorrentsSavePath"

    if data.get(key) != cache_path:
        data[key] = cache_path
        ok, result, _reachable = torrserver_request(
            {"action": "set", "sets": data}, port
        )
        if not ok:
            return "error", "Unable to apply cache directory: {}".format(result)

    remove_file(CACHE_PENDING_FILE)
    return "applied", ""


def remove_file(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def apply_pending_cache_path():
    """Apply a cache directory saved while TorrServer was down.

    Returns True when nothing is left to do.
    """
    cache_path = read_file(CACHE_PENDING_FILE, "")
    if not cache_path:
        return True

    status, _message = set_cache_path(cache_path)
    return status == "applied"


PASSWORD_PLACEHOLDER = "••••••••"


def load_accounts():
    try:
        with open(ACCS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def get_saved_account():
    accounts = load_accounts()
    if not accounts:
        return "", ""

    username, password = next(iter(accounts.items()))
    return str(username), str(password)


def save_account(username, password, previous_username="", others=None):
    """Store the helper-managed account first.

    With *others* (a list of (name, password)) the accounts are exactly the
    main one plus those, in that order. Without it the other TorrServer users
    that are already stored are kept.
    """
    accounts = load_accounts()

    if previous_username and previous_username != username:
        accounts.pop(previous_username, None)

    ordered = {username: password}
    if others is None:
        for name, value in accounts.items():
            if name != username:
                ordered[name] = value
    else:
        for name, value in others:
            ordered[name] = value

    write_file(ACCS_FILE, json.dumps(ordered), mode=0o600)


def get_extra_accounts():
    """The accounts after the first one: users added next to the main one."""
    accounts = load_accounts()
    return [(str(name), str(value)) for name, value in list(accounts.items())[1:]]


def parse_extra_users(params, main_username):
    """Read the extra user rows of the form. Returns (users, error)."""
    names = params.get("extra_user", [])
    passwords = params.get("extra_pass", [])
    stored = load_accounts()
    users = []
    seen = {main_username}

    for index, raw_name in enumerate(names):
        name = raw_name.strip()
        password = passwords[index] if index < len(passwords) else ""

        if not name and (not password or password == PASSWORD_PLACEHOLDER):
            continue  # an empty row the person left blank

        if not valid_username(name):
            return None, "Username must not contain a colon or control characters"

        if name in seen:
            return None, "Duplicate username: " + name
        seen.add(name)

        if password == PASSWORD_PLACEHOLDER or not password:
            if name in stored:
                password = str(stored[name])
            else:
                return None, "Password is required for user: " + name

        users.append((name, password))

    if len(users) + 1 > MAX_ACCOUNTS:
        return None, "Too many users, at most: {}".format(MAX_ACCOUNTS)

    return users, ""


def valid_username(username):
    # ":" would break HTTP Basic auth; control characters are never valid.
    return bool(re.match(r"^[^:\x00-\x1f\x7f]{1,%d}$" % USERNAME_MAX_LENGTH, username))


def get_listening_tcp_ports():
    ports = set()

    for path in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(path, "r", encoding="ascii") as f:
                next(f, None)
                for line in f:
                    parts = line.split()
                    if len(parts) < 4 or parts[3] != "0A":
                        continue

                    try:
                        _, port_hex = parts[1].rsplit(":", 1)
                        ports.add(int(port_hex, 16))
                    except (ValueError, TypeError):
                        continue
        except (OSError, IOError):
            continue

    return ports


def is_port_in_use(port_number, allowed_ports=None):
    allowed_ports = set(allowed_ports or ())
    return port_number in (get_listening_tcp_ports() - allowed_ports)


# Every message is a complete sentence so it can be translated as a whole
# (translations are matched as text; a number in the middle would prevent that).
WEB_PORT_ERRORS = ("Web port is invalid", "Web port must be between 1024 and 65535")
HTTPS_PORT_ERRORS = ("HTTPS port is invalid", "HTTPS port must be between 1024 and 65535")


def parse_port(value, errors):
    invalid, out_of_range = errors

    if not value.isdigit():
        return None, invalid

    number = int(value)
    if number < 1024 or number > 65535:
        return None, out_of_range

    return number, ""


def save_settings(params):
    def field(name, default=""):
        return params.get(name, [default])[0]

    port = field("port").strip()
    auth = field("auth", "0")
    username = field("username").strip()
    password = field("password")
    torrserver_dir = field("torrserver_dir").strip()
    fuse = field("fuse", "0")
    https = field("https", "0")
    https_port = field("https_port", "8091").strip()
    force_https = field("force_https", "0")
    http_media = field("http_media", "0")
    https_only = field("https_only", "0")
    plex_scan = field("plex_scan", "0")
    plex_url = field("plex_url", PLEX_DEFAULT_URL).strip()
    plex_token = field("plex_token").strip()
    plex_section = field("plex_section").strip()
    plex_on_add = "1" if field("plex_on_add", "0") == "1" else "0"
    plex_on_remove = "1" if field("plex_on_remove", "0") == "1" else "0"
    proxy_url_raw = field("proxy_url").strip()
    proxy_url = normalize_proxy_url(proxy_url_raw)

    old_port = get_port()
    old_https_port = get_https_port()
    saved_username, saved_password = get_saved_account()

    # ---- 1. Validate everything first; nothing is changed until all pass.

    # The directory is optional: without one TorrServer keeps its data in the
    # package folder. Only FUSE needs a place to mount.
    if not torrserver_dir and fuse == "1":
        return False, "Choose the TorrServer directory with the Browse button"

    if torrserver_dir:
        if len(torrserver_dir) > 1:
            torrserver_dir = torrserver_dir.rstrip("/")

        if re.search(r"\s", torrserver_dir):
            return False, "TorrServer directory must not contain spaces"

        if cache_browser_path(torrserver_dir) != torrserver_dir:
            return False, "Invalid TorrServer directory"

    port_number, error = parse_port(port, WEB_PORT_ERRORS)
    if port_number is None:
        return False, error

    https_port_number, error = parse_port(https_port, HTTPS_PORT_ERRORS)
    if https_port_number is None:
        return False, error

    if port_number == HELPER_PORT:
        return False, "Web port is reserved for TorrServer Helper: {}".format(port_number)

    if is_port_in_use(port_number, allowed_ports={old_port}):
        return False, "Web port is already in use: {}".format(port_number)

    # The HTTPS port only matters when HTTPS is enabled.
    if https == "1":
        if https_port_number == HELPER_PORT:
            return False, "HTTPS port is reserved for TorrServer Helper: {}".format(https_port_number)

        if https_port_number == port_number:
            return False, "HTTPS port must differ from Web port"

        if is_port_in_use(https_port_number, allowed_ports={old_https_port}):
            return False, "HTTPS port is already in use: {}".format(https_port_number)

    if auth == "1":
        if not username:
            return False, "Username is required"

        if not valid_username(username):
            return False, "Username must not contain a colon or control characters"

        if password == PASSWORD_PLACEHOLDER or not password:
            # The stored password may only be reused for the same account.
            if saved_password and username == saved_username:
                password = saved_password
            else:
                return False, "Password is required"

        extra_users = None
        if params.get("extra_users_present", [""])[0] == "1":
            extra_users, extra_error = parse_extra_users(params, username)
            if extra_users is None:
                return False, extra_error

    if proxy_url_raw and not proxy_url:
        return False, "Reverse proxy address must look like https://torr.example.com"

    # The Plex scan needs FUSE; its fields are disabled in the form otherwise.
    plex_on = fuse == "1" and plex_scan == "1"
    plex_warning = ""

    if plex_on:
        plex_url = normalize_plex_url(plex_url or PLEX_DEFAULT_URL)
        if not plex_url:
            return False, "Plex address must look like http://127.0.0.1:32400"

        if plex_section:
            plex_section = normalize_plex_sections(plex_section)
            if not plex_section:
                return False, "Plex library IDs must be numbers separated by commas"

        if plex_token == PASSWORD_PLACEHOLDER or not plex_token:
            plex_token = read_file(PLEX_TOKEN_FILE, "")

        if not plex_token:
            return False, "Plex token is required"

        if not PLEX_TOKEN_PATTERN.match(plex_token):
            return False, "Plex token may contain only letters, digits, - and _"

        # A wrong token or library ID would fail silently later: ask Plex now.
        # If Plex is simply not reachable the settings are still saved.
        for section in (plex_section.split(",") if plex_section else [""]):
            state, plex_message = plex_check(plex_url, plex_token, section)
            if state == "bad":
                return False, plex_message
            if state == "offline":
                plex_warning = "Plex could not be reached now, so the token and library ID were not checked"
                break

    # ---- 2. Apply. Side effects start only after validation succeeded.

    status = "applied"

    if torrserver_dir:
        ok, directory_message = prepare_torrserver_directory(torrserver_dir)
        if not ok:
            return False, directory_message

        # TorrServer is still listening on old_port at this point. If it is
        # not running at all the change is queued and applied when it starts.
        status, cache_message = set_cache_path(get_cache_dir(torrserver_dir), old_port)
        if status == "error":
            return False, cache_message

    try:
        if auth == "1":
            save_account(username, password, saved_username, extra_users)

        write_file(TORRSERVER_DIR_FILE, torrserver_dir)
        write_file(AUTH_FILE, "1" if auth == "1" else "0")
        write_file(FUSE_FILE, "1" if fuse == "1" else "0")
        write_file(PORT_FILE, str(port_number))
        write_file(HTTPS_PORT_FILE, str(https_port_number))
        write_file(HTTPS_FILE, "1" if https == "1" else "0")
        # "HTTPS only" closes the HTTP port, so it excludes the redirect and
        # the plain-HTTP stream links (TorrServer refuses the combination).
        only = https == "1" and https_only == "1"
        force = https == "1" and force_https == "1" and not only
        write_file(HTTPS_ONLY_FILE, "1" if only else "0")
        write_file(FORCE_HTTPS_FILE, "1" if force else "0")
        # Plain-HTTP media URLs only make sense while HTTP is redirected.
        write_file(HTTP_MEDIA_FILE, "1" if force and http_media == "1" else "0")
        write_file(PROXY_URL_FILE, proxy_url)
        write_file(PLEX_SCAN_FILE, "1" if plex_on else "0")
        if plex_on:
            write_file(PLEX_URL_FILE, plex_url)
            write_file(PLEX_SECTION_FILE, plex_section)
            write_file(PLEX_ON_ADD_FILE, plex_on_add)
            write_file(PLEX_ON_REMOVE_FILE, plex_on_remove)
            write_file(PLEX_TOKEN_FILE, plex_token, mode=0o600)
    except OSError as e:
        return False, "Unable to write settings: {}".format(e)

    if status == "pending":
        return True, "Settings saved. The cache directory is applied when TorrServer starts"

    if plex_warning:
        return True, "Settings saved. " + plex_warning

    return True, "Settings saved"


def get_log_path(name):
    return LOG_FILES.get(name)


def get_log_by_name(name):
    log_path = get_log_path(name)
    if not log_path:
        return "Invalid log file"

    try:
        with open(log_path, "r", encoding="utf-8", errors="replace") as f:
            data = f.read()

        if len(data) > 200000:
            data = data[-200000:]

        return data

    except FileNotFoundError:
        return "Log file not found: {}".format(name)
    except Exception as e:
        return "Unable to read log: {}".format(e)


def rotate_log(path):
    try:
        if not os.path.isfile(path):
            return

        if os.path.getsize(path) < LOG_MAX_SIZE:
            return

        oldest = "{}.{}".format(path, LOG_BACKUP_COUNT)
        if os.path.exists(oldest):
            os.remove(oldest)

        for number in range(LOG_BACKUP_COUNT - 1, 0, -1):
            source = "{}.{}".format(path, number)
            target = "{}.{}".format(path, number + 1)

            if os.path.exists(source):
                os.replace(source, target)

        # copy + truncate: the writer keeps its file descriptor, so the file
        # cannot be renamed away.
        shutil.copyfile(path, "{}.1".format(path))
        os.truncate(path, 0)

    except Exception:
        pass


def rotate_log_if_needed():
    rotate_log(TORRSERVER_LOG)


def page_header(title="TorrServer"):
    return """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{}</title>
<style>
* {{
    box-sizing: border-box;
}}

body {{
    font-family: Arial, Helvetica, sans-serif;
    margin: 0;
    background: #eef0f3;
    color: #222;
    font-size: 14px;
}}

.container {{
    max-width: 1100px;
    margin: 0 auto;
    padding: 14px 18px 30px;
}}

.card {{
    background: #fff;
    border: 1px solid #d6d9de;
    border-radius: 6px;
    padding: 20px;
    margin-bottom: 12px;
    box-shadow: 0 1px 2px rgba(0,0,0,.08);
}}

.card h1 {{
    margin: 0 0 18px;
    font-size: 25px;
    font-weight: 600;
}}

.card h2 {{
    margin: 0 0 12px;
    font-size: 20px;
    font-weight: 600;
}}

table {{
    width: 100%;
    border-collapse: collapse;
}}

td {{
    padding: 9px 6px;
    border-bottom: 1px solid #e5e7eb;
    vertical-align: middle;
}}

td:first-child {{
    width: 230px;
    font-weight: 600;
}}

input[type=text],
input[type=password],
input[type=number],
select {{
    height: 36px;
    width: 100%;
    max-width: 520px;
    padding: 7px 10px;
    border: 1px solid #bfc4cb;
    border-radius: 3px;
    background: #fff;
    color: #222;
    font-size: 14px;
}}

input:focus,
select:focus {{
    outline: none;
    border-color: #1677ff;
    box-shadow: 0 0 0 2px rgba(22,119,255,.12);
}}

button,
.button {{
    display: inline-block;
    min-height: 36px;
    border: 1px solid transparent;
    border-radius: 4px;
    padding: 8px 15px;
    cursor: pointer;
    text-decoration: none;
    background: #1677ff;
    color: #fff;
    font-size: 14px;
    line-height: 18px;
}}

button:hover,
.button:hover {{
    filter: brightness(.96);
}}

button.secondary,
.button.secondary {{
    background: #6b6f75;
}}

button.danger,
.button.danger {{
    background: #d32f2f;
}}

button.danger:disabled,
.button.danger:disabled {{
    background: #777;
    opacity: 0.55;
    cursor: not-allowed;
}}

.status-running {{
    color: #16803c;
    font-weight: 600;
}}

.status-stopped {{
    color: #c62828;
    font-weight: 600;
}}

.media-hint {{
    margin: 2px 0 14px;
    padding: 12px 14px;
    border: 1px solid #e2e8f0;
    border-radius: 6px;
    background: #f8fafc;
}}

.media-hint summary {{
    cursor: pointer;
    font-weight: 600;
    color: #30415e;
}}

.users-count {{
    float: right;
    min-width: 22px;
    padding: 1px 8px;
    border-radius: 11px;
    background: #e2e8f0;
    color: #30415e;
    font-size: 12px;
    font-weight: 600;
    text-align: center;
}}

.users-list {{
    max-height: 190px;
    overflow-y: auto;
    margin: 10px 0 8px;
    padding-right: 4px;
}}

.user-row {{
    display: grid;
    grid-template-columns: 1fr 1fr 36px;
    gap: 8px;
    margin-bottom: 8px;
}}

.user-remove {{
    padding: 0;
    min-height: 36px;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    background: #fff;
    color: #64748b;
    font-size: 20px;
    line-height: 1;
    cursor: pointer;
}}

.user-remove:hover {{
    color: #c62828;
    border-color: #c62828;
}}

.users-add {{
    min-height: 34px;
}}

.media-hint[open] > summary {{
    margin-bottom: 10px;
}}

.media-sub {{
    margin-top: 10px;
}}

.plex-when {{
    display: flex;
    flex-wrap: wrap;
    gap: 6px 22px;
    margin: 4px 0 10px;
}}

.plex-when label {{
    display: flex;
    align-items: center;
    gap: 8px;
}}

.plex-libraries-head {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px 14px;
    margin: 6px 0;
}}

.plex-libraries {{
    max-height: 190px;
    overflow-y: auto;
}}

.plex-library {{
    display: flex;
    align-items: flex-start;
    gap: 10px;
    padding: 7px 10px;
    margin-bottom: 6px;
    border: 1px solid #d6deea;
    border-radius: 8px;
}}

.plex-library small {{
    display: block;
    color: #6b7a90;
    overflow-wrap: anywhere;
}}

.plex-library.in-fuse {{
    border-color: #7aa7f0;
    background: #f3f8ff;
}}

.media-sub summary {{
    cursor: pointer;
    font-weight: 600;
    color: #30415e;
}}

.media-sub ul {{
    margin: 6px 0 0;
    padding-left: 18px;
    color: #40536f;
}}

.media-sub li {{
    margin-bottom: 4px;
}}

.media-hint ul {{
    margin: 6px 0 0;
    padding-left: 18px;
    color: #40536f;
}}

.media-hint li {{
    margin-bottom: 4px;
}}

.browse-denied {{
    float: right;
    padding: 1px 9px;
    border-radius: 10px;
    background: #fef3c7;
    color: #92400e;
    font-size: 12px;
    font-weight: 600;
}}

.ssl-manual h4 {{
    margin: 16px 0 6px;
    font-size: 14px;
}}

.ssl-manual p {{
    margin: 6px 0;
    line-height: 1.5;
}}

.ssl-manual pre {{
    box-sizing: border-box;
    max-width: 100%;
    overflow-x: auto;
}}

.stopped-info {{
    flex: 0 0 calc(100% - 90px);
    min-width: 0;
    margin: 14px 0 0 90px;
}}

.status-banner:has(.stopped-info) {{
    flex-wrap: wrap;
}}

.stopped-info pre {{
    box-sizing: border-box;
    max-width: 100%;
    overflow-x: auto;
    min-height: 0;
    font-size: 12px;
    padding: 10px 12px;
    margin: 6px 0 0;
}}

.status-restarting {{
    color: #b45309;
    font-weight: 600;
}}

.notice {{
    background: #fff7d6;
    border: 1px solid #e6cf75;
    border-left: 4px solid #e0b100;
    border-radius: 4px;
    padding: 12px 14px;
    margin-bottom: 16px;
    color: #5f4b00;
}}

.notice strong {{
    color: #4d3d00;
}}

.form-row {{
    margin-bottom: 16px;
}}

.form-row label {{
    display: block;
    margin-bottom: 6px;
    font-weight: 600;
}}

.help {{
    margin-top: 6px;
    color: #6b7280;
    font-size: 13px;
}}

.actions {{
    display: flex;
    gap: 8px;
    align-items: center;
    margin-top: 24px;
    padding-top: 16px;
    border-top: 1px solid #d9dce1;
}}

pre {{
    white-space: pre-wrap;
    word-break: break-word;
    background: #111;
    color: #ddd;
    padding: 15px;
    border-radius: 4px;
    overflow-x: auto;
    min-height: 180px;
    margin: 0;
    font-family: Consolas, "Courier New", monospace;
    font-size: 13px;
    line-height: 1.35;
}}

.checkbox-row {{
    margin: 8px 0;
}}

.app-shell {{
    display: flex;
    min-height: calc(100vh - 28px);
    margin: -14px -18px -30px;
    background: #f1f5f9;
}}

.app-sidebar {{
    width: 220px;
    flex: 0 0 220px;
    background: #ffffff;
    border-right: 1px solid #d6dee8;
    padding: 18px 10px;
}}

.side-item {{
    display: flex;
    align-items: center;
    gap: 12px;
    height: 44px;
    margin: 3px 0;
    padding: 0 13px;
    border-radius: 5px;
    color: #30415e;
    text-decoration: none;
    font-size: 14px;
}}

.side-item:hover {{
    background: #edf5ff;
}}

.side-item.active {{
    background: #e5f1ff;
    color: #1167c9;
    box-shadow: inset 3px 0 0 #1677ff;
}}

.side-icon {{
    width: 22px;
    height: 22px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
}}

.side-icon svg {{
    width: 20px;
    height: 20px;
    fill: none;
    stroke: currentColor;
    stroke-width: 1.8;
    stroke-linecap: round;
    stroke-linejoin: round;
}}

.app-content {{
    flex: 1;
    min-width: 0;
    padding: 28px 28px 36px;
}}

.app-title {{
    font-size: 28px;
    font-weight: 600;
    color: #17233b;
    margin-bottom: 16px;
}}

.status-banner {{
    min-height: 104px;
    background: #fff;
    border: 1px solid #d9e1eb;
    border-radius: 7px;
    box-shadow: 0 1px 3px rgba(30,50,80,.06);
    display: flex;
    align-items: center;
    padding: 18px 22px;
    margin-bottom: 18px;
}}

.status-logo {{
    width: 72px;
    height: 72px;
    flex: 0 0 72px;
    margin-right: 18px;
    display: flex;
    align-items: center;
    justify-content: center;
}}

.status-logo img {{
    width: 72px;
    height: 72px;
    object-fit: contain;
    display: block;
}}

.status-text {{
    flex: 1;
}}

.status-text .status-running,
.status-text .status-restarting,
.status-text .status-stopped {{
    font-size: 23px;
}}

.status-subtitle {{
    color: #627089;
    margin-top: 5px;
    font-size: 14px;
}}

.light-button {{
    background: #eaf3ff !important;
    color: #1a3f70 !important;
    border-color: #d4e5f8 !important;
}}

.dashboard-grid {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 18px;
}}

.dashboard-card {{
    background: #fff;
    border: 1px solid #d9e1eb;
    border-radius: 7px;
    box-shadow: 0 1px 3px rgba(30,50,80,.06);
    padding: 20px 22px;
    min-width: 0;
}}

.dashboard-card-title {{
    display: flex;
    align-items: center;
    gap: 11px;
    font-size: 19px;
    font-weight: 600;
    color: #17233b;
    padding-bottom: 13px;
    border-bottom: 1px solid #e2e8f0;
    margin-bottom: 4px;
}}

.metric-icon {{
    width: 34px;
    height: 34px;
    border-radius: 7px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    background: #edf3fa;
    color: #354b68;
}}

.metric-icon svg {{
    width: 19px;
    height: 19px;
    fill: none;
    stroke: currentColor;
    stroke-width: 1.8;
    stroke-linecap: round;
    stroke-linejoin: round;
}}

.metric-table td {{
    padding: 9px 2px;
    border-bottom: 1px solid #e4e9ef;
}}

.metric-table td:first-child {{
    width: 46%;
    font-weight: 400;
    color: #40536f;
}}

.metric-table td.path-value {{
    word-break: break-all;
}}

.metric-table td:last-child {{
    color: #1d2e49;
}}

.download {{
    color: #20a04b;
}}

.settings-layout {{
    max-width: 980px;
}}

.settings-card {{
    background: #fff;
    border: 1px solid #d9e1eb;
    border-radius: 7px;
    box-shadow: 0 1px 3px rgba(30,50,80,.06);
    margin-bottom: 16px;
    overflow: hidden;
}}

.language-card .settings-card-body {{
    padding-top: 12px;
    padding-bottom: 12px;
}}

.language-card .form-row {{
    margin-bottom: 0;
}}

.language-card label {{
    display: flex;
    align-items: center;
    gap: 11px;
}}

.settings-card.disabled {{
    opacity: 0.55;
}}

.settings-card-title {{
    display: flex;
    align-items: center;
    gap: 11px;
    padding: 15px 18px;
    border-bottom: 1px solid #e2e8f0;
    font-size: 18px;
    font-weight: 600;
    color: #17233b;
}}

.settings-card-body {{
    padding: 18px 20px;
}}

.settings-card .form-row {{
    display: grid;
    grid-template-columns: 190px minmax(0, 1fr);
    align-items: center;
    gap: 18px;
    margin-bottom: 14px;
}}

.settings-card .form-row label {{
    margin: 0;
    color: #30415e;
}}

.settings-card input[type=text],
.settings-card input[type=password],
.settings-card input[type=number],
.settings-card select {{
    max-width: 620px;
}}

.settings-card .checkbox-row {{
    margin: 0 0 14px;
}}

.settings-card .checkbox-row label {{
    color: #30415e;
}}

.settings-card .help {{
    margin: 4px 0 0;
    color: #64748b;
}}

.settings-card.save-bar {{
    position: sticky;
    bottom: 0;
    z-index: 5;
    margin-bottom: 0;
    box-shadow: 0 -3px 10px rgba(30,50,80,.10);
}}

.settings-card .actions {{
    margin: 0;
    padding: 16px 20px;
    background: #f8fafc;
}}

.logs-card {{
    background: #fff;
    border: 1px solid #d9e1eb;
    border-radius: 7px;
    box-shadow: 0 1px 3px rgba(30,50,80,.06);
    padding: 18px;
}}

.logs-toolbar {{
    display: flex;
    gap: 8px;
    align-items: center;
    margin-bottom: 14px;
}}

.logs-toolbar select {{
    width: 220px;
}}

.logs-toolbar button,
.logs-toolbar .button {{
    min-height: 36px;
}}

.logs-output {{
    min-height: 520px;
    max-height: calc(100vh - 250px);
    overflow: auto;
    background: #101820;
    border: 1px solid #0b1117;
    color: #d8dee7;
    padding: 16px;
    border-radius: 5px;
    white-space: pre-wrap;
    word-break: break-word;
    font-family: Consolas, "Courier New", monospace;
    font-size: 12px;
    line-height: 1.42;
}}

@media (max-width: 800px) {{
    .container {{
        padding: 10px;
    
    
    }}

    .app-shell {{
        margin: -10px -10px -30px;
    
    
    }}

    .app-sidebar {{
        width: 170px;
        flex-basis: 170px;
    
    
    }}

    .app-content {{
        padding: 18px 14px 28px;
    
    
    }}

    .dashboard-grid {{
        grid-template-columns: 1fr;
    
    
    }}

    .settings-card .form-row {{
        grid-template-columns: 1fr;
        gap: 6px;
    
    
    }}

    .settings-card input[type=text],
.settings-card input[type=password],
.settings-card input[type=number],
.settings-card select {{
        max-width: 100%;
    
    
    }}

    .logs-toolbar {{
        align-items: stretch;
        flex-direction: column;
    
    
    }}

    .logs-toolbar select {{
        width: 100%;
    
    
    }}
}}

.web-ui-actions {{
    display: flex;
    gap: 10px;
    align-items: flex-start;
}}

.web-ui-action {{
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 5px;
}}

.web-ui-address {{
    font-size: 11px;
    color: #64748b;
    white-space: nowrap;
}}

.button.disabled {{
    opacity: 0.42;
    cursor: default;
    pointer-events: none;
}}

.web-ui-address.disabled {{
    color: #94a3b8;
}}

.info-card {{
    position: relative;
    grid-column: 1 / -1;
}}

.info-maintainer-top {{
    position: absolute;
    top: 18px;
    right: 20px;
    font-size: 11px;
    color: #64748b;
    white-space: nowrap;
}}

.info-layout {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 24px;
    padding-top: 12px;
}}

.info-text {{
    min-width: 180px;
}}

.info-title {{
    font-size: 18px;
    font-weight: 600;
    color: #1d2e49;
}}

.info-subtitle {{
    margin-top: 5px;
    color: #64748b;
    font-size: 14px;
}}

.info-links {{
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 8px;
    flex: 1 1 auto;
    max-width: 460px;
}}

.info-link {{
    display: flex;
    align-items: center;
    justify-content: center;
    box-sizing: border-box;
    min-height: 40px;
    padding: 6px 12px;
    text-align: center;
    line-height: 1.3;
    border: 1px solid #d6e0ec;
    border-radius: 6px;
    background: #f7f9fc;
    color: #294766;
    text-decoration: none;
    font-size: 13px;
    font-weight: 500;
}}

.info-link:hover {{
    background: #edf3fa;
    border-color: #c7d5e5;
}}

.info-donate {{
    background: #fff5e9;
    border-color: #f3d5b1;
    color: #a85c13;
}}

.info-donate:hover {{
    background: #ffecd6;
    border-color: #e8bf8e;
}}

@media (max-width: 800px) {{
    .info-layout {{
        flex-direction: column;
        align-items: stretch;
    
    
    }}

    .info-links {{
        grid-template-columns: 1fr;
    }}

    .info-maintainer-top {{
        position: static;
        margin-bottom: 8px;
        white-space: normal;
    
    
    }}
}}
</style>
</head>
<body>
<div class="container">
""".format(html.escape(title))


def page_footer():
    return """
</div>
</body>
</html>
"""


def app_sidebar(active):
    items = [
        ("./", "status", "Status", "status"),
        ("./settings", "settings", "Settings", "settings"),
        ("./logs", "logs", "Logs", "logs"),
    ]

    parts = ['<div class="app-sidebar">']
    for href, icon, label, key in items:
        cls = "side-item active" if key == active else "side-item"
        parts.append(
            '<a class="{}" href="{}"><span class="side-icon" data-icon="{}"></span><span>{}</span></a>'.format(
                cls, href, icon, label
            )
        )
    parts.append("</div>")
    return "".join(parts)


def get_status_logo_data_uri():
    try:
        with open(STATUS_LOGO_FILE, "rb") as f:
            encoded = base64.b64encode(f.read()).decode("ascii")
        return "data:image/png;base64,{}".format(encoded)
    except Exception:
        return ""

RESTART_WATCH_SCRIPT = """
<script>
(function () {
    var started = Date.now();

    function poll() {
        if (Date.now() - started > 100000) {
            window.location.reload();
            return;
        }

        fetch('./restart-status', {cache: 'no-store', credentials: 'same-origin'})
            .then(function (response) { return response.text(); })
            .then(function (text) {
                if (text.trim() === 'ready') {
                    window.location.reload();
                } else {
                    setTimeout(poll, 1000);
                }
            })
            .catch(function () { setTimeout(poll, 1500); });
    }

    setTimeout(poll, 1500);
})();
</script>
"""

# While nothing is restarting, the status page notices by itself that
# TorrServer was stopped or started somewhere else (its own web page, DSM).
STATE_WATCH_SCRIPT = """
<script>
(function () {
    var shown = '__STATE__';

    function poll() {
        if (document.hidden) {
            setTimeout(poll, 5000);
            return;
        }

        fetch('./server-state', {cache: 'no-store', credentials: 'same-origin'})
            .then(function (response) { return response.text(); })
            .then(function (text) {
                var now = text.trim();
                if ((now === 'running' || now === 'stopped') && now !== shown) {
                    window.location.reload();
                } else {
                    setTimeout(poll, 5000);
                }
            })
            .catch(function () { setTimeout(poll, 8000); });
    }

    setTimeout(poll, 5000);
})();
</script>
"""


def main_page(host):
    status = get_status()

    configured_port = get_port()
    configured_https = get_https_enabled()
    auth = get_auth_enabled()

    # Each protocol shows its own port, or "Disabled" (HTTPS off). With
    # "Force HTTPS" the HTTP port still answers, but only with a redirect.
    http_value = str(configured_port)
    if configured_https and get_https_only():
        http_value = "Disabled"
    elif configured_https and get_force_https():
        http_value += (
            ", redirects to HTTPS, streams stay on HTTP"
            if get_http_media()
            else ", redirects to HTTPS"
        )
    https_value = str(get_https_port()) if configured_https else "Disabled"

    running = get_running_ports()
    running_http_port = running["http"]
    running_https_port = running["https"]
    running_ssl = running["ssl"]
    running_force_https = running["force_https"] or running["https_only"]

    http_action = ""
    if running_http_port is not None and not running_force_https:
        http_action = '''        <div class="web-ui-action">
            <a class="button light-button"
               href="http://{0}:{1}/"
               target="_blank">
                🌐 Open HTTP ↗
            </a>
            <div class="web-ui-address">http://{0}:{1}</div>
        </div>
'''.format(host, running_http_port)

    https_action = ""
    if running_ssl and running_https_port is not None:
        https_action = '''        <div class="web-ui-action">
            <a class="button light-button"
               href="https://{0}:{1}/"
               target="_blank">
                🔒 Open HTTPS ↗
            </a>
            <div class="web-ui-address">https://{0}:{1}</div>
        </div>
'''.format(host, running_https_port)

    proxy_action = ""
    proxy_url = get_proxy_url()
    if proxy_url and (running_http_port is not None or running_https_port is not None):
        proxy_action = '''        <div class="web-ui-action">
            <a class="button light-button"
               href="{0}/"
               target="_blank">
                🔗 Open via proxy ↗
            </a>
            <div class="web-ui-address">{0}</div>
        </div>
'''.format(html.escape(proxy_url, quote=True))

    web_ui_actions = proxy_action + http_action + https_action

    restarting = restart_in_progress()

    if restarting:
        status = "Restarting"
        status_class = "status-restarting"
        status_text = "TorrServer is restarting. This page will update automatically."
    else:
        status_class = (
            "status-running"
            if status == "Running"
            else "status-stopped"
        )
        if status == "Running":
            status_text = "TorrServer is running normally."
        else:
            status_text = "TorrServer is not running."

    if status == "Stopped" and not restarting:
        # Where the "Open" buttons are while TorrServer runs.
        web_ui_actions = START_ACTION

    status_logo = get_status_logo_data_uri()

    body = page_header("TorrServer")

    body += """
<div class="app-shell">

{sidebar}

<div class="app-content">

<div class="app-title">Status</div>

<div class="status-banner">
    <div class="status-logo">
        <img src="{16}" alt="TorrServer">
    </div>
    <div class="status-text">
        <div class="{0}">{1}</div>
        <div class="status-subtitle">{14}</div>
    </div>
    {15}
    {stopped_info}
</div>

<div class="dashboard-grid">

<div class="dashboard-card">
    <div class="dashboard-card-title">
        <span class="metric-icon server-icon" data-icon="server"></span>
        <span>TorrServer</span>
    </div>

    <table class="metric-table">
        <tr>
            <td>Version</td>
            <td>{4}</td>
        </tr>
        <tr>
            <td>HTTP</td>
            <td>{5}</td>
        </tr>
        <tr>
            <td>HTTPS</td>
            <td>{6}</td>
        </tr>
        <tr>
            <td>Directory</td>
            <td class="path-value" translate="no">{directory}</td>
        </tr>
        <tr>
            <td>FUSE</td>
            <td>{fuse}</td>
        </tr>
        <tr>
            <td>Authentication</td>
            <td>{7}</td>
        </tr>
        <tr>
            <td>Uptime</td>
            <td>{8}</td>
        </tr>
    </table>
</div>

<div class="dashboard-card">
    <div class="dashboard-card-title">
        <span class="metric-icon system-icon" data-icon="cpu"></span>
        <span>System</span>
    </div>

    <table class="metric-table">
        <tr>
            <td>DSM</td>
            <td>{9}</td>
        </tr>
        <tr>
            <td>NAS model</td>
            <td>{10}</td>
        </tr>
        <tr>
            <td>CPU</td>
            <td>{11}</td>
        </tr>
        <tr>
            <td>Cores</td>
            <td>{12}</td>
        </tr>
        <tr>
            <td>Memory</td>
            <td>{memory}</td>
        </tr>
        <tr>
            <td>Architecture</td>
            <td>{13}</td>
        </tr>
    </table>
</div>


<div class="dashboard-card info-card">
    <div class="info-maintainer-top">TorrServer DSM for Synology, maintained by vladlenas</div>

    <div class="dashboard-card-title">
        <span class="metric-icon" data-icon="info"></span>
        <span>Information</span>
    </div>

    <div class="info-layout">
        <div class="info-text">
            <div class="info-title">TorrServer DSM</div>
            <div class="info-subtitle">TorrServer project, TorrServer DSM package and support</div>
        </div>

        <div class="info-links">
            <a class="info-link" href="https://github.com/YouROK/TorrServer" target="_blank" rel="noopener noreferrer">TorrServer Project ↗</a>
            <a class="info-link" href="https://github.com/vladlenas/TorrServer-DSM" target="_blank" rel="noopener noreferrer">TorrServer DSM Project ↗</a>
            <a class="info-link info-donate" href="https://github.com/YouROK/TorrServer#donate" target="_blank" rel="noopener noreferrer">♥ Support TorrServer project ↗</a>
            <a class="info-link info-donate" href="https://paypal.me/VoxelFirmware" target="_blank" rel="noopener noreferrer">♥ Support TorrServer DSM project ↗</a>
        </div>
    </div>
</div>


</div>
</div>
</div>
""".format(
        status_class,
        html.escape(status),
        html.escape(host),
        configured_port,
        html.escape(get_torrserver_version()),
        http_value,
        https_value,
        "Enabled" if auth else "Disabled",
        html.escape(get_torrserver_uptime()),
        html.escape(get_dsm_version()),
        html.escape(get_nas_model()),
        html.escape(get_cpu_model()),
        get_cpu_cores(),
        html.escape(get_architecture()),
        status_text,
        '<div class="web-ui-actions{}">{}</div>'.format(
            ' start-actions' if web_ui_actions is START_ACTION else '', web_ui_actions
        ) if web_ui_actions else '',
        status_logo,
        memory=html.escape(get_memory_text()),
        sidebar=app_sidebar("status"),
        directory=html.escape(get_torrserver_dir() or "Not set"),
        fuse="Enabled" if read_file(FUSE_FILE, "0") == "1" else "Disabled",
        stopped_info=stopped_info_html() if (status == "Stopped" and not restarting) else "",
    )

    if restarting:
        body += RESTART_WATCH_SCRIPT
    else:
        body += STATE_WATCH_SCRIPT.replace("__STATE__", status.lower())

    body += page_footer()
    return localize_html(body)


AUTH_CARD = """
<div class="settings-card">
    <div class="settings-card-title">
        <span class="metric-icon" data-icon="key"></span>
        <span>Authentication</span>
    </div>
    <div class="settings-card-body">

        <div class="checkbox-row">
            <label>
                <input type="checkbox" name="auth" value="1" {} onchange="toggleAuth()">
                Enable authentication
            </label>
        </div>

        <div id="authFields">
            <div class="form-row">
                <label for="username">Username</label>
                <input id="username" type="text" name="username" value="{}" {}>
            </div>

            <div class="form-row">
                <label for="password">Password</label>
                <input id="password" type="password" name="password" value="{}" data-password-placeholder="{}" {}>
            </div>

            <details class="media-hint users-menu" __USERS_OPEN__>
                <summary>
                    <span>Additional users</span>
                    <span class="users-count" id="usersCount">__USERS_COUNT__</span>
                </summary>

                <input type="hidden" name="extra_users_present" value="1" {}>

                <div id="userRows" class="users-list">__USER_ROWS__</div>

                <button type="button" class="secondary users-add" onclick="addUser()" {}>+ Add user</button>

                <template id="userRowTemplate">__USER_ROW__</template>
            </details>
        </div>

    </div>
</div>
"""


USER_ROW = """
<div class="user-row">
    <input type="text" name="extra_user" value="__NAME__" placeholder="Username" maxlength="64" autocomplete="off" {}>
    <input type="password" name="extra_pass" value="__PASS__" data-password-placeholder="__PASS__" placeholder="Password" autocomplete="new-password" {}>
    <button type="button" class="user-remove" onclick="removeUser(this)" title="Remove user" aria-label="Remove user" {}>×</button>
</div>
"""


def user_row(name="", has_password=False, disabled=False):
    flag = "disabled" if disabled else ""
    return (
        USER_ROW.format(flag, flag, flag)
        .replace("__NAME__", html.escape(name, quote=True))
        .replace("__PASS__", html.escape(PASSWORD_PLACEHOLDER if has_password else "", quote=True))
    )


PROXY_BLOCK = """
<details class="media-hint">
    <summary>Reverse proxy</summary>

    <div class="form-row">
        <label for="proxyUrl">Address</label>
        <input id="proxyUrl" type="text" name="proxy_url" value="__PROXY__" placeholder="https://torr.example.com" autocomplete="off">
    </div>

    <div class="help" style="margin-top:6px;">
        Optional. If TorrServer is published through a DSM reverse proxy, enter its address and the Open button on the Status page will use it.
    </div>
</details>
"""


SSL_SCRIPT = """#!/bin/sh
ARCHIVE=/usr/syno/etc/certificate/_archive
ID=$(cat "$ARCHIVE/DEFAULT")
DEST=/volume1/certs

mkdir -p "$DEST"
for f in fullchain.pem privkey.pem; do
    cp "$ARCHIVE/$ID/$f" "$DEST/$f.tmp"
    chown TorrServer "$DEST/$f.tmp"
    chmod 600 "$DEST/$f.tmp"
    mv "$DEST/$f.tmp" "$DEST/$f"
done
"""

# Information only: nothing here is a form field. Every paragraph is a single
# line so that it is found as one key in the locale files.
SSL_BLOCK = """
<details class="media-hint ssl-manual">
    <summary>SSL certificate instructions</summary>

        <p>The HTTPS certificate is set on the TorrServer web page. The package runs with the limited rights that DSM gives it, so it does not read or copy DSM certificates itself.</p>

        <h4>Manual upload</h4>
        <p>Turn on HTTPS above, then save and restart. Open the TorrServer web page, go to Settings, Additional, HTTPS and upload the certificate and the key.</p>
        <p>A certificate uploaded this way is not renewed by itself. Upload it again after each renewal, or use one of the two options below.</p>

        <h4>Option 1: reverse proxy (recommended)</h4>
        <p>Create a reverse proxy rule in DSM for the TorrServer port and assign your certificate to it in the DSM certificate settings. DSM renews the certificate by itself, and HTTPS can stay off in TorrServer.</p>

        <h4>Option 2: Task Scheduler</h4>
        <p>Create a Task Scheduler task of the type User-defined script. Run it as root, repeat it daily and use this script. It copies the DSM certificate to a folder of your choice and gives the TorrServer user access to it:</p>
        <pre translate="no">__SCRIPT__</pre>
        <p>Then set the certificate and the key on the TorrServer web page to the two files in that folder. TorrServer re-reads them, so a renewed certificate is picked up without a restart.</p>
        <p>If your certificate is for a domain and is not the default one, put its ID into the script. The IDs are the folder names in /usr/syno/etc/certificate/_archive.</p>

</details>
""".replace("__SCRIPT__", html.escape(SSL_SCRIPT.strip("\n")))


PLEX_BLOCK = """
<div id="fuseHint">
    <details class="media-hint">
        <summary>Using FUSE with Plex</summary>

    <div class="checkbox-row">
        <label>
            <input type="checkbox" name="plex_scan" value="1" __CHECKED__ onchange="togglePlex()">
            Scan automatically
        </label>
    </div>

    <div id="plexFields">
        <div class="plex-when">
            <label><input type="checkbox" name="plex_on_add" value="1" __ON_ADD__> when a torrent is added</label>
            <label><input type="checkbox" name="plex_on_remove" value="1" __ON_REMOVE__> when a torrent is removed</label>
        </div>

        <div class="form-row">
            <label for="plexUrl">Plex address</label>
            <input id="plexUrl" type="text" name="plex_url" value="__URL__" placeholder="http://127.0.0.1:32400" autocomplete="off">
        </div>

        <div class="form-row">
            <label for="plexToken">Plex token</label>
            <input id="plexToken" type="password" name="plex_token" value="__TOKEN__" data-password-placeholder="__TOKEN__" autocomplete="new-password">
        </div>

        <input id="plexSection" type="hidden" name="plex_section" value="__SECTION__">

        <div class="plex-libraries-head">
            <button type="button" id="plexLoad" class="secondary" onclick="loadPlexLibraries()">Load libraries from Plex</button>
            <span id="plexSelected" class="help"></span>
        </div>
        <div id="plexLibraries" class="plex-libraries"></div>
        <div id="plexLoadMessage" class="help"></div>

        <div class="help">
            Tick the libraries that use the FUSE folder. Nothing ticked: all libraries are scanned. The scan only reads folder names and does not download any torrent data.
        </div>
    </div>

    <details class="media-sub">
        <summary>Plex settings that stop Plex from downloading your torrents</summary>
        <ul>
            <li>FUSE can be used as a media library source for Plex.</li>
            <li>In the TorrServer web interface settings keep <b>“Show only active torrents”</b> disabled so Plex can see the library without starting torrents.</li>
            <li>In Plex open <b>Settings → Library</b> and set <b>Generate video preview thumbnails</b>, <b>Generate chapter thumbnails</b>, <b>Generate intro video markers</b>, <b>Generate credits video markers</b> and <b>Analyze audio tracks for loudness</b> to <b>Never</b>. The intro and credits markers exist only with Plex Pass.</li>
            <li>In <b>Settings → Scheduled Tasks</b> turn off <b>Perform extensive media analysis during maintenance</b>.</li>
            <li>In <b>Settings → Library</b> turn off <b>Empty trash automatically after every scan</b>, so a scan that runs while the FUSE folder is empty cannot delete items together with their watch progress.</li>
        </ul>
        <div class="help">
            Normal library scanning can remain enabled. Background analysis and thumbnail generation may read large virtual files and cause significant CPU, network and storage load. The names of the Plex settings can differ slightly between Plex versions.
        </div>
    </details>

    <details class="media-sub">
        <summary>Where to find the Plex token</summary>
        <ul>
            <li><b>Token:</b> in Plex Web open any item, click the three dots, choose Get Info, then View XML. The address of the XML page contains X-Plex-Token=... : that is the token.</li>
                    </ul>
    </details>
    </details>
</div>
"""


def plex_block():
    settings = get_plex_settings()
    saved = read_file(PLEX_SCAN_FILE, "0") == "1"
    return (
        PLEX_BLOCK
        .replace("__CHECKED__", "checked" if saved else "")
        .replace("__URL__", html.escape(settings["url"], quote=True))
        .replace("__TOKEN__", html.escape(PASSWORD_PLACEHOLDER if settings["token"] else "", quote=True))
        .replace("__SECTION__", html.escape(settings["section"], quote=True))
        .replace("__ON_ADD__", "checked" if settings["on_add"] else "")
        .replace("__ON_REMOVE__", "checked" if settings["on_remove"] else "")
    )


def settings_page(message="", torrserver_dir_override=""):
    fuse = read_file(FUSE_FILE, "0") == "1"
    torrserver_dir = torrserver_dir_override or get_torrserver_dir()
    port = get_port()
    auth = get_auth_enabled()
    https = get_https_enabled()
    https_port = get_https_port()
    force_https = get_force_https()
    http_media = get_http_media()
    https_only = get_https_only()
    saved_username, saved_password = get_saved_account()
    extra_accounts = get_extra_accounts()

    body = page_header("TorrServer Settings")

    body += """
<div class="app-shell">

{sidebar}

<div class="app-content">

<div class="app-title">Settings</div>

{language_selector}

<div class="notice">
To apply changes, click <b>Save</b>, then <b>Restart</b>.
</div>
""".format(
        sidebar=app_sidebar("settings"),
        language_selector=language_selector(),
    )

    if message:
        body += '<div class="notice">{}</div>'.format(html.escape(message))

    body += """
<div class="settings-layout">

<form method="post" action="./settings">
<fieldset {} style="border:0;padding:0;margin:0;min-width:0;">

<div class="settings-card">
    <div class="settings-card-title">
        <span class="metric-icon" data-icon="server"></span>
        <span>TorrServer</span>
    </div>
    <div class="settings-card-body">

        <div class="form-row">
            <label for="webPort">Web port (HTTP)</label>
            <input id="webPort" type="number" name="port" min="1024" max="65535" value="{}">
        </div>

        <div class="form-row">
            <label for="torrserverDir">TorrServer directory</label>
            <div style="display:flex;gap:8px;max-width:620px;">
                <input id="torrserverDir" type="text" name="torrserver_dir" value="{}" placeholder="/volume1/...">
                <button type="button" class="secondary" onclick="openTorrServerBrowser()">Browse</button>
            </div>
            <div class="help" style="grid-column:2">
                Optional. The Cache and FUSE folders are created here: Cache for the TorrServer disk cache and FUSE for the virtual file system. The disk cache is switched on in the TorrServer web interface.
            </div>
        </div>

        <div class="checkbox-row">
            <label>
                <input type="checkbox" name="fuse" value="1" {} {} onchange="toggleFuseHint()">
                Enable FUSE filesystem
            </label>
        </div>

{plex_block}

    </div>
</div>

{auth_card}

<div class="settings-card">
    <div class="settings-card-title">
        <span class="metric-icon" data-icon="lock"></span>
        <span>HTTPS</span>
    </div>
    <div class="settings-card-body">

        <div class="checkbox-row">
            <label>
                <input type="checkbox" name="https" value="1" {} {} onchange="toggleHttps()">
                Enable HTTPS
            </label>
        </div>

        <div class="form-row">
            <label for="httpsPort">HTTPS port</label>
            <input id="httpsPort" type="number" name="https_port" min="1024" max="65535" value="{}">
        </div>

        <div class="checkbox-row">
            <label>
                <input type="checkbox" name="force_https" value="1" {} {} onchange="toggleHttps(this)">
                Force HTTPS (redirect HTTP to HTTPS)
            </label>
        </div>

        <div class="checkbox-row">
            <label>
                <input type="checkbox" name="http_media" value="1" {} {} onchange="toggleHttps(this)">
                Keep stream links on HTTP for players and TVs
            </label>
        </div>
        <div id="httpMediaHint" class="media-hint">
            Players and TVs that cannot use HTTPS keep working: only the stream links (/stream, /play, playlists) stay on plain HTTP, everything else is redirected. The streams and the password of HTTP authentication are then sent unencrypted, so use this on a trusted home network only.
        </div>

        <div class="checkbox-row">
            <label>
                <input type="checkbox" name="https_only" value="1" {} {} onchange="toggleHttps(this)">
                HTTPS only (close the HTTP port)
            </label>
        </div>
        <div id="httpsOnlyHint" class="media-hint">
            Nothing is served over plain HTTP any more, not even a redirect, so no request or password can leave the NAS unencrypted. Use it with a trusted certificate: with the self-signed one, players and TVs will not play.
        </div>

{proxy_block}

{ssl_block}

    </div>
</div>

<div class="settings-card save-bar">
    <div class="actions">
        <button type="submit">Save</button>
        <button type="submit" formaction="./restart" class="danger">Restart</button>
    </div>
</div>

</fieldset>
</form>

</div>

<script>
function toggleHttps(changed) {{
    var field = function(name) {{ return document.querySelector('input[name="' + name + '"]'); }};
    var https = field('https').checked;
    var force = field('force_https');
    var media = field('http_media');
    var only = field('https_only');

    // "HTTPS only" and the redirect exclude each other.
    if (changed === only && only.checked) {{ force.checked = false; }}
    if (changed === force && force.checked) {{ only.checked = false; }}
    if (only.checked) {{ force.checked = false; }}
    if (!force.checked) {{ media.checked = false; }}

    document.getElementById('httpsPort').disabled = !https;
    force.disabled = !https;
    only.disabled = !https;
    media.disabled = !(https && force.checked);
    document.getElementById('httpMediaHint').style.display = media.checked && !media.disabled ? 'block' : 'none';
    document.getElementById('httpsOnlyHint').style.display = only.checked && !only.disabled ? 'block' : 'none';
}}

function toggleAuth() {{
    var checkbox = document.querySelector('input[name="auth"]');
    var fields = document.getElementById('authFields');
    var inputs = fields.querySelectorAll('input, button');

    for (var i = 0; i < inputs.length; i++) {{
        inputs[i].disabled = !checkbox.checked;
    }}
}}

function updateUsersCount() {{
    var count = document.querySelectorAll('#userRows .user-row').length;
    document.getElementById('usersCount').textContent = count;
}}

function addUser() {{
    var rows = document.getElementById('userRows');
    var template = document.getElementById('userRowTemplate');
    rows.appendChild(template.content.cloneNode(true));
    updateUsersCount();
    rows.scrollTop = rows.scrollHeight;
    var inputs = rows.querySelectorAll('input[name="extra_user"]');
    inputs[inputs.length - 1].focus();
}}

function removeUser(button) {{
    var row = button.closest('.user-row');
    row.parentNode.removeChild(row);
    updateUsersCount();
}}

function togglePlex() {{
    var checkbox = document.querySelector('input[name="plex_scan"]');
    var inputs = document.getElementById('plexFields').querySelectorAll('input');

    for (var i = 0; i < inputs.length; i++) {{
        inputs[i].disabled = !checkbox.checked;
    }}
}}

function plexIds() {{
    return document.getElementById('plexSection').value.split(',').filter(function (x) {{ return x; }});
}}

function showPlexSelected() {{
    var ids = plexIds();
    document.getElementById('plexSelected').textContent = ids.length ? 'Selected libraries: ' + ids.join(', ') : 'All libraries';
}}

function loadPlexLibraries() {{
    var message = document.getElementById('plexLoadMessage');
    var list = document.getElementById('plexLibraries');
    var body = new URLSearchParams();
    body.set('plex_url', document.getElementById('plexUrl').value);
    body.set('plex_token', document.getElementById('plexToken').value);
    body.set('torrserver_dir', document.querySelector('input[name="torrserver_dir"]').value);
    message.textContent = 'Loading...';
    fetch('./plex-libraries', {{method: 'POST', body: body, credentials: 'same-origin'}})
        .then(function (response) {{ return response.json(); }})
        .then(function (data) {{
            list.textContent = '';
            if (!data.ok) {{
                var errors = {{
                    url: 'Plex address must look like http://127.0.0.1:32400',
                    notoken: 'Plex token is required',
                    token: 'Plex rejected the token',
                    offline: 'Plex could not be reached now'
                }};
                message.textContent = errors[data.error] || errors.offline;
                return;
            }}
            message.textContent = '';
            var chosen = plexIds();
            data.libraries.forEach(function (library) {{
                var row = document.createElement('label');
                row.className = 'plex-library' + (library.fuse ? ' in-fuse' : '');
                var box = document.createElement('input');
                box.type = 'checkbox';
                box.value = library.id;
                box.checked = chosen.indexOf(library.id) !== -1;
                box.addEventListener('change', function () {{
                    var ids = [];
                    list.querySelectorAll('input').forEach(function (item) {{
                        if (item.checked) ids.push(item.value);
                    }});
                    document.getElementById('plexSection').value = ids.join(',');
                    showPlexSelected();
                }});
                var text = document.createElement('span');
                text.textContent = library.title + ' (' + library.type + ')';
                var path = document.createElement('small');
                path.textContent = library.path;
                text.appendChild(path);
                row.appendChild(box);
                row.appendChild(text);
                list.appendChild(row);
            }});
        }})
        .catch(function () {{ message.textContent = 'Plex could not be reached now'; }});
}}

function toggleFuseHint() {{
    var checkbox = document.querySelector('input[name="fuse"]');
    document.getElementById('fuseHint').style.display = checkbox.checked ? 'block' : 'none';
}}

function openTorrServerBrowser() {{
    var field = document.querySelector('input[name="torrserver_dir"]');
    var path = field.value.trim();
    if (!path) path = '/';
    window.location.href = './browse?path=' + encodeURIComponent(path) + '&target=torrserver';
}}

var plexToken = document.getElementById('plexToken');
if (plexToken) {{
    var plexPlaceholder = plexToken.getAttribute('data-password-placeholder') || '';

    plexToken.addEventListener('focus', function() {{
        if (this.value === plexPlaceholder) {{
            this.value = '';
        }}
    }});

    plexToken.addEventListener('blur', function() {{
        if (!this.value && plexPlaceholder) {{
            this.value = plexPlaceholder;
        }}
    }});
}}

var passwordField = document.getElementById('password');
if (passwordField) {{
    var passwordPlaceholder = passwordField.getAttribute('data-password-placeholder') || '';

    passwordField.addEventListener('focus', function() {{
        if (this.value === passwordPlaceholder) {{
            this.value = '';
        }}
    }});

    passwordField.addEventListener('blur', function() {{
        if (!this.value && passwordPlaceholder) {{
            this.value = passwordPlaceholder;
        }}
    }});
}}

toggleHttps();
toggleAuth();
togglePlex();
showPlexSelected();
toggleFuseHint();
</script>
""".format(
        "",
        port,
        html.escape(torrserver_dir, quote=True),
        "checked" if fuse else "",
        "",
        "checked" if https else "",
        "",
        https_port,
        "checked" if force_https and not https_only else "",
        "" if https else "disabled",
        "checked" if http_media and not https_only else "",
        "" if https and force_https and not https_only else "disabled",
        "checked" if https_only else "",
        "" if https else "disabled",
        proxy_block=PROXY_BLOCK.replace("__PROXY__", html.escape(get_proxy_url(), quote=True)),
        ssl_block=SSL_BLOCK,
        plex_block=plex_block(),
        auth_card=AUTH_CARD.format(
            "checked" if auth else "",
            html.escape(saved_username, quote=True),
            "" if auth else "disabled",
            html.escape(PASSWORD_PLACEHOLDER if saved_password else "", quote=True),
            html.escape(PASSWORD_PLACEHOLDER if saved_password else "", quote=True),
            "" if auth else "disabled",
            "" if auth else "disabled",
            "" if auth else "disabled",
        )
        .replace("__USER_ROWS__", "".join(user_row(name, True, not auth) for name, _ in extra_accounts))
        .replace("__USER_ROW__", user_row())
        .replace("__USERS_COUNT__", str(len(extra_accounts)))
        .replace("__USERS_OPEN__", "")
    )

    body += page_footer()
    return localize_html(body)

def cache_browser_path(path):
    """Return a safe cache-browser path under /volume* only."""
    if not path:
        return "/"

    path = os.path.abspath(path)

    if path == "/":
        return "/"

    if not re.match(r"^/volume[0-9]+(?:/.*)?$", path):
        return "/"

    real = os.path.realpath(path)
    if not re.match(r"^/volume[0-9]+(?:/.*)?$", real):
        return "/"

    if not os.path.isdir(real):
        return "/"

    return real


def cache_browser_page(path, target="cache"):
    path = cache_browser_path(path)

    if path == "/":
        # At the top level show only DSM volumes.
        try:
            names = sorted(
                name for name in os.listdir("/")
                if re.match(r"^volume[0-9]+$", name)
                and os.path.isdir(os.path.join("/", name))
            )
        except OSError:
            names = []
        parent = None
    else:
        try:
            names = sorted(
                name for name in os.listdir(path)
                if os.path.isdir(os.path.join(path, name))
                and not name.startswith(".")
                and not name.startswith("@")
            )
        except OSError:
            names = []
        parent = os.path.dirname(path.rstrip("/")) or "/"

    rows = []
    for name in names:
        child = os.path.join(path, name) if path != "/" else os.path.join("/", name)
        # Folder names are the user's own text and are never translated.
        label = '<span translate="no">{}/</span>'.format(html.escape(name))
        if path != "/" and not os.access(child, os.W_OK | os.X_OK):
            label += ' <span class="browse-denied">no write access</span>'
        rows.append(
            '<div style="margin:6px 0;">'
            '<a class="button secondary" style="width:100%;box-sizing:border-box;text-align:left;" '
            'href="./browse?path={}&target={}">{}</a>'
            '</div>'.format(
                quote(child, safe=""),
                quote(target, safe=""),
                label
            )
        )

    if not rows:
        rows.append('<p>No accessible directories.</p>')

    parent_html = ""
    if parent is not None:
        parent_html = '<a class="button secondary" href="./browse?path={}&target={}">..</a>'.format(
            quote(parent, safe=""),
            quote(target, safe="")
        )

    if target == "torrserver":
        select_href = "./settings?torrserver_dir={}".format(quote(path, safe=""))
        page_title = "Select TorrServer directory"
    elif target == "fuse":
        select_href = "./settings?fuse_path={}".format(quote(path, safe=""))
        page_title = "Select FUSE directory"
    else:
        select_href = "./settings?cache_path={}".format(quote(path, safe=""))
        page_title = "Select cache directory"

    # A folder the TorrServer user cannot write to is chosen anyway only by
    # mistake: say so here, before Save, and name the shared folder to fix.
    warning = ""
    if path != "/" and not os.access(path, os.W_OK | os.X_OK):
        warning = '<div class="notice">{}{}{}{}{}</div>'.format(
            NOT_WRITABLE_A,
            '<span translate="no">{}</span>'.format(html.escape(path)),
            NOT_WRITABLE_B,
            '<span translate="no">{}</span>'.format(html.escape(share_of(path))),
            NOT_WRITABLE_C,
        )

    body = page_header(page_title)
    body += """
<div class="card">
<h1>{}</h1>
<p><b>Current:</b> <code>{}</code></p>
{warning}
<div style="margin-bottom:15px;">
{}
</div>
<div style="margin-bottom:15px;">
<a class="button" href="{}">Select this directory</a>
</div>
<div>
{}
</div>
</div>
""".format(
        page_title,
        html.escape(path),
        parent_html,
        select_href,
        "".join(rows),
        warning=warning,
    )

    body += page_footer()
    return localize_html(body)

def log_options():
    """The log and its rotated copies that exist (the log itself always)."""
    names = [
        name for name, path in LOG_FILES.items()
        if name == "TorrServer.log" or os.path.isfile(path)
    ]
    return "\n        ".join('<option value="{0}">{0}</option>'.format(name) for name in names)


def logs_page():
    body = page_header("TorrServer Logs")

    body += """
<div class="app-shell">

{sidebar}

<div class="app-content">

<div class="app-title">Logs</div>

<div class="logs-card">

<div class="logs-toolbar">
    <select id="logSelect">
        {log_options}
    </select>

    <button type="button" onclick="openLog()">↻ Refresh</button>

    <a class="button secondary"
       id="downloadButton"
       href="./download-log?name=TorrServer.log">
        ↓ Download
    </a>
</div>

<pre id="logContent" class="logs-output">Loading TorrServer.log...</pre>

</div>
</div>
</div>

<script>
function openLog() {{
    var name = document.getElementById("logSelect").value;
    document.getElementById("logContent").textContent = "Loading " + name + "...";

    var basePath = window.location.pathname.substring(
        0,
        window.location.pathname.lastIndexOf("/") + 1
    );

    fetch(basePath + "read-log?name=" + encodeURIComponent(name))
        .then(function(response) {{
            if (!response.ok) {{
                throw new Error("HTTP " + response.status);
            }}
            return response.text();
        }})
        .then(function(data) {{
            var output = document.getElementById("logContent");
            output.textContent = data;
            // Like "tail": open on the newest lines, scroll up for older ones.
            output.scrollTop = output.scrollHeight;
            document.getElementById("downloadButton").href =
                basePath + "download-log?name=" + encodeURIComponent(name);
        }})
        .catch(function(error) {{
            document.getElementById("logContent").textContent =
                "Unable to read log: " + error;
        }});
}}

document.getElementById("logSelect").addEventListener("change", openLog);
window.addEventListener("load", openLog);
</script>
""".format(sidebar=app_sidebar("logs"), log_options=log_options())

    body += page_footer()
    return localize_html(body)


class Handler(BaseHTTPRequestHandler):

    def send_security_headers(self):
        # Pages hold settings: never cache them, and only DSM itself (same
        # origin) may frame them.
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "frame-ancestors 'self'")

    def send_html(self, content, status=200):
        data = content.encode("utf-8")

        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_security_headers()
        self.end_headers()

        self.wfile.write(data)

    def send_text(self, content, status=200):
        data = content.encode("utf-8")

        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_security_headers()
        self.end_headers()

        self.wfile.write(data)

    def redirect(self, location, extra_headers=()):
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        for name, value in extra_headers:
            self.send_header(name, value)
        self.send_security_headers()
        self.end_headers()

    def client_ip(self):
        # nginx overwrites X-Real-IP with the real peer address.
        value = (self.headers.get("X-Real-IP", "") or "").strip()
        return value if re.match(r"^[0-9A-Fa-f:.]{3,45}$", value) else self.client_address[0]

    def cookie_value(self, name):
        for part in (self.headers.get("Cookie", "") or "").split(";"):
            key, _, value = part.strip().partition("=")
            if key == name:
                return value
        return ""

    def send_message_page(self, title, text, status):
        """A tiny page with a title and one sentence, translated like the rest."""
        page = (
            "<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title>{title}</title></head>"
            "<body style=\"font-family:Arial,sans-serif;margin:40px\">"
            "<h2>{title}</h2><p>{text}</p></body></html>"
        ).format(title=html.escape(title), text=html.escape(text))
        self.send_html(localize_html(page), status)

    def send_denied(self):
        self.send_message_page(
            "Access denied",
            "Sign in to DSM as an administrator and open the TorrServer DSM application.",
            403,
        )

    def authorize(self):
        """Only DSM administrators may use the helper. Returns True if allowed;
        otherwise the response has already been sent."""
        parsed = urlparse(self.path)
        query_token = parse_qs(parsed.query).get("SynoToken", [""])[0].strip()
        cookie_token = self.cookie_value(TOKEN_COOKIE)
        header_token = (self.headers.get("X-SYNO-TOKEN", "") or "").strip()

        token = header_token or query_token or cookie_token
        if token and not TOKEN_PATTERN.match(token):
            token = ""

        user, reason = check_dsm_session(
            self.headers.get("Cookie", "") or "",
            token,
            self.client_ip(),
            self.request_host(),
        )

        if not user:
            auth_log("denied {} {} from {}: {}".format(
                self.command, parsed.path, self.client_ip(), reason))
            self.send_denied()
            return False

        # The DSM desktop hands the token over in the URL once; keep it in a
        # cookie and redirect to the clean URL so it does not stay in the
        # address bar or in later links.
        if query_token and query_token == token and query_token != cookie_token \
                and self.command == "GET":
            flags = "; Path={}; HttpOnly; SameSite=Strict".format(TOKEN_COOKIE_PATH)
            if (self.headers.get("X-Forwarded-Proto", "") or "").lower() == "https":
                flags += "; Secure"
            self.redirect(
                "./" + parsed.path.lstrip("/"),
                extra_headers=(("Set-Cookie", "{}={}{}".format(TOKEN_COOKIE, query_token, flags)),),
            )
            return False

        return True

    def request_host(self):
        """Host name from the Host header, restricted to hostname characters
        so it is safe to embed in HTML."""
        raw = (self.headers.get("Host", "") or "").strip()

        if raw.startswith("["):
            name = raw.split("]", 1)[0] + "]"
        else:
            name = raw.split(":", 1)[0]

        if re.match(r"^[A-Za-z0-9._\-\[\]:]{1,255}$", name):
            return name

        return "localhost"

    def is_same_origin(self):
        """CSRF guard: a POST must come from a page served by this host.

        Browsers always send Origin (or at least Referer) on cross-site form
        posts, so a missing or foreign value is rejected.
        """
        expected = self.request_host().strip("[]").lower()

        for header in ("Origin", "Referer"):
            value = self.headers.get(header)
            if not value:
                continue

            try:
                actual = urlparse(value).hostname
            except ValueError:
                return False

            return bool(actual) and actual.lower() == expected

        return False

    def read_post_params(self):
        """Return parsed form parameters, or None after sending an error."""
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError:
            self.send_text("Invalid Content-Length", 400)
            return None

        if length < 0:
            self.send_text("Invalid Content-Length", 400)
            return None

        if length > MAX_POST_BYTES:
            self.send_text("Request too large", 413)
            return None

        body = self.rfile.read(length).decode("utf-8", errors="replace")
        return parse_qs(body)

    def do_GET(self):
        if not self.authorize():
            return

        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/":
            self.send_html(main_page(self.request_host()))
            return

        if path == "/server-state":
            self.send_text(get_status().lower())
            return

        if path == "/restart-status":
            self.send_text("wait" if restart_in_progress() else "ready")
            return

        if path == "/settings":
            query = parse_qs(parsed.query)
            torrserver_dir = query.get("torrserver_dir", [""])[0]
            self.send_html(
                settings_page(
                    torrserver_dir_override=torrserver_dir
                )
            )
            return

        if path == "/browse":
            query = parse_qs(parsed.query)
            selected_path = query.get("path", ["/"])[0]
            target = query.get("target", ["cache"])[0]
            self.send_html(cache_browser_page(selected_path, target))
            return

        if path == "/logs":
            self.send_html(logs_page())
            return

        if path == "/read-log":
            query = parse_qs(parsed.query)
            name = query.get("name", [""])[0]
            log_path = get_log_path(name)

            if not log_path:
                self.send_text("Invalid log file", 400)
                return

            self.send_text(get_log_by_name(name))
            return

        if path == "/download-log":
            query = parse_qs(parsed.query)
            name = query.get("name", [""])[0]
            log_path = get_log_path(name)

            if not log_path:
                self.send_text("Invalid log file", 400)
                return

            try:
                with open(log_path, "rb") as f:
                    data = f.read()

                self.send_response(200)
                self.send_header(
                    "Content-Type",
                    "application/octet-stream"
                )
                self.send_header(
                    "Content-Disposition",
                    'attachment; filename="{}"'.format(name)
                )
                self.send_header(
                    "Content-Length",
                    str(len(data))
                )
                self.end_headers()

                self.wfile.write(data)

            except FileNotFoundError:
                self.send_text("Log file not found: {}".format(name), 404)
            except Exception as e:
                self.send_text(
                    "Unable to download log: {}".format(str(e)),
                    500,
                )

            return

        self.send_html("Not Found", 404)

    def do_POST(self):
        if not self.authorize():
            return

        parsed = urlparse(self.path)
        path = parsed.path

        if not self.is_same_origin():
            self.send_message_page(
                "Forbidden",
                "Cross-site request rejected. Reload the page and try again.",
                403,
            )
            return

        params = self.read_post_params()
        if params is None:
            return

        if path == "/language":
            language = params.get("language", ["en"])[0]
            if set_language(language):
                self.redirect("./settings")
            else:
                self.send_html(settings_page("Invalid language"), 400)
            return

        if path == "/settings":
            ok, message = save_settings(params)

            if ok:
                self.redirect("./settings")
            else:
                self.send_html(settings_page(message), 400)

            return

        if path == "/plex-libraries":
            url = normalize_plex_url(params.get("plex_url", [""])[0].strip() or PLEX_DEFAULT_URL)
            token = params.get("plex_token", [""])[0].strip()
            if token == PASSWORD_PLACEHOLDER or not token:
                token = read_file(PLEX_TOKEN_FILE, "")
            fuse_folder = params.get("torrserver_dir", [""])[0].strip() or get_torrserver_dir()
            fuse_folder = os.path.join(fuse_folder, "FUSE")

            if not url:
                answer = {"ok": False, "error": "url"}
            elif not token:
                answer = {"ok": False, "error": "notoken"}
            else:
                state, libraries = plex_libraries(url, token, fuse_folder)
                answer = {"ok": True, "libraries": libraries} if state == "ok" else {"ok": False, "error": state}

            self.send_text(json.dumps(answer))
            return

        if path == "/fix-port":
            ok, message = reset_torrent_port()

            if ok:
                ok, message = restart_torrserver()

            if ok:
                self.redirect("./")
            else:
                self.send_html(
                    localize_html(
                        page_header("Restart Error")
                        + """
<div class="card">
<h1>Restart failed</h1>
<p>{}</p>
</div>
""".format(html.escape(message))
                        + page_footer()
                    ),
                    500,
                )

            return

        if path == "/restart":
            ok, message = restart_torrserver()

            if ok:
                self.redirect("./")
            else:
                self.send_html(
                    localize_html(
                        page_header("Restart Error")
                        + """
<div class="card">
<h1>Restart failed</h1>
<p>{}</p>
</div>
""".format(html.escape(message))
                        + page_footer()
                    ),
                    500,
                )

            return

        self.send_html("Not Found", 404)

    def log_message(self, format_string, *args):
        return


def plex_log(message):
    try:
        print("{} plex: {}".format(time.strftime("%Y/%m/%d %H:%M:%S UTC0", time.gmtime()), message),
              file=sys.stderr, flush=True)
    except Exception:
        pass


def plex_get_json(url, token, path):
    """GET *path* from Plex and parse the JSON answer. Returns ``(status, data)``;
    status is 0 when Plex could not be reached, data is None unless it is 200."""
    request = urllib.request.Request(
        url + path,
        headers={"X-Plex-Token": token, "Accept": "application/json"},
        method="GET",
    )
    handlers = [_NoRedirect()]
    host = urlparse(url).hostname or ""
    if url.startswith("https://") and host in ("127.0.0.1", "localhost"):
        handlers.append(urllib.request.HTTPSHandler(context=_local_tls_context()))
    opener = urllib.request.build_opener(*handlers)

    try:
        with opener.open(request, timeout=10) as response:
            return response.status, json.loads(response.read(2 * 1024 * 1024).decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        return e.code, None
    except Exception:
        return 0, None


def plex_libraries(url, token, fuse_folder=""):
    """The libraries Plex knows: ``(state, list)`` with state "ok", "token" or "offline".
    ``fuse`` marks the libraries whose folder is the FUSE folder or lies inside it."""
    status, data = plex_get_json(url, token, "/library/sections")
    if status in (401, 403):
        return "token", []
    if status != 200 or not isinstance(data, dict):
        return "offline", []

    fuse_folder = fuse_folder.rstrip("/")
    libraries = []
    for item in (data.get("MediaContainer") or {}).get("Directory") or []:
        if not isinstance(item, dict) or not PLEX_SECTION_PATTERN.match(str(item.get("key", ""))):
            continue
        paths = [
            str(location.get("path", ""))
            for location in item.get("Location") or []
            if isinstance(location, dict)
        ]
        libraries.append({
            "id": str(item["key"]),
            "title": str(item.get("title", "")),
            "type": str(item.get("type", "")),
            "path": ", ".join(paths),
            "fuse": bool(fuse_folder) and any(
                path.rstrip("/") == fuse_folder or path.startswith(fuse_folder + "/") for path in paths
            ),
        })
    return "ok", libraries


def plex_request(url, token, path):
    """GET *path* from Plex. Returns ``(status, error)``: status is the HTTP
    code, or 0 when Plex could not be reached at all."""
    full = url + path
    request = urllib.request.Request(
        full,
        headers={"X-Plex-Token": token, "Accept": "application/json"},
        method="GET",
    )
    handlers = [_NoRedirect()]
    host = urlparse(url).hostname or ""
    if url.startswith("https://") and host in ("127.0.0.1", "localhost"):
        handlers.append(urllib.request.HTTPSHandler(context=_local_tls_context()))
    opener = urllib.request.build_opener(*handlers)

    try:
        with opener.open(request, timeout=10) as response:
            response.read(1024)
            return response.status, ""
    except urllib.error.HTTPError as e:
        return e.code, str(e.reason)
    except Exception as e:
        return 0, str(e)


def plex_check(url, token, section):
    """Check the token and the library ID. Returns ``(state, message)`` with
    state "ok", "bad" (Plex answered: wrong token or library) or "offline".
    An empty *section* only asks for the list of libraries."""
    path = "/library/sections/{}".format(section) if section else "/library/sections"
    status, _error = plex_request(url, token, path)

    if status == 200:
        return "ok", ""
    if status in (401, 403):
        return "bad", "Plex rejected the token"
    if status == 404:
        return "bad", "Plex library not found: check the library ID"
    return "offline", ""


def plex_refresh(settings, scanned=None):
    """Ask Plex to scan the libraries. Listing a FUSE folder reads no torrent data.
    Returns ``(ok, error)``; every library is asked even if one of them fails.
    ``error`` names every failed library, ``scanned`` collects the ones that worked."""
    ok = True
    errors = []
    sections = normalize_plex_sections(settings["section"]).split(",") if settings["section"] else ["all"]
    for section in sections:
        status, error = plex_request(
            settings["url"],
            settings["token"],
            "/library/sections/{}/refresh".format(section),
        )
        if status != 200:
            ok = False
            errors.append("library {}: {}".format(section, error or status))
        elif scanned is not None:
            scanned.append(section)
    return ok, "; ".join(errors)


PLEX_POLL_SECONDS = 5
# A new torrent shows up in the FUSE folder only after its metadata arrived,
# which for a magnet link can take a while: scan once soon and once later.
PLEX_SCAN_DELAYS = (3, 45)


class PlexWatcher:
    """Scans the Plex library when a torrent is added to or removed from TorrServer."""

    def __init__(self):
        self.known = None
        self.due = []
        self.failed = False

    def torrent_hashes(self):
        ok, data, _reachable = torrserver_request({"action": "list"}, path="/torrents")
        if not ok or not isinstance(data, list):
            return None
        return {
            str(item.get("hash"))
            for item in data
            if isinstance(item, dict) and item.get("hash")
        }

    def step(self, now):
        settings = get_plex_settings()

        if not settings["active"]:
            self.known = None
            self.due = []
            return

        hashes = self.torrent_hashes()
        if hashes is not None:
            # The first answer is only the starting point: torrents that were
            # already there are not "added". A removed torrent leaves the FUSE
            # folder, so Plex needs a scan for that too.
            added = settings["on_add"] and hashes - self.known if self.known is not None else False
            removed = settings["on_remove"] and self.known - hashes if self.known is not None else False
            if added or removed:
                self.due.extend(now + delay for delay in PLEX_SCAN_DELAYS)
            self.known = hashes

        ready = [moment for moment in self.due if moment <= now]
        if not ready:
            return

        self.due = [moment for moment in self.due if moment > now]
        scanned = []
        ok, error = plex_refresh(settings, scanned)

        if ok:
            self.failed = False
            plex_log("scan requested for {}".format(
                "library " + settings["section"] if settings["section"] else "all libraries"))
        elif not self.failed:
            # One line per streak of failures, not one every few seconds.
            self.failed = True
            plex_log("scan request failed: {}".format(error))
            if scanned:
                plex_log("scan requested for library " + ", ".join(scanned))


def plex_watch_loop():
    watcher = PlexWatcher()
    while True:
        try:
            watcher.step(time.monotonic())
        except Exception:
            pass
        time.sleep(PLEX_POLL_SECONDS)


PENDING_POLL_SECONDS = 5


def pending_cache_loop():
    while True:
        try:
            if not apply_pending_cache_path():
                time.sleep(PENDING_POLL_SECONDS)
                continue
        except Exception:
            pass

        time.sleep(PENDING_POLL_SECONDS * 2)


def log_rotation_loop():
    while True:
        rotate_log_if_needed()
        time.sleep(10)


def run():
    # Plain HTTP on loopback only. DSM nginx terminates TLS and proxies
    # /webman/3rdparty/TorrServer/helper/ here, so the browser never talks to
    # this port directly (no mixed content, no unauthenticated LAN exposure).
    server = ThreadingHTTPServer((HOST, HELPER_PORT), Handler)
    server.daemon_threads = True

    rotation_thread = threading.Thread(
        target=log_rotation_loop,
        daemon=True,
    )
    rotation_thread.start()

    pending_thread = threading.Thread(
        target=pending_cache_loop,
        daemon=True,
    )
    pending_thread.start()

    plex_thread = threading.Thread(
        target=plex_watch_loop,
        daemon=True,
    )
    plex_thread.start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    run()
