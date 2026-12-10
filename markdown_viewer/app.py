"""
Flask application factory and configuration.
"""

import codecs
import contextlib
import errno
import os
import pathlib
import logging
import sys
import time
from logging.handlers import RotatingFileHandler
from typing import Optional, Dict, Any, Iterator, NamedTuple
import uuid

from flask import Flask, g, jsonify, request, send_from_directory, Blueprint, make_response
from flask_cors import CORS

from .desktop_auth import DesktopCSRFProtect

if sys.platform == "win32":
    import msvcrt  # pylint: disable=import-error
else:
    import fcntl  # pylint: disable=import-error


# Configuration classes
class Config:  # pylint: disable=too-few-public-methods
    """Base configuration."""

    SECRET_KEY = os.environ.get("SECRET_KEY")
    MAX_CONTENT_LENGTH = 50 * 1024 * 1024  # 50MB max file size
    UPLOAD_FOLDER = os.path.join(os.path.dirname(__file__), "uploads")
    TEMP_FOLDER = os.path.join(os.path.dirname(__file__), "temp")
    # Default to filesystem root — the server only binds to 127.0.0.1 so
    # restricting by path adds no real security for a local desktop tool.
    ALLOWED_DOCUMENTS_DIR = os.environ.get(
        "ALLOWED_DOCUMENTS_DIR",
        str(pathlib.Path(pathlib.Path.home().anchor)),  # C:\ on Windows, / on Unix
    )

    # Security settings — server always binds to 127.0.0.1 over HTTP,
    # so SESSION_COOKIE_SECURE must be False (Secure flag is for HTTPS only).
    SESSION_COOKIE_SECURE = False
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Strict"
    WTF_CSRF_TIME_LIMIT = None  # CSRF token doesn't expire


class DevelopmentConfig(Config):  # pylint: disable=too-few-public-methods
    """Development configuration."""

    DEBUG = True


class ProductionConfig(Config):  # pylint: disable=too-few-public-methods
    """Production configuration."""

    DEBUG = False


config_by_name = {
    "development": DevelopmentConfig,
    "production": ProductionConfig,
    "default": ProductionConfig,
}

LOG_FILE = "logs/markdown_viewer.log"
FALLBACK_LOG_FILE = "logs/markdown_viewer.utf8.log"
_LOG_READ_CHUNK = 1024 * 1024
_MAX_ARCHIVE_ATTEMPTS = 1000
_LOCK_RETRIES = 3
_LOCK_RETRY_DELAY = 0.05  # seconds
_LOCK_TIMEOUT = 5.0  # seconds to wait for another process that is archiving
_LOCK_POLL_DELAY = 0.02
_LOCK_CONTENTION_ERRNOS = frozenset({errno.EACCES, errno.EAGAIN, errno.EDEADLK, errno.EWOULDBLOCK})


class LogDestination(NamedTuple):
    """Where file logging should go (``path`` is None when no safe destination exists)."""

    path: Optional[str]
    archived: Optional[str] = None
    notice: Optional[str] = None


def _utf8_state(path: str) -> Optional[bool]:
    """True if *path* is missing or entirely valid UTF-8, False if not, None if unreadable."""
    if not os.path.isfile(path):
        return True
    decoder = codecs.getincrementaldecoder("utf-8")()
    try:
        with open(path, "rb") as handle:
            while chunk := handle.read(_LOG_READ_CHUNK):
                decoder.decode(chunk)
        decoder.decode(b"", final=True)
    except UnicodeDecodeError:
        return False
    except OSError:
        return None
    return True


def _rename_without_overwrite(source: str, target: str) -> None:
    """Rename *source* to *target*, raising FileExistsError instead of replacing *target*."""
    if os.name == "nt":
        os.rename(source, target)  # refuses to replace; also fails while the file is in use
        return
    os.link(source, target)  # atomic and fails if *target* exists (os.rename would replace it)
    try:
        os.unlink(source)
    except OSError:
        os.unlink(target)  # roll back so no duplicate copy is left behind
        raise


def _try_lock(descriptor: int) -> bool:
    """Take a non-blocking exclusive OS lock; False when another holder has it.

    Raises OSError when the filesystem does not support locking.
    """
    try:
        if sys.platform == "win32":
            os.lseek(descriptor, 0, os.SEEK_SET)
            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno in _LOCK_CONTENTION_ERRNOS:
            return False
        raise
    return True


def _wait_for_lock(descriptor: int) -> Optional[bool]:
    """True once locked, False after ``_LOCK_TIMEOUT`` seconds, None if locking is unsupported."""
    deadline = time.monotonic() + _LOCK_TIMEOUT
    while True:
        try:
            if _try_lock(descriptor):
                return True
        except OSError:
            return None
        if time.monotonic() >= deadline:
            return False
        time.sleep(_LOCK_POLL_DELAY)


@contextlib.contextmanager
def _archive_lock(path: str) -> Iterator[Optional[bool]]:
    """Serialise log archival across threads and processes with an OS lock on ``<path>.lock``.

    Yields True when the lock is held, False if it stayed busy past the bounded wait, or
    None when locking is unavailable. The OS drops the lock when the holder exits or
    crashes, so a leftover ``.lock`` file is never stale and is deliberately not deleted
    (unlinking a lock file would reintroduce the race).
    """
    try:
        descriptor = os.open(f"{path}.lock", os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
        yield None
        return
    try:
        yield _wait_for_lock(descriptor)
    finally:
        os.close(descriptor)  # closing releases the lock


def archive_legacy_log(path: str) -> Optional[str]:
    """Move a non-UTF-8 log aside so new UTF-8 entries never mix with it.

    Releases before the UTF-8 fix opened the log with the locale encoding (e.g. CP1252),
    so the file may hold bytes that are not valid UTF-8. The bytes are never converted
    or deleted; the file is renamed to ``<name>.legacy[-N]``, which is outside the
    ``<name>.1`` .. ``<name>.N`` rotation pattern and therefore never pruned. Archival is
    serialised by a cross-process lock, so concurrent starts archive the file exactly once
    and an existing archive is never overwritten.

    Returns the archive path, or None if the file was not archived by this call (it could
    not be, or another process already did).
    """
    with _archive_lock(path) as held:
        if held is False:
            return None  # busy past the bounded wait: the caller falls back to the UTF-8 log
        if held and _utf8_state(path) is not False:
            return None  # another process archived it while this one waited for the lock
        return _archive_without_lock(path)


def _archive_without_lock(path: str) -> Optional[str]:
    """Rename *path* to the first free ``<path>.legacy[-N]`` name."""
    for attempt in range(1, _MAX_ARCHIVE_ATTEMPTS + 1):
        archive = f"{path}.legacy" if attempt == 1 else f"{path}.legacy-{attempt}"
        for retry in range(_LOCK_RETRIES + 1):
            try:
                _rename_without_overwrite(path, archive)
            except FileExistsError:
                break  # try the next archive name
            except PermissionError:  # Windows: briefly held open by another starting process
                if retry < _LOCK_RETRIES:
                    time.sleep(_LOCK_RETRY_DELAY)
                    continue
                return None
            except OSError:  # unsupported filesystem, or another process moved it first
                return None
            return archive
    return None


def choose_log_destination(
    path: str = LOG_FILE, fallback: str = FALLBACK_LOG_FILE
) -> LogDestination:
    """Pick a log file that is safe to append UTF-8 to, without ever touching legacy bytes.

    1. *path* is missing, empty or valid UTF-8: use it.
    2. *path* is legacy-encoded: archive it, then use a fresh *path*.
    3. It cannot be archived (e.g. locked): use the single fixed *fallback* file.
    4. The fallback is unusable as well: no file logging (the application still starts).
    """
    state = _utf8_state(path)
    archived = archive_legacy_log(path) if state is False else None
    if state is True or archived or _utf8_state(path) is True:  # last check: another process won
        return LogDestination(path, archived)

    if _utf8_state(fallback) is True:
        notice = f"{path} is not UTF-8 and could not be archived; logging to {fallback} instead"
        return LogDestination(fallback, notice=notice)
    return LogDestination(None, notice=f"No UTF-8-safe log file available ({path}, {fallback})")


def configure_logging(app: Flask) -> None:
    """Configure application logging."""
    if not app.debug:
        if not os.path.exists("logs"):
            os.mkdir("logs")
        destination = choose_log_destination()
        if destination.path is None:
            app.logger.warning(destination.notice)
            return
        try:
            file_handler = RotatingFileHandler(
                destination.path, maxBytes=10485760, backupCount=10, encoding="utf-8"
            )
        except OSError as exc:
            if destination.path == LOG_FILE:
                raise  # unchanged behaviour: an unusable main log location is a startup error
            app.logger.warning("File logging disabled, cannot open %s: %s", destination.path, exc)
            return
        file_handler.setFormatter(
            logging.Formatter(
                "%(asctime)s %(levelname)s [%(name)s] [%(pathname)s:%(lineno)d] %(message)s"
            )
        )
        file_handler.setLevel(logging.INFO)
        app.logger.addHandler(file_handler)
        app.logger.setLevel(logging.INFO)
        # Also capture logs from all markdown_viewer sub-modules
        pkg_logger = logging.getLogger("markdown_viewer")
        pkg_logger.addHandler(file_handler)
        pkg_logger.setLevel(logging.INFO)
        app.logger.info("Markdown Viewer startup")
        if destination.archived:
            app.logger.info(
                "Previous non-UTF-8 log preserved unchanged as %s", destination.archived
            )
        if destination.notice:
            app.logger.warning(destination.notice)


def create_app(config: Optional[Dict[str, Any]] = None) -> Flask:  # pylint: disable=too-many-locals
    """Create and configure the Flask application."""
    app = Flask(__name__)

    # Auto-generate an ephemeral SECRET_KEY if not explicitly set.
    # This server always binds to 127.0.0.1 only, so there is no session data
    # worth protecting across restarts. A persistent SECRET_KEY is only needed
    # when deploying as a shared/network-accessible server (set via env var).
    env = os.getenv("FLASK_ENV", "production")
    if not os.environ.get("SECRET_KEY") and (config is None or "SECRET_KEY" not in config):
        import secrets as _secrets  # pylint: disable=import-outside-toplevel

        os.environ["SECRET_KEY"] = _secrets.token_hex()

    # Load configuration
    try:
        app.config.from_object(config_by_name.get(env, config_by_name["default"]))
    except ValueError as e:
        # Re-raise configuration errors with clear message
        raise RuntimeError(f"Configuration error: {e}") from e

    # Config.SECRET_KEY is a class-level attribute evaluated at import time,
    # so if we auto-generated the key above we must push it into app.config now.
    if os.environ.get("SECRET_KEY"):
        app.config["SECRET_KEY"] = os.environ["SECRET_KEY"]

    # Apply custom configuration
    if config:
        app.config.update(config)

    # Configure logging
    configure_logging(app)

    # Enable CORS for Electron and local testing
    backend_port = os.environ.get("BACKEND_PORT", "5000")

    # In development, allow file:// and localhost origins
    if env == "development" or app.debug:
        cors_origins = "*"  # Allow all origins in development
    else:
        # In production, restrict to specific origins
        cors_origins = [
            f"http://localhost:{backend_port}",
            f"http://127.0.0.1:{backend_port}",
            "app://.",
        ]

    CORS(
        app,
        resources={
            r"/api/*": {
                "origins": cors_origins,
                "methods": ["GET", "POST", "PUT", "DELETE", "OPTIONS"],
                "allow_headers": ["Content-Type", "X-CSRF-Token", "X-CSRFToken"],
                "expose_headers": ["Content-Type"],
                "supports_credentials": True,
                "max_age": 3600,
            }
        },
    )

    # Enable CSRF protection
    csrf = DesktopCSRFProtect()
    csrf.init_app(app)

    # Ensure required temp directory exists
    os.makedirs(app.config["TEMP_FOLDER"], exist_ok=True)

    # Add request ID for tracing
    @app.before_request
    def add_request_id():
        g.request_id = str(uuid.uuid4())

    @app.after_request
    def log_request(response):
        request_id = getattr(g, "request_id", "unknown")
        app.logger.info(
            "[%s] %s %s %s", request_id, request.method, request.path, response.status_code
        )
        # Security headers — applied to every response.
        # CSP is intentionally permissive for localhost-only desktop tool usage;
        # tighten if ever exposed to a network.
        response.headers.setdefault(
            "Content-Security-Policy",
            (
                "default-src 'self'; "
                "script-src 'self' 'unsafe-eval' 'unsafe-inline' "
                "https://cdn.jsdelivr.net https://cdnjs.cloudflare.com; "
                "style-src 'self' 'unsafe-inline' "
                "https://cdn.jsdelivr.net https://cdnjs.cloudflare.com; "
                "img-src 'self' data: https:; "
                "font-src 'self' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com; "
                "connect-src 'self' http://localhost:* http://127.0.0.1:*;"
            ),
        )
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
        )
        return response

    # Register blueprints
    from .routes import api_bp  # pylint: disable=import-outside-toplevel
    from .favourites_routes import favourites_bp  # pylint: disable=import-outside-toplevel
    from .db.database import init_db  # pylint: disable=import-outside-toplevel

    app.register_blueprint(api_bp, url_prefix="/api")
    app.register_blueprint(favourites_bp, url_prefix="/api")
    init_db(app)

    # Serve the Electron renderer UI for browser mode
    renderer_dir = os.path.join(os.path.dirname(__file__), "electron", "renderer")
    ui_bp = Blueprint("ui", __name__)

    @ui_bp.route("/")
    def index():
        resp = make_response(send_from_directory(renderer_dir, "index.html"))
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
        return resp

    @ui_bp.route("/styles/<path:filename>")
    def renderer_styles(filename):
        resp = make_response(send_from_directory(os.path.join(renderer_dir, "styles"), filename))
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @ui_bp.route("/scripts/<path:filename>")
    def renderer_scripts(filename):
        resp = make_response(send_from_directory(os.path.join(renderer_dir, "scripts"), filename))
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @ui_bp.route("/vendor/<path:filename>")
    def renderer_vendor(filename):
        resp = make_response(send_from_directory(os.path.join(renderer_dir, "vendor"), filename))
        resp.headers["Cache-Control"] = "public, max-age=31536000"  # Cache vendor files for 1 year
        return resp

    app.register_blueprint(ui_bp)

    # Register error handlers
    from werkzeug.exceptions import HTTPException  # pylint: disable=import-outside-toplevel

    @app.errorhandler(HTTPException)
    def handle_http_exception(e):
        """Handle HTTP exceptions with consistent format."""
        return (
            jsonify(
                {
                    "success": False,
                    "error": {"message": e.description, "type": e.name, "code": e.code},
                }
            ),
            e.code,
        )

    @app.errorhandler(Exception)
    def handle_exception(e):
        """Handle all other exceptions."""
        app.logger.error("Unhandled exception: %s", e, exc_info=True)
        return (
            jsonify(
                {
                    "success": False,
                    "error": {"message": "Internal server error", "type": "InternalServerError"},
                }
            ),
            500,
        )

    return app
