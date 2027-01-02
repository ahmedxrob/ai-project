from __future__ import annotations
import asyncio, base64, html, json, os, sqlite3, re, math, random, importlib.util, hashlib, shutil, ipaddress, calendar, contextvars
from contextlib import asynccontextmanager, contextmanager
from html.parser import HTMLParser
import threading
import unicodedata
import time as clock
import secrets, hmac, logging, tempfile, traceback, uuid
from logging.handlers import RotatingFileHandler
from fastapi.responses import RedirectResponse, JSONResponse
from datetime import datetime, date, timedelta, time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from urllib.parse import urlparse
from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

APP_VERSION = '3.12.8'
APP_RELEASE_CHANNEL = 'stable'
SOLAR_ESTIMATOR_MODEL_VERSION = 'south-azimuth-interval-v3'
SOLAR_ESTIMATOR_MIGRATION_NAME = 'solar_open_meteo_interval_end_v3'
DATA = Path(os.getenv('XROB_DATA_DIR', '/config'))
DATA.mkdir(parents=True, exist_ok=True)
DB = DATA / 'xrob_assistant.db'
MIKASA_PHOTO_DIR = DATA / 'mikasa_photos'
MIKASA_PHOTO_DIR.mkdir(parents=True, exist_ok=True)
MIKASA_PHOTO_MAX_BYTES = 10 * 1024 * 1024
WWW = Path(__file__).resolve().parent / 'www'


TOKEN = os.getenv('XROB_TELEGRAM_TOKEN', '').strip()
ALLOWED_CHAT = os.getenv('XROB_TELEGRAM_CHAT_ID', '').strip()
MIKASA_PERSONA_SOURCE = 'bundled file'
MIKASA_GITHUB_RAW_URL = 'https://raw.githubusercontent.com/ahmedxrob/ai-project/main/xrob-assistant/rootfs/mikasa_persona.py'
MIKASA_GITHUB_RAW_HOST = 'raw.githubusercontent.com'
MIKASA_PERSONA_MAX_BYTES = 1024 * 1024
_MIKASA_UPDATE_LOCK = asyncio.Lock()
_MIKASA_COMMAND_LOCK = asyncio.Lock()
_MIKASA_ACTION_VERIFICATION: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar('xrob_mikasa_action_verification', default=None)
_SOLAR_FORECAST_LOCK = asyncio.Lock()
_MIKASA_WEB_SEARCH_CACHE: dict[str, tuple[float, list[dict[str, str]]]] = {}
_MIKASA_WEB_SEARCH_CACHE_TTL = 180
_DATABASE_BACKUP_LOCK = threading.RLock()
_DATABASE_CONNECTION_CONDITION = threading.Condition(threading.Lock())
_DATABASE_ACTIVE_CONNECTIONS = 0
_DATABASE_MAINTENANCE_ACTIVE = False
_DATABASE_MAINTENANCE_OWNER: int | None = None
_MANUAL_BACKUP_LOCK = threading.Lock()
_LAST_MANUAL_BACKUP_AT = 0.0
MANUAL_BACKUP_COOLDOWN_SECONDS = 60
DATABASE_BACKUP_RETENTION = max(3, min(60, int(os.getenv('XROB_BACKUP_RETENTION', '3') or '3')))
AUTO_BACKUPS_ENABLED = os.getenv('XROB_AUTO_BACKUPS', 'true').strip().lower() in ('1','true','yes','on')
_CONFIG_LOGIN_USERNAME = os.getenv('XROB_LOGIN_USERNAME', '').strip()
_CONFIG_LOGIN_PASSWORD = os.getenv('XROB_LOGIN_PASSWORD', '')
_BOOTSTRAP_LOGIN_ITERATIONS = 310_000
_BOOTSTRAP_LOGIN_SALT: bytes | None = None
_BOOTSTRAP_LOGIN_HASH: bytes | None = None
_GENERATED_LOGIN = False
AUTH_CONFIGURATION_ERROR = ''


def _load_or_create_bootstrap_login() -> tuple[str, bytes, bytes]:
    # Load a protected first-run login verifier and create it once when needed.
    # Only a PBKDF2 verifier and salt persist; the plaintext is shown once.
    credential_path = DATA / '.xrob_login_credentials.json'
    if credential_path.is_symlink():
        raise RuntimeError('The XROB bootstrap credential file must not be a symbolic link.')
    if credential_path.is_file():
        try:
            os.chmod(credential_path, 0o600)
            stored = json.loads(credential_path.read_text(encoding='utf-8'))
            username = str(stored.get('username') or '')
            iterations = int(stored.get('iterations') or 0)
            salt = base64.urlsafe_b64decode(str(stored.get('salt') or '').encode('ascii'))
            password_hash = base64.urlsafe_b64decode(str(stored.get('password_hash') or '').encode('ascii'))
            if (not username or len(username) > 80 or not 200_000 <= iterations <= 1_000_000
                    or len(salt) != 16 or len(password_hash) != 32):
                raise ValueError('invalid credential metadata')
            global _BOOTSTRAP_LOGIN_ITERATIONS
            _BOOTSTRAP_LOGIN_ITERATIONS = iterations
            return username, salt, password_hash
        except Exception as exc:
            raise RuntimeError(
                'The saved XROB bootstrap login verifier is unreadable. Set both login_username and '
                'login_password in the add-on configuration to recover access safely.'
            ) from exc

    username = 'admin'
    password = secrets.token_urlsafe(24)
    salt = secrets.token_bytes(16)
    password_hash = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt, _BOOTSTRAP_LOGIN_ITERATIONS)
    payload = {
        'username': username,
        'iterations': _BOOTSTRAP_LOGIN_ITERATIONS,
        'salt': base64.urlsafe_b64encode(salt).decode('ascii'),
        'password_hash': base64.urlsafe_b64encode(password_hash).decode('ascii'),
    }
    temporary = DATA / f'.xrob_login_credentials.{uuid.uuid4().hex}.tmp'
    fd = os.open(str(temporary), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(payload, handle, separators=(',', ':'))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, credential_path)
        try:
            directory_fd = os.open(str(DATA), os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except OSError:
            pass
    finally:
        temporary.unlink(missing_ok=True)
    print(
        '\n' + '=' * 68 + '\n'
        'XROB FIRST-RUN LOGIN CREATED\n'
        f'Username: {username}\nPassword: {password}\n'
        'Save this password now. It is shown only once. You can replace it by '
        'setting both login_username and login_password in the add-on options.\n'
        + '=' * 68,
        flush=True,
    )
    return username, salt, password_hash


if bool(_CONFIG_LOGIN_USERNAME) != bool(_CONFIG_LOGIN_PASSWORD):
    LOGIN_USERNAME = _CONFIG_LOGIN_USERNAME
    LOGIN_PASSWORD = _CONFIG_LOGIN_PASSWORD
    AUTH_CONFIGURATION_ERROR = 'Set both login_username and login_password, or clear both to use the generated first-run login.'
elif _CONFIG_LOGIN_USERNAME and _CONFIG_LOGIN_PASSWORD:
    LOGIN_USERNAME = _CONFIG_LOGIN_USERNAME
    LOGIN_PASSWORD = _CONFIG_LOGIN_PASSWORD
else:
    LOGIN_USERNAME, _BOOTSTRAP_LOGIN_SALT, _BOOTSTRAP_LOGIN_HASH = _load_or_create_bootstrap_login()
    LOGIN_PASSWORD = ''
    _GENERATED_LOGIN = True
AUTH_ENABLED = True
SESSION_COOKIE_NAME = 'xrob_session'
SESSION_MAX_AGE_SECONDS = 12 * 60 * 60
_AUTH_ATTEMPTS: dict[str, list[float]] = {}
_AUTH_ATTEMPT_BUCKET_LIMIT = 2048
_AUTH_SESSION_TOKEN_PATTERN = re.compile(r'^[A-Za-z0-9_-]{40,100}$')
_SYSTEM_NOTIFY_LAST: dict[str, float] = {}
SYSTEM_RUNTIME: dict[str, Any] = {'started_at': None, 'ready': False, 'background_tasks': {}, 'worker_health': {}, 'last_backup_verification': None, 'request_count': 0, 'last_request_at': None}
WORKER_HEARTBEAT_INTERVAL_SECONDS = max(5, min(60, int(os.getenv('XROB_WORKER_HEARTBEAT_SECONDS', '15') or '15')))
WORKER_STALE_AFTER_SECONDS = max(60, min(1800, int(os.getenv('XROB_WORKER_STALE_SECONDS', '180') or '180')))
WORKER_RECOVERY_TIMEOUT_SECONDS = 5
_SESSION_SECRET_LOCK = threading.Lock()
_SESSION_SECRET_CACHE: bytes | None = None
_LOGGER = logging.getLogger('xrob.system')
_LOGGER.setLevel(logging.INFO)
if not _LOGGER.handlers:
    try:
        _handler = RotatingFileHandler(DATA / 'xrob_runtime.log', maxBytes=1_000_000, backupCount=4, encoding='utf-8')
        _handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
        _LOGGER.addHandler(_handler)
    except OSError:
        pass

_MIKASA_ENGINE_REQUIRED_API = (
    'configure', 'MIKASA_PERSONA_ENGINE_VERSION', 'MIKASA_ENGINE_EXPORTS',
    'MIKASA_INTERNAL_PREFIX', 'MIKASA_UNKNOWN_REPLY_PREFIX', 'MIKASA_CAPABILITY_CATALOG',
    'MIKASA_ATTACHMENT_CAPABILITIES',
)

_MIKASA_REQUIRED_API = (
    'PERSONA_VERSION', 'TELEGRAM_PROFILE_DESCRIPTION', 'TELEGRAM_PROFILE_SHORT_DESCRIPTION',
    'start_message', 'unclear_message', 'morning_opening', 'morning_closing', 'playful_message',
    'social_reply', 'normalize_english_command', 'to_english_text', 'command_prefix', 'help_intro', 'help_boundary', 'reminder_task',
    'reminder_routine', 'routine_moved_to_tomorrow', 'routine_already_tomorrow', 'event_countdown_reply', 'event_not_found_reply', 'reminder_bill', 'reminder_bill_early', 'reminder_cook',
    'meal_suggestion', 'meal_checkin', 'meal_confirmed', 'meal_unconfirmed', 'meal_undo_unavailable', 'meal_moved', 'task_created',
    'fallback_reply', 'unsupported_message', 'processing_error', 'task_completed', 'bill_paid', 'today_empty', 'today_open_count',
    'routine_completed', 'app_status_reply', 'agenda_item_line', 'agenda_conversation_line', 'today_agenda_reply',
    'tomorrow_agenda_reply', 'daily_review_reply', 'morning_report', 'ensure_voice', 'command_reply',
    'photo_changed_message', 'photo_liked_reply', 'photo_change_requested_reply', 'photo_unavailable_reply',
    'configure', 'MIKASA_PERSONA_ENGINE_VERSION', 'MIKASA_ENGINE_EXPORTS',
    'MIKASA_INTERNAL_PREFIX', 'MIKASA_UNKNOWN_REPLY_PREFIX', 'MIKASA_CAPABILITY_CATALOG',
    'MIKASA_ATTACHMENT_CAPABILITIES',
)
_MIKASA_BASE_REQUIRED_API = tuple(name for name in _MIKASA_REQUIRED_API if name not in _MIKASA_ENGINE_REQUIRED_API)


def _load_persona_file(path: Path, module_name: str, require_engine: bool = True):
    """Load and validate a persona by absolute file path, not sys.path lookup."""
    path = Path(path).resolve()
    if not path.is_file():
        raise FileNotFoundError(f'Mikasa voice file is missing: {path}')
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f'could not create a Python loader for Mikasa voice file: {path}')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    required_api = _MIKASA_REQUIRED_API if require_engine else _MIKASA_BASE_REQUIRED_API
    missing = [name for name in required_api if not hasattr(module, name)]
    if missing:
        raise ImportError('incomplete Mikasa persona file; missing required functions: ' + ', '.join(missing))
    if require_engine:
        engine_exports = tuple(getattr(module, 'MIKASA_ENGINE_EXPORTS', ()))
        if not engine_exports or any(not isinstance(name, str) or not callable(getattr(module, name, None)) for name in engine_exports):
            raise ImportError('Mikasa persona engine exports are empty or incomplete.')
        engine_version = str(getattr(module, 'MIKASA_PERSONA_ENGINE_VERSION', '')).strip()
        if not re.fullmatch(r'\d+(?:\.\d+){1,3}', engine_version):
            raise ImportError('Mikasa persona engine must declare a numeric version.')
    return module


def _persona_version_order(value: Any) -> tuple[int, int, int, int]:
    """Return a comparable four-part version; unknown legacy labels sort first."""
    match = re.search(r'(?<!\d)(\d+(?:\.\d+){1,3})(?!\d)', str(value or ''))
    if not match:
        return (0, 0, 0, 0)
    parts = tuple(int(part) for part in match.group(1).split('.'))
    return (parts + (0, 0, 0, 0))[:4]


def _merge_legacy_persona_with_engine(persona_path: Path, bundled_path: Path) -> Path:
    """Append the bundled engine to an existing persona-only config file safely.

    This preserves local persona wording/custom functions while moving the old
    separate runtime's functionality into the existing mikasa_persona.py file.
    A timestamped pre-merge backup is written before the atomic replacement.
    """
    persona_path = Path(persona_path).resolve()
    bundled_path = Path(bundled_path).resolve()
    legacy_source = persona_path.read_text(encoding='utf-8')
    marker = '# ── Mikasa command, conversation and learning engine (single-file persona) ──'
    if marker in legacy_source or 'MIKASA_PERSONA_ENGINE_VERSION' in legacy_source:
        raise ImportError('Mikasa persona already contains a partial or complete engine; refusing to append a duplicate.')
    legacy_module = _load_persona_file(persona_path, f'xrob_mikasa_legacy_{os.getpid()}', require_engine=False)
    bundled_source = bundled_path.read_text(encoding='utf-8')
    marker_at = bundled_source.find(marker)
    if marker_at < 0:
        raise ImportError('bundled Mikasa persona does not contain the single-file engine section.')
    bundled_module = _load_persona_file(bundled_path, f'xrob_mikasa_bundle_{os.getpid()}')
    legacy_version = str(getattr(legacy_module, 'PERSONA_VERSION', '0'))
    bundled_version = str(getattr(bundled_module, 'PERSONA_VERSION', '12.3.0'))
    if _persona_version_order(legacy_version) < _persona_version_order(bundled_version):
        version_line = f'PERSONA_VERSION = "{bundled_version}"'
        updated, count = re.subn(r'(?m)^PERSONA_VERSION\s*=\s*([\'"]).*?\1\s*$', version_line, legacy_source, count=1)
        if count:
            legacy_source = updated

    engine_imports = (
        '\n# Imports required by the bundled Mikasa command/conversation engine.\n'
        'import asyncio, hashlib, json, math, random, re, sqlite3, threading, unicodedata\n'
        'from datetime import datetime, date, timedelta, time\n'
        'from pathlib import Path\n'
        'from collections import defaultdict, deque\n'
        'from typing import Any, Callable\n\n'
    )
    merged_source = legacy_source.rstrip() + engine_imports + bundled_source[marker_at:]
    compile(merged_source, str(persona_path), 'exec')
    if len(merged_source.encode('utf-8')) > MIKASA_PERSONA_MAX_BYTES:
        raise ValueError('merged Mikasa persona exceeds the configured update size limit.')

    backup_dir = DATA / 'backups' / 'mikasa_persona'
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    backup = backup_dir / f'mikasa_persona-before-engine-merge-{stamp}.py'
    shutil.copy2(persona_path, backup)
    staged = persona_path.with_name(f'.{persona_path.name}.merge-{os.getpid()}.tmp')
    try:
        staged.write_text(merged_source, encoding='utf-8')
        os.replace(staged, persona_path)
    finally:
        try:
            staged.unlink(missing_ok=True)
        except OSError:
            pass
    return backup


def _load_mikasa_persona_module():
    """Load one self-contained Mikasa source file; config copy wins equal versions."""
    global MIKASA_PERSONA_SOURCE
    app_dir = Path(__file__).resolve().parent
    local_persona = DATA / 'mikasa_persona.py'
    bundled_persona = app_dir / 'mikasa_persona.py'
    if local_persona.is_file() and not local_persona.is_symlink() and bundled_persona.is_file():
        try:
            _load_persona_file(local_persona, f'xrob_mikasa_preflight_{os.getpid()}')
        except Exception:
            try:
                backup = _merge_legacy_persona_with_engine(local_persona, bundled_persona)
                print(f'Merged Mikasa conversation engine into existing persona file; backup saved as {backup.name}.', flush=True)
            except Exception as merge_exc:
                print(f'Could not merge the installed Mikasa persona automatically; bundled persona remains available: {merge_exc}', flush=True)
    candidates = [
        (DATA / 'mikasa_persona.py', 'GitHub/local single file', 2),
        (app_dir / 'mikasa_persona.py', 'bundled single file', 1),
        (app_dir / 'rootfs' / 'mikasa_persona.py', 'bundled single file', 1),
        (Path('/rootfs/mikasa_persona.py'), 'bundled single file', 1),
    ]
    valid = []
    errors = []
    seen = set()
    for path, source, priority in candidates:
        try:
            resolved = path.resolve()
            if resolved in seen or not resolved.is_file() or path.is_symlink():
                continue
            seen.add(resolved)
            module = _load_persona_file(resolved, f'xrob_mikasa_{len(valid)}')
            version = str(getattr(module, 'PERSONA_VERSION', 'unknown'))
            valid.append((_persona_version_order(version), priority, module, source, resolved))
        except Exception as exc:
            errors.append(f'{path}: {exc}')
    if not valid:
        raise FileNotFoundError('No valid Mikasa persona file found. ' + ' | '.join(errors))
    valid.sort(key=lambda entry: (entry[0], entry[1]))
    _version, _priority, module, source, path = valid[-1]
    MIKASA_PERSONA_SOURCE = source
    module.__xrob_source_path__ = str(path)
    print(f'Loaded Mikasa {getattr(module, "PERSONA_VERSION", "unknown")} from {path} ({source})', flush=True)
    return module


mikasa_persona = _load_mikasa_persona_module()


SCHEMA = '''
CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, title TEXT NOT NULL, start_at TEXT NOT NULL, end_at TEXT, category TEXT DEFAULT 'personal', notes TEXT DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS idx_events_start_at ON events(start_at,id);
CREATE TABLE IF NOT EXISTS tasks (id INTEGER PRIMARY KEY, title TEXT NOT NULL, due_date TEXT, due_time TEXT, priority TEXT DEFAULT 'normal', status TEXT DEFAULT 'open', completed_at TEXT, category TEXT DEFAULT 'general', notes TEXT DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS idx_tasks_status_due ON tasks(status,due_date,due_time,id);
CREATE TABLE IF NOT EXISTS weights (id INTEGER PRIMARY KEY, date TEXT NOT NULL, kg REAL NOT NULL, notes TEXT DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS workouts (id INTEGER PRIMARY KEY, date TEXT NOT NULL, name TEXT NOT NULL, duration_min INTEGER DEFAULT 0, notes TEXT DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS workout_plan (id INTEGER PRIMARY KEY, weekday TEXT NOT NULL, name TEXT NOT NULL, notes TEXT DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS exercises (id INTEGER PRIMARY KEY, workout_id INTEGER NOT NULL, name TEXT NOT NULL, sets INTEGER DEFAULT 0, reps TEXT DEFAULT '', weight_kg REAL DEFAULT 0, FOREIGN KEY(workout_id) REFERENCES workouts(id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS treadmill (id INTEGER PRIMARY KEY, date TEXT NOT NULL, duration_min REAL DEFAULT 0, distance_km REAL DEFAULT 0, speed_kmh REAL DEFAULT 0, incline REAL DEFAULT 0, calories_kcal REAL DEFAULT 0, notes TEXT DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS bills (id INTEGER PRIMARY KEY, name TEXT NOT NULL, amount_mad REAL DEFAULT 0, due_date TEXT NOT NULL, recurrence TEXT DEFAULT 'none', reminder_days INTEGER DEFAULT 3, status TEXT DEFAULT 'unpaid', paid_at TEXT, notes TEXT DEFAULT '', recurrence_day INTEGER, series_id INTEGER, show_in_finance INTEGER NOT NULL DEFAULT 1, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS documents (id INTEGER PRIMARY KEY, name TEXT NOT NULL, expiry_date TEXT NOT NULL, reminder_days INTEGER DEFAULT 30, reference TEXT DEFAULT '', notes TEXT DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS routines (id INTEGER PRIMARY KEY, name TEXT NOT NULL, interval_days INTEGER DEFAULT 1, last_done TEXT, next_due TEXT, category TEXT DEFAULT 'personal', notes TEXT DEFAULT '', routine_time TEXT DEFAULT '10:00', routine_late_time TEXT DEFAULT NULL, routine_rollover_after_late INTEGER NOT NULL DEFAULT 0, keep_schedule_on_late INTEGER NOT NULL DEFAULT 0, routine_group TEXT NOT NULL DEFAULT 'personal', ha_notification_message TEXT NOT NULL DEFAULT '', ha_notify_telegram INTEGER NOT NULL DEFAULT 1, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS idx_routines_due_group ON routines(next_due,routine_group,id);
CREATE TABLE IF NOT EXISTS routine_logs (id INTEGER PRIMARY KEY, routine_id INTEGER NOT NULL, completed_at TEXT NOT NULL, source TEXT NOT NULL DEFAULT 'manual', FOREIGN KEY(routine_id) REFERENCES routines(id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS notification_log (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, item_id INTEGER NOT NULL, reminder_date TEXT NOT NULL, UNIQUE(kind,item_id,reminder_date));
CREATE TABLE IF NOT EXISTS app_migrations (name TEXT PRIMARY KEY, applied_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS telegram_state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS auth_devices (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 name TEXT NOT NULL DEFAULT '',
 mac_address TEXT NOT NULL DEFAULT '',
 browser_label TEXT NOT NULL DEFAULT 'Unknown browser',
 user_agent TEXT NOT NULL DEFAULT '',
 first_ip TEXT NOT NULL DEFAULT '',
 last_ip TEXT NOT NULL DEFAULT '',
 first_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 last_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 login_count INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_auth_devices_last_seen ON auth_devices(last_seen_at DESC,id DESC);
CREATE TABLE IF NOT EXISTS auth_device_identifiers (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 device_id INTEGER NOT NULL,
 identifier_hash TEXT NOT NULL UNIQUE,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(device_id) REFERENCES auth_devices(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_auth_device_identifiers_device ON auth_device_identifiers(device_id);
CREATE TABLE IF NOT EXISTS auth_sessions (
 token_hash TEXT PRIMARY KEY,
 credential_fingerprint TEXT NOT NULL,
 device_id INTEGER,
 created_at INTEGER NOT NULL,
 expires_at INTEGER NOT NULL,
 last_seen_at INTEGER NOT NULL,
 FOREIGN KEY (device_id) REFERENCES auth_devices(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_auth_sessions_expiry ON auth_sessions(expires_at);
CREATE INDEX IF NOT EXISTS idx_auth_sessions_device ON auth_sessions(device_id);
CREATE TABLE IF NOT EXISTS telegram_inbox (update_id INTEGER PRIMARY KEY, chat_id TEXT NOT NULL, reply TEXT NOT NULL, sent_at TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS mikasa_response_history (intent TEXT PRIMARY KEY, last_variant INTEGER NOT NULL DEFAULT -1, recent_variants_json TEXT NOT NULL DEFAULT '[]', selections INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS mikasa_learning_log (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 fingerprint TEXT NOT NULL UNIQUE,
 sample_text TEXT NOT NULL,
 normalized_text TEXT NOT NULL,
 occurrences INTEGER NOT NULL DEFAULT 1,
 status TEXT NOT NULL DEFAULT 'new' CHECK(status IN ('new','learned','ignored')),
 teaching_reply TEXT NOT NULL DEFAULT '',
 intent_note TEXT NOT NULL DEFAULT '',
 first_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 last_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_mikasa_learning_status_seen ON mikasa_learning_log(status,last_seen_at DESC);
CREATE TABLE IF NOT EXISTS mikasa_knowledge (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 phrase TEXT NOT NULL,
 normalized_phrase TEXT NOT NULL UNIQUE,
 reply TEXT NOT NULL,
 locale TEXT NOT NULL DEFAULT 'english',
 category TEXT NOT NULL DEFAULT 'custom',
 enabled INTEGER NOT NULL DEFAULT 1,
 notes TEXT NOT NULL DEFAULT '',
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_mikasa_knowledge_enabled ON mikasa_knowledge(enabled,category);
CREATE TABLE IF NOT EXISTS mikasa_conversation_log (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 source TEXT NOT NULL DEFAULT 'telegram',
 user_text TEXT NOT NULL,
 reply_text TEXT NOT NULL,
 intent TEXT NOT NULL DEFAULT '',
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_mikasa_conversation_created ON mikasa_conversation_log(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_mikasa_conversation_source_id ON mikasa_conversation_log(source,id DESC);
CREATE TABLE IF NOT EXISTS mikasa_activity_log (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 source TEXT NOT NULL DEFAULT 'telegram',
 event_type TEXT NOT NULL DEFAULT 'conversation',
 intent TEXT NOT NULL DEFAULT '',
 operation TEXT NOT NULL DEFAULT '',
 outcome TEXT NOT NULL DEFAULT 'processed',
 user_text TEXT NOT NULL DEFAULT '',
 response_text TEXT NOT NULL DEFAULT '',
 error_type TEXT NOT NULL DEFAULT '',
 persona_version TEXT NOT NULL DEFAULT '',
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_mikasa_activity_created ON mikasa_activity_log(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_mikasa_activity_type ON mikasa_activity_log(event_type,created_at DESC);
-- mikasa_translation_cache may exist in databases upgraded from the cloud-AI
-- release. It is intentionally no longer read or written; legacy rows are kept.

CREATE TABLE IF NOT EXISTS recipes (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL, meal_type TEXT NOT NULL DEFAULT 'any', cuisine TEXT DEFAULT '',
 prep_min INTEGER DEFAULT 0, cook_min INTEGER DEFAULT 0, servings REAL DEFAULT 2, difficulty TEXT DEFAULT 'easy',
 ingredients_json TEXT NOT NULL DEFAULT '[]', instructions TEXT DEFAULT '', dietary_tags TEXT DEFAULT '',
 calories_kcal REAL, protein_g REAL, carbs_g REAL, fat_g REAL, source_url TEXT DEFAULT '', notes TEXT DEFAULT '',
 favorite INTEGER DEFAULT 0, rating INTEGER DEFAULT 0, eating_interval_days INTEGER NOT NULL DEFAULT 1, batch_plates INTEGER NOT NULL DEFAULT 7, is_active INTEGER NOT NULL DEFAULT 1,
 meal_source TEXT NOT NULL DEFAULT 'home', plates_ready INTEGER NOT NULL DEFAULT 0, next_routine_date TEXT,
 excluded_weekdays_json TEXT NOT NULL DEFAULT '[]', remind_when_empty INTEGER NOT NULL DEFAULT 0,
 created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_recipes_meal_type ON recipes(meal_type);
CREATE TABLE IF NOT EXISTS meal_plans (
 id INTEGER PRIMARY KEY, plan_date TEXT NOT NULL, meal_type TEXT NOT NULL, recipe_id INTEGER,
 servings REAL NOT NULL DEFAULT 2, notes TEXT DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(plan_date, meal_type), FOREIGN KEY(recipe_id) REFERENCES recipes(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_meal_plans_date ON meal_plans(plan_date);
CREATE TABLE IF NOT EXISTS shopping_items (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL, quantity REAL DEFAULT 1, unit TEXT DEFAULT '',
 category TEXT DEFAULT 'Other', checked INTEGER DEFAULT 0, source TEXT DEFAULT 'manual', created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_shopping_checked ON shopping_items(checked, category, name);
CREATE TABLE IF NOT EXISTS meal_ingredients (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL, photo_data TEXT NOT NULL DEFAULT '',
 calories_kcal REAL, calories_basis TEXT NOT NULL DEFAULT '100g',
 quantity_left REAL NOT NULL DEFAULT 0, quantity_unit TEXT NOT NULL DEFAULT 'g',
 notes TEXT NOT NULL DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_meal_ingredients_name ON meal_ingredients(name COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS meal_batches (
 id INTEGER PRIMARY KEY, recipe_id INTEGER NOT NULL, start_date TEXT NOT NULL, plates_total INTEGER NOT NULL, plates_scheduled INTEGER NOT NULL DEFAULT 0,
 eating_interval_days INTEGER NOT NULL DEFAULT 1, last_scheduled_date TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(recipe_id) REFERENCES recipes(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_meal_batches_active ON meal_batches(recipe_id, plates_scheduled, plates_total);
CREATE TABLE IF NOT EXISTS daily_meals (
 id INTEGER PRIMARY KEY, plan_date TEXT NOT NULL UNIQUE, recipe_id INTEGER NOT NULL, batch_id INTEGER, status TEXT NOT NULL DEFAULT 'pending', assignment_source TEXT NOT NULL DEFAULT 'automatic',
 notified_date TEXT, suggestion_notified_date TEXT, checkin_notified_date TEXT, confirmed_at TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(recipe_id) REFERENCES recipes(id) ON DELETE RESTRICT, FOREIGN KEY(batch_id) REFERENCES meal_batches(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_daily_meals_date ON daily_meals(plan_date, status);
CREATE TABLE IF NOT EXISTS meal_cook_reminders (id INTEGER PRIMARY KEY, recipe_id INTEGER NOT NULL, due_date TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open', created_at TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(recipe_id,due_date), FOREIGN KEY(recipe_id) REFERENCES recipes(id) ON DELETE CASCADE);
CREATE INDEX IF NOT EXISTS idx_meal_cook_reminders_date ON meal_cook_reminders(due_date,status);
CREATE TABLE IF NOT EXISTS meal_schedule_skips (plan_date TEXT PRIMARY KEY, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS idx_meal_schedule_skips_date ON meal_schedule_skips(plan_date);
CREATE TRIGGER IF NOT EXISTS weights_no_duplicate_date_insert BEFORE INSERT ON weights WHEN EXISTS (SELECT 1 FROM weights WHERE date=NEW.date) BEGIN SELECT RAISE(ABORT, 'weight date already exists'); END;
CREATE TRIGGER IF NOT EXISTS weights_no_duplicate_date_update BEFORE UPDATE OF date ON weights WHEN EXISTS (SELECT 1 FROM weights WHERE date=NEW.date AND id!=NEW.id) BEGIN SELECT RAISE(ABORT, 'weight date already exists'); END;
CREATE TABLE IF NOT EXISTS mikasa_memory (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 category TEXT NOT NULL DEFAULT 'context',
 content TEXT NOT NULL,
 normalized_content TEXT NOT NULL UNIQUE,
 source TEXT NOT NULL DEFAULT 'user',
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_mikasa_memory_category ON mikasa_memory(category,updated_at DESC,id DESC);
CREATE TABLE IF NOT EXISTS mikasa_progress_events (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 event_key TEXT NOT NULL UNIQUE,
 event_type TEXT NOT NULL,
 title TEXT NOT NULL,
 details_json TEXT NOT NULL DEFAULT '{}',
 event_date TEXT NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 acknowledged_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_mikasa_progress_pending ON mikasa_progress_events(acknowledged_at,event_date DESC,id DESC);
CREATE TABLE IF NOT EXISTS routine_ha_action_log (
 action_key TEXT PRIMARY KEY,
 routine_id INTEGER NOT NULL,
 timing TEXT NOT NULL,
 run_date TEXT NOT NULL,
 entity_id TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'pending',
 response TEXT NOT NULL DEFAULT '',
 notification_sent INTEGER NOT NULL DEFAULT 0,
 notification_message TEXT NOT NULL DEFAULT '',
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(routine_id) REFERENCES routines(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_routine_ha_action_log_routine ON routine_ha_action_log(routine_id,created_at DESC);
CREATE TABLE IF NOT EXISTS finance_accounts (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 name TEXT NOT NULL,
 account_type TEXT NOT NULL DEFAULT 'cash',
 currency TEXT NOT NULL DEFAULT 'MAD',
 opening_balance REAL NOT NULL DEFAULT 0,
 notes TEXT NOT NULL DEFAULT '',
 archived INTEGER NOT NULL DEFAULT 0,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS finance_transactions (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 account_id INTEGER NOT NULL,
 to_account_id INTEGER,
 transaction_type TEXT NOT NULL CHECK(transaction_type IN ('income','expense','transfer')),
 amount_mad REAL NOT NULL CHECK(amount_mad > 0),
 category TEXT NOT NULL DEFAULT 'Other',
 description TEXT NOT NULL,
 transaction_date TEXT NOT NULL,
 transaction_time TEXT NOT NULL DEFAULT '',
 telegram_notify_enabled INTEGER NOT NULL DEFAULT 0,
 telegram_notification_message TEXT NOT NULL DEFAULT '',
 telegram_notified_at TEXT,
 notes TEXT NOT NULL DEFAULT '',
 related_bill_id INTEGER,
 recurring_template_id INTEGER,
 recurring_occurrence_date TEXT,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(account_id) REFERENCES finance_accounts(id) ON DELETE RESTRICT,
 FOREIGN KEY(to_account_id) REFERENCES finance_accounts(id) ON DELETE RESTRICT
);
CREATE INDEX IF NOT EXISTS idx_finance_transactions_date ON finance_transactions(transaction_date DESC,id DESC);
CREATE INDEX IF NOT EXISTS idx_finance_transactions_account ON finance_transactions(account_id,transaction_date DESC);
CREATE INDEX IF NOT EXISTS idx_finance_transactions_recent_identity ON finance_transactions(account_id,transaction_date,transaction_type,amount_mad,created_at DESC);
CREATE INDEX IF NOT EXISTS idx_finance_transactions_type_date ON finance_transactions(transaction_type,transaction_date DESC,id DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_finance_transactions_bill ON finance_transactions(related_bill_id) WHERE related_bill_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS finance_recurring_transactions (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 name TEXT NOT NULL,
 transaction_type TEXT NOT NULL CHECK(transaction_type IN ('income','expense','transfer')),
 amount_mad REAL NOT NULL CHECK(amount_mad > 0),
 account_id INTEGER NOT NULL,
 to_account_id INTEGER,
 category TEXT NOT NULL DEFAULT 'Other',
 description TEXT NOT NULL,
 recurrence TEXT NOT NULL DEFAULT 'weekly' CHECK(recurrence IN ('weekly','biweekly','monthly','quarterly','yearly')),
 start_date TEXT NOT NULL,
 next_run_date TEXT NOT NULL,
 run_time TEXT NOT NULL DEFAULT '09:00',
 notify_telegram INTEGER NOT NULL DEFAULT 1,
 notification_message TEXT NOT NULL DEFAULT '',
 anchor_day INTEGER NOT NULL DEFAULT 1,
 end_date TEXT,
 notes TEXT NOT NULL DEFAULT '',
 is_active INTEGER NOT NULL DEFAULT 1,
 last_run_date TEXT,
 last_error TEXT NOT NULL DEFAULT '',
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(account_id) REFERENCES finance_accounts(id) ON DELETE RESTRICT,
 FOREIGN KEY(to_account_id) REFERENCES finance_accounts(id) ON DELETE RESTRICT
);
CREATE INDEX IF NOT EXISTS idx_finance_recurring_due ON finance_recurring_transactions(is_active,next_run_date,id);
CREATE TABLE IF NOT EXISTS system_events (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 severity TEXT NOT NULL DEFAULT 'info',
 component TEXT NOT NULL DEFAULT 'application',
 message TEXT NOT NULL,
 details TEXT NOT NULL DEFAULT '',
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_system_events_created ON system_events(created_at DESC,id DESC);
CREATE TABLE IF NOT EXISTS ha_energy_samples (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 sampled_at TEXT NOT NULL UNIQUE,
 pv_power_w REAL,
 load_power_w REAL,
 grid_power_w REAL,
 grid_import_polarity TEXT NOT NULL DEFAULT 'negative',
 battery_soc_pct REAL,
 battery_soc_reference_pct REAL,
 battery_soc_reference_entity TEXT NOT NULL DEFAULT '',
 battery_voltage_v REAL,
 battery_current_a REAL,
 battery_power_w REAL,
 battery_signed_current_a REAL,
 battery_voltage_soc_pct REAL,
 battery_ah_delta REAL,
 battery_soc_delta_ah REAL,
 battery_model_version TEXT NOT NULL DEFAULT '',
 battery_config_hash TEXT NOT NULL DEFAULT '',
 battery_direction TEXT NOT NULL DEFAULT '',
 battery_quality TEXT NOT NULL DEFAULT '',
 pv_delta_kwh REAL NOT NULL DEFAULT 0,
 load_delta_kwh REAL NOT NULL DEFAULT 0,
 grid_import_delta_kwh REAL NOT NULL DEFAULT 0,
 grid_export_delta_kwh REAL NOT NULL DEFAULT 0,
 pv_valid INTEGER NOT NULL DEFAULT 0,
 load_valid INTEGER NOT NULL DEFAULT 0,
 grid_valid INTEGER NOT NULL DEFAULT 0,
 pv_sensor_id TEXT NOT NULL DEFAULT '',
 load_sensor_id TEXT NOT NULL DEFAULT '',
 grid_sensor_id TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_ha_energy_samples_time ON ha_energy_samples(sampled_at DESC);
CREATE TABLE IF NOT EXISTS ha_solar_forecasts (
 target_hour TEXT PRIMARY KEY, fetched_at TEXT NOT NULL,
 cloud_cover_pct REAL, irradiance_wm2 REAL, temperature_c REAL,
 base_kwh REAL NOT NULL DEFAULT 0, correction_factor REAL NOT NULL DEFAULT 1,
 predicted_kwh REAL NOT NULL DEFAULT 0, actual_kwh REAL,
 actual_sample_count INTEGER NOT NULL DEFAULT 0, learned_at TEXT,
 model_version TEXT NOT NULL DEFAULT 'south-azimuth-interval-v3'
);
CREATE INDEX IF NOT EXISTS idx_ha_solar_forecasts_fetched ON ha_solar_forecasts(fetched_at DESC);
CREATE TABLE IF NOT EXISTS ha_solar_learning (
 cloud_band TEXT PRIMARY KEY, correction_factor REAL NOT NULL DEFAULT 1,
 sample_count INTEGER NOT NULL DEFAULT 0, mae_percent REAL NOT NULL DEFAULT 0,
 updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ha_solar_estimator_state (
 id INTEGER PRIMARY KEY CHECK(id=1), reset_at TEXT NOT NULL,
 model_version TEXT NOT NULL DEFAULT 'south-azimuth-interval-v3'
);
CREATE TABLE IF NOT EXISTS ha_battery_estimator_state (
 id INTEGER PRIMARY KEY CHECK(id=1),
 model_version TEXT NOT NULL DEFAULT 'hybrid-coulomb-learning-v1',
 nominal_capacity_ah REAL NOT NULL DEFAULT 250,
 learned_capacity_ah REAL NOT NULL DEFAULT 250,
 capacity_confidence_pct REAL NOT NULL DEFAULT 0,
 current_soc_pct REAL,
 confidence_pct REAL NOT NULL DEFAULT 0,
 status TEXT NOT NULL DEFAULT 'collecting_baseline',
 updated_at TEXT,
 last_sampled_at TEXT,
 last_learning_date TEXT,
 last_direction TEXT NOT NULL DEFAULT 'unknown',
 cycle_start_soc_pct REAL,
 cycle_start_at TEXT,
 cycle_discharge_ah REAL NOT NULL DEFAULT 0,
 cycle_reference_capacity_ah REAL NOT NULL DEFAULT 0,
 calibration_count INTEGER NOT NULL DEFAULT 0,
 total_samples INTEGER NOT NULL DEFAULT 0,
 current_valid_samples INTEGER NOT NULL DEFAULT 0,
 full_cycles_equivalent REAL NOT NULL DEFAULT 0,
 last_calibration_at TEXT,
 last_full_charge_at TEXT,
 soc_anchor_quality TEXT NOT NULL DEFAULT 'unknown',
 battery_config_hash TEXT NOT NULL DEFAULT '',
 notes TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS ha_battery_estimator_daily (
 day TEXT PRIMARY KEY,
 start_soc_pct REAL,
 end_soc_pct REAL,
 min_soc_pct REAL,
 max_soc_pct REAL,
 sample_count INTEGER NOT NULL DEFAULT 0,
 current_valid_samples INTEGER NOT NULL DEFAULT 0,
 discharge_ah REAL NOT NULL DEFAULT 0,
 charge_ah REAL NOT NULL DEFAULT 0,
 discharge_kwh REAL NOT NULL DEFAULT 0,
 charge_kwh REAL NOT NULL DEFAULT 0,
 voltage_observations INTEGER NOT NULL DEFAULT 0,
 confidence_pct REAL,
 learned_capacity_ah REAL,
 model_version TEXT NOT NULL DEFAULT '',
 updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ha_battery_daily_day ON ha_battery_estimator_daily(day DESC);
CREATE TABLE IF NOT EXISTS ha_battery_capacity_cycles (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 cycle_start_at TEXT NOT NULL,
 cycle_end_at TEXT NOT NULL,
 nominal_capacity_ah REAL NOT NULL,
 reference_capacity_ah REAL NOT NULL DEFAULT 250,
 measured_capacity_ah REAL NOT NULL,
 raw_net_discharge_ah REAL NOT NULL,
 adjusted_net_discharge_ah REAL NOT NULL,
 reserve_soc_pct REAL NOT NULL,
 accepted INTEGER NOT NULL DEFAULT 0,
 variance_pct REAL,
 config_hash TEXT NOT NULL DEFAULT '',
 notes TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_ha_battery_capacity_cycles_end ON ha_battery_capacity_cycles(cycle_end_at DESC);
CREATE TABLE IF NOT EXISTS ha_tag_scans (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 tag_id TEXT NOT NULL,
 tag_name TEXT NOT NULL DEFAULT '',
 device_id TEXT NOT NULL DEFAULT '',
 scanned_at TEXT NOT NULL,
 routine_id INTEGER,
 result TEXT NOT NULL DEFAULT 'unassigned'
);
CREATE INDEX IF NOT EXISTS idx_ha_tag_scans_time ON ha_tag_scans(scanned_at DESC,id DESC);
'''

SQLITE_BUSY_TIMEOUT_MS = 30000


@contextmanager
def _database_maintenance():
    """Pause new DB connections and wait for existing ones before file replacement."""
    global _DATABASE_MAINTENANCE_ACTIVE, _DATABASE_MAINTENANCE_OWNER
    owner = threading.get_ident()
    with _DATABASE_CONNECTION_CONDITION:
        while _DATABASE_MAINTENANCE_ACTIVE:
            _DATABASE_CONNECTION_CONDITION.wait()
        _DATABASE_MAINTENANCE_ACTIVE = True
        _DATABASE_MAINTENANCE_OWNER = owner
        while _DATABASE_ACTIVE_CONNECTIONS:
            _DATABASE_CONNECTION_CONDITION.wait()
    try:
        yield
    finally:
        with _DATABASE_CONNECTION_CONDITION:
            _DATABASE_MAINTENANCE_OWNER = None
            _DATABASE_MAINTENANCE_ACTIVE = False
            _DATABASE_CONNECTION_CONDITION.notify_all()


@contextmanager
def connect():
    """Open a short-lived SQLite connection with safe restore coordination.

    Ordinary requests may use independent SQLite connections concurrently. A
    restore temporarily blocks new connections and waits for current ones to
    finish, preventing writes to an orphaned database inode or stale WAL file.
    """
    global _DATABASE_ACTIVE_CONNECTIONS
    owner = threading.get_ident()
    with _DATABASE_CONNECTION_CONDITION:
        while _DATABASE_MAINTENANCE_ACTIVE and _DATABASE_MAINTENANCE_OWNER != owner:
            _DATABASE_CONNECTION_CONDITION.wait()
        _DATABASE_ACTIVE_CONNECTIONS += 1
    c = None
    try:
        c = sqlite3.connect(DB, timeout=SQLITE_BUSY_TIMEOUT_MS / 1000)
        c.row_factory = sqlite3.Row
        c.execute('PRAGMA foreign_keys=ON')
        c.execute(f'PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_MS}')
        c.execute('PRAGMA synchronous=NORMAL')
        c.execute('PRAGMA temp_store=MEMORY')
        c.execute('PRAGMA cache_size=-8000')
        c.execute('PRAGMA mmap_size=67108864')
        try:
            yield c
            c.commit()
        except Exception:
            try:
                if c.in_transaction:
                    c.rollback()
            except sqlite3.Error:
                _LOGGER.warning('SQLite rollback failed while handling a database error.')
            raise
    finally:
        if c is not None:
            c.close()
        with _DATABASE_CONNECTION_CONDITION:
            _DATABASE_ACTIVE_CONNECTIONS -= 1
            if _DATABASE_ACTIVE_CONNECTIONS <= 0:
                _DATABASE_ACTIVE_CONNECTIONS = 0
                _DATABASE_CONNECTION_CONDITION.notify_all()

def _migrate_legacy_bill_series(c: sqlite3.Connection) -> None:
    """Give each bill an identity and safely connect obvious legacy recurrence rows.

    Before 0.4.16, each paid recurrence generated a new independent bill row.
    The old rows did not store their relationship. We reconnect only unambiguous
    adjacent occurrences whose name, amount, recurrence, anchor day and notes
    match exactly, and where the earlier occurrence is already paid.
    """
    marker = c.execute("SELECT 1 FROM app_migrations WHERE name='bill_series_identity_v1'").fetchone()
    if marker:
        # Rows created by a previous version or imported manually may still have
        # a NULL series id. Keep them individually addressable rather than merging.
        c.execute('UPDATE bills SET series_id=id WHERE series_id IS NULL')
        return

    records = [dict(row) for row in c.execute('SELECT * FROM bills ORDER BY due_date,id').fetchall()]
    for bill in records:
        if bill.get('series_id') is None:
            bill['series_id'] = int(bill['id'])
            c.execute('UPDATE bills SET series_id=? WHERE id=?', (int(bill['id']), int(bill['id'])))

    grouped: dict[tuple, list[dict]] = {}
    for bill in records:
        recurrence = (bill.get('recurrence') or 'none').lower()
        if recurrence not in ('monthly', 'quarterly', 'yearly'):
            continue
        try:
            due = date.fromisoformat(str(bill['due_date']))
            anchor = int(bill.get('recurrence_day') or due.day)
            amount = round(float(bill.get('amount_mad') or 0), 2)
        except (TypeError, ValueError):
            continue
        signature = (
            str(bill.get('name') or '').strip().casefold(), amount, recurrence,
            anchor, str(bill.get('notes') or '').strip(),
        )
        grouped.setdefault(signature, []).append(bill)

    for signature_rows in grouped.values():
        signature_rows.sort(key=lambda item: (item['due_date'], int(item['id'])))
        for index, current in enumerate(signature_rows):
            if current.get('status') != 'paid':
                continue
            try:
                due = date.fromisoformat(str(current['due_date']))
                recurrence = (current.get('recurrence') or 'none').lower()
                anchor = int(current.get('recurrence_day') or due.day)
                expected = next_recurrence_date(due, recurrence, anchor)
                paid_at = current.get('paid_at')
                try:
                    paid_day = datetime.fromisoformat(str(paid_at)).date() if paid_at else due
                except (TypeError, ValueError):
                    paid_day = due
                # Legacy payment handling skipped cycles that had already passed
                # when the user paid late. Reproduce that exact next-due rule.
                while expected and expected <= paid_day:
                    expected = next_recurrence_date(expected, recurrence, anchor)
            except (TypeError, ValueError):
                continue
            if expected is None:
                continue
            candidates = [candidate for candidate in signature_rows[index + 1:]
                          if candidate['due_date'] == expected.isoformat()
                          and int(candidate.get('series_id') or candidate['id']) == int(candidate['id'])]
            # Multiple matches are ambiguous, so leave them as separate bills.
            if len(candidates) != 1:
                continue
            candidate = candidates[0]
            root_id = int(current.get('series_id') or current['id'])
            c.execute('UPDATE bills SET series_id=? WHERE id=?', (root_id, int(candidate['id'])))
            candidate['series_id'] = root_id

    c.execute("INSERT INTO app_migrations(name) VALUES('bill_series_identity_v1')")



def _database_backup_files() -> list[Path]:
    """Return readable regular backup files, tolerating cleanup races."""
    backup_dir = DB.parent / 'backups'
    if not backup_dir.is_dir():
        return []
    files: list[tuple[float, Path]] = []
    for path in backup_dir.glob('xrob_assistant-*.db'):
        try:
            if path.is_symlink() or not path.is_file():
                continue
            files.append((path.stat().st_mtime, path))
        except OSError:
            # Retention/cleanup can remove a file between glob and stat.
            continue
    return [path for _modified, path in sorted(files, key=lambda item: (item[0], item[1].name), reverse=True)]


def _create_database_backup(*, force: bool = False) -> Path | None:
    """Create and restore-test a consistent SQLite snapshot.

    The process-local lock serializes scheduled/manual backups. A temporary
    destination is never exposed as a completed backup; it is atomically
    renamed only after SQLite has finished and its quick integrity check passes.
    """
    if not DB.is_file() or DB.is_symlink() or DB.stat().st_size <= 0:
        return None
    backup_dir = DB.parent / 'backups'
    backup_dir.mkdir(parents=True, exist_ok=True)
    with _DATABASE_BACKUP_LOCK:
        existing = _database_backup_files()
        today_key = datetime.now().astimezone().strftime('%Y%m%d')
        todays = next((item for item in existing if item.name.startswith(f'xrob_assistant-{today_key}-')), None)
        if todays and not force:
            # Refresh today's snapshot when the live DB or WAL has changed.
            try:
                database_mtime = DB.stat().st_mtime
                wal_path = Path(str(DB) + '-wal')
                if wal_path.is_file():
                    database_mtime = max(database_mtime, wal_path.stat().st_mtime)
                if todays.stat().st_mtime >= database_mtime:
                    try:
                        _verify_database_backup(todays)
                        return todays
                    except Exception as verify_error:
                        _record_system_event(
                            'error', 'backup',
                            f'Existing snapshot failed restore verification: {todays.name}',
                            str(verify_error),
                        )
                        _LOGGER.warning(
                            'Existing snapshot %s failed restore verification; creating a replacement.',
                            todays.name,
                        )
            except OSError:
                pass

        stamp = datetime.now().astimezone().strftime('%Y%m%d-%H%M%S-%f')
        target = backup_dir / f'xrob_assistant-{stamp}.db'
        temporary = backup_dir / f'.{target.name}.tmp'
        source: sqlite3.Connection | None = None
        destination: sqlite3.Connection | None = None
        promoted = False
        try:
            source = sqlite3.connect(str(DB), timeout=30)
            source.execute('PRAGMA busy_timeout=30000')
            destination = sqlite3.connect(str(temporary), timeout=30)
            destination.execute('PRAGMA busy_timeout=30000')
            source.backup(destination, pages=256, sleep=0.05)
            check = destination.execute('PRAGMA quick_check').fetchone()
            if not check or str(check[0]).lower() != 'ok':
                raise RuntimeError('The database backup did not pass SQLite quick_check.')
            destination.commit()
            destination.close()
            destination = None
            source.close()
            source = None
            os.replace(temporary, target)
            promoted = True

            try:
                verification = _verify_database_backup(target)
            except Exception as exc:
                # Never leave an unverified snapshot at the head of the restore list.
                target.unlink(missing_ok=True)
                promoted = False
                try:
                    _record_system_event('error', 'backup', 'Backup restore verification failed.', str(exc))
                except Exception:
                    _LOGGER.exception('Could not record backup verification failure')
                _LOGGER.exception('Backup restore verification failed for %s', target)
                raise
            try:
                _record_system_event(
                    'info', 'backup', f'Backup created and restore-tested: {target.name}',
                    json.dumps(verification),
                )
            except Exception:
                # A logging failure must not invalidate an already verified backup.
                _LOGGER.exception('Could not record successful backup event for %s', target.name)

            # Retention runs only after a verified new backup is in place.
            try:
                for stale in _database_backup_files()[DATABASE_BACKUP_RETENTION:]:
                    try:
                        stale.unlink(missing_ok=True)
                    except OSError as exc:
                        _LOGGER.warning('Could not prune old backup %s (%s)', stale.name, type(exc).__name__)
            except OSError as exc:
                _LOGGER.warning('Database backup retention scan failed (%s)', type(exc).__name__)
            return target
        finally:
            if destination is not None:
                try:
                    destination.close()
                except sqlite3.Error:
                    _LOGGER.warning('Could not close temporary backup database cleanly')
            if source is not None:
                try:
                    source.close()
                except sqlite3.Error:
                    _LOGGER.warning('Could not close source database after backup')
            # Remove abandoned temp files on every failure path. If a target was
            # promoted but failed verification it was already removed above.
            try:
                temporary.unlink(missing_ok=True)
            except OSError as exc:
                _LOGGER.warning('Could not remove incomplete backup temporary file (%s)', type(exc).__name__)


def _latest_database_backup() -> Path | None:
    files = _database_backup_files()
    return files[0] if files else None


def _verify_database_backup(backup_path: Path) -> dict[str, Any]:
    """Perform a non-destructive restore drill into a temporary SQLite file."""
    backup_path = Path(backup_path).resolve()
    if not backup_path.is_file() or backup_path.stat().st_size <= 0:
        raise RuntimeError('Backup file is missing or empty.')
    required_tables = {'tasks', 'events', 'telegram_state', 'finance_accounts'}
    with tempfile.TemporaryDirectory(prefix='.xrob-restore-test-', dir=str(backup_path.parent)) as temp_dir:
        restored_path = Path(temp_dir) / 'restored.db'
        source: sqlite3.Connection | None = None
        restored: sqlite3.Connection | None = None
        try:
            source = sqlite3.connect(str(backup_path), timeout=30)
            source.execute('PRAGMA busy_timeout=30000')
            restored = sqlite3.connect(str(restored_path), timeout=30)
            restored.execute('PRAGMA busy_timeout=30000')
            source.backup(restored, pages=256, sleep=0.05)
            integrity = restored.execute('PRAGMA quick_check').fetchone()
            if not integrity or str(integrity[0]).lower() != 'ok':
                raise RuntimeError('Restored database failed SQLite quick_check.')
            tables = {str(row[0]) for row in restored.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            missing = sorted(required_tables - tables)
            if missing:
                raise RuntimeError('Restored database is missing required tables: ' + ', '.join(missing))
            table_count = len(tables)
            core_table_counts = {
                table: int(restored.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
                for table in sorted(required_tables)
            }
        finally:
            if restored is not None:
                restored.close()
            if source is not None:
                source.close()
    result = {'restorable': True, 'integrity': 'ok', 'tables_verified': table_count, 'core_table_counts': core_table_counts, 'checked_at': datetime.now().astimezone().isoformat(timespec='seconds')}
    SYSTEM_RUNTIME['last_backup_verification'] = result
    return result


def _redact_sensitive_text(value: Any) -> str:
    text = str(value or '')
    for secret in (TOKEN, ALLOWED_CHAT, LOGIN_PASSWORD):
        if secret:
            text = text.replace(secret, '[REDACTED]')
    return text


def _record_system_event(severity: str, component: str, message: str, details: str = '') -> None:
    """Persist a bounded, private operational event without interrupting app work."""
    try:
        safe_message = _redact_sensitive_text(message)[:500]
        safe_details = _redact_sensitive_text(details)[:6000]
        with connect() as c:
            c.execute('INSERT INTO system_events(severity,component,message,details) VALUES(?,?,?,?)',
                      (str(severity or 'info')[:16], str(component or 'application')[:48], safe_message, safe_details))
            c.execute("DELETE FROM system_events WHERE id NOT IN (SELECT id FROM system_events ORDER BY id DESC LIMIT 200)")
    except Exception:
        try:
            _LOGGER.exception('Could not persist system event: %s', str(message)[:160])
        except Exception:
            pass


def _session_secret() -> bytes:
    """Load or atomically create the per-install key used for auth metadata."""
    global _SESSION_SECRET_CACHE
    if _SESSION_SECRET_CACHE is not None:
        return _SESSION_SECRET_CACHE
    with _SESSION_SECRET_LOCK:
        if _SESSION_SECRET_CACHE is not None:
            return _SESSION_SECRET_CACHE
        secret_path = DATA / '.xrob_session_secret'
        try:
            if not secret_path.exists():
                fd = os.open(str(secret_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, 'wb') as handle:
                    handle.write(secrets.token_bytes(48))
                    handle.flush()
                    os.fsync(handle.fileno())
        except FileExistsError:
            # Another process may have won the first-create race. Read below.
            pass
        try:
            os.chmod(secret_path, 0o600)
        except OSError:
            pass
        secret = secret_path.read_bytes()
        if len(secret) < 32:
            # Recover safely from an interrupted first write. Replacing this
            # installation key invalidates old sessions but never user data.
            replacement = secrets.token_bytes(48)
            temporary = DATA / f'.xrob_session_secret.{uuid.uuid4().hex}.tmp'
            fd = os.open(str(temporary), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'wb') as handle:
                handle.write(replacement)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, secret_path)
            secret = replacement
        _SESSION_SECRET_CACHE = secret
        return secret


def _credential_fingerprint() -> str:
    # A non-reversible fingerprint lets credential changes revoke every saved session.
    credential_material = _BOOTSTRAP_LOGIN_HASH.hex() if _GENERATED_LOGIN and _BOOTSTRAP_LOGIN_HASH else LOGIN_PASSWORD
    return hmac.new(_session_secret(), (LOGIN_USERNAME + ':' + credential_material).encode('utf-8'), hashlib.sha256).hexdigest()


def _issue_auth_session(device_id: int | None = None, now: int | None = None) -> str:
    # Persist only the hash of a random opaque token, never the browser's bearer token.
    issued = int(now if now is not None else clock.time())
    token = secrets.token_urlsafe(48)
    token_hash = hashlib.sha256(token.encode('ascii')).hexdigest()
    fingerprint = _credential_fingerprint()
    with connect() as c:
        c.execute('DELETE FROM auth_sessions WHERE expires_at<=? OR credential_fingerprint<>?', (issued, fingerprint))
        c.execute(
            'INSERT INTO auth_sessions(token_hash,credential_fingerprint,device_id,created_at,expires_at,last_seen_at) VALUES(?,?,?,?,?,?)',
            (token_hash, fingerprint, int(device_id) if device_id is not None else None,
             issued, issued + SESSION_MAX_AGE_SECONDS, issued),
        )
    return token


def _validate_auth_session(token: str | None, now: int | None = None) -> bool:
    # This server-side lookup makes logout revocable across tabs and browser copies.
    if not AUTH_ENABLED:
        return True
    if not token or not _AUTH_SESSION_TOKEN_PATTERN.fullmatch(str(token)):
        return False
    current = int(now if now is not None else clock.time())
    token_hash = hashlib.sha256(str(token).encode('ascii')).hexdigest()
    fingerprint = _credential_fingerprint()
    try:
        with connect() as c:
            row = c.execute(
                'SELECT credential_fingerprint,expires_at,last_seen_at FROM auth_sessions WHERE token_hash=?',
                (token_hash,),
            ).fetchone()
            if row is None:
                return False
            stored_fingerprint = str(row['credential_fingerprint'] or '')
            expires_at = int(row['expires_at'] or 0)
            if expires_at <= current or not hmac.compare_digest(stored_fingerprint, fingerprint):
                c.execute('DELETE FROM auth_sessions WHERE token_hash=?', (token_hash,))
                return False
            # Avoid writing on every request while still keeping a useful last-seen time.
            if current - int(row['last_seen_at'] or 0) >= 300:
                c.execute('UPDATE auth_sessions SET last_seen_at=? WHERE token_hash=?', (current, token_hash))
        return True
    except (sqlite3.Error, OSError, ValueError, TypeError):
        _LOGGER.exception('Session validation failed; denying access safely')
        return False


def _revoke_auth_session(token: str | None) -> bool:
    if not token or not _AUTH_SESSION_TOKEN_PATTERN.fullmatch(str(token)):
        return False
    token_hash = hashlib.sha256(str(token).encode('ascii')).hexdigest()
    try:
        with connect() as c:
            cursor = c.execute('DELETE FROM auth_sessions WHERE token_hash=?', (token_hash,))
        return cursor.rowcount > 0
    except sqlite3.Error:
        _LOGGER.exception('Could not revoke browser session')
        return False


_DEVICE_COOKIE_NAME = 'xrob_device_id'


def _browser_device_label(user_agent: str, platform_hint: str = '') -> str:
    """Return a friendly device/browser label without trying to fingerprint hardware."""
    ua = str(user_agent or '').casefold()
    platform = str(platform_hint or '').casefold()
    if 'edg/' in ua:
        browser = 'Edge'
    elif 'opr/' in ua or 'opera' in ua:
        browser = 'Opera'
    elif 'firefox/' in ua:
        browser = 'Firefox'
    elif 'chrome/' in ua or 'crios/' in ua:
        browser = 'Chrome'
    elif 'safari/' in ua:
        browser = 'Safari'
    else:
        browser = 'Web browser'
    if 'iphone' in ua or 'iphone' in platform:
        device = 'iPhone'
    elif 'ipad' in ua or 'ipad' in platform:
        device = 'iPad'
    elif 'android' in ua or 'android' in platform:
        device = 'Android device'
    elif 'windows' in ua or 'win' in platform:
        device = 'Windows PC'
    elif 'mac os' in ua or 'mac' in platform:
        device = 'Mac'
    elif 'linux' in ua or 'linux' in platform:
        device = 'Linux device'
    else:
        device = 'Device'
    return f'{browser} on {device}'


def _lookup_lan_mac_address(client_ip: str) -> str:
    """Best-effort IPv4 neighbor lookup; never trusts client-supplied MAC headers.

    Browsers cannot read their own MAC address. XROB can sometimes observe it in
    the server's ARP cache when the client connects directly from the same LAN.
    Reverse proxies, IPv6, private-address randomization and container networking
    often make it unavailable, so an unavailable MAC is a normal result.
    """
    try:
        address = ipaddress.ip_address(str(client_ip or '').strip())
        # Restrict to common home-LAN ranges. Do not mistake the HA add-on's
        # 172.16/12 bridge/ingress network for an end-user device.
        if address.version != 4 or not (
            address in ipaddress.ip_network('192.168.0.0/16')
            or address in ipaddress.ip_network('10.0.0.0/8')
        ):
            return ''
        target = str(address)
        with open('/proc/net/arp', 'r', encoding='ascii', errors='ignore') as arp_file:
            next(arp_file, None)
            for line in arp_file:
                fields = line.split()
                if len(fields) < 6 or fields[0] != target:
                    continue
                try:
                    complete = bool(int(fields[2], 16) & 0x2)
                except ValueError:
                    complete = False
                mac = fields[3].upper()
                if not complete or not re.fullmatch(r'(?:[0-9A-F]{2}:){5}[0-9A-F]{2}', mac):
                    return ''
                octets = bytes.fromhex(mac.replace(':', ''))
                if octets == b'\x00' * 6 or octets[0] & 1:
                    return ''
                return mac
    except (OSError, ValueError, StopIteration):
        return ''
    return ''


def _register_auth_device(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    """Record a browser login and return whether this browser/device is new."""
    raw_key = str(payload.get('device_key') or '').strip()
    if not re.fullmatch(r'[a-zA-Z0-9_-]{24,80}', raw_key):
        # If localStorage is unavailable, reuse the prior HttpOnly device cookie.
        # The browser cannot read this cookie, but the browser sends it securely
        # with the login request, so private-mode/storage-restricted sessions do
        # not create a fresh device record on every successful sign-in.
        cookie_key = str(request.cookies.get(_DEVICE_COOKIE_NAME) or '').strip()
        raw_key = cookie_key if re.fullmatch(r'[a-zA-Z0-9_-]{24,80}', cookie_key) else secrets.token_urlsafe(24)
    identifier_hash = hashlib.sha256(raw_key.encode('utf-8')).hexdigest()
    user_agent = str(request.headers.get('user-agent') or '')[:500]
    platform_hint = str(payload.get('device_platform') or '')[:80]
    browser_label = _browser_device_label(user_agent, platform_hint)
    client_ip = str(request.client.host if request.client else '')[:64]
    mac_address = _lookup_lan_mac_address(client_ip)
    is_new = False
    with connect() as c:
        device = c.execute(
            "SELECT d.* FROM auth_devices d JOIN auth_device_identifiers i ON i.device_id=d.id WHERE i.identifier_hash=? LIMIT 1",
            (identifier_hash,),
        ).fetchone()
        # If browser storage was cleared but a stable LAN MAC is visible, reuse
        # the physical-device record and attach the new browser key.
        if device is None and mac_address:
            device = c.execute(
                'SELECT * FROM auth_devices WHERE mac_address=? ORDER BY last_seen_at DESC,id DESC LIMIT 1',
                (mac_address,),
            ).fetchone()
        if device is None:
            is_new = True
            cursor = c.execute(
                "INSERT INTO auth_devices(name,mac_address,browser_label,user_agent,first_ip,last_ip) VALUES('',?,?,?,?,?)",
                (mac_address, browser_label, user_agent, client_ip, client_ip),
            )
            device_id = int(cursor.lastrowid)
        else:
            device_id = int(device['id'])
            c.execute(
                "UPDATE auth_devices SET mac_address=CASE WHEN ?<>'' THEN ? ELSE mac_address END,browser_label=?,user_agent=?,last_ip=?,last_seen_at=CURRENT_TIMESTAMP,login_count=login_count+1 WHERE id=?",
                (mac_address, mac_address, browser_label, user_agent, client_ip, device_id),
            )
        c.execute(
            'INSERT OR IGNORE INTO auth_device_identifiers(device_id,identifier_hash) VALUES(?,?)',
            (device_id, identifier_hash),
        )
        row = c.execute('SELECT * FROM auth_devices WHERE id=?', (device_id,)).fetchone()
    return {
        'device_id': device_id, 'device_key': raw_key, 'is_new': is_new,
        'name': str(row['name'] or ''), 'mac_address': str(row['mac_address'] or ''),
        'browser_label': str(row['browser_label'] or browser_label), 'ip': client_ip,
        'login_count': int(row['login_count'] or 1),
    }


def _name_latest_unnamed_auth_device(name: str) -> str:
    clean = re.sub(r'\s+', ' ', str(name or '')).strip()[:48]
    if len(clean) < 2:
        return 'Please give the device a name with at least two characters, love.'
    with connect() as c:
        row = c.execute(
            "SELECT id,browser_label,mac_address FROM auth_devices WHERE trim(name)='' ORDER BY last_seen_at DESC,id DESC LIMIT 1"
        ).fetchone()
        if row is None:
            return 'There are no unnamed devices waiting for a name.'
        c.execute('UPDATE auth_devices SET name=? WHERE id=?', (clean, int(row['id'])))
    return f'All named, love 💗 I’ll remember this device as “{clean}” ({row["browser_label"]}). You can find it in Settings → Recognized devices.'


def _rename_auth_device(device_id: int, name: str) -> str:
    clean = re.sub(r'\s+', ' ', str(name or '')).strip()[:48]
    if len(clean) < 2:
        raise HTTPException(400, 'Device names must contain at least two characters.')
    with connect() as c:
        cursor = c.execute('UPDATE auth_devices SET name=? WHERE id=?', (clean, int(device_id)))
        if cursor.rowcount != 1:
            raise HTTPException(404, 'Recognized device not found.')
    return clean

def _auth_attempt_allowed(client_key: str) -> bool:
    now = clock.monotonic()
    attempts = [stamp for stamp in _AUTH_ATTEMPTS.get(client_key, []) if now - stamp < 300]
    _AUTH_ATTEMPTS[client_key] = attempts
    return len(attempts) < 10


def _record_auth_failure(client_key: str) -> None:
    now = clock.monotonic()
    # Bound memory use if a public endpoint is probed from many source addresses.
    if len(_AUTH_ATTEMPTS) >= _AUTH_ATTEMPT_BUCKET_LIMIT:
        stale = [key for key, stamps in _AUTH_ATTEMPTS.items() if not stamps or now - stamps[-1] >= 300]
        for key in stale:
            _AUTH_ATTEMPTS.pop(key, None)
        while len(_AUTH_ATTEMPTS) >= _AUTH_ATTEMPT_BUCKET_LIMIT:
            oldest = min(_AUTH_ATTEMPTS, key=lambda key: _AUTH_ATTEMPTS[key][-1] if _AUTH_ATTEMPTS[key] else 0)
            _AUTH_ATTEMPTS.pop(oldest, None)
    _AUTH_ATTEMPTS.setdefault(client_key, []).append(now)


async def _notify_mikasa_system_event(kind: str, summary: str, *, dedupe_key: str | None = None) -> bool:
    """Send a short operational message to the configured private Telegram chat."""
    if not TOKEN or not ALLOWED_CHAT:
        return False
    key = dedupe_key or f'{kind}:{summary[:100]}'
    now = clock.monotonic()
    if now - _SYSTEM_NOTIFY_LAST.get(key, -10_000) < 300:
        return False
    _SYSTEM_NOTIFY_LAST[key] = now
    message = f'Mikasa 💗 · XROB {kind}\n{summary[:900]}\nTime: {datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")}'
    try:
        import httpx
        async with httpx.AsyncClient(timeout=8.0) as client:
            response = await client.post(f'https://api.telegram.org/bot{TOKEN}/sendMessage', json={
                'chat_id': ALLOWED_CHAT, 'text': message, 'disable_web_page_preview': True
            })
            response.raise_for_status()
            payload = response.json()
            if not payload.get('ok'):
                raise RuntimeError(str(payload.get('description') or 'Telegram rejected the message'))
        return True
    except Exception as exc:
        _LOGGER.warning('Telegram system notification failed (%s): %s', kind, type(exc).__name__)
        return False


async def _automatic_backup_loop() -> None:
    while True:
        _worker_heartbeat('automatic-backups', phase='checking')
        success = True
        if AUTO_BACKUPS_ENABLED:
            try:
                today_prefix = datetime.now().astimezone().strftime('xrob_assistant-%Y%m%d-')
                if not any(path.name.startswith(today_prefix) for path in _database_backup_files()):
                    backup = await asyncio.to_thread(_create_database_backup, force=False)
                    if backup:
                        await _notify_mikasa_system_event('backup', f'Automatic daily backup completed and restore-tested: {backup.name}.', dedupe_key='daily-backup:' + datetime.now().astimezone().strftime('%Y%m%d'))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                success = False
                _worker_mark_error('automatic-backups', exc, phase='backup-error')
                _record_system_event('error', 'backup', 'Automatic backup failed.', f'{type(exc).__name__}: {exc}')
                _LOGGER.exception('Automatic backup failed')
                try:
                    await asyncio.wait_for(_notify_mikasa_system_event('backup warning', 'Automatic backup failed. Open Application Health & Diagnostics for details.', dedupe_key='backup-failure:' + datetime.now().astimezone().strftime('%Y%m%d')), timeout=8.0)
                except Exception:
                    pass
        await _worker_sleep('automatic-backups', 900, last_cycle_succeeded=success)


def _enable_database_wal() -> None:
    connection = sqlite3.connect(str(DB), timeout=30)
    try:
        connection.execute('PRAGMA busy_timeout=30000')
        mode = connection.execute('PRAGMA journal_mode=WAL').fetchone()
        if not mode or str(mode[0]).lower() != 'wal':
            print('SQLite WAL mode is unavailable; continuing with the database default.', flush=True)
    finally:
        connection.close()

def _integrate_signed_grid_power(p0: float, p1: float, elapsed_seconds: float, import_sign: str = 'negative') -> tuple[float, float]:
    """Integrate signed grid power into import/export without zero-crossing bias.

    import_sign is the raw sensor polarity that means utility import. Values are
    normalized internally so negative always means import and positive means export.
    """
    values = (float(p0), float(p1), float(elapsed_seconds))
    if not all(math.isfinite(v) for v in values) or elapsed_seconds <= 0:
        return 0.0, 0.0
    polarity = str(import_sign or 'negative').lower()
    if polarity not in ('negative', 'positive'):
        polarity = 'negative'
    if polarity == 'positive':
        p0, p1 = -p0, -p1
    divisor = 3_600_000.0
    if p0 <= 0 and p1 <= 0:
        return ((abs(p0) + abs(p1)) * 0.5 * elapsed_seconds / divisor, 0.0)
    if p0 >= 0 and p1 >= 0:
        return (0.0, (p0 + p1) * 0.5 * elapsed_seconds / divisor)
    total = abs(p0) + abs(p1)
    if total <= 0:
        return 0.0, 0.0
    zero_fraction = abs(p0) / total
    first_span = elapsed_seconds * zero_fraction
    second_span = elapsed_seconds - first_span
    if p0 < 0 < p1:
        import_kwh = 0.5 * abs(p0) * first_span / divisor
        export_kwh = 0.5 * p1 * second_span / divisor
    else:  # p0 > 0 > p1
        export_kwh = 0.5 * p0 * first_span / divisor
        import_kwh = 0.5 * abs(p1) * second_span / divisor
    return import_kwh, export_kwh


def init_db():
    # Snapshot existing user data before schema migrations. A failed backup is
    # non-fatal, but is always visible in the add-on log.
    try:
        if DB.is_file() and DB.stat().st_size > 0:
            _create_database_backup(force=False)
        _enable_database_wal()
    except Exception as exc:
        print(f'Pre-startup database backup/WAL warning: {exc}', flush=True)
    with connect() as c:
        c.executescript(SCHEMA)
        # Solar model v3 fixes two data-alignment defects: the Open-Meteo azimuth
        # convention and the preceding-hour meaning of global_tilted_irradiance.
        # Old forecasts/calibration remain available as legacy audit records, but
        # must not train the corrected model with wrong orientation/hour windows.
        solar_forecast_columns = {r['name'] for r in c.execute('PRAGMA table_info(ha_solar_forecasts)').fetchall()}
        if 'model_version' not in solar_forecast_columns:
            c.execute("ALTER TABLE ha_solar_forecasts ADD COLUMN model_version TEXT NOT NULL DEFAULT 'legacy-v1'")
        solar_state_columns = {r['name'] for r in c.execute('PRAGMA table_info(ha_solar_estimator_state)').fetchall()}
        if 'model_version' not in solar_state_columns:
            c.execute("ALTER TABLE ha_solar_estimator_state ADD COLUMN model_version TEXT NOT NULL DEFAULT 'legacy-v1'")
        solar_model_migration = c.execute('SELECT 1 FROM app_migrations WHERE name=?', (SOLAR_ESTIMATOR_MIGRATION_NAME,)).fetchone()
        if not solar_model_migration:
            now_solar = _solar_now().isoformat(timespec='seconds')
            c.execute('DELETE FROM ha_solar_learning')
            c.execute("UPDATE ha_solar_forecasts SET model_version='legacy-v1' WHERE model_version<>?", (SOLAR_ESTIMATOR_MODEL_VERSION,))
            c.execute('''INSERT INTO ha_solar_estimator_state(id,reset_at,model_version) VALUES(1,?,?)
                         ON CONFLICT(id) DO UPDATE SET reset_at=excluded.reset_at,model_version=excluded.model_version''',
                      (now_solar, SOLAR_ESTIMATOR_MODEL_VERSION))
            c.execute('INSERT INTO app_migrations(name) VALUES(?)', (SOLAR_ESTIMATOR_MIGRATION_NAME,))
        response_history_columns = {r['name'] for r in c.execute('PRAGMA table_info(mikasa_response_history)').fetchall()}
        if 'recent_variants_json' not in response_history_columns:
            c.execute("ALTER TABLE mikasa_response_history ADD COLUMN recent_variants_json TEXT NOT NULL DEFAULT '[]'")
        finance_transaction_columns = {r['name'] for r in c.execute('PRAGMA table_info(finance_transactions)').fetchall()}
        if 'recurring_template_id' not in finance_transaction_columns:
            c.execute('ALTER TABLE finance_transactions ADD COLUMN recurring_template_id INTEGER')
        if 'recurring_occurrence_date' not in finance_transaction_columns:
            c.execute('ALTER TABLE finance_transactions ADD COLUMN recurring_occurrence_date TEXT')
        finance_transaction_columns = {r['name'] for r in c.execute('PRAGMA table_info(finance_transactions)').fetchall()}
        transaction_migrations = {
            'transaction_time': "TEXT NOT NULL DEFAULT ''",
            'telegram_notify_enabled': 'INTEGER NOT NULL DEFAULT 0',
            'telegram_notification_message': "TEXT NOT NULL DEFAULT ''",
            'telegram_notified_at': 'TEXT',
        }
        for column, definition in transaction_migrations.items():
            if column not in finance_transaction_columns:
                c.execute(f'ALTER TABLE finance_transactions ADD COLUMN {column} {definition}')
        recurring_columns = {r['name'] for r in c.execute('PRAGMA table_info(finance_recurring_transactions)').fetchall()}
        recurring_migrations = {
            'run_time': "TEXT NOT NULL DEFAULT '09:00'",
            'notify_telegram': 'INTEGER NOT NULL DEFAULT 1',
            'notification_message': "TEXT NOT NULL DEFAULT ''",
        }
        for column, definition in recurring_migrations.items():
            if column not in recurring_columns:
                c.execute(f'ALTER TABLE finance_recurring_transactions ADD COLUMN {column} {definition}')
        c.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_finance_recurring_occurrence ON finance_transactions(recurring_template_id,recurring_occurrence_date) WHERE recurring_template_id IS NOT NULL AND recurring_occurrence_date IS NOT NULL')
        # Retire the old Daily Rating feature completely. This removes only its
        # dedicated table, settings and notification markers; all other XROB data
        # (including recipes, routines, meals, fitness and bills) remains intact.
        c.execute('DROP INDEX IF EXISTS idx_daily_ratings_updated')
        c.execute('DROP TABLE IF EXISTS daily_ratings')
        c.execute("DELETE FROM telegram_state WHERE lower(key) LIKE 'setting:daily_rating%' OR lower(key) LIKE 'setting:daily-rating%'")
        c.execute("DELETE FROM notification_log WHERE lower(kind) IN ('daily-rating','daily_rating','daily rating')")
        # Remove obsolete cloud/local-model preferences from earlier releases.
        # This is settings-only cleanup: all user records, learned phrases,
        # conversations and historical translation-cache tables are preserved.
        c.execute("DELETE FROM telegram_state WHERE key IN ("
                  "'setting:mikasa_ai_enabled','setting:mikasa_ai_model',"
                  "'setting:mikasa_ai_timeout','setting:mikasa_cloud_data_enabled',"
                  "'setting:mikasa_mood','setting:mikasa_mood_auto_next_at',"
                  "'setting:mikasa_mood_last_interaction_at')")
        # English-only assistant migration: keep historical rows for traceability,
        # but disable saved reply entries that were created in other languages.
        english_migration = c.execute(
            "SELECT 1 FROM app_migrations WHERE name='mikasa_english_only_v1'"
        ).fetchone()
        if not english_migration:
            c.execute("UPDATE mikasa_knowledge SET enabled=0 WHERE lower(COALESCE(locale,''))<>'english'")
            c.execute("INSERT INTO telegram_state(key,value) VALUES('setting:mikasa_language','english') "
                      "ON CONFLICT(key) DO UPDATE SET value='english'")
            c.execute("INSERT INTO telegram_state(key,value) VALUES('setting:mikasa_custom_instructions','') "
                      "ON CONFLICT(key) DO UPDATE SET value=''")
            c.execute("INSERT INTO app_migrations(name) VALUES('mikasa_english_only_v1')")
        # Preserve task completion dates going forward. Older databases keep their
        # existing status values; we do not guess when historic tasks were done.
        task_columns = {r['name'] for r in c.execute('PRAGMA table_info(tasks)').fetchall()}
        if 'completed_at' not in task_columns:
            c.execute('ALTER TABLE tasks ADD COLUMN completed_at TEXT')
        # Add the optional task time column to databases created by earlier versions.
        recipe_columns = {r['name'] for r in c.execute('PRAGMA table_info(recipes)').fetchall()}
        if 'eating_interval_days' not in recipe_columns:
            c.execute('ALTER TABLE recipes ADD COLUMN eating_interval_days INTEGER NOT NULL DEFAULT 1')
        if 'batch_plates' not in recipe_columns:
            c.execute('ALTER TABLE recipes ADD COLUMN batch_plates INTEGER NOT NULL DEFAULT 7')
        if 'is_active' not in recipe_columns:
            c.execute('ALTER TABLE recipes ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1')
        had_plates_ready = 'plates_ready' in recipe_columns
        if 'meal_source' not in recipe_columns:
            c.execute("ALTER TABLE recipes ADD COLUMN meal_source TEXT NOT NULL DEFAULT 'home'")
        if 'plates_ready' not in recipe_columns:
            c.execute('ALTER TABLE recipes ADD COLUMN plates_ready INTEGER NOT NULL DEFAULT 0')
        if 'next_routine_date' not in recipe_columns:
            c.execute('ALTER TABLE recipes ADD COLUMN next_routine_date TEXT')
        if 'excluded_weekdays_json' not in recipe_columns:
            c.execute("ALTER TABLE recipes ADD COLUMN excluded_weekdays_json TEXT NOT NULL DEFAULT '[]'")
        if 'remind_when_empty' not in recipe_columns:
            # Meal preparation reminders are now explicit per-meal opt-ins.
            # Existing meals remain quiet after upgrade.
            c.execute('ALTER TABLE recipes ADD COLUMN remind_when_empty INTEGER NOT NULL DEFAULT 0')
        cook_opt_in_migration = c.execute("SELECT 1 FROM app_migrations WHERE name='meal_cook_reminders_opt_in_v1'").fetchone()
        if not cook_opt_in_migration:
            c.execute("UPDATE meal_cook_reminders SET status='cancelled' WHERE status IN ('open','snoozed') AND EXISTS (SELECT 1 FROM recipes r WHERE r.id=meal_cook_reminders.recipe_id AND COALESCE(r.remind_when_empty,0)=0)")
            c.execute("INSERT INTO app_migrations(name) VALUES('meal_cook_reminders_opt_in_v1')")
        # Meal Manager 0.4.0 adds a single-plate-per-day schedule. The older
        # meal_plans table is retained so historical 0.3.0 data is not lost.
        c.execute('''CREATE TABLE IF NOT EXISTS meal_batches (
            id INTEGER PRIMARY KEY, recipe_id INTEGER NOT NULL, start_date TEXT NOT NULL,
            plates_total INTEGER NOT NULL, plates_scheduled INTEGER NOT NULL DEFAULT 0,
            eating_interval_days INTEGER NOT NULL DEFAULT 1, last_scheduled_date TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(recipe_id) REFERENCES recipes(id) ON DELETE CASCADE)''')
        c.execute('CREATE INDEX IF NOT EXISTS idx_meal_batches_active ON meal_batches(recipe_id, plates_scheduled, plates_total)')
        c.execute('''CREATE TABLE IF NOT EXISTS daily_meals (
            id INTEGER PRIMARY KEY, plan_date TEXT NOT NULL UNIQUE, recipe_id INTEGER NOT NULL, batch_id INTEGER,
            status TEXT NOT NULL DEFAULT 'pending', assignment_source TEXT NOT NULL DEFAULT 'automatic', notified_date TEXT, confirmed_at TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(recipe_id) REFERENCES recipes(id) ON DELETE RESTRICT,
            FOREIGN KEY(batch_id) REFERENCES meal_batches(id) ON DELETE SET NULL)''')
        c.execute('CREATE INDEX IF NOT EXISTS idx_daily_meals_date ON daily_meals(plan_date, status)')
        daily_meal_columns = {r['name'] for r in c.execute('PRAGMA table_info(daily_meals)').fetchall()}
        if 'suggestion_notified_date' not in daily_meal_columns:
            c.execute('ALTER TABLE daily_meals ADD COLUMN suggestion_notified_date TEXT')
        if 'checkin_notified_date' not in daily_meal_columns:
            c.execute('ALTER TABLE daily_meals ADD COLUMN checkin_notified_date TEXT')
        if 'assignment_source' not in daily_meal_columns:
            c.execute("ALTER TABLE daily_meals ADD COLUMN assignment_source TEXT NOT NULL DEFAULT 'unknown'")
        c.execute('''CREATE TABLE IF NOT EXISTS meal_cook_reminders (
            id INTEGER PRIMARY KEY, recipe_id INTEGER NOT NULL, due_date TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open', created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(recipe_id,due_date), FOREIGN KEY(recipe_id) REFERENCES recipes(id) ON DELETE CASCADE)''')
        c.execute('CREATE INDEX IF NOT EXISTS idx_meal_cook_reminders_date ON meal_cook_reminders(due_date,status)')
        c.execute('CREATE TABLE IF NOT EXISTS meal_schedule_skips (plan_date TEXT PRIMARY KEY, created_at TEXT DEFAULT CURRENT_TIMESTAMP)')
        c.execute('CREATE INDEX IF NOT EXISTS idx_meal_schedule_skips_date ON meal_schedule_skips(plan_date)')
        if not had_plates_ready:
            c.execute('''UPDATE recipes SET plates_ready=MAX(batch_plates,
                (SELECT COUNT(*) FROM daily_meals dm WHERE dm.recipe_id=recipes.id AND dm.status='pending'))
                WHERE is_active=1''')
        c.execute('''UPDATE recipes SET next_routine_date=COALESCE(
            (SELECT date(MAX(dm.plan_date), '+' || recipes.eating_interval_days || ' day')
             FROM daily_meals dm WHERE dm.recipe_id=recipes.id), date('now'))
            WHERE next_routine_date IS NULL''')
        task_columns = {r['name'] for r in c.execute('PRAGMA table_info(tasks)').fetchall()}
        if 'due_time' not in task_columns:
            c.execute('ALTER TABLE tasks ADD COLUMN due_time TEXT')
        bill_columns = {r['name'] for r in c.execute('PRAGMA table_info(bills)').fetchall()}
        if 'recurrence_day' not in bill_columns:
            c.execute('ALTER TABLE bills ADD COLUMN recurrence_day INTEGER')
        if 'series_id' not in bill_columns:
            c.execute('ALTER TABLE bills ADD COLUMN series_id INTEGER')
        if 'show_in_finance' not in bill_columns:
            c.execute('ALTER TABLE bills ADD COLUMN show_in_finance INTEGER NOT NULL DEFAULT 1')
        c.execute('UPDATE bills SET show_in_finance=1 WHERE show_in_finance IS NULL')
        _migrate_legacy_bill_series(c)
        c.execute('CREATE INDEX IF NOT EXISTS idx_bills_series_status_date ON bills(series_id,status,due_date,id)')
        energy_columns = {r['name'] for r in c.execute('PRAGMA table_info(ha_energy_samples)').fetchall()}
        if 'grid_export_delta_kwh' not in energy_columns:
            c.execute('ALTER TABLE ha_energy_samples ADD COLUMN grid_export_delta_kwh REAL NOT NULL DEFAULT 0')
            energy_columns.add('grid_export_delta_kwh')
        if 'grid_import_polarity' not in energy_columns:
            c.execute("ALTER TABLE ha_energy_samples ADD COLUMN grid_import_polarity TEXT NOT NULL DEFAULT 'negative'")
            energy_columns.add('grid_import_polarity')
        c.execute("UPDATE ha_energy_samples SET grid_import_polarity='negative' WHERE grid_import_polarity IS NULL OR grid_import_polarity NOT IN ('negative','positive')")
        for column in ('pv_valid', 'load_valid', 'grid_valid', 'pv_sensor_id', 'load_sensor_id', 'grid_sensor_id'):
            if column not in energy_columns:
                c.execute(f'ALTER TABLE ha_energy_samples ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0')
        energy_battery_columns = {
            'battery_power_w': 'REAL',
            'battery_soc_reference_pct': 'REAL',
            'battery_soc_reference_entity': "TEXT NOT NULL DEFAULT ''",
            'battery_signed_current_a': 'REAL',
            'battery_voltage_soc_pct': 'REAL',
            'battery_ah_delta': 'REAL',
            'battery_soc_delta_ah': 'REAL',
            'battery_model_version': "TEXT NOT NULL DEFAULT ''",
            'battery_config_hash': "TEXT NOT NULL DEFAULT ''",
            'battery_direction': "TEXT NOT NULL DEFAULT ''",
            'battery_quality': "TEXT NOT NULL DEFAULT ''",
            'battery_quality_legacy': 'TEXT',
            'battery_sensor_map_hash': "TEXT NOT NULL DEFAULT ''",
        }
        for column, declaration in energy_battery_columns.items():
            if column not in energy_columns:
                c.execute(f'ALTER TABLE ha_energy_samples ADD COLUMN {column} {declaration}')
                energy_columns.add(column)
        daily_battery_columns = {r['name'] for r in c.execute('PRAGMA table_info(ha_battery_estimator_daily)').fetchall()}
        if 'model_version' not in daily_battery_columns:
            c.execute("ALTER TABLE ha_battery_estimator_daily ADD COLUMN model_version TEXT NOT NULL DEFAULT ''")
        battery_state_columns = {r['name'] for r in c.execute('PRAGMA table_info(ha_battery_estimator_state)').fetchall()}
        if 'last_full_charge_at' not in battery_state_columns:
            c.execute('ALTER TABLE ha_battery_estimator_state ADD COLUMN last_full_charge_at TEXT')
        if 'soc_anchor_quality' not in battery_state_columns:
            c.execute("ALTER TABLE ha_battery_estimator_state ADD COLUMN soc_anchor_quality TEXT NOT NULL DEFAULT 'unknown'")
        if 'battery_config_hash' not in battery_state_columns:
            c.execute("ALTER TABLE ha_battery_estimator_state ADD COLUMN battery_config_hash TEXT NOT NULL DEFAULT ''")
        if 'cycle_reference_capacity_ah' not in battery_state_columns:
            c.execute('ALTER TABLE ha_battery_estimator_state ADD COLUMN cycle_reference_capacity_ah REAL NOT NULL DEFAULT 0')
        battery_cycle_columns = {r['name'] for r in c.execute('PRAGMA table_info(ha_battery_capacity_cycles)').fetchall()}
        if 'reference_capacity_ah' not in battery_cycle_columns:
            c.execute('ALTER TABLE ha_battery_capacity_cycles ADD COLUMN reference_capacity_ah REAL NOT NULL DEFAULT 250')
        # Historical grid samples contain signed power. Rebuild using the default
        # negative=import convention; the user can select positive=import in Energy
        # settings after checking a known nighttime-import condition.
        grid_sign_migration = c.execute("SELECT 1 FROM app_migrations WHERE name='grid_signed_import_export_v1'").fetchone()
        if not grid_sign_migration:
            # Clear legacy one-direction totals before rebuilding from signed samples;
            # this prevents old positive=import assumptions surviving on invalid gaps.
            c.execute('UPDATE ha_energy_samples SET grid_import_delta_kwh=0,grid_export_delta_kwh=0')
            history = c.execute('SELECT id,sampled_at,grid_power_w,grid_sensor_id,grid_valid FROM ha_energy_samples ORDER BY sampled_at,id').fetchall()
            previous_grid = None
            for current_grid in history:
                row = dict(current_grid)
                if previous_grid is not None:
                    try:
                        t0 = datetime.fromisoformat(str(previous_grid['sampled_at']))
                        t1 = datetime.fromisoformat(str(row['sampled_at']))
                        elapsed = (t1 - t0).total_seconds()
                        same_day = t0.date() == t1.date()
                        same_sensor = str(previous_grid.get('grid_sensor_id') or '') == str(row.get('grid_sensor_id') or '') and bool(row.get('grid_sensor_id'))
                        both_valid = bool(previous_grid.get('grid_valid')) and bool(row.get('grid_valid'))
                        p0 = float(previous_grid['grid_power_w']) if previous_grid.get('grid_power_w') is not None else None
                        p1 = float(row['grid_power_w']) if row.get('grid_power_w') is not None else None
                        if same_day and same_sensor and both_valid and p0 is not None and p1 is not None and 30 <= elapsed <= 900:
                            import_kwh, export_kwh = _integrate_signed_grid_power(p0, p1, elapsed, 'negative')
                            c.execute("UPDATE ha_energy_samples SET grid_import_delta_kwh=?,grid_export_delta_kwh=?,grid_import_polarity='negative' WHERE id=?",
                                      (round(import_kwh, 6), round(export_kwh, 6), row['id']))
                    except (TypeError, ValueError, OverflowError):
                        pass
                previous_grid = row
            c.execute("INSERT INTO app_migrations(name) VALUES('grid_signed_import_export_v1')")
        c.execute("INSERT OR IGNORE INTO ha_battery_estimator_state(id,model_version) VALUES(1,'hybrid-coulomb-learning-v1')")
        c.execute("INSERT OR IGNORE INTO app_migrations(name) VALUES('battery_hybrid_estimator_v1')")
        battery_v2_migration = c.execute("SELECT 1 FROM app_migrations WHERE name='battery_hybrid_estimator_v2_safe_anchor'").fetchone()
        if not battery_v2_migration:
            # Preserve the old signed telemetry for audit, but do not let v1 samples
            # seed or integrate the v2 SOC model.
            c.execute("""UPDATE ha_energy_samples
                         SET battery_quality_legacy=CASE WHEN battery_quality_legacy IS NULL THEN battery_quality ELSE battery_quality_legacy END,
                             battery_quality=CASE WHEN battery_quality IN ('current','power-derived-current','conflict','standby','direction-unconfirmed')
                                                  THEN 'archived-v1' ELSE battery_quality END
                         WHERE battery_signed_current_a IS NOT NULL OR battery_quality IN ('current','power-derived-current','conflict','standby','direction-unconfirmed')""")
            c.execute("""UPDATE ha_battery_estimator_state SET model_version='hybrid-coulomb-learning-v2',
                         learned_capacity_ah=nominal_capacity_ah,capacity_confidence_pct=0,current_soc_pct=NULL,
                         confidence_pct=0,status='waiting_for_anchor',updated_at=NULL,last_sampled_at=NULL,
                         last_learning_date=NULL,last_direction='unknown',cycle_start_soc_pct=NULL,cycle_start_at=NULL,
                         cycle_discharge_ah=0,calibration_count=0,total_samples=0,current_valid_samples=0,
                         full_cycles_equivalent=0,last_calibration_at=NULL,
                         notes='Previous-model samples are archived. Waiting for a fresh low-current battery anchor; usable bank capacity is unverified.'
                         WHERE id=1""")
            c.execute("INSERT INTO app_migrations(name) VALUES('battery_hybrid_estimator_v2_safe_anchor')")
        # Historical samples do not store each source sensor's original freshness
        # timestamp, so old BMS percentages cannot safely be reconstructed as the
        # new calibrated estimate. Archive them for traceability, then clear the
        # active SOC history; only fresh, direction-confirmed samples repopulate it.
        if 'battery_soc_bms_legacy_pct' not in energy_columns:
            c.execute('ALTER TABLE ha_energy_samples ADD COLUMN battery_soc_bms_legacy_pct REAL')
            energy_columns.add('battery_soc_bms_legacy_pct')
        battery_curve_migration = c.execute(
            "SELECT 1 FROM app_migrations WHERE name='battery_voltage_soc_curve_v2'"
        ).fetchone()
        if not battery_curve_migration:
            c.execute('''UPDATE ha_energy_samples
                         SET battery_soc_bms_legacy_pct=COALESCE(battery_soc_bms_legacy_pct,battery_soc_pct),
                             battery_soc_pct=NULL
                         WHERE battery_soc_pct IS NOT NULL OR battery_soc_bms_legacy_pct IS NOT NULL''')
            # Preserve the optional legacy Home Assistant SOC reference setting;
            # 3.12.8 exposes it as a separate reference, never as an automatic XROB anchor.
            c.execute("INSERT INTO app_migrations(name) VALUES('battery_voltage_soc_curve_v2')")
        routine_columns = {r['name'] for r in c.execute('PRAGMA table_info(routines)').fetchall()}
        if 'nfc_tag_id' not in routine_columns:
            c.execute("ALTER TABLE routines ADD COLUMN nfc_tag_id TEXT NOT NULL DEFAULT ''")
            routine_columns.add('nfc_tag_id')
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_routines_nfc_tag_id ON routines(nfc_tag_id) WHERE nfc_tag_id IS NOT NULL AND TRIM(nfc_tag_id)!=''")
        if 'routine_time' not in routine_columns:
            c.execute("ALTER TABLE routines ADD COLUMN routine_time TEXT DEFAULT '10:00'")
        if 'routine_late_time' not in routine_columns:
            c.execute("ALTER TABLE routines ADD COLUMN routine_late_time TEXT DEFAULT NULL")
        if 'routine_rollover_after_late' not in routine_columns:
            c.execute('ALTER TABLE routines ADD COLUMN routine_rollover_after_late INTEGER NOT NULL DEFAULT 0')
        if 'keep_schedule_on_late' not in routine_columns:
            c.execute('ALTER TABLE routines ADD COLUMN keep_schedule_on_late INTEGER NOT NULL DEFAULT 0')
        for column, declaration in (
            ('ha_action_type', "TEXT NOT NULL DEFAULT 'none'"),
            ('ha_entity_id', "TEXT NOT NULL DEFAULT ''"),
            ('ha_action_timing', "TEXT NOT NULL DEFAULT 'due'"),
        ):
            if column not in routine_columns:
                c.execute(f'ALTER TABLE routines ADD COLUMN {column} {declaration}')
        for column, declaration in (
            ('routine_group', "TEXT NOT NULL DEFAULT 'personal'"),
            ('ha_notification_message', "TEXT NOT NULL DEFAULT ''"),
            ('ha_notify_telegram', 'INTEGER NOT NULL DEFAULT 1'),
        ):
            if column not in routine_columns:
                c.execute(f'ALTER TABLE routines ADD COLUMN {column} {declaration}')
        # Put existing routines with configured Home Assistant actions in Mikasa's
        # group; ordinary reminders remain in My routines.
        group_migration = c.execute("SELECT 1 FROM app_migrations WHERE name='routine_groups_v1'").fetchone()
        if not group_migration:
            c.execute("UPDATE routines SET routine_group='mikasa' WHERE COALESCE(ha_action_type,'none')!='none'")
            c.execute("INSERT INTO app_migrations(name) VALUES('routine_groups_v1')")
        # Remove stale Home Assistant configuration from personal routines
        # created by releases that allowed hidden HA fields to leak through.
        personal_ha_cleanup = c.execute("SELECT 1 FROM app_migrations WHERE name='personal_routine_ha_cleanup_v1'").fetchone()
        if not personal_ha_cleanup:
            c.execute("""UPDATE routines SET ha_action_type='none',ha_entity_id='',ha_action_timing='due',
                         ha_notification_message='',ha_notify_telegram=0
                         WHERE routine_group='personal' AND COALESCE(ha_action_type,'none')!='none'""")
            c.execute("INSERT INTO app_migrations(name) VALUES('personal_routine_ha_cleanup_v1')")
        action_log_columns = {r['name'] for r in c.execute('PRAGMA table_info(routine_ha_action_log)').fetchall()}
        if 'notification_sent' not in action_log_columns:
            c.execute('ALTER TABLE routine_ha_action_log ADD COLUMN notification_sent INTEGER NOT NULL DEFAULT 0')
        if 'notification_message' not in action_log_columns:
            c.execute("ALTER TABLE routine_ha_action_log ADD COLUMN notification_message TEXT NOT NULL DEFAULT ''")
        # Remove all model-provider settings from previous releases; XROB 2.0
        # uses only its bundled deterministic intelligence and local records.
        c.execute("DELETE FROM telegram_state WHERE key LIKE 'setting:mikasa_local_ai_%'")  # purge retired connection settings
        # Simplify recurring finance schedules to a single name and an open-ended cadence.
        # Preserve IDs, account links, run dates and generated ledger history; clear only
        # the retired notes/description/end-date fields that no longer exist in the UI.
        recurring_simple_migration = c.execute(
            "SELECT 1 FROM app_migrations WHERE name='finance_simple_recurring_v1'"
        ).fetchone()
        if not recurring_simple_migration:
            c.execute("UPDATE finance_recurring_transactions SET description=substr(name,1,160),notes='',end_date=NULL")
            c.execute("INSERT INTO app_migrations(name) VALUES('finance_simple_recurring_v1')")
        # Financial data is introduced additively. Existing bills and payments remain untouched.
        if not c.execute('SELECT 1 FROM finance_accounts LIMIT 1').fetchone():
            c.execute("INSERT INTO finance_accounts(name,account_type,currency,opening_balance,notes) VALUES('Cash','cash','MAD',0,'Default account')")
        elif not c.execute('SELECT 1 FROM finance_accounts WHERE archived=0 LIMIT 1').fetchone():
            # Recover at least one selectable account after an interrupted or older archive operation.
            c.execute('UPDATE finance_accounts SET archived=0 WHERE id=(SELECT MIN(id) FROM finance_accounts)')
        # Retire monthly budgets at the user's request. The old budget table
        # contained only optional limits; transaction and account history is untouched.
        c.execute('DROP INDEX IF EXISTS idx_finance_budgets_month')
        c.execute('DROP TABLE IF EXISTS finance_budgets')
        # The user's saved information remains intact; the unused Goals label is retired.
        c.execute("UPDATE mikasa_memory SET category='context' WHERE lower(category)='goal'")
        routine_log_columns = {r['name'] for r in c.execute('PRAGMA table_info(routine_logs)').fetchall()}
        if 'source' not in routine_log_columns:
            c.execute("ALTER TABLE routine_logs ADD COLUMN source TEXT NOT NULL DEFAULT 'manual'")
        # Old versions did not record why a routine was completed. Recover the
        # activity-linked rows so deleting an old weight/session can also undo
        # the matching automatic routine check. Other historic checks stay manual.
        activity_log_migration = c.execute("SELECT 1 FROM app_migrations WHERE name='routine_activity_log_sources_v1'").fetchone()
        if not activity_log_migration:
            c.execute('''UPDATE routine_logs SET source='weight'
                         WHERE EXISTS (SELECT 1 FROM routines r
                                       WHERE r.id=routine_logs.routine_id
                                         AND (lower(r.name) LIKE '%weight%' OR lower(r.name) LIKE '%weigh%'))
                           AND EXISTS (SELECT 1 FROM weights w WHERE w.date=routine_logs.completed_at)''')
            c.execute('''UPDATE routine_logs SET source='treadmill'
                         WHERE EXISTS (SELECT 1 FROM routines r
                                       WHERE r.id=routine_logs.routine_id AND lower(r.name) LIKE '%treadmill%')
                           AND EXISTS (SELECT 1 FROM treadmill t WHERE t.date=routine_logs.completed_at)''')
            c.execute("INSERT INTO app_migrations(name) VALUES('routine_activity_log_sources_v1')")
        # Keep one completion row per routine and day, including concurrent
        # Telegram, website and activity-triggered updates.
        c.execute('''DELETE FROM routine_logs
                     WHERE id NOT IN (SELECT MIN(id) FROM routine_logs GROUP BY routine_id,completed_at)''')
        c.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_routine_logs_unique_day ON routine_logs(routine_id,completed_at)')
        # In 0.1.11, 12:00 was automatically populated for every routine.
        # Convert those generated defaults to NULL so late reminders are opt-in.
        # Preserve any other time that the user may have deliberately selected.
        late_opt_in_migration = c.execute("SELECT 1 FROM app_migrations WHERE name='routine_late_reminder_optional_v1'").fetchone()
        if not late_opt_in_migration:
            c.execute("UPDATE routines SET routine_late_time=NULL WHERE routine_late_time='12:00'")
            c.execute("INSERT INTO app_migrations(name) VALUES('routine_late_reminder_optional_v1')")
        # Preserve the intended behavior for existing routines that already
        # have a late reminder: enable next-day rollover once during migration.
        rollover_migration = c.execute("SELECT 1 FROM app_migrations WHERE name='routine_rollover_after_late_v1'").fetchone()
        if not rollover_migration:
            c.execute("UPDATE routines SET routine_rollover_after_late=1 WHERE routine_late_time IS NOT NULL AND TRIM(routine_late_time)!=''")
            c.execute("INSERT INTO app_migrations(name) VALUES('routine_rollover_after_late_v1')")
        # Starter routines are inserted only once.
        if c.execute('SELECT COUNT(*) FROM routines').fetchone()[0] == 0:
            today = date.today().isoformat()
            for name, days, cat in [('Nail care',15,'personal care'),('Haircut',30,'personal care'),('Shower',1,'hygiene')]:
                c.execute('INSERT INTO routines(name,interval_days,last_done,next_due,category,routine_time,routine_late_time) VALUES(?,?,?,?,?,?,?)', (name,days,None,today,cat,'10:00',None))
        # Add a daily Weight check once during this upgrade so the scheduled/late
        # reminder flow works immediately; users can later edit or delete it.
        weight_seed = c.execute("SELECT 1 FROM app_migrations WHERE name='seed_weight_check_routine_v1'").fetchone()
        if not weight_seed:
            has_weight = c.execute("SELECT 1 FROM routines WHERE lower(name) LIKE '%weight%' OR lower(name) LIKE '%weigh%' LIMIT 1").fetchone()
            if not has_weight:
                c.execute("INSERT INTO routines(name,interval_days,last_done,next_due,category,routine_time,routine_late_time) VALUES(?,1,NULL,?,'health','10:00',NULL)", ('Weight check', date.today().isoformat()))
            c.execute("INSERT INTO app_migrations(name) VALUES('seed_weight_check_routine_v1')")
        # Add a daily Treadmill check only once, unless the user already has a
        # routine whose name identifies treadmill activity. Logging a treadmill
        # session will automatically check this routine for that session's date.
        treadmill_seed = c.execute("SELECT 1 FROM app_migrations WHERE name='seed_treadmill_check_routine_v1'").fetchone()
        if not treadmill_seed:
            has_treadmill = c.execute("SELECT 1 FROM routines WHERE lower(name) LIKE '%treadmill%' LIMIT 1").fetchone()
            if not has_treadmill:
                c.execute("INSERT INTO routines(name,interval_days,last_done,next_due,category,routine_time,routine_late_time) VALUES(?,1,NULL,?,'fitness','10:00',NULL)", ('Treadmill check', date.today().isoformat()))
            c.execute("INSERT INTO app_migrations(name) VALUES('seed_treadmill_check_routine_v1')")
    with connect() as c:
        c.execute('PRAGMA optimize')
    _configure_mikasa_variant_selector()

def rows(sql, params=()):
    with connect() as c: return [dict(r) for r in c.execute(sql, params).fetchall()]
def one(sql, params=()):
    with connect() as c:
        r=c.execute(sql,params).fetchone(); return dict(r) if r else None

class Payload(BaseModel):
    data: dict[str, Any] = Field(default_factory=dict)

TABLES = {
 'events': ('events', ['title','start_at','end_at','category','notes']),
 'tasks': ('tasks', ['title','due_date','due_time','priority','status','category','notes']),
 'weights': ('weights', ['date','kg','notes']),
 'workouts': ('workouts', ['date','name','notes']),
 'workout_plan': ('workout_plan', ['weekday','name','notes']),
 'treadmill': ('treadmill', ['date','duration_min','distance_km','speed_kmh','incline','calories_kcal','notes']),
 'bills': ('bills', ['name','amount_mad','due_date','recurrence','reminder_days','status','paid_at','notes','show_in_finance']),
 'documents': ('documents', ['name','expiry_date','reminder_days','reference','notes']),
 'routines': ('routines', ['name','interval_days','last_done','next_due','category','notes','routine_time','routine_late_time','routine_rollover_after_late','keep_schedule_on_late','ha_action_type','ha_entity_id','ha_action_timing','routine_group','ha_notification_message','ha_notify_telegram','nfc_tag_id']),
 'recipes': ('recipes', ['name','calories_kcal','ingredients_json','eating_interval_days','batch_plates','meal_source','plates_ready','excluded_weekdays_json','remind_when_empty']),
 'meal_cook_reminders': ('meal_cook_reminders', ['recipe_id','due_date','status']),
 'meal_plans': ('meal_plans', ['plan_date','meal_type','recipe_id','servings','notes']),
 'daily_meals': ('daily_meals', ['plan_date','recipe_id','batch_id','status','notified_date','confirmed_at']),
 'shopping_items': ('shopping_items', ['name','checked','source']),
 'ingredients': ('meal_ingredients', ['name','photo_data','calories_kcal','calories_basis','quantity_left','quantity_unit','notes']),
}

INGREDIENT_UNITS = {'g', 'kg', 'ml', 'l', 'pcs'}
INGREDIENT_CALORIE_BASES = {'100g', '100ml', 'item'}
INGREDIENT_PHOTO_MAX_BYTES = 800 * 1024


def _normalize_ingredient_photo(value: Any) -> str:
    raw = str(value or '').strip()
    if not raw:
        return ''
    match = re.fullmatch(r'data:image/(jpeg|png|webp);base64,([A-Za-z0-9+/=\r\n]+)', raw)
    if not match:
        raise HTTPException(400, 'Ingredient photos must be JPG, PNG or WebP images.')
    mime, encoded = match.groups()
    try:
        content = base64.b64decode(re.sub(r'\s+', '', encoded), validate=True)
    except Exception:
        raise HTTPException(400, 'The selected ingredient photo is invalid.')
    if not content or len(content) > INGREDIENT_PHOTO_MAX_BYTES:
        raise HTTPException(400, 'Ingredient photos must be smaller than 800 KB after compression.')
    signatures = {
        'jpeg': content.startswith(b'\xff\xd8\xff'),
        'png': content.startswith(b'\x89PNG\r\n\x1a\n'),
        'webp': len(content) >= 12 and content[:4] == b'RIFF' and content[8:12] == b'WEBP',
    }
    if not signatures.get(mime, False):
        raise HTTPException(400, 'The photo contents do not match the image format.')
    return f'data:image/{mime};base64,{base64.b64encode(content).decode("ascii")}'


def _normalize_ingredient_payload(data: dict[str, Any], *, existing: dict[str, Any] | None = None) -> dict[str, Any]:
    merged = dict(existing or {})
    merged.update(data or {})
    name = str(merged.get('name') or '').strip()
    if not name:
        raise HTTPException(400, 'Ingredient name is required.')
    if len(name) > 100:
        raise HTTPException(400, 'Ingredient names must be 100 characters or fewer.')
    unit = str(merged.get('quantity_unit') or 'g').strip().lower()
    if unit not in INGREDIENT_UNITS:
        raise HTTPException(400, 'Choose g, kg, ml, l or pcs for the quantity unit.')
    default_basis = 'item' if unit == 'pcs' else '100ml' if unit in ('ml', 'l') else '100g'
    basis = str(merged.get('calories_basis') or default_basis).strip().lower()
    if basis not in INGREDIENT_CALORIE_BASES:
        raise HTTPException(400, 'Choose calories per 100 g, per 100 ml or per item.')
    try:
        quantity = float(merged.get('quantity_left', 0) or 0)
        if not math.isfinite(quantity) or quantity < 0 or quantity > 1_000_000_000:
            raise ValueError()
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(400, 'Quantity left must be a finite, non-negative number.')
    raw_kcal = merged.get('calories_kcal')
    if raw_kcal in ('', None):
        kcal = None
    else:
        try:
            kcal = float(raw_kcal)
            if not math.isfinite(kcal) or not 0 <= kcal <= 10000:
                raise ValueError()
        except (TypeError, ValueError, OverflowError):
            raise HTTPException(400, 'Calories must be between 0 and 10,000 kcal.')
    photo = _normalize_ingredient_photo(merged.get('photo_data', ''))
    notes = str(merged.get('notes') or '').strip()[:500]
    return {
        'name': name,
        'photo_data': photo,
        'calories_kcal': kcal,
        'calories_basis': basis,
        'quantity_left': round(quantity, 3),
        'quantity_unit': unit,
        'notes': notes,
    }


def _ingredient_remaining_kcal(ingredient: dict[str, Any]) -> float | None:
    kcal = ingredient.get('calories_kcal')
    if kcal is None:
        return None
    quantity = float(ingredient.get('quantity_left') or 0)
    unit = str(ingredient.get('quantity_unit') or 'g')
    basis = str(ingredient.get('calories_basis') or '100g')
    if basis == 'item':
        return round(quantity * float(kcal), 1) if unit == 'pcs' else None
    if basis == '100ml':
        return round(quantity * (10 if unit == 'l' else 1) / 100 * float(kcal), 1) if unit in ('ml', 'l') else None
    if basis == '100g':
        return round(quantity * (1000 if unit == 'kg' else 1) / 100 * float(kcal), 1) if unit in ('g', 'kg') else None
    return None


def _worker_heartbeat(name: str, *, phase: str = 'working', successful: bool = False) -> None:
    """Record a lightweight heartbeat and the last completed worker cycle."""
    now = clock.time()
    stamp = datetime.now().astimezone().isoformat(timespec='seconds')
    health = SYSTEM_RUNTIME.setdefault('worker_health', {}).setdefault(name, {
        'restart_count': 0,
        'iteration_count': 0,
        'last_success_at': None,
        'last_success_epoch': None,
        'last_error_at': None,
        'last_error': None,
    })
    health.update({
        'status': 'running',
        'phase': str(phase or 'working')[:80],
        'last_heartbeat_at': stamp,
        'last_heartbeat_epoch': now,
        'stale_after_seconds': WORKER_STALE_AFTER_SECONDS,
    })
    if phase not in ('idle', 'starting', 'recovering'):
        health['iteration_count'] = int(health.get('iteration_count') or 0) + 1
    if successful:
        health['last_success_at'] = stamp
        health['last_success_epoch'] = now
        health['last_error'] = None
    SYSTEM_RUNTIME.setdefault('background_tasks', {})[name] = 'running'


def _worker_mark_error(name: str, exc: BaseException, *, phase: str = 'error') -> None:
    """Keep a redacted summary of a handled worker error for diagnostics."""
    now = clock.time()
    health = SYSTEM_RUNTIME.setdefault('worker_health', {}).setdefault(name, {})
    health.update({
        'status': 'running',
        'phase': str(phase or 'error')[:80],
        'last_error_at': datetime.now().astimezone().isoformat(timespec='seconds'),
        'last_error_epoch': now,
        'last_error': _redact_sensitive_text(f'{type(exc).__name__}: {exc}')[:600],
    })


async def _worker_sleep(name: str, seconds: float, *, last_cycle_succeeded: bool = False) -> None:
    """Sleep without losing liveness: refresh worker heartbeat while idle."""
    deadline = clock.monotonic() + max(0.0, float(seconds))
    first = True
    while True:
        remaining = deadline - clock.monotonic()
        _worker_heartbeat(name, phase='idle', successful=(first and last_cycle_succeeded))
        first = False
        if remaining <= 0:
            return
        await asyncio.sleep(min(float(WORKER_HEARTBEAT_INTERVAL_SECONDS), remaining))


async def _supervise_background_service(
    name: str,
    worker,
    *,
    retry_delay: float = 10.0,
    stale_after: float | None = None,
    heartbeat_check_interval: float | None = None,
) -> None:
    """Restart failed or heartbeat-stalled workers, with visible recovery state."""
    stale_limit = max(0.05, float(stale_after or WORKER_STALE_AFTER_SECONDS))
    check_interval = max(0.05, float(heartbeat_check_interval or min(15.0, WORKER_HEARTBEAT_INTERVAL_SECONDS)))
    while True:
        worker_task = None
        try:
            health = SYSTEM_RUNTIME.setdefault('worker_health', {}).setdefault(name, {})
            health.setdefault('restart_count', 0)
            _worker_heartbeat(name, phase='starting')
            worker_task = asyncio.create_task(worker(), name=f'{name}-run')
            while True:
                done, _ = await asyncio.wait({worker_task}, timeout=check_interval)
                if done:
                    await worker_task
                    raise RuntimeError('The background worker returned unexpectedly.')
                current = SYSTEM_RUNTIME.setdefault('worker_health', {}).get(name, {})
                last_heartbeat = float(current.get('last_heartbeat_epoch') or 0)
                age = max(0.0, clock.time() - last_heartbeat) if last_heartbeat else stale_limit + 1
                if age > stale_limit:
                    raise TimeoutError(f'No heartbeat received for {age:.0f} seconds (limit {stale_limit:.0f}s).')
        except asyncio.CancelledError:
            if worker_task and not worker_task.done():
                worker_task.cancel()
                await asyncio.gather(worker_task, return_exceptions=True)
            SYSTEM_RUNTIME.setdefault('background_tasks', {})[name] = 'stopped'
            SYSTEM_RUNTIME.setdefault('worker_health', {}).setdefault(name, {})['status'] = 'stopped'
            raise
        except Exception as exc:
            if worker_task and not worker_task.done():
                worker_task.cancel()
                try:
                    await asyncio.wait_for(worker_task, timeout=WORKER_RECOVERY_TIMEOUT_SECONDS)
                except (asyncio.CancelledError, Exception):
                    pass
            health = SYSTEM_RUNTIME.setdefault('worker_health', {}).setdefault(name, {})
            health['status'] = 'recovering'
            health['phase'] = 'recovering'
            health['last_error_at'] = datetime.now().astimezone().isoformat(timespec='seconds')
            health['last_error_epoch'] = clock.time()
            health['last_error'] = _redact_sensitive_text(f'{type(exc).__name__}: {exc}')[:600]
            health['restart_count'] = int(health.get('restart_count') or 0) + 1
            SYSTEM_RUNTIME.setdefault('background_tasks', {})[name] = 'recovering'
            _record_system_event('error', 'background-task', f'Background service {name} failed or stopped heartbeating; restarting.', health['last_error'])
            _LOGGER.exception('Background service %s failed or stopped heartbeating; retrying in %.0f seconds', name, retry_delay)
            try:
                await asyncio.wait_for(
                    _notify_mikasa_system_event('service error', f'The {name} background service failed or stopped responding and is restarting automatically. Check Application Health & Diagnostics if it continues.', dedupe_key='background:' + name),
                    timeout=8.0,
                )
            except asyncio.CancelledError:
                SYSTEM_RUNTIME.setdefault('background_tasks', {})[name] = 'stopped'
                raise
            except Exception:
                pass
            await asyncio.sleep(max(0.1, retry_delay))


def _system_resource_probe() -> dict[str, Any]:
    """Probe database connectivity and storage without blocking the event loop."""
    started = clock.perf_counter()
    with connect() as c:
        c.execute('SELECT 1').fetchone()
    connection_ms = round((clock.perf_counter() - started) * 1000, 2)
    usage = shutil.disk_usage(DB.parent)
    free_percent = round((usage.free / usage.total) * 100, 1) if usage.total else None
    if usage.free < 128 * 1024 * 1024 or (free_percent is not None and free_percent < 2):
        storage_status = 'critical'
    elif usage.free < 512 * 1024 * 1024 or (free_percent is not None and free_percent < 5):
        storage_status = 'low'
    else:
        storage_status = 'healthy'
    return {
        'database_status': 'healthy',
        'database_connection_ms': connection_ms,
        'storage_status': storage_status,
        'storage_total_bytes': int(usage.total),
        'storage_used_bytes': int(usage.used),
        'free_disk_bytes': int(usage.free),
        'free_disk_percent': free_percent,
        'last_probe_at': datetime.now().astimezone().isoformat(timespec='seconds'),
    }


async def system_health_loop() -> None:
    """Continuously sample SQLite and disk capacity, recording only state changes."""
    while True:
        _worker_heartbeat('system-health', phase='resource-probe')
        probe_ok = True
        try:
            result = await asyncio.to_thread(_system_resource_probe)
            resource = SYSTEM_RUNTIME.setdefault('resource_health', {})
            previous_database = resource.get('database_status')
            previous_storage = resource.get('storage_status')
            resource.update(result)
            if result['storage_status'] != previous_storage:
                severity = 'error' if result['storage_status'] == 'critical' else 'warning' if result['storage_status'] == 'low' else 'info'
                if previous_storage is not None or severity != 'info':
                    _record_system_event(severity, 'storage', f'Storage capacity is {result["storage_status"]}.', f'{result["free_disk_percent"]}% free · {result["free_disk_bytes"]} bytes available.')
                if result['storage_status'] in ('low', 'critical') and previous_storage != result['storage_status']:
                    try:
                        await asyncio.wait_for(_notify_mikasa_system_event('storage warning', f'XROB storage is {result["storage_status"]}: {result["free_disk_percent"]}% free. Remove old files or increase the add-on storage before it fills.', dedupe_key='storage:' + result['storage_status']), timeout=8.0)
                    except Exception:
                        pass
            if previous_database not in (None, 'healthy'):
                _record_system_event('info', 'database', 'SQLite connectivity recovered.', f'Response time: {result["database_connection_ms"]} ms.')
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            probe_ok = False
            resource = SYSTEM_RUNTIME.setdefault('resource_health', {})
            previous_database = resource.get('database_status')
            resource.update({
                'database_status': 'needs_attention',
                'database_error': _redact_sensitive_text(f'{type(exc).__name__}: {exc}')[:300],
                'last_probe_at': datetime.now().astimezone().isoformat(timespec='seconds'),
            })
            _worker_mark_error('system-health', exc, phase='database-probe-error')
            if previous_database != 'needs_attention':
                _record_system_event('error', 'database', 'SQLite connectivity check failed.', resource['database_error'])
                try:
                    await asyncio.wait_for(_notify_mikasa_system_event('database warning', 'XROB could not complete its SQLite connectivity check. Check Application Health & Diagnostics and the add-on logs.', dedupe_key='database-connectivity'), timeout=8.0)
                except Exception:
                    pass
        await _worker_sleep('system-health', 60, last_cycle_succeeded=probe_ok)


@asynccontextmanager
async def lifespan(app):
    if AUTH_CONFIGURATION_ERROR:
        raise RuntimeError(AUTH_CONFIGURATION_ERROR)
    init_db()
    _retire_legacy_mikasa_runtime_file()
    # The first daily snapshot is created after migrations, then verified through a temporary restore.
    if AUTO_BACKUPS_ENABLED:
        try:
            _create_database_backup(force=False)
        except Exception as exc:
            _record_system_event('error', 'backup', 'Startup backup failed.', f'{type(exc).__name__}: {exc}')
            _LOGGER.exception('Startup backup failed')
    _record_mikasa_learning_persona_version(str(getattr(mikasa_persona, 'PERSONA_VERSION', 'unknown')))
    try:
        maintain_meal_schedule()
    except Exception as exc:
        _record_system_event('warning', 'meal-scheduler', 'Initial meal schedule maintenance failed.', str(exc))
        _LOGGER.exception('Initial meal schedule maintenance failed')
    background = [
        asyncio.create_task(_supervise_background_service('meal-schedule', meal_schedule_loop), name='meal-schedule'),
        asyncio.create_task(_supervise_background_service('routine-ha-actions', routine_ha_action_loop), name='routine-ha-actions'),
        asyncio.create_task(_supervise_background_service('finance-recurring', finance_recurring_loop), name='finance-recurring'),
        asyncio.create_task(_supervise_background_service('automatic-backups', _automatic_backup_loop), name='automatic-backups'),
        asyncio.create_task(_supervise_background_service('energy-sampler', _energy_sampler_loop), name='energy-sampler'),
        asyncio.create_task(_supervise_background_service('solar-forecast', _solar_forecast_loop), name='solar-forecast'),
        asyncio.create_task(_supervise_background_service('system-health', system_health_loop), name='system-health'),
    ]
    if TOKEN and ALLOWED_CHAT:
        background.extend([
            asyncio.create_task(_supervise_background_service('telegram-poll', telegram_poll), name='telegram-poll'),
            asyncio.create_task(_supervise_background_service('reminders', reminder_loop), name='reminders'),
        ])
    elif TOKEN:
        _LOGGER.warning('Telegram token is set but allowed chat ID is empty; bot disabled for safety.')
    SYSTEM_RUNTIME['started_at'] = datetime.now().astimezone().isoformat(timespec='seconds')
    SYSTEM_RUNTIME['ready'] = False
    SYSTEM_RUNTIME['background_tasks'] = {task.get_name(): 'running' for task in background}
    for task in background:
        def _on_task_done(done, task_name=task.get_name()):
            if done.cancelled():
                SYSTEM_RUNTIME['background_tasks'][task_name] = 'stopped'
                return
            error = done.exception()
            if error is not None:
                SYSTEM_RUNTIME['background_tasks'][task_name] = 'failed'
                _record_system_event('error', 'background-task', f'Background service {task_name} stopped unexpectedly.', f'{type(error).__name__}: {error}')
                _LOGGER.error('Background service %s stopped unexpectedly', task_name, exc_info=(type(error), error, error.__traceback__))
                try:
                    asyncio.get_running_loop().create_task(_notify_mikasa_system_event('service error', f'The {task_name} background service stopped unexpectedly. Check Application Health & Diagnostics.', dedupe_key='background:' + task_name))
                except RuntimeError:
                    pass
            else:
                SYSTEM_RUNTIME['background_tasks'][task_name] = 'stopped'
        task.add_done_callback(_on_task_done)
    if TOKEN and ALLOWED_CHAT:
        sent = await _notify_mikasa_system_event('started', f'XROB Assistant {APP_VERSION} is online. Database initialized; automatic backups are {"enabled" if AUTO_BACKUPS_ENABLED else "disabled"}. Open Application Health & Diagnostics for the current status.', dedupe_key='startup:' + str(SYSTEM_RUNTIME['started_at']))
        _record_system_event('info', 'startup', 'Application started.', f'Telegram startup notice sent: {sent}')
    else:
        _record_system_event('info', 'startup', 'Application started.', 'Telegram notifications are not configured.')
    SYSTEM_RUNTIME['ready'] = True
    try:
        yield
    finally:
        SYSTEM_RUNTIME['ready'] = False
        for task in background:
            task.cancel()
        if background:
            await asyncio.gather(*background, return_exceptions=True)

app = FastAPI(title='XROB Assistant API', version=APP_VERSION, lifespan=lifespan, docs_url=None, redoc_url=None)
app.mount('/static', StaticFiles(directory=WWW), name='static')


def _apply_security_and_cache_headers(request: Request, response: Response) -> Response:
    """Apply the same browser protections to normal and authentication-gate responses."""
    path = request.url.path
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers['Referrer-Policy'] = 'no-referrer' if path.startswith('/api/routines/nfc/iphone/scan/') else response.headers.get('Referrer-Policy', 'same-origin')
    response.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
    response.headers.setdefault('Permissions-Policy', 'camera=(), microphone=(), geolocation=()')
    # Hash every inline script served in index.html. This keeps the single-file
    # dashboard self-contained while avoiding unsafe-inline scripts.
    script_sources = ["'self'"]
    if path in {'/', '/login'}:
        try:
            page = (WWW / 'index.html').read_bytes()
            inline_scripts = re.findall(rb'<script\b([^>]*)>(.*?)</script\s*>', page, flags=re.I | re.S)
            for attributes, script_body in inline_scripts:
                if re.search(rb'\bsrc\s*=', attributes, flags=re.I) or not script_body.strip():
                    continue
                digest = base64.b64encode(hashlib.sha256(script_body).digest()).decode('ascii')
                script_sources.append(f"'sha256-{digest}'")
        except OSError:
            # The page route will return the normal file error; never weaken CSP.
            pass
    response.headers['Content-Security-Policy'] = (
        "default-src 'self'; script-src " + ' '.join(script_sources) + "; "
        "style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; "
        "object-src 'none'; base-uri 'self'; frame-ancestors 'self'"
    )
    if path == '/' or path.startswith('/api/'):
        response.headers['Cache-Control'] = 'no-store'
    return response


def _request_has_same_origin(request: Request) -> bool:
    """Require browser write requests to originate from this exact host."""
    fetch_site = str(request.headers.get('sec-fetch-site') or '').strip().lower()
    if fetch_site and fetch_site != 'same-origin':
        return False
    expected_host = str(request.headers.get('host') or '').strip().lower()
    origin = str(request.headers.get('origin') or '').strip()
    referer = str(request.headers.get('referer') or '').strip()
    candidate = origin or referer
    if candidate:
        try:
            parsed = urlparse(candidate)
            return parsed.scheme in {'http', 'https'} and bool(parsed.netloc) and parsed.netloc.lower() == expected_host
        except Exception:
            return False
    return fetch_site == 'same-origin'


@app.middleware('http')
async def add_security_and_cache_headers(request, call_next):
    request_id = uuid.uuid4().hex[:16]
    request.state.request_id = request_id
    SYSTEM_RUNTIME['request_count'] = int(SYSTEM_RUNTIME.get('request_count') or 0) + 1
    SYSTEM_RUNTIME['last_request_at'] = datetime.now().astimezone().isoformat(timespec='seconds')
    path = request.url.path
    if request.method.upper() in {'POST', 'PUT', 'PATCH', 'DELETE'} and path.startswith('/api/'):
        # The iPhone Shortcuts endpoint is protected by its own high-entropy
        # XROB NFC token and may not send browser Origin/Fetch-Metadata headers.
        if path != '/api/routines/nfc/iphone/complete' and not _request_has_same_origin(request):
            response = JSONResponse({'detail': 'Cross-site request rejected. Reload XROB and try again.'}, status_code=403)
            response = _apply_security_and_cache_headers(request, response)
            response.headers['X-Request-ID'] = request_id
            return response
    if AUTH_ENABLED:
        # Only the logo and PWA manifest are intentionally public static assets.
        # Do not let /static/index.html bypass the dashboard login page.
        public_static = path in {'/static/xrob-logo.png', '/static/manifest.webmanifest'}
        allowed = path in {'/login', '/healthz', '/readyz', '/api/auth/login', '/api/auth/session', '/api/routines/nfc/iphone/complete'} or path.startswith('/api/routines/nfc/iphone/scan/') or public_static
        authenticated = _validate_auth_session(request.cookies.get(SESSION_COOKIE_NAME))
        if not allowed and not authenticated:
            if path == '/' or (not path.startswith('/api/') and request.method == 'GET'):
                response = RedirectResponse('/login', status_code=303)
            else:
                response = JSONResponse({'detail': 'Authentication required.'}, status_code=401)
            response = _apply_security_and_cache_headers(request, response)
            response.headers['X-Request-ID'] = request_id
            return response
        if path == '/login' and authenticated:
            response = _apply_security_and_cache_headers(request, RedirectResponse('/', status_code=303))
            response.headers['X-Request-ID'] = request_id
            return response
    try:
        response = await call_next(request)
    except Exception:
        # The registered exception handler logs and reports the error; middleware
        # still allows Starlette's error handling to produce the 500 response.
        raise
    response.headers['X-Request-ID'] = request_id
    return _apply_security_and_cache_headers(request, response)


@app.get('/login')
def login_page():
    if not AUTH_ENABLED:
        return RedirectResponse('/', status_code=303)
    return FileResponse(WWW / 'index.html', headers={'Cache-Control': 'no-store'})


@app.get('/api/auth/session')
def auth_session(request: Request):
    return {'enabled': AUTH_ENABLED, 'authenticated': (not AUTH_ENABLED) or _validate_auth_session(request.cookies.get(SESSION_COOKIE_NAME)), 'expires_in_seconds': SESSION_MAX_AGE_SECONDS}


@app.post('/api/auth/login')
async def auth_login(payload: Payload, request: Request, response: Response, background_tasks: BackgroundTasks):
    if not AUTH_ENABLED:
        return {'authenticated': True, 'enabled': False}
    client_key = (request.client.host if request.client else 'unknown')[:80]
    if not _auth_attempt_allowed(client_key):
        raise HTTPException(429, 'Too many login attempts. Wait five minutes and try again.')
    username = str(payload.data.get('username') or '')
    password = str(payload.data.get('password') or '')
    valid_user = hmac.compare_digest(username.encode(), LOGIN_USERNAME.encode())
    if _GENERATED_LOGIN and _BOOTSTRAP_LOGIN_SALT and _BOOTSTRAP_LOGIN_HASH:
        submitted_hash = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), _BOOTSTRAP_LOGIN_SALT, _BOOTSTRAP_LOGIN_ITERATIONS)
        valid_password = hmac.compare_digest(submitted_hash, _BOOTSTRAP_LOGIN_HASH)
    else:
        valid_password = hmac.compare_digest(password.encode(), LOGIN_PASSWORD.encode())
    if not (valid_user and valid_password):
        _record_auth_failure(client_key)
        _record_system_event('warning', 'authentication', 'Failed login attempt.', f'Client: {client_key}')
        raise HTTPException(401, 'The username or password is incorrect.')
    _AUTH_ATTEMPTS.pop(client_key, None)
    device = _register_auth_device(payload.data, request)
    response.set_cookie(SESSION_COOKIE_NAME, _issue_auth_session(device['device_id']), max_age=SESSION_MAX_AGE_SECONDS, httponly=True, secure=(request.url.scheme == 'https' or str(request.headers.get('x-forwarded-proto') or '').split(',')[0].strip().lower() == 'https'), samesite='strict', path='/')
    response.set_cookie(_DEVICE_COOKIE_NAME, device['device_key'], max_age=365*24*60*60, httponly=True, secure=(request.url.scheme == 'https' or str(request.headers.get('x-forwarded-proto') or '').split(',')[0].strip().lower() == 'https'), samesite='strict', path='/')
    _record_system_event('info', 'authentication', 'Successful login.',
                         f'Client: {client_key}; device_id={device["device_id"]}; MAC={device["mac_address"] or "unavailable"}; browser={device["browser_label"]}')
    if device['is_new']:
        mac_line = f'MAC address: {device["mac_address"]} (best-effort local network lookup).' if device['mac_address'] else 'MAC address: unavailable from this network path. I recorded this browser using its private browser ID instead.'
        summary = (
            f'A new device/browser just signed in to XROB.\n'
            f'Device #{device["device_id"]}: {device["browser_label"]}\n'
            f'Client IP: {device["ip"] or "unavailable"}\n'
            f'{mac_line}\n\n'
            f'Would you like to name it? Reply with /name_device {device["device_id"]} My iPhone. '
            f'You can also rename any saved device in XROB → Settings → Recognized devices.'
        )
        # Never make sign-in wait for Telegram networking; send the alert after
        # the successful login response has been returned to the browser.
        background_tasks.add_task(
            _notify_mikasa_system_event, 'new device login', summary,
            dedupe_key=f'new-auth-device:{device["device_id"]}'
        )
    return {'authenticated': True, 'expires_in_seconds': SESSION_MAX_AGE_SECONDS,
            'device': {'id': device['device_id'], 'new': device['is_new'], 'label': device['browser_label'],
                       'mac_available': bool(device['mac_address'])}}


@app.get('/api/auth/devices')
def list_auth_devices(request: Request):
    current_raw = str(request.cookies.get(_DEVICE_COOKIE_NAME) or '').strip()
    current_hash = hashlib.sha256(current_raw.encode('utf-8')).hexdigest() if current_raw else ''
    now = int(clock.time())
    fingerprint = _credential_fingerprint()
    with connect() as c:
        records = c.execute(
            "SELECT d.*,"
            "CASE WHEN EXISTS(SELECT 1 FROM auth_device_identifiers i WHERE i.device_id=d.id AND i.identifier_hash=?) THEN 1 ELSE 0 END AS is_current,"
            "(SELECT COUNT(*) FROM auth_sessions s WHERE s.device_id=d.id AND s.expires_at>? AND s.credential_fingerprint=?) AS active_sessions "
            "FROM auth_devices d ORDER BY d.last_seen_at DESC,d.id DESC LIMIT 40",
            (current_hash, now, fingerprint),
        ).fetchall()
    return {'devices': [
        {'id': int(row['id']), 'name': str(row['name'] or ''),
         'browser_label': str(row['browser_label'] or 'Unknown browser'),
         'mac_address': str(row['mac_address'] or ''),
         'first_ip': str(row['first_ip'] or ''), 'last_ip': str(row['last_ip'] or ''),
         'first_seen_at': str(row['first_seen_at'] or ''), 'last_seen_at': str(row['last_seen_at'] or ''),
         'login_count': int(row['login_count'] or 0), 'is_current': bool(row['is_current']),
         'active_sessions': int(row['active_sessions'] or 0)}
        for row in records
    ]}


@app.post('/api/auth/devices/{device_id}/revoke')
def revoke_auth_device_sessions(device_id: int, request: Request):
    """Revoke every server-side session for one recognized device, preserving its history."""
    current_raw = str(request.cookies.get(_DEVICE_COOKIE_NAME) or '').strip()
    current_hash = hashlib.sha256(current_raw.encode('utf-8')).hexdigest() if current_raw else ''
    now = int(clock.time())
    fingerprint = _credential_fingerprint()
    with connect() as c:
        device = c.execute('SELECT id FROM auth_devices WHERE id=?', (int(device_id),)).fetchone()
        if device is None:
            raise HTTPException(404, 'Recognized device not found.')
        is_current = bool(current_hash and c.execute(
            'SELECT 1 FROM auth_device_identifiers WHERE device_id=? AND identifier_hash=? LIMIT 1',
            (int(device_id), current_hash),
        ).fetchone())
        active_count = int(c.execute(
            'SELECT COUNT(*) FROM auth_sessions WHERE device_id=? AND expires_at>? AND credential_fingerprint=?',
            (int(device_id), now, fingerprint),
        ).fetchone()[0] or 0)
        # Remove expired and stale-fingerprint rows for this device too. The device
        # and its identifier remain, so its name and login history are preserved.
        c.execute('DELETE FROM auth_sessions WHERE device_id=?', (int(device_id),))
    return {'ok': True, 'device_id': int(device_id), 'revoked_sessions': active_count,
            'current_device': is_current, 'device_history_preserved': True}


@app.patch('/api/auth/devices/{device_id}')
def rename_auth_device(device_id: int, payload: Payload):
    name = _rename_auth_device(device_id, payload.data.get('name') or '')
    return {'ok': True, 'id': int(device_id), 'name': name}


@app.post('/api/auth/logout')
def auth_logout(request: Request, response: Response):
    _revoke_auth_session(request.cookies.get(SESSION_COOKIE_NAME))
    response.delete_cookie(SESSION_COOKIE_NAME, path='/', httponly=True, samesite='strict')
    # Keep the non-authenticating device identifier across logout. It contains
    # no session authority; retaining it lets XROB recognize the same device
    # after sign-out even when browser localStorage is blocked.
    return {'authenticated': False}


@app.exception_handler(Exception)
async def handle_unexpected_exception(request: Request, exc: Exception):
    trace = _redact_sensitive_text(''.join(traceback.format_exception(type(exc), exc, exc.__traceback__))[-5500:])
    request_id = getattr(request.state, 'request_id', uuid.uuid4().hex[:16])
    message = f'{request.method} {request.url.path} failed: {type(exc).__name__} [request {request_id}]'
    _LOGGER.error('%s\n%s', message, trace)
    _record_system_event('error', 'http', message, trace)
    await _notify_mikasa_system_event('application error', f'{request.method} {request.url.path} failed with {type(exc).__name__}. Check Application Health & Diagnostics and the add-on log for the technical details.', dedupe_key='http-error:' + request.url.path + ':' + type(exc).__name__)
    return JSONResponse({'detail': 'An unexpected application error occurred. The event was recorded; check Application Health & Diagnostics.', 'request_id': request_id}, status_code=500, headers={'X-Request-ID': request_id})


@app.exception_handler(HTTPException)
async def handle_http_exception(request: Request, exc: HTTPException):
    if int(exc.status_code) >= 500:
        message = f'{request.method} {request.url.path} returned HTTP {exc.status_code}.'
        detail = _redact_sensitive_text(exc.detail or 'Internal server error')
        _LOGGER.error('%s %s', message, detail)
        _record_system_event('error', 'http', message, detail)
        await _notify_mikasa_system_event('application error', f'{request.method} {request.url.path} returned HTTP {exc.status_code}. Check Application Health & Diagnostics and the add-on log.', dedupe_key='http-status:' + request.url.path + ':' + str(exc.status_code))
    return JSONResponse({'detail': exc.detail}, status_code=exc.status_code, headers=exc.headers)


@app.post('/api/system/client-error')
async def report_client_error(payload: Payload, request: Request):
    data = payload.data
    message = _redact_sensitive_text(re.sub(r'[\r\n\t]+', ' ', str(data.get('message') or 'Unknown browser error')).strip())[:500]
    source = _redact_sensitive_text(re.sub(r'[\r\n\t]+', ' ', str(data.get('source') or 'browser')).strip())[:240]
    stack = _redact_sensitive_text(data.get('stack') or '')[:2000]
    fingerprint = hashlib.sha256((message + '|' + source).encode()).hexdigest()[:16]
    _record_system_event('error', 'browser', message, f'Source: {source}\n{stack}')
    await _notify_mikasa_system_event('application error', f'The XROB browser interface reported an error: {message}. Open Application Health & Diagnostics for details.', dedupe_key='browser-error:' + fingerprint)
    return {'recorded': True}


@app.get('/')
def home():
    return FileResponse(WWW/'index.html', headers={'Cache-Control': 'no-store'})


def _persona_health_check() -> tuple[bool, str]:
    missing = [name for name in _MIKASA_REQUIRED_API if not hasattr(mikasa_persona, name)]
    exports = tuple(getattr(mikasa_persona, 'MIKASA_ENGINE_EXPORTS', ()))
    if missing or not exports or any(not callable(getattr(mikasa_persona, name, None)) for name in exports):
        return False, 'Mikasa persona API is incomplete.'
    return True, str(getattr(mikasa_persona, 'PERSONA_VERSION', 'unknown'))


def _readiness_snapshot() -> dict[str, Any]:
    database_ok = False
    database_detail = 'unavailable'
    try:
        with connect() as c:
            result = c.execute('PRAGMA quick_check').fetchone()
            database_detail = str(result[0]) if result else 'unknown'
            database_ok = database_detail.lower() == 'ok'
    except Exception as exc:
        database_detail = f'{type(exc).__name__}: check failed'
    persona_ok, persona_detail = _persona_health_check()
    tasks = dict(SYSTEM_RUNTIME.get('background_tasks') or {})
    worker_health = dict(SYSTEM_RUNTIME.get('worker_health') or {})
    now = clock.time()
    not_running: dict[str, str] = {}
    stale_workers: dict[str, int] = {}
    for name, state in tasks.items():
        details = worker_health.get(name) or {}
        heartbeat = float(details.get('last_heartbeat_epoch') or 0)
        stale_after = max(1.0, float(details.get('stale_after_seconds') or WORKER_STALE_AFTER_SECONDS))
        age = max(0.0, now - heartbeat) if heartbeat else stale_after + 1
        if state != 'running':
            not_running[name] = state
        elif age > stale_after:
            not_running[name] = 'stale'
            stale_workers[name] = int(age)
    workers_ok = bool(tasks) and not not_running
    ready_flag = bool(SYSTEM_RUNTIME.get('ready'))
    return {
        'ready': bool(ready_flag and database_ok and persona_ok and workers_ok),
        'application_ready': ready_flag,
        'database_ok': database_ok,
        'database_integrity': database_detail,
        'persona_ok': persona_ok,
        'persona_version': persona_detail,
        'background_workers_ok': workers_ok,
        'background_workers': tasks,
        'worker_health': worker_health,
        'workers_not_running': not_running,
        'workers_stale': stale_workers,
    }


@app.get('/healthz')
def liveness_probe():
    # Minimal unauthenticated liveness probe for container orchestration.
    return {'status': 'ok', 'app': 'XROB Assistant', 'version': APP_VERSION}


@app.get('/readyz')
def readiness_probe():
    # Deliberately expose only readiness, not private diagnostics.
    snapshot = _readiness_snapshot()
    if not snapshot['ready']:
        raise HTTPException(503, 'XROB is starting or one of its core services needs attention.')
    return {'status': 'ready', 'version': APP_VERSION}


@app.get('/api/health/database')
def database_health():
    """Fast, read-only SQLite availability probe for the shared topbar.

    Use a short probe-specific busy timeout so the status indicator can report
    a blocked/unavailable database promptly. Normal application operations keep
    the longer 30-second timeout to ride out brief concurrent writes.
    """
    started = clock.perf_counter()
    probe = None
    probe_timeout_ms = 2000
    try:
        # mode=rw is deliberate: a missing DB must be reported as unavailable,
        # not silently created as an empty file by a health check.
        database_uri = DB.resolve().as_uri() + '?mode=rw'
        probe = sqlite3.connect(database_uri, uri=True, timeout=probe_timeout_ms / 1000)
        probe.execute(f'PRAGMA busy_timeout={probe_timeout_ms}')
        probe.execute('SELECT 1').fetchone()
    except sqlite3.Error as exc:
        _LOGGER.warning('Local database health probe failed (%s).', type(exc).__name__)
        raise HTTPException(503, 'The local database is temporarily unavailable.') from None
    finally:
        if probe is not None:
            probe.close()
    elapsed_ms = round((clock.perf_counter() - started) * 1000, 2)
    return {
        'status': 'ok',
        'database': 'connected',
        'database_status': 'healthy',
        'connection_ms': elapsed_ms,
        'probe_timeout_ms': probe_timeout_ms,
        'busy_timeout_ms': SQLITE_BUSY_TIMEOUT_MS,
        'checked_at': datetime.now().astimezone().isoformat(timespec='seconds'),
    }


@app.get('/api/health')
def health():
    try:
        db_started = clock.perf_counter()
        with connect() as c:
            c.execute('SELECT 1').fetchone()
        db_connection_ms = round((clock.perf_counter() - db_started) * 1000, 2)
        snapshot = _readiness_snapshot()
        return {
            'status': 'ok', 'app': 'XROB Assistant', 'version': APP_VERSION,
            'release_channel': APP_RELEASE_CHANNEL, 'database': 'connected',
            'database_status': 'healthy', 'database_connection_ms': db_connection_ms,
            'database_busy_timeout_ms': SQLITE_BUSY_TIMEOUT_MS,
            'sqlite_version': sqlite3.sqlite_version,
            'mikasa_persona_version': getattr(mikasa_persona, 'PERSONA_VERSION', 'unknown'),
            'mikasa_persona_source': MIKASA_PERSONA_SOURCE,
            'ready': snapshot['ready'], 'background_workers_ok': snapshot['background_workers_ok'],
        }
    except Exception:
        raise HTTPException(503, 'Database check failed. See the add-on log for details.')


@app.get('/api/system/diagnostics')
def system_diagnostics():
    """Safe operational diagnostics; never returns bot tokens or private records."""
    database_ok = False
    integrity = 'not checked'
    db_connection_ms = None
    db_check_ms = None
    db_error = None
    db_started = clock.perf_counter()
    try:
        with connect() as c:
            db_connection_ms = round((clock.perf_counter() - db_started) * 1000, 2)
            check_started = clock.perf_counter()
            result = c.execute('PRAGMA quick_check').fetchone()
            db_check_ms = round((clock.perf_counter() - check_started) * 1000, 2)
            integrity = str(result[0]) if result else 'unknown'
            database_ok = integrity.lower() == 'ok'
    except Exception as exc:
        db_error = _redact_sensitive_text(f'{type(exc).__name__}: {exc}')[:300]
        integrity = 'failed — inspect add-on logs'
    backup = _latest_database_backup()
    snapshot = _readiness_snapshot()
    try:
        db_size = DB.stat().st_size if DB.exists() else 0
        wal_path = Path(str(DB) + '-wal')
        shm_path = Path(str(DB) + '-shm')
        wal_size = wal_path.stat().st_size if wal_path.is_file() else 0
        shm_size = shm_path.stat().st_size if shm_path.is_file() else 0
    except OSError:
        db_size = wal_size = shm_size = 0
    storage_total = storage_used = free_bytes = None
    try:
        usage = shutil.disk_usage(DB.parent)
        storage_total, storage_used, free_bytes = int(usage.total), int(usage.used), int(usage.free)
        free_percent = round((free_bytes / storage_total) * 100, 1) if storage_total else None
    except OSError:
        free_percent = None
    if free_bytes is None:
        storage_status = 'unknown'
    elif free_bytes < 128 * 1024 * 1024 or (free_percent is not None and free_percent < 2):
        storage_status = 'critical'
    elif free_bytes < 512 * 1024 * 1024 or (free_percent is not None and free_percent < 5):
        storage_status = 'low'
    else:
        storage_status = 'healthy'
    active_sessions = 0
    if AUTH_ENABLED:
        try:
            with connect() as c:
                active_sessions = int(c.execute('SELECT COUNT(*) FROM auth_sessions WHERE expires_at>? AND credential_fingerprint=?', (int(clock.time()), _credential_fingerprint())).fetchone()[0])
        except sqlite3.Error:
            active_sessions = -1
    core_ok = database_ok and snapshot['persona_ok'] and bool(SYSTEM_RUNTIME.get('ready')) and snapshot['background_workers_ok'] and storage_status == 'healthy'
    worker_health = {}
    now_epoch = clock.time()
    for name, details in (SYSTEM_RUNTIME.get('worker_health') or {}).items():
        detail = dict(details)
        last_heartbeat = float(detail.get('last_heartbeat_epoch') or 0)
        last_success = float(detail.get('last_success_epoch') or 0)
        detail['heartbeat_age_seconds'] = max(0, int(now_epoch - last_heartbeat)) if last_heartbeat else None
        detail['last_success_age_seconds'] = max(0, int(now_epoch - last_success)) if last_success else None
        detail.pop('last_heartbeat_epoch', None)
        detail.pop('last_success_epoch', None)
        detail.pop('last_error_epoch', None)
        worker_health[str(name)] = detail
    return {
        'app_version': APP_VERSION,
        'release_channel': APP_RELEASE_CHANNEL,
        'persona_version': str(getattr(mikasa_persona, 'PERSONA_VERSION', 'unknown')),
        'persona_source': MIKASA_PERSONA_SOURCE,
        'database_status': 'healthy' if database_ok else 'needs_attention',
        'database_integrity': integrity,
        'database_error': db_error or (SYSTEM_RUNTIME.get('resource_health') or {}).get('database_error'),
        'database_connection_ms': db_connection_ms,
        'database_check_ms': db_check_ms,
        'database_size_bytes': db_size,
        'database_wal_size_bytes': wal_size,
        'database_shm_size_bytes': shm_size,
        'database_total_size_bytes': db_size + wal_size + shm_size,
        'overall_status': 'healthy' if core_ok else 'degraded',
        'overall_status_detail': ('All core services are ready.' if core_ok else 'One or more core services, heartbeats or storage checks need attention.'),
        'ready': bool(SYSTEM_RUNTIME.get('ready')),
        'readiness': snapshot,
        'persona_status': 'healthy' if snapshot['persona_ok'] else 'needs_attention',
        'storage_status': storage_status,
        'active_sessions': active_sessions,
        'sqlite_version': sqlite3.sqlite_version,
        'backup_count': len(_database_backup_files()),
        'latest_backup': backup.name if backup else None,
        'latest_backup_modified': datetime.fromtimestamp(backup.stat().st_mtime).astimezone().isoformat(timespec='minutes') if backup else None,
        'free_disk_bytes': free_bytes,
        'storage_total_bytes': storage_total,
        'storage_used_bytes': storage_used,
        'free_disk_percent': free_percent,
        'resource_monitor': dict(SYSTEM_RUNTIME.get('resource_health') or {}),
        'telegram_configured': bool(TOKEN and ALLOWED_CHAT),
        'authentication_enabled': AUTH_ENABLED,
        'authentication_mode': 'generated-first-run' if _GENERATED_LOGIN else 'configured',
        'automatic_backups_enabled': AUTO_BACKUPS_ENABLED,
        'backup_retention': DATABASE_BACKUP_RETENTION,
        'last_backup_verification': SYSTEM_RUNTIME.get('last_backup_verification'),
        'started_at': SYSTEM_RUNTIME.get('started_at'),
        'background_tasks': dict(SYSTEM_RUNTIME.get('background_tasks') or {}),
        'worker_health': worker_health,
        'request_count': int(SYSTEM_RUNTIME.get('request_count') or 0),
        'last_request_at': SYSTEM_RUNTIME.get('last_request_at'),
        'log_file': 'xrob_runtime.log' if (DATA / 'xrob_runtime.log').is_file() else None,
    }


@app.get('/api/system/integrations')
async def system_integrations():
    """Check connected services without exposing tokens, private data or raw URLs."""
    import httpx

    checked_at = datetime.now().astimezone().isoformat(timespec='seconds')
    items: list[dict[str, Any]] = []

    # Home Assistant Core: use the Supervisor proxy, never a user-supplied URL.
    if not _ha_api_ready():
        items.append({
            'id': 'home_assistant', 'name': 'Home Assistant', 'status': 'not_configured',
            'message': 'Supervisor API access is not available to this add-on.',
            'latency_ms': None, 'checked_at': checked_at,
        })
    else:
        started = clock.perf_counter()
        try:
            await _ha_core_request('GET', 'config')
            items.append({
                'id': 'home_assistant', 'name': 'Home Assistant', 'status': 'healthy',
                'message': 'Home Assistant Core responded through the Supervisor API.',
                'latency_ms': round((clock.perf_counter() - started) * 1000, 1),
                'checked_at': checked_at,
            })
        except Exception as exc:
            _LOGGER.warning('Home Assistant integration health check failed (%s).', type(exc).__name__)
            items.append({
                'id': 'home_assistant', 'name': 'Home Assistant', 'status': 'error',
                'message': f'Home Assistant did not respond ({type(exc).__name__}). Check the add-on API permission and Home Assistant logs.',
                'latency_ms': round((clock.perf_counter() - started) * 1000, 1),
                'checked_at': checked_at,
            })

    # Telegram getMe verifies the token with Telegram but never returns it to the client.
    if not TOKEN:
        telegram_status = 'not_configured'
        telegram_message = 'Add the Telegram bot token in the XROB add-on options.'
        telegram_latency = None
        bot_username = None
    else:
        started = clock.perf_counter()
        telegram_status = 'error'
        telegram_message = 'Telegram Bot API could not be reached.'
        telegram_latency = None
        bot_username = None
        try:
            async with httpx.AsyncClient(timeout=7.0) as client:
                response = await client.get(f'https://api.telegram.org/bot{TOKEN}/getMe')
            telegram_latency = round((clock.perf_counter() - started) * 1000, 1)
            payload = response.json() if response.content else {}
            if response.status_code == 200 and isinstance(payload, dict) and payload.get('ok') and isinstance(payload.get('result'), dict):
                bot_username = str(payload['result'].get('username') or '')[:80] or None
                if ALLOWED_CHAT:
                    telegram_status = 'healthy'
                    telegram_message = f'Telegram authenticated the bot{(" @" + bot_username) if bot_username else ""}.'
                else:
                    telegram_status = 'needs_setup'
                    telegram_message = 'The bot token is valid, but the allowed chat ID is missing.'
            else:
                telegram_status = 'error'
                telegram_message = 'Telegram rejected the bot token or returned an unsuccessful response.'
        except Exception as exc:
            telegram_latency = round((clock.perf_counter() - started) * 1000, 1)
            telegram_status = 'error'
            telegram_message = f'Telegram Bot API check failed ({type(exc).__name__}). Check network access and the bot token.'
            _LOGGER.warning('Telegram integration health check failed (%s).', type(exc).__name__)

    items.append({
        'id': 'telegram_api', 'name': 'Telegram Bot API', 'status': telegram_status,
        'message': telegram_message, 'latency_ms': telegram_latency,
        'bot_username': bot_username, 'checked_at': checked_at,
    })

    # Telegram's long-poll worker is checked separately from token validity.
    if not TOKEN or not ALLOWED_CHAT:
        poller_status = 'not_configured'
        poller_message = 'Configure both the bot token and allowed chat ID to enable message delivery.'
        poller_age = None
    else:
        worker = dict((SYSTEM_RUNTIME.get('worker_health') or {}).get('telegram-poll') or {})
        heartbeat_epoch = float(worker.get('last_heartbeat_epoch') or 0)
        poller_age = max(0, int(clock.time() - heartbeat_epoch)) if heartbeat_epoch else None
        task_status = str((SYSTEM_RUNTIME.get('background_tasks') or {}).get('telegram-poll') or 'unknown')
        if task_status == 'running' and poller_age is not None and poller_age <= WORKER_STALE_AFTER_SECONDS:
            poller_status = 'healthy'
            poller_message = 'Telegram update polling is running and its heartbeat is current.'
        elif task_status in ('recovering', 'running'):
            poller_status = 'degraded'
            poller_message = 'Telegram polling is recovering or its heartbeat is late.'
        else:
            poller_status = 'error'
            poller_message = f'Telegram polling worker is {task_status}.'
    items.append({
        'id': 'telegram_poller', 'name': 'Telegram message worker', 'status': poller_status,
        'message': poller_message, 'heartbeat_age_seconds': poller_age,
        'checked_at': checked_at,
    })

    # Surface every supervised worker with the same stale-heartbeat rule as readiness.
    workers: list[dict[str, Any]] = []
    for name, task_status in sorted((SYSTEM_RUNTIME.get('background_tasks') or {}).items()):
        details = dict((SYSTEM_RUNTIME.get('worker_health') or {}).get(name) or {})
        heartbeat_epoch = float(details.get('last_heartbeat_epoch') or 0)
        heartbeat_age = max(0, int(clock.time() - heartbeat_epoch)) if heartbeat_epoch else None
        if task_status == 'running' and heartbeat_age is not None and heartbeat_age <= WORKER_STALE_AFTER_SECONDS:
            status = 'healthy'
        elif task_status == 'recovering' or task_status == 'running':
            status = 'degraded'
        else:
            status = 'error'
        workers.append({
            'name': str(name), 'status': status, 'phase': str(details.get('phase') or task_status)[:80],
            'heartbeat_age_seconds': heartbeat_age,
            'restart_count': int(details.get('restart_count') or 0),
            'last_success_at': details.get('last_success_at'),
            'last_error': _redact_sensitive_text(str(details.get('last_error') or ''))[:240] or None,
        })

    statuses = [str(item.get('status') or '') for item in items]
    if any(status == 'error' for status in statuses) or any(worker['status'] == 'error' for worker in workers):
        overall = 'needs_attention'
    elif any(status in ('degraded', 'needs_setup', 'not_configured') for status in statuses) or any(worker['status'] == 'degraded' for worker in workers):
        overall = 'partial'
    else:
        overall = 'healthy'
    return {
        'status': overall, 'checked_at': checked_at, 'integrations': items,
        'workers': workers, 'worker_stale_after_seconds': WORKER_STALE_AFTER_SECONDS,
    }


@app.post('/api/system/integrations/telegram-test')
async def test_telegram_delivery():
    """Send one explicit test message to the configured allowed chat."""
    import httpx
    if not TOKEN or not ALLOWED_CHAT:
        raise HTTPException(409, 'Configure both the Telegram bot token and allowed chat ID first.')
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            response = await client.post(
                f'https://api.telegram.org/bot{TOKEN}/sendMessage',
                json={'chat_id': ALLOWED_CHAT, 'text': 'XROB integration test: Telegram message delivery is working.'},
            )
        payload = response.json() if response.content else {}
        if response.status_code != 200 or not isinstance(payload, dict) or not payload.get('ok'):
            _record_system_event('warning', 'telegram', 'Telegram test message was not delivered.', 'Telegram did not confirm message delivery.')
            raise HTTPException(502, 'Telegram did not confirm delivery. Check the allowed chat ID and bot permissions.')
        _record_system_event('info', 'telegram', 'Telegram test message delivered.', 'The user requested an end-to-end delivery test.')
        message = payload.get('result') if isinstance(payload.get('result'), dict) else {}
        return {'delivered': True, 'message_id': int(message.get('message_id') or 0), 'checked_at': datetime.now().astimezone().isoformat(timespec='seconds')}
    except HTTPException:
        raise
    except Exception as exc:
        _LOGGER.warning('Telegram delivery test failed (%s).', type(exc).__name__)
        _record_system_event('warning', 'telegram', 'Telegram test message failed.', type(exc).__name__)
        raise HTTPException(502, f'Telegram delivery test failed ({type(exc).__name__}).') from None


@app.get('/api/system/events')
def system_events(limit: int = Query(30, ge=1, le=100)):
    with connect() as c:
        rows = c.execute('SELECT id,severity,component,message,details,created_at FROM system_events ORDER BY id DESC LIMIT ?', (limit,)).fetchall()
    return [dict(row) for row in rows]


@app.post('/api/energy/battery/anchor-reference')
async def anchor_battery_soc_from_reference(payload: Payload):
    """Seed a provisional SOC from an explicitly selected Home Assistant reference sensor.

    The reported value is never silently treated as XROB SOC. The user must opt in,
    the mapped source must be fresh and within 0-100%, and a fresh current-model
    battery sample must exist. Capacity remains unverified and no capacity cycle starts.
    """
    if (payload.data or {}).get('confirmed') is not True:
        raise HTTPException(400, 'Explicit confirmation is required before using the reported SOC as a provisional starting point.')
    if not _ha_api_ready():
        raise HTTPException(503, 'Home Assistant API is not connected.')
    states = await _ha_read_all_states()
    candidates = _energy_sensor_candidates(states)
    detected = _detect_energy_sensors(candidates)
    saved = _energy_config()
    by_id = {str(item.get('entity_id')): item for item in states if item.get('entity_id')}
    config = _energy_effective_sensor_config(saved, detected, by_id)
    entity_id = str(config.get('battery_soc') or '')
    if not entity_id:
        raise HTTPException(409, 'No Battery SOC reference is mapped. Map sensor.battery_soc in Energy settings first.')
    reference = _energy_read_value(by_id, entity_id, 'battery_soc')
    freshness = _energy_sensor_freshness(by_id.get(entity_id), entity_id, 'battery_soc')
    if reference is None or freshness.get('status') != 'fresh':
        raise HTTPException(409, 'The mapped SOC reference is unavailable, invalid or stale. A fresh numeric 0–100% reading is required.')
    config_hash = _battery_integration_config_hash(config)
    now = datetime.now().astimezone()
    with connect() as c:
        row = c.execute('SELECT * FROM ha_battery_estimator_state WHERE id=1').fetchone()
        latest_row = c.execute('SELECT * FROM ha_energy_samples ORDER BY sampled_at DESC,id DESC LIMIT 1').fetchone()
        if row is None or latest_row is None:
            raise HTTPException(409, 'Fresh battery current telemetry is required before setting a provisional starting point.')
        state, latest = dict(row), dict(latest_row)
        if _battery_number(state.get('current_soc_pct')) is not None:
            raise HTTPException(409, 'XROB already has an SOC baseline. This action only seeds an unanchored estimator; it will not overwrite an existing estimate.')
        latest_at = _battery_parse_timestamp(latest.get('sampled_at'))
        if not latest_at or (now - latest_at).total_seconds() > 900:
            raise HTTPException(409, 'Battery current telemetry is stale. Wait for a fresh five-minute sample.')
        if latest.get('battery_model_version') != BATTERY_ESTIMATOR_MODEL_VERSION or latest.get('battery_config_hash') != config_hash:
            raise HTTPException(409, 'The latest battery sample does not match the active estimator settings. Wait for a fresh sample.')
        expected_sensor_map_hash = _battery_sensor_map_fingerprint({'entities': config})
        if latest.get('battery_sensor_map_hash') != expected_sensor_map_hash:
            raise HTTPException(409, 'Battery sensor mappings changed after the latest sample. Wait for a fresh sample before adopting the reported SOC.')
        if latest.get('battery_quality') not in ('current', 'standby', 'power-derived-current') or latest.get('battery_signed_current_a') is None:
            raise HTTPException(409, 'A direction-confirmed battery-current sample is required to start SOC integration.')
        stamp = now.isoformat(timespec='seconds')
        value = round(float(reference), 2)
        note = (f'User confirmed {value:.1f}% from the mapped Home Assistant reference {entity_id} as a provisional starting point. '
                'XROB now integrates signed current from this point. The reference is not a capacity or health measurement; '
                'a confirmed full-charge anchor is still required before reserve-cycle capacity learning can begin.')
        c.execute("""UPDATE ha_battery_estimator_state SET current_soc_pct=?,confidence_pct=12,status='provisional_soc',
                     updated_at=?,last_sampled_at=?,last_learning_date=?,last_direction=?,soc_anchor_quality='external_sensor_provisional',
                     battery_config_hash=?,cycle_start_soc_pct=NULL,cycle_start_at=NULL,cycle_discharge_ah=0,cycle_reference_capacity_ah=0,notes=?
                     WHERE id=1""",
                  (value, stamp, latest_at.isoformat(timespec='seconds'), latest_at.date().isoformat(), latest.get('battery_direction') or 'unknown', config_hash, note))
        c.execute('UPDATE ha_energy_samples SET battery_soc_pct=?,battery_soc_reference_pct=?,battery_soc_reference_entity=? WHERE id=?',
                  (value, value, entity_id, latest['id']))
        c.execute("""INSERT INTO ha_battery_estimator_daily(day,start_soc_pct,end_soc_pct,min_soc_pct,max_soc_pct,
                     sample_count,current_valid_samples,discharge_ah,charge_ah,discharge_kwh,charge_kwh,
                     voltage_observations,confidence_pct,learned_capacity_ah,model_version,updated_at)
                     VALUES(?,?,?,?,?,0,0,0,0,0,0,0,12,?,?,?)
                     ON CONFLICT(day) DO UPDATE SET start_soc_pct=COALESCE(ha_battery_estimator_daily.start_soc_pct,excluded.start_soc_pct),
                     end_soc_pct=excluded.end_soc_pct,min_soc_pct=CASE WHEN ha_battery_estimator_daily.min_soc_pct IS NULL THEN excluded.min_soc_pct ELSE MIN(ha_battery_estimator_daily.min_soc_pct,excluded.min_soc_pct) END,
                     max_soc_pct=CASE WHEN ha_battery_estimator_daily.max_soc_pct IS NULL THEN excluded.max_soc_pct ELSE MAX(ha_battery_estimator_daily.max_soc_pct,excluded.max_soc_pct) END,
                     confidence_pct=12,updated_at=excluded.updated_at""",
                  (latest_at.date().isoformat(), value, value, value, value, state.get('learned_capacity_ah') or state.get('nominal_capacity_ah') or 250.0,
                   BATTERY_ESTIMATOR_MODEL_VERSION, stamp))
    result = _battery_estimator_snapshot()
    _record_system_event('warning', 'battery-estimator', 'User selected a provisional SOC reference.',
                         f'User seeded XROB SOC from {entity_id}; reference={value:.1f}%; capacity remains unverified.')
    return {'anchored': True, 'provisional': True, 'battery_estimator': result,
            'message': f'XROB started from {value:.1f}% using {entity_id}. This is provisional; battery capacity and health remain unverified.'}


@app.post('/api/energy/battery/confirm-full')
async def confirm_battery_full_charge(payload: Payload):
    """Anchor SOC after a guarded user confirmation; no inverter status field is required.

    The user attests that the normal GEL charging process has completed. The API
    independently verifies a sustained low-current, stable-voltage evidence window
    from fresh direct-current samples. A high voltage by itself is never enough.
    """
    data = payload.data or {}
    if data.get('confirmed') is not True or data.get('manual_completion') is not True:
        raise HTTPException(400, 'Explicit confirmation that the normal battery charging process has completed is required.')
    config = _energy_config()
    nominal_ah = float(config.get('battery_nominal_ah') or 250)
    nominal_v = float(config.get('battery_nominal_voltage_v') or 24)
    with connect() as c:
        row = c.execute('SELECT * FROM ha_battery_estimator_state WHERE id=1').fetchone()
        sample = c.execute('SELECT * FROM ha_energy_samples ORDER BY sampled_at DESC,id DESC LIMIT 1').fetchone()
        if row is None or sample is None:
            raise HTTPException(409, 'Battery telemetry has not been recorded yet.')
        state, latest = dict(row), dict(sample)
        last = _battery_parse_timestamp(state.get('last_sampled_at'))
        now = datetime.now().astimezone()
        if not last or (now - last).total_seconds() > 900:
            raise HTTPException(409, 'Battery telemetry is stale. Wait for a fresh sample before confirming full charge.')
        if latest.get('battery_quality') not in ('current', 'standby'):
            raise HTTPException(409, 'Fresh direct battery-current telemetry is required; power-derived or conflicting readings cannot anchor full charge.')
        config_hash = _battery_integration_config_hash(config)
        evidence_rows = [dict(r) for r in c.execute(
            '''SELECT sampled_at,battery_voltage_v,battery_current_a,battery_signed_current_a,battery_direction,
                      battery_quality,battery_sensor_map_hash,battery_model_version,battery_config_hash
               FROM ha_energy_samples ORDER BY sampled_at DESC,id DESC LIMIT 5'''
        ).fetchall()]
        evidence = _battery_manual_full_charge_evidence(evidence_rows, nominal_ah, nominal_v,
                    float(config.get('battery_float_voltage_v') or 27.4),
                    float(config.get('battery_charge_taper_pct') or 0.5),
                    BATTERY_ESTIMATOR_MODEL_VERSION, config_hash)
        if not evidence.get('available'):
            raise HTTPException(409, str(evidence.get('reason') or 'Battery readings do not yet support a safe full-charge anchor.'))
        if state.get('cycle_start_at'):
            raise HTTPException(409, 'A full-charge anchor already exists for this cycle. Record the normal reserve first, then confirm the next full charge.')
        prior_full = _battery_parse_timestamp(state.get('last_full_charge_at'))
        if prior_full:
            discharged_since = c.execute(
                "SELECT 1 FROM ha_energy_samples WHERE sampled_at>? AND battery_direction='discharging' LIMIT 1",
                (state.get('last_full_charge_at'),)
            ).fetchone()
            if not discharged_since and state.get('cycle_start_at'):
                raise HTTPException(409, 'A full-charge anchor already exists for this cycle. Record the normal reserve first, then confirm the next full charge.')
        stamp = now.isoformat(timespec='seconds')
        anchor_stamp = str(latest.get('sampled_at') or stamp)
        note = ('User confirmed that the normal GEL charging process had completed. Five fresh direct-current samples showed stable voltage near the configured float target and a low-current taper; no inverter FLOAT/FULL status field was required. SOC is anchored at 100%; capacity remains unverified until two independent reserve-safe cycles are confirmed.')
        cycle_reference_ah = (_battery_number(state.get('learned_capacity_ah')) if int(state.get('calibration_count') or 0) >= 1
                              else nominal_ah) or nominal_ah
        c.execute("""UPDATE ha_battery_estimator_state SET model_version=?,current_soc_pct=100,
                     confidence_pct=MAX(confidence_pct,35),status='anchored_learning',updated_at=?,
                     last_sampled_at=?,last_direction=?,cycle_start_soc_pct=100,cycle_start_at=?,
                     cycle_discharge_ah=0,cycle_reference_capacity_ah=?,last_full_charge_at=?,soc_anchor_quality='user_confirmed_charge_complete',
                     battery_config_hash=?,notes=? WHERE id=1""",
                  (BATTERY_ESTIMATOR_MODEL_VERSION, stamp, anchor_stamp, latest.get('battery_direction') or 'unknown', anchor_stamp,
                   cycle_reference_ah, anchor_stamp, config_hash, note))
        c.execute('UPDATE ha_energy_samples SET battery_soc_pct=100 WHERE id=?', (latest['id'],))
        c.execute("""INSERT INTO ha_battery_estimator_daily(day,start_soc_pct,end_soc_pct,min_soc_pct,max_soc_pct,
                     sample_count,current_valid_samples,discharge_ah,charge_ah,discharge_kwh,charge_kwh,
                     voltage_observations,confidence_pct,learned_capacity_ah,model_version,updated_at)
                     VALUES(?,100,100,100,100,0,0,0,0,0,0,0,35,?,?,?)
                     ON CONFLICT(day) DO UPDATE SET model_version=excluded.model_version,end_soc_pct=100,max_soc_pct=100,
                     confidence_pct=MAX(ha_battery_estimator_daily.confidence_pct,35),updated_at=excluded.updated_at""",
                  (now.date().isoformat(), state.get('learned_capacity_ah') or nominal_ah, BATTERY_ESTIMATOR_MODEL_VERSION, stamp))
    result = _battery_estimator_snapshot()
    _record_system_event('info', 'battery-estimator', 'User confirmed the normal battery charging process is complete.',
                         'User confirmed charge completion after five fresh direct-current samples verified a stable voltage near the configured float target and low taper current; no inverter status field was required.')
    return {'confirmed': True, 'battery_estimator': result, 'evidence': evidence,
            'message': 'Full-charge anchor saved at 100%. Capacity remains unverified until two reserve-safe cycles are measured.'}


@app.post('/api/energy/battery/confirm-reserve')
async def confirm_battery_reserve(payload: Payload):
    '''Use the user's explicit confirmation that the configured safe reserve is reached.

    This is not an automatic cutoff recommendation. Only confirm when the bank has
    reached the user's normal operating reserve; never discharge below it to train.
    The Peukert/charge-efficiency-adjusted Ah throughput from the last user-confirmed full charge estimates capacity.
    '''
    if (payload.data or {}).get('confirmed') is not True:
        raise HTTPException(400, 'Explicit reserve confirmation is required.')
    config = _energy_config()
    nominal_ah = float(config.get('battery_nominal_ah') or 250)
    reserve = float(config.get('battery_min_soc_pct') if config.get('battery_min_soc_pct') is not None else 50)
    with connect() as c:
        row = c.execute('SELECT * FROM ha_battery_estimator_state WHERE id=1').fetchone()
        if row is None:
            raise HTTPException(409, 'Battery estimator has no state yet.')
        state = dict(row)
        last = _battery_parse_timestamp(state.get('last_sampled_at'))
        now = datetime.now().astimezone()
        if not last or (now - last).total_seconds() > 900:
            raise HTTPException(409, 'Battery telemetry is stale. Wait for a fresh sample before confirming reserve.')
        if not state.get('cycle_start_at') or state.get('soc_anchor_quality') not in ('user_confirmed_full_charge', 'user_confirmed_charge_complete'):
            raise HTTPException(409, 'A validated full-charge anchor is required before a reserve cycle can be measured.')
        discharged_ah = max(0.0, _battery_number(state.get('cycle_discharge_ah')) or 0.0)
        minimum_ah = max(10.0, nominal_ah * 0.05)
        if discharged_ah < minimum_ah:
            raise HTTPException(409, f'Not enough measured discharge yet ({discharged_ah:.1f} Ah; need at least {minimum_ah:.1f} Ah).')
        if reserve >= 99.0:
            raise HTTPException(409, 'The configured reserve leaves too little measurement range for capacity learning.')
        reserve_fraction = max(0.05, (100.0 - reserve) / 100.0)
        peukert = float(config.get('battery_peukert_exponent') or 1.25)
        # The active cycle locks its C-rate reference when the full-charge anchor is
        # created. Use that exact reference when solving Peukert capacity; subsequent
        # cycles may use the first measured capacity instead of the nameplate value.
        cycle_reference_ah = _battery_number(state.get('cycle_reference_capacity_ah')) or nominal_ah
        candidate_ah = (discharged_ah * (cycle_reference_ah ** max(0.0, peukert - 1.0)) / reserve_fraction) ** (1.0 / peukert)
        if not (nominal_ah * 0.15 <= candidate_ah <= nominal_ah * 1.20):
            raise HTTPException(409, f'This cycle implies an implausible capacity ({candidate_ah:.1f} Ah). It was not saved; check telemetry and reserve settings.')
        count = int(state.get('calibration_count') or 0)
        config_hash = str(state.get('battery_config_hash') or _battery_integration_config_hash(config))
        accepted_rows = c.execute(
            'SELECT measured_capacity_ah FROM ha_battery_capacity_cycles WHERE accepted=1 AND config_hash=? ORDER BY cycle_end_at,id',
            (config_hash,)
        ).fetchall()
        prior_values = [float(r['measured_capacity_ah']) for r in accepted_rows if _battery_number(r['measured_capacity_ah']) is not None]
        if not prior_values and count >= 1:
            # Recovery path for a database whose state predates the detailed cycle ledger.
            prior_values = [_battery_number(state.get('learned_capacity_ah')) or nominal_ah]
        previous_candidate = (sum(prior_values) / len(prior_values)) if prior_values else nominal_ah
        prior_count = len(prior_values) if prior_values else count
        variance_pct = (abs(candidate_ah - previous_candidate) / max(1.0, previous_candidate) * 100.0) if prior_count >= 1 else None
        accepted = prior_count <= 0 or (variance_pct is not None and variance_pct <= 25.0)
        if accepted:
            new_count = prior_count + 1
            measured_ah = ((sum(prior_values) + candidate_ah) / new_count) if prior_values else candidate_ah
            confidence = 35.0 if new_count == 1 else min(95.0, 65.0 + 5.0 * (new_count - 2))
            status = 'capacity_updated' if new_count >= 2 else 'one_cycle_measured'
            note = (f'{new_count} accepted reserve-safe capacity cycle(s) recorded; two consistent cycles establish the first measured estimate. '
                    f'SOC is anchored at the confirmed {reserve:.0f}% reserve. Continue normal use; do not intentionally discharge below your reserve.')
        else:
            # Retain the accepted-cycle mean and keep the divergent sample for audit.
            new_count = prior_count
            measured_ah = previous_candidate
            confidence = float(state.get('capacity_confidence_pct') or 35.0)
            status = 'capacity_cycle_variance_rejected'
            note = (f'This cycle differs from the accepted-cycle mean by {variance_pct:.1f}%, exceeding the 25% consistency limit. '
                    'Its evidence is retained but not averaged. SOC is anchored at the confirmed reserve; collect another normal cycle.')
        stamp = now.isoformat(timespec='seconds')
        cycle_start_at = str(state.get('cycle_start_at') or '')
        c.execute('''INSERT INTO ha_battery_capacity_cycles
                     (cycle_start_at,cycle_end_at,nominal_capacity_ah,reference_capacity_ah,measured_capacity_ah,raw_net_discharge_ah,
                      adjusted_net_discharge_ah,reserve_soc_pct,accepted,variance_pct,config_hash,notes)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''',
                  (cycle_start_at, stamp, nominal_ah, cycle_reference_ah, round(candidate_ah, 2),
                   round(_battery_number(state.get('cycle_discharge_ah')) or 0.0, 3),
                   round(discharged_ah, 3), reserve, 1 if accepted else 0,
                   round(variance_pct, 2) if variance_pct is not None else None,
                   str(state.get('battery_config_hash') or _battery_integration_config_hash(config)), note))
        c.execute('''UPDATE ha_battery_estimator_state SET learned_capacity_ah=?,capacity_confidence_pct=?,
                     current_soc_pct=?,confidence_pct=?,status=?,updated_at=?,last_sampled_at=?,last_direction=?,
                     cycle_start_soc_pct=NULL,cycle_start_at=NULL,cycle_discharge_ah=0,cycle_reference_capacity_ah=0,calibration_count=?,
                     last_calibration_at=?,soc_anchor_quality='user_confirmed_reserve',notes=? WHERE id=1''',
                  (round(measured_ah, 2), confidence, reserve, min(75.0, max(35.0, float(state.get('confidence_pct') or 0))),
                   status, stamp, state.get('last_sampled_at'), state.get('last_direction') or 'unknown', new_count,
                   stamp if accepted else state.get('last_calibration_at'), note))
        c.execute('UPDATE ha_energy_samples SET battery_soc_pct=? WHERE sampled_at=(SELECT MAX(sampled_at) FROM ha_energy_samples)', (reserve,))
        c.execute('UPDATE ha_battery_estimator_daily SET end_soc_pct=?,min_soc_pct=CASE WHEN min_soc_pct IS NULL THEN ? ELSE MIN(min_soc_pct,?) END,max_soc_pct=CASE WHEN max_soc_pct IS NULL THEN ? ELSE MAX(max_soc_pct,?) END,updated_at=? WHERE day=?',
                  (reserve, reserve, reserve, reserve, reserve, stamp[:19], now.date().isoformat()))
    result = _battery_estimator_snapshot()
    _record_system_event('info' if accepted else 'warning', 'battery-estimator', 'User confirmed the configured battery reserve.',
                         f'Reserve-safe capacity observation {candidate_ah:.1f} Ah using a {cycle_reference_ah:.1f} Ah Peukert reference; accepted={accepted}; {new_count} accepted cycles.')
    return {'confirmed': True, 'accepted_for_capacity': accepted, 'variance_pct': round(variance_pct, 1) if variance_pct is not None else None,
            'capacity_observation_ah': round(candidate_ah, 2), 'calibration_count': new_count,
            'capacity_verified': bool(result.get('capacity_verified')), 'battery_estimator': result,
            'message': ('Reserve saved as an SOC anchor, but the cycle differed too much from the previous capacity measurement. Another normal cycle is needed.' if not accepted else
                        'Reserve recorded. Capacity remains unverified until a second consistent cycle is measured.' if new_count < 2 else
                        f'Capacity verified from {new_count} consistent reserve-safe cycles. Estimated capacity is now available.')}


@app.get('/api/energy/battery-estimator/report')
def download_battery_estimator_report():
    """Export the battery learner evidence, model state and retained sample series."""
    now = datetime.now().astimezone()
    config = _energy_config()
    state = one('SELECT * FROM ha_battery_estimator_state WHERE id=1') or {}
    daily = rows('SELECT * FROM ha_battery_estimator_daily ORDER BY day DESC LIMIT 180')
    samples = rows('''SELECT sampled_at,battery_voltage_v,battery_current_a,battery_power_w,
                      battery_signed_current_a,battery_voltage_soc_pct,battery_soc_pct,battery_soc_reference_pct,battery_soc_reference_entity,battery_ah_delta,battery_soc_delta_ah,
                      battery_model_version,battery_config_hash,battery_direction,battery_quality,battery_quality_legacy,battery_sensor_map_hash
                      FROM ha_energy_samples ORDER BY sampled_at ASC,id ASC''')
    capacity_cycles = rows('SELECT * FROM ha_battery_capacity_cycles ORDER BY cycle_end_at DESC LIMIT 100')
    current_model_samples = [item for item in samples if item.get('battery_model_version') == BATTERY_ESTIMATOR_MODEL_VERSION]
    state_config_hash = str(state.get('battery_config_hash') or '')
    current_configuration_samples = [item for item in current_model_samples if item.get('battery_config_hash') == state_config_hash]
    model_valid = [item for item in current_configuration_samples
                   if item.get('battery_signed_current_a') is not None and item.get('battery_quality') in ('current','power-derived-current')]
    raw_integrated = [item for item in current_configuration_samples if item.get('battery_ah_delta') is not None]
    soc_integrated = [item for item in current_configuration_samples if item.get('battery_soc_delta_ah') is not None]
    retained_valid = [item for item in samples if item.get('battery_signed_current_a') is not None and item.get('battery_quality') in ('current','power-derived-current')]
    report = {
        'report_type': 'xrob_battery_estimator_learning_report',
        'report_schema_version': 4,
        'generated_at': now.isoformat(timespec='seconds'),
        'app_version': APP_VERSION,
        'model': {
            'name': 'Peukert and charge-efficiency adjusted signed-current SOC with user-attested full-charge anchors',
            'model_version': BATTERY_ESTIMATOR_MODEL_VERSION,
            'primary_method': 'Signed-current integration with 30-second midpoint slices. Positive current means discharge. Discharge is normalized to the user-configured rated-capacity time basis with a Peukert exponent; charging Ah is multiplied by the configured coulombic-efficiency factor.',
            'secondary_method': 'Voltage is diagnostic-only and never converted into SOC. Five fresh direct-current samples must pass the configured stable-float and low-taper gates before a button is enabled; the user must then explicitly attest that the normal charger programme has completed. No inverter FLOAT/FULL entity is required.',
            'capacity_learning': 'A user-confirmed full-to-reserve cycle converts Peukert-adjusted Ah to the configured rated-capacity time basis by solving for the capacity-dependent Peukert reference current. Two independent cycles within 25% of each other are required to publish measured usable capacity and capacity-based health. A divergent second cycle is retained as rejected evidence and does not overwrite the first candidate. No deliberate deep discharge is requested.',
            'confidence_is_not_accuracy': 'Confidence describes telemetry coverage and anchor/calibration evidence; it is not a certified error bound or a BMS measurement.',
        },
        'configuration': {
            'nominal_voltage_v': config.get('battery_nominal_voltage_v'),
            'nominal_capacity_ah': config.get('battery_nominal_ah'),
            'configured_usable_kwh': config.get('battery_usable_kwh'),
            'charge_efficiency_pct': config.get('battery_charge_efficiency_pct'),
            'charge_taper_pct_of_rated_ah': config.get('battery_charge_taper_pct'),
            'peukert_exponent': config.get('battery_peukert_exponent'),
            'capacity_reference_rate_hours': float(config.get('battery_capacity_rate_hours') or 20.0),
            'float_voltage_target_v': config.get('battery_float_voltage_v'),
            'configured_capacity_semantics': 'Rated-new reference only; not treated as current capacity until two consistent reserve-safe measured cycles are completed.',
            'reported_bank_condition': 'User reports the 24 V GEL bank is approximately two years old and weakened; current usable capacity is unverified.',
            'reserve_soc_pct': config.get('battery_min_soc_pct'),
            'grid_import_sign': config.get('grid_import_sign', 'negative'),
            'mapped_battery_entities': {field: str(config.get(field) or '') for field in ('battery_voltage','battery_current','battery_soc','battery_charging_power','battery_discharging_power','battery_power') if config.get(field)},
        },
        'estimator_state': {key: state.get(key) for key in (
            'model_version','nominal_capacity_ah','learned_capacity_ah','capacity_confidence_pct','current_soc_pct',
            'confidence_pct','status','updated_at','last_sampled_at','last_learning_date','last_direction',
            'cycle_start_soc_pct','cycle_start_at','cycle_discharge_ah','cycle_reference_capacity_ah','calibration_count','total_samples',
            'current_valid_samples','full_cycles_equivalent','last_calibration_at','last_full_charge_at','soc_anchor_quality','battery_config_hash','notes')},
        'live_summary': _battery_estimator_snapshot(),
        'data_quality': {
            'retained_samples_all_versions': len(samples),
            'current_model_samples': len(current_model_samples),
            'current_configuration_samples': len(current_configuration_samples),
            'current_configuration_integrable_samples': len(model_valid),
            'current_configuration_samples_with_raw_terminal_ah': len(raw_integrated),
            'current_configuration_samples_with_soc_adjusted_ah': len(soc_integrated),
            'estimator_state_total_samples_current_model': int(state.get('total_samples') or 0),
            'estimator_state_direct_current_samples_current_model': int(state.get('current_valid_samples') or 0),
            'historical_integrable_samples_all_versions': len(retained_valid),
            'archived_v1_samples': sum(1 for item in samples if item.get('battery_quality') == 'archived-v1'),
            'unversioned_legacy_samples': sum(1 for item in samples if not item.get('battery_model_version')),
            'coverage_percent_current_configuration': round(len(model_valid) / len(current_configuration_samples) * 100, 1) if current_configuration_samples else 0,
            'first_sample_at_all_versions': samples[0].get('sampled_at') if samples else None,
            'last_sample_at_all_versions': samples[-1].get('sampled_at') if samples else None,
            'daily_records_all_versions': len(daily),
            'capacity_cycle_records': len(capacity_cycles),
            'accepted_capacity_cycle_records_current_configuration': sum(1 for item in capacity_cycles if item.get('accepted') and item.get('config_hash') == state_config_hash),
        },
        'daily_learning': daily,
        'capacity_cycles': capacity_cycles,
        'samples': samples,
        'interpretation_guide': [
            'battery_soc_pct is the v6 signed-current SOC estimate. battery_ah_delta is raw terminal Ah; battery_soc_delta_ah is the adjusted Ah used by the SOC integrator. Voltage is diagnostic-only and never converted into SOC.',
            'battery_signed_current_a uses positive = discharge and negative = charge. battery_power_w follows the same sign convention.',
            'Raw and adjusted Ah are integrated only between consecutive samples written by the same estimator version, battery configuration and sensor mapping. A model/configuration change requires a fresh baseline sample.',
            'The configured rated-capacity time basis (for example C20 or C10) must match the battery datasheet. Peukert exponent 1.25 and charge efficiency 95% are generic lead-acid starting assumptions, not a substitute for exact battery specifications.',
            'Rows marked with a blank battery_model_version are retained from older versions and do not contribute to current-model counters or SOC integration.',
            'Five fresh direct-current samples over at least 18 minutes, stable near the configured float target and below the configured taper current only enable the manual confirmation button. A user must confirm the normal charging programme has actually completed. Voltage alone never anchors SOC.',
            'Each reserve-safe cycle stores the Peukert reference capacity used at its full-charge anchor. Capacity candidates are solved against that exact reference, and all accepted cycles for the current battery configuration are equally averaged. Two consistent cycles are required before publishing usable kWh; a divergent cycle is retained but rejected. Never deep-discharge GEL batteries to force calibration.',
            'The configured usable-kWh value is a rated-new reference only. Current usable energy and runtime remain unavailable until two consistent reserve-safe measured cycles establish capacity.',
            'An optional Home Assistant battery_soc reference is stored separately from XROB coulomb SOC. It may be displayed as a reported reference; it is never silently copied into XROB SOC. A user must explicitly confirm Use reported SOC as provisional starting point before XROB integrates from it.',
            'The user reports the GEL bank is about two years old and weakened. Confidence is telemetry/anchor evidence, not certified SOC accuracy or state of health.',
        ],
    }
    stamp = now.strftime('%Y%m%d-%H%M%S')
    return Response(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False),
        media_type='application/json; charset=utf-8',
        headers={'Content-Disposition': f'attachment; filename="xrob-battery-estimator-report-{stamp}.json"',
                 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})


@app.get('/api/system/report')
def download_full_application_report():
    """Create a privacy-conscious engineering report for offline app review."""
    now = datetime.now().astimezone()
    diagnostics = system_diagnostics()
    # Keep the export shareable: preserve error classes and health states, but
    # do not copy free-form exception messages or readiness diagnostics that
    # could contain a private command, endpoint or user-entered value.
    def safe_error_kind(value: Any) -> str | None:
        raw = str(value or '').strip()
        if not raw:
            return None
        # Worker diagnostics can contain arbitrary exception text (including a
        # user-entered value or command output). Only preserve a small allowlist
        # of standard exception class names; everything else is a generic flag.
        prefix = raw.split(':', 1)[0].strip()
        known_error_types = {
            'RuntimeError', 'ValueError', 'TypeError', 'KeyError', 'IndexError',
            'AttributeError', 'AssertionError', 'ImportError', 'ModuleNotFoundError',
            'OSError', 'TimeoutError', 'ConnectionError', 'PermissionError',
            'FileNotFoundError', 'NotADirectoryError', 'IsADirectoryError',
            'sqlite3.Error', 'OperationalError', 'IntegrityError', 'ProgrammingError',
            'HTTPError', 'HTTPStatusError', 'RequestError', 'JSONDecodeError',
            'CancelledError', 'UnicodeError', 'UnicodeDecodeError', 'OverflowError',
        }
        return prefix if prefix in known_error_types else 'reported_error'
    safe_diagnostics = dict(diagnostics)
    safe_diagnostics['database_error'] = safe_error_kind(diagnostics.get('database_error'))
    safe_resource = dict(diagnostics.get('resource_monitor') or {})
    if 'database_error' in safe_resource:
        safe_resource['database_error'] = safe_error_kind(safe_resource.get('database_error'))
    safe_diagnostics['resource_monitor'] = safe_resource
    safe_workers = {}
    for worker_name, worker_info in (diagnostics.get('worker_health') or {}).items():
        safe_worker = dict(worker_info)
        if 'last_error' in safe_worker:
            safe_worker['last_error_type'] = safe_error_kind(safe_worker.pop('last_error'))
        safe_workers[str(worker_name)] = safe_worker
    safe_diagnostics['worker_health'] = safe_workers
    readiness = dict(diagnostics.get('readiness') or {})
    readiness['worker_health'] = {
        str(worker_name): {key: value for key, value in dict(worker_info).items() if key != 'last_error'}
        for worker_name, worker_info in (readiness.get('worker_health') or {}).items()
    }
    safe_diagnostics['readiness'] = readiness
    with connect() as c:
        table_names = [str(item['name']) for item in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()]
        counts = {}
        schema = {}
        for table_name in table_names:
            safe = table_name.replace('"', '""')
            try:
                counts[table_name] = int(c.execute(f'SELECT COUNT(*) FROM "{safe}"').fetchone()[0])
                columns = [str(item['name']) for item in c.execute(f'PRAGMA table_info("{safe}")').fetchall()]
                schema[table_name] = {'column_count': len(columns), 'columns': columns}
            except sqlite3.Error as exc:
                counts[table_name] = None
                schema[table_name] = {'error': type(exc).__name__}
        migration_rows = c.execute('SELECT name,applied_at FROM app_migrations ORDER BY name').fetchall() if 'app_migrations' in table_names else []
        recent_events = c.execute('SELECT severity,component,created_at FROM system_events ORDER BY id DESC LIMIT 100').fetchall() if 'system_events' in table_names else []
    event_list = [dict(event) for event in recent_events]
    backups = []
    for backup in _database_backup_files():
        try:
            backups.append({'name': backup.name, 'size_bytes': backup.stat().st_size,
                            'modified_at': datetime.fromtimestamp(backup.stat().st_mtime).astimezone().isoformat(timespec='seconds')})
        except OSError:
            continue
    try:
        frontend_path = WWW / 'index.html'
        frontend = {'present': frontend_path.is_file(), 'size_bytes': frontend_path.stat().st_size if frontend_path.is_file() else None,
                    'sha256': hashlib.sha256(frontend_path.read_bytes()).hexdigest() if frontend_path.is_file() else None}
    except OSError:
        frontend = {'present': False, 'error': 'frontend asset could not be read'}
    energy_config = _energy_config()
    energy_summary = {
        'home_assistant_api_ready': _ha_api_ready(),
        'mapped_fields': {field: bool(energy_config.get(field)) for field in ENERGY_SENSOR_FIELDS},
        'battery': _battery_estimator_snapshot(),
        'solar_model_version': SOLAR_ESTIMATOR_MODEL_VERSION,
        'solar_learning_bands': rows('SELECT cloud_band,sample_count,mae_percent,updated_at FROM ha_solar_learning ORDER BY cloud_band'),
        'energy_samples_retained': int(counts.get('ha_energy_samples') or 0),
    }
    api_routes = []
    for route in app.routes:
        methods = sorted(method for method in (getattr(route, 'methods', None) or []) if method not in ('HEAD','OPTIONS'))
        path = getattr(route, 'path', '')
        if path and path.startswith('/api/'):
            api_routes.append({'path': path, 'methods': methods})
    report = {
        'report_type': 'xrob_assistant_full_application_review',
        'report_schema_version': 1,
        'generated_at': now.isoformat(timespec='seconds'),
        'application': {
            'name': 'XROB Assistant', 'version': APP_VERSION, 'release_channel': APP_RELEASE_CHANNEL,
            'python_version': __import__('sys').version.split()[0], 'platform': __import__('platform').platform(),
            'timezone': os.getenv('TZ') or 'Africa/Casablanca', 'frontend': frontend,
            'mikasa_persona_version': str(getattr(mikasa_persona, 'PERSONA_VERSION', 'unknown')),
            'mikasa_persona_source': MIKASA_PERSONA_SOURCE,
        },
        'overall_diagnostics': safe_diagnostics,
        'database': {
            'integrity': safe_diagnostics.get('database_integrity'),
            'table_row_counts': counts,
            'schema': schema,
            'migrations': [dict(item) for item in migration_rows],
            'backups': backups,
        },
        'energy': energy_summary,
        'runtime': {
            'background_tasks': safe_diagnostics.get('background_tasks'),
            'worker_health': safe_diagnostics.get('worker_health'),
            'request_count': diagnostics.get('request_count'),
            'last_request_at': diagnostics.get('last_request_at'),
            'resource_monitor': safe_diagnostics.get('resource_monitor'),
        },
        'integrations': {
            'home_assistant_configured': _ha_api_ready(),
            'telegram_configured': bool(TOKEN and ALLOWED_CHAT),
            'authentication_enabled': AUTH_ENABLED,
            'automatic_backups_enabled': AUTO_BACKUPS_ENABLED,
            'backup_retention': DATABASE_BACKUP_RETENTION,
        },
        'recent_system_events': event_list,
        'api_route_inventory': api_routes,
        'privacy': {
            'excluded': ['Telegram bot token and chat ID', 'login credentials and session tokens',
                         'finance transaction/bill contents', 'planner text and notes', 'Mikasa conversation text',
                         'device identifiers, MAC addresses and browser fingerprints'],
            'included': ['aggregate SQLite table counts and column names', 'runtime/worker/backup health',
                         'system-event severity/component/timestamp metadata only (event messages and details excluded)', 'battery estimator telemetry and learning samples',
                         'Home Assistant entity mapping names and frontend file hash'],
        },
        'review_guidance': [
            'This is a support/engineering snapshot, not an automatic proof that every interactive browser workflow passes.',
            'Review overall_diagnostics, database.integrity, runtime.worker_health and recent_system_events first.',
            'The battery telemetry is included so SOC integration, capacity calibration and sensor quality can be independently checked.',
            'For visual bugs, include screenshots and browser/device details alongside this report.',
        ],
    }
    stamp = now.strftime('%Y%m%d-%H%M%S')
    return Response(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False),
        media_type='application/json; charset=utf-8',
        headers={'Content-Disposition': f'attachment; filename="xrob-assistant-full-report-{stamp}.json"',
                 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})


@app.post('/api/system/backup/verify')
def verify_latest_database_backup():
    backup = _latest_database_backup()
    if not backup:
        raise HTTPException(404, 'No database backup is available to test.')
    try:
        result = _verify_database_backup(backup)
        _record_system_event('info', 'backup', f'Restore drill passed for {backup.name}.', json.dumps(result))
        return {'filename': backup.name, **result}
    except Exception as exc:
        _record_system_event('error', 'backup', f'Restore drill failed for {backup.name}.', f'{type(exc).__name__}: {exc}')
        _LOGGER.exception('Restore drill failed for %s', backup.name)
        raise HTTPException(500, 'Backup restore verification failed. The original database was not changed.')




def _resolve_database_backup(filename: str) -> Path:
    """Resolve only a retained regular backup basename; never accept paths."""
    safe_name = str(filename or '').strip()
    if not re.fullmatch(r'xrob_assistant-\d{8}-\d{6}-\d{6}\.db', safe_name):
        raise HTTPException(404, 'Backup not found.')
    for candidate in _database_backup_files():
        if candidate.name == safe_name and not candidate.is_symlink() and candidate.is_file():
            return candidate
    raise HTTPException(404, 'Backup not found or no longer retained.')


@app.get('/api/system/backups')
def list_database_backups():
    records = []
    for backup in _database_backup_files():
        try:
            stat = backup.stat()
            records.append({
                'filename': backup.name,
                'size_bytes': int(stat.st_size),
                'modified_at': datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(timespec='seconds'),
                'latest': not records,
            })
        except OSError:
            continue
    return {'backups': records, 'retention': DATABASE_BACKUP_RETENTION,
            'automatic_backups_enabled': AUTO_BACKUPS_ENABLED}


@app.get('/api/system/backups/{filename}/download')
def download_database_backup(filename: str):
    backup = _resolve_database_backup(filename)
    return FileResponse(
        backup, media_type='application/vnd.sqlite3', filename=backup.name,
        headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'},
    )


@app.post('/api/system/backups/{filename}/verify')
def verify_database_backup(filename: str):
    backup = _resolve_database_backup(filename)
    try:
        result = _verify_database_backup(backup)
        _record_system_event('info', 'backup', f'Restore drill passed for {backup.name}.', json.dumps(result))
        return {'filename': backup.name, **result}
    except Exception as exc:
        _record_system_event('error', 'backup', f'Restore drill failed for {backup.name}.', f'{type(exc).__name__}: {exc}')
        _LOGGER.exception('Restore drill failed for %s', backup.name)
        raise HTTPException(500, 'Backup restore verification failed. The original database was not changed.')


@app.post('/api/system/backups/{filename}/restore')
def restore_database_backup(filename: str):
    """Safely restore one retained snapshot after creating a fresh safety copy."""
    selected = _resolve_database_backup(filename)
    stamp = datetime.now().astimezone().strftime('%Y%m%d-%H%M%S-%f')
    staged = DATA / f'.xrob-restore-stage-{stamp}.db'
    previous = DATA / f'.xrob-pre-restore-{stamp}.db'
    safety_backup: Path | None = None
    restored_check: dict[str, Any] = {}
    try:
        with _DATABASE_BACKUP_LOCK, _database_maintenance():
            # Re-resolve and stage the chosen file while retention and normal
            # SQLite clients are paused, so it cannot disappear mid-restore.
            selected = _resolve_database_backup(filename)
            selected_check = _verify_database_backup(selected)
            source = sqlite3.connect(str(selected), timeout=30)
            target = sqlite3.connect(str(staged), timeout=30)
            try:
                source.execute('PRAGMA busy_timeout=30000')
                target.execute('PRAGMA busy_timeout=30000')
                source.backup(target, pages=256, sleep=0.05)
                target.commit()
                integrity = target.execute('PRAGMA quick_check').fetchone()
                if not integrity or str(integrity[0]).lower() != 'ok':
                    raise RuntimeError('The staged restore copy failed SQLite integrity verification.')
            finally:
                target.close()
                source.close()
            os.chmod(staged, 0o600)

            # Preserve the currently running database before any replacement.
            # The backup is independently restore-tested and uses the same
            # retention policy as normal manual/automatic snapshots.
            safety_backup = _create_database_backup(force=True)
            if safety_backup is None:
                raise RuntimeError('Could not create a verified pre-restore safety backup.')

            # All normal application connections are blocked by the maintenance
            # lock at this point. Checkpoint and close SQLite before file replace.
            live = sqlite3.connect(str(DB), timeout=30)
            try:
                live.execute('PRAGMA busy_timeout=30000')
                checkpoint = live.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()
                if checkpoint and int(checkpoint[0]) != 0:
                    raise RuntimeError('The active database is busy; try the restore again.')
            finally:
                live.close()
            Path(str(DB) + '-wal').unlink(missing_ok=True)
            Path(str(DB) + '-shm').unlink(missing_ok=True)

            if DB.is_symlink():
                raise RuntimeError('The active database path is a symbolic link; restore was refused.')
            os.replace(DB, previous)
            try:
                os.replace(staged, DB)
                os.chmod(DB, 0o600)
                _enable_database_wal()
                init_db()  # Apply any schema migrations from a pre-upgrade snapshot.
                restored_check = _verify_database_backup(DB)
                _record_system_event(
                    'warning', 'backup', f'Restored database from {selected.name}.',
                    f'Safety copy: {safety_backup.name}; integrity: {restored_check.get("integrity")}; '
                    f'tables: {restored_check.get("tables_verified")}.',
                )
            except Exception:
                # Roll back to the untouched pre-restore database if promotion,
                # WAL setup, migrations or post-restore verification fail.
                try:
                    Path(str(DB) + '-wal').unlink(missing_ok=True)
                    Path(str(DB) + '-shm').unlink(missing_ok=True)
                    if DB.exists():
                        DB.unlink()
                    os.replace(previous, DB)
                    _enable_database_wal()
                except Exception:
                    _LOGGER.exception('CRITICAL: automatic rollback after restore failed; safety copy is %s', safety_backup.name)
                raise
            try:
                previous.unlink(missing_ok=True)
            except OSError:
                _LOGGER.warning('Could not remove temporary pre-restore database %s; the verified safety backup remains.', previous.name)
        return {
            'restored': True, 'filename': selected.name,
            'safety_backup': safety_backup.name,
            'tables_verified': int(restored_check.get('tables_verified') or selected_check.get('tables_verified') or 0),
            'integrity': 'ok',
            'message': 'Database restored. A verified safety backup of the previous database was retained.',
        }
    except HTTPException:
        raise
    except Exception as exc:
        _LOGGER.exception('Database restore failed for %s', filename)
        _record_system_event('error', 'backup', f'Database restore failed for {filename}.', f'{type(exc).__name__}: {exc}')
        raise HTTPException(500, 'Restore failed. XROB attempted to return to the previous database; check App Info → System health & backups before continuing.')
    finally:
        staged.unlink(missing_ok=True)


@app.post('/api/system/backup')
def create_database_backup():
    global _LAST_MANUAL_BACKUP_AT
    try:
        with _MANUAL_BACKUP_LOCK:
            now = clock.monotonic()
            elapsed = now - _LAST_MANUAL_BACKUP_AT
            if _LAST_MANUAL_BACKUP_AT and elapsed < MANUAL_BACKUP_COOLDOWN_SECONDS:
                retry_after = max(1, int(MANUAL_BACKUP_COOLDOWN_SECONDS - elapsed))
                raise HTTPException(429, f'Please wait {retry_after} seconds before creating another manual backup.')
            backup = _create_database_backup(force=True)
            if backup is None:
                raise HTTPException(409, 'The database has not been created yet.')
            _LAST_MANUAL_BACKUP_AT = now
        return {'created': True, 'filename': backup.name, 'size_bytes': backup.stat().st_size}
    except HTTPException:
        raise
    except Exception:
        print('Manual database backup failed.', flush=True)
        raise HTTPException(500, 'Database backup failed. See the add-on log for details.')


@app.post('/api/daily-meals/restore')
def restore_daily_meal_day(payload: Payload):
    try:
        plan_day = date.fromisoformat(str(payload.data.get('plan_date') or ''))
    except (TypeError, ValueError):
        raise HTTPException(400, 'Choose a valid date.')
    if plan_day < date.today():
        raise HTTPException(400, 'Past dates are read-only in the weekly meal plan.')
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        c.execute('DELETE FROM meal_schedule_skips WHERE plan_date=?', (plan_day.isoformat(),))
    rebuild_start = date.today() if plan_day == date.today() else date.today() + timedelta(days=1)
    rebuilt = _rebuild_automatic_meal_schedule(rebuild_start)
    return {'plan_date': plan_day.isoformat(), 'restored': True, **rebuilt}


@app.get('/api/meal-schedule-skips')
def list_meal_schedule_skips(start_date: str | None = None, end_date: str | None = None):
    try:
        start = date.fromisoformat(start_date) if start_date else date.today()
        end = date.fromisoformat(end_date) if end_date else start + timedelta(days=90)
        if end < start or (end - start).days > 365:
            raise ValueError()
    except (TypeError, ValueError):
        raise HTTPException(400, 'Choose a valid date range up to 365 days.')
    return rows('SELECT plan_date FROM meal_schedule_skips WHERE plan_date BETWEEN ? AND ? ORDER BY plan_date', (start.isoformat(), end.isoformat()))


TELEGRAM_PREFERENCE_DEFAULTS = {
    'morning_report_enabled': '0',
    'morning_report_time': '07:30',
    'evening_recap_enabled': '0',
    'evening_recap_time': '21:00',
    'weekly_productivity_enabled': '0',
    'weekly_productivity_weekday': '6',
    'weekly_productivity_time': '19:00',
    'playful_messages_enabled': '0',
    'playful_frequency': 'few',
    'mikasa_learning_enabled': '1',
    'mikasa_photo_rotation_enabled': '0',
    'mikasa_photo_rotation_interval': 'weekly',
    'finance_weekly_report_enabled': '1',
    'finance_weekly_report_weekday': '4',
    'finance_weekly_report_time': '18:00',
}


def _telegram_setting_get(key: str, default: str = '') -> str:
    row = one('SELECT value FROM telegram_state WHERE key=?', (f'setting:{key}',))
    return str(row['value']) if row else default


def _telegram_setting_set(key: str, value: str) -> None:
    with connect() as c:
        c.execute("INSERT INTO telegram_state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                  (f'setting:{key}', str(value)))


def get_telegram_preferences() -> dict[str, Any]:
    values = {key: _telegram_setting_get(key, default)
              for key, default in TELEGRAM_PREFERENCE_DEFAULTS.items()}
    return {
        'morning_report_enabled': values['morning_report_enabled'] == '1',
        'morning_report_time': values['morning_report_time'],
        'evening_recap_enabled': values['evening_recap_enabled'] == '1',
        'evening_recap_time': values['evening_recap_time'],
        'weekly_productivity_enabled': values['weekly_productivity_enabled'] == '1',
        'weekly_productivity_weekday_index': int(values['weekly_productivity_weekday']) if str(values['weekly_productivity_weekday']).isdigit() and 0 <= int(values['weekly_productivity_weekday']) <= 6 else 6,
        'weekly_productivity_time': values['weekly_productivity_time'],
        'playful_messages_enabled': values['playful_messages_enabled'] == '1',
        'playful_frequency': values['playful_frequency'],
        'mikasa_learning_enabled': values['mikasa_learning_enabled'] == '1',
        'mikasa_photo_rotation_enabled': values['mikasa_photo_rotation_enabled'] == '1',
        'mikasa_photo_rotation_interval': values['mikasa_photo_rotation_interval'],
        'telegram_configured': bool(TOKEN and ALLOWED_CHAT),
        'timezone': os.getenv('TZ', 'Local add-on time'),
    }


@app.get('/api/telegram-settings')
def read_telegram_settings():
    return get_telegram_preferences()


@app.post('/api/telegram-settings')
def save_telegram_settings(payload: Payload):
    data = payload.data
    current = get_telegram_preferences()
    updates: dict[str, str] = {}
    for field, key in (
        ('morning_report_enabled', 'morning_report_enabled'),
        ('evening_recap_enabled', 'evening_recap_enabled'),
        ('weekly_productivity_enabled', 'weekly_productivity_enabled'),
        ('playful_messages_enabled', 'playful_messages_enabled'),
        ('mikasa_learning_enabled', 'mikasa_learning_enabled'),
        ('mikasa_photo_rotation_enabled', 'mikasa_photo_rotation_enabled'),
    ):
        if field in data:
            if not isinstance(data[field], bool):
                raise HTTPException(400, f'{field} must be true or false.')
            updates[key] = '1' if data[field] else '0'
    if 'morning_report_time' in data:
        value = str(data['morning_report_time'] or '').strip()
        try:
            parsed = datetime.strptime(value, '%H:%M')
            if parsed.strftime('%H:%M') != value:
                raise ValueError()
        except ValueError:
            raise HTTPException(400, 'Choose a valid morning report time in 24-hour HH:MM format.')
        updates['morning_report_time'] = value
    for field, key, label, default in (
        ('evening_recap_time', 'evening_recap_time', 'Evening recap time', '21:00'),
        ('weekly_productivity_time', 'weekly_productivity_time', 'Weekly productivity review time', '19:00'),
    ):
        if field in data:
            value = str(data[field] or default).strip()
            try:
                parsed = datetime.strptime(value, '%H:%M')
                if parsed.strftime('%H:%M') != value:
                    raise ValueError()
            except ValueError:
                raise HTTPException(400, f'{label} must use 24-hour HH:MM format.')
            updates[key] = value
    if 'weekly_productivity_weekday' in data or 'weekly_productivity_weekday_index' in data:
        raw = data.get('weekly_productivity_weekday_index', data.get('weekly_productivity_weekday'))
        if isinstance(raw, str) and raw.strip().casefold() in {name.casefold() for name in WEEKDAY_NAMES}:
            weekday_index = next(i for i, name in enumerate(WEEKDAY_NAMES) if name.casefold() == raw.strip().casefold())
        else:
            try:
                text_value = str(raw).strip()
                if not text_value or not text_value.lstrip('+-').isdigit():
                    raise ValueError()
                weekday_index = int(text_value)
            except (TypeError, ValueError, OverflowError):
                raise HTTPException(400, 'Choose a valid productivity review weekday.')
        if not 0 <= weekday_index <= 6:
            raise HTTPException(400, 'Productivity review weekday must be Monday (0) through Sunday (6).')
        updates['weekly_productivity_weekday'] = str(weekday_index)
    if 'playful_frequency' in data:
        value = str(data['playful_frequency'] or '').strip().lower()
        if value not in ('few', 'daily'):
            raise HTTPException(400, 'Choose either a few times per week or daily.')
        updates['playful_frequency'] = value
    if 'mikasa_photo_rotation_interval' in data:
        value = str(data['mikasa_photo_rotation_interval'] or '').strip().lower()
        if value not in ('daily', 'every_3_days', 'weekly'):
            raise HTTPException(400, 'Choose daily, every 3 days, or weekly photo rotation.')
        updates['mikasa_photo_rotation_interval'] = value
    for key, value in updates.items():
        _telegram_setting_set(key, value)
    return get_telegram_preferences()


APP_PREFERENCE_DEFAULTS = {
    'meal_intensity_light_max_kcal': 400,
    'meal_intensity_medium_max_kcal': 700,
    'treadmill_heat_red_max_minutes': 30,
    'treadmill_heat_green_min_minutes': 60,
    'gym_heat_red_max_sessions': 1,
    'gym_heat_green_min_sessions': 3,
}


def get_app_preferences() -> dict[str, int]:
    result: dict[str, int] = {}
    for key, default in APP_PREFERENCE_DEFAULTS.items():
        raw = _telegram_setting_get(key, str(default))
        try:
            result[key] = int(raw)
        except (TypeError, ValueError):
            result[key] = default
    return result


@app.get('/api/app-settings')
def read_app_settings():
    return get_app_preferences()


@app.post('/api/app-settings')
def save_app_settings(payload: Payload):
    data = payload.data
    values = get_app_preferences()
    bounds = {
        'meal_intensity_light_max_kcal': (0, 10000),
        'meal_intensity_medium_max_kcal': (1, 10000),
        'treadmill_heat_red_max_minutes': (0, 1440),
        'treadmill_heat_green_min_minutes': (1, 1440),
        'gym_heat_red_max_sessions': (0, 100),
        'gym_heat_green_min_sessions': (1, 100),
    }
    for key, (minimum, maximum) in bounds.items():
        if key not in data:
            continue
        raw = data[key]
        try:
            number = int(raw)
            if str(raw).strip() not in (str(number), f'{number}.0') or not minimum <= number <= maximum:
                raise ValueError()
        except (TypeError, ValueError):
            raise HTTPException(400, f'{key} must be a whole number between {minimum} and {maximum}.')
        values[key] = number
    if values['meal_intensity_medium_max_kcal'] <= values['meal_intensity_light_max_kcal']:
        raise HTTPException(400, 'The Medium calorie limit must be greater than the Light limit.')
    if values['treadmill_heat_green_min_minutes'] <= values['treadmill_heat_red_max_minutes']:
        raise HTTPException(400, 'The treadmill green threshold must be greater than its red threshold.')
    if values['gym_heat_green_min_sessions'] <= values['gym_heat_red_max_sessions']:
        raise HTTPException(400, 'The gym green threshold must be greater than its red threshold.')
    for key, value in values.items():
        _telegram_setting_set(key, str(value))
    return get_app_preferences()


# Mikasa Telegram profile-photo gallery --------------------------------------
def _mikasa_photo_filename(filename: str) -> str:
    """Return a safe, flat JPG filename; never accept caller-supplied paths."""
    raw = str(filename or '').strip().replace('\\', '/')
    if '/' in raw or raw in ('', '.', '..'):
        raise HTTPException(400, 'Choose a JPG/JPEG image file.')
    source = Path(raw)
    if source.suffix.lower() not in ('.jpg', '.jpeg'):
        raise HTTPException(415, 'Telegram profile photos must be JPG/JPEG files.')
    stem = re.sub(r'[^A-Za-z0-9_-]+', '_', source.stem).strip('_-')[:60] or 'mikasa'
    return stem + '.jpg'


def _mikasa_validate_jpeg(content: bytes) -> None:
    if not content or len(content) > MIKASA_PHOTO_MAX_BYTES:
        raise HTTPException(413, 'Each photo must be between 1 byte and 10 MB.')
    if len(content) < 4 or content[:3] != b'\xff\xd8\xff' or b'\xff\xd9' not in content[-65536:]:
        raise HTTPException(415, 'The uploaded file is not a complete JPEG image. Please use JPG/JPEG.')


def _save_mikasa_photo(filename: str, content: bytes) -> dict[str, Any]:
    safe_name = _mikasa_photo_filename(filename)
    _mikasa_validate_jpeg(content)
    target = MIKASA_PHOTO_DIR / safe_name
    if target.exists():
        stem = Path(safe_name).stem
        index = 2
        while (MIKASA_PHOTO_DIR / f'{stem}_{index}.jpg').exists():
            index += 1
        safe_name = f'{stem}_{index}.jpg'
        target = MIKASA_PHOTO_DIR / safe_name
    temporary = target.with_suffix('.jpg.part')
    try:
        temporary.write_bytes(content)
        temporary.replace(target)
    except OSError as exc:
        temporary.unlink(missing_ok=True)
        raise HTTPException(500, f'Could not save the photo: {exc}') from exc
    return {'filename': safe_name, 'size_bytes': len(content), 'url': f'/api/mikasa/photos/file/{safe_name}'}


def _mikasa_selected_avatar_file() -> str:
    selected = _telegram_setting_get('mikasa_avatar_file', '')
    if selected:
        candidate = MIKASA_PHOTO_DIR / selected
        if candidate.is_file() and not candidate.is_symlink() and candidate.parent.resolve() == MIKASA_PHOTO_DIR.resolve():
            return selected
    # Keep the Telegram profile photo as the natural default. If no synced
    # Telegram image is available, use the most recent local gallery item.
    active = _telegram_setting_get('mikasa_photo_active_file', '')
    candidates = [active] if active else []
    try:
        candidates.extend(item.name for item in sorted(
            (p for p in MIKASA_PHOTO_DIR.iterdir() if p.is_file() and not p.is_symlink() and p.suffix.lower() == '.jpg'),
            key=lambda p: p.stat().st_mtime, reverse=True,
        ))
    except OSError:
        pass
    for filename in candidates:
        if filename and re.fullmatch(r'[A-Za-z0-9_-]{1,64}(?:_[0-9]+)?\.jpg', filename):
            candidate = MIKASA_PHOTO_DIR / filename
            if candidate.is_file() and not candidate.is_symlink():
                return filename
    return ''


def _mikasa_photo_gallery_payload() -> dict[str, Any]:
    active = _telegram_setting_get('mikasa_photo_active_file', '')
    selected_avatar = _mikasa_selected_avatar_file()
    photos = []
    try:
        items = sorted((item for item in MIKASA_PHOTO_DIR.iterdir()
                        if item.is_file() and not item.is_symlink() and item.suffix.lower() == '.jpg'), key=lambda item: item.name.lower())
    except OSError:
        items = []
    for item in items:
        try:
            size = item.stat().st_size
        except OSError:
            continue
        photos.append({
            'filename': item.name,
            'size_bytes': size,
            'url': f'/api/mikasa/photos/file/{item.name}',
            'is_active': item.name == active,
            'is_avatar': item.name == selected_avatar,
            'source': 'telegram' if item.name.startswith('tg_') else 'uploaded',
        })
    return {
        'folder': str(MIKASA_PHOTO_DIR),
        'count': len(photos),
        'photos': photos,
        'active_filename': active or None,
        'avatar_filename': selected_avatar or None,
        'telegram_photo_count': sum(1 for item in photos if item['source'] == 'telegram'),
        'rotation_enabled': _telegram_setting_get('mikasa_photo_rotation_enabled', '0') == '1',
        'rotation_interval': _telegram_setting_get('mikasa_photo_rotation_interval', 'weekly'),
        'telegram_configured': bool(TOKEN and ALLOWED_CHAT),
        'telegram_token_configured': bool(TOKEN),
    }


@app.get('/api/mikasa/avatar/status')
def get_mikasa_avatar_status():
    filename = _mikasa_selected_avatar_file()
    changed = _telegram_setting_get('mikasa_avatar_updated_at', '') or _telegram_setting_get('mikasa_photo_last_changed_at', '')
    if filename and not changed:
        try:
            changed = str((MIKASA_PHOTO_DIR / filename).stat().st_mtime_ns)
        except OSError:
            changed = ''
    version = f'{filename or "none"}:{changed or "0"}'
    return Response(content=json.dumps({'filename': filename or None, 'version': version}), media_type='application/json', headers={'Cache-Control': 'no-store'})


@app.get('/api/mikasa/avatar')
def get_mikasa_avatar():
    """Serve the selected, locally cached Telegram/profile-gallery avatar."""
    filename = _mikasa_selected_avatar_file()
    if not filename:
        raise HTTPException(404, 'No Mikasa avatar is selected. Sync Telegram profile photos or upload a JPG.')
    target = MIKASA_PHOTO_DIR / filename
    if target.is_symlink() or not target.is_file() or target.parent.resolve() != MIKASA_PHOTO_DIR.resolve():
        raise HTTPException(404, 'Mikasa avatar not found.')
    return FileResponse(target, media_type='image/jpeg', headers={'Cache-Control': 'no-store'})


@app.post('/api/mikasa/photos/select')
async def select_mikasa_avatar(payload: Payload):
    """Set one gallery image as both the Telegram bot photo and XROB avatar.

    Commit the local avatar only after Telegram confirms setMyProfilePhoto, so
    a failed network/API request cannot leave the website and Telegram apart.
    """
    filename = str(payload.data.get('filename') or '').strip()
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}(?:_[0-9]+)?\.jpg', filename):
        raise HTTPException(400, 'Choose a photo from Mikasa’s gallery.')
    target = MIKASA_PHOTO_DIR / filename
    if target.is_symlink() or not target.is_file() or target.parent.resolve() != MIKASA_PHOTO_DIR.resolve():
        raise HTTPException(404, 'That Mikasa photo is no longer available.')
    if not TOKEN:
        raise HTTPException(503, 'Telegram bot token is not configured. The photo was not changed.')
    import httpx
    try:
        timeout = httpx.Timeout(30.0, connect=8.0)
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            await _apply_mikasa_profile_photo(client, target)
    except Exception as exc:
        print(f'Mikasa website photo selection could not sync to Telegram: {type(exc).__name__}: {exc}', flush=True)
        message = str(exc).strip() or 'Telegram did not confirm the profile photo update.'
        raise HTTPException(502, f'Telegram profile photo was not changed: {message[:300]}') from None
    return {
        'selected': True, 'telegram_updated': True, 'website_updated': True,
        'filename': filename, 'avatar_url': '/api/mikasa/avatar',
        **_mikasa_photo_gallery_payload(),
    }


def _mikasa_telegram_photo_filename(file_unique_id: str, fallback_content: bytes = b'') -> str:
    stable_id = re.sub(r'[^A-Za-z0-9_-]', '', str(file_unique_id or ''))[:48]
    if not stable_id:
        stable_id = hashlib.sha256(fallback_content).hexdigest()[:32]
    return f'tg_{stable_id}.jpg'


def _save_mikasa_telegram_photo(file_unique_id: str, content: bytes) -> dict[str, Any]:
    """Atomically cache one Telegram profile photo under a stable filename."""
    _mikasa_validate_jpeg(content)
    filename = _mikasa_telegram_photo_filename(file_unique_id, content)
    target = MIKASA_PHOTO_DIR / filename
    temporary = MIKASA_PHOTO_DIR / f'.{filename}.part'
    try:
        temporary.write_bytes(content)
        temporary.replace(target)
    except OSError as exc:
        temporary.unlink(missing_ok=True)
        raise RuntimeError('Could not cache a Telegram profile photo.') from exc
    return {'filename': filename, 'size_bytes': len(content), 'url': f'/api/mikasa/photos/file/{filename}'}


async def _sync_mikasa_telegram_profile_photos() -> dict[str, Any]:
    """Import recent profile images exposed by Telegram for this bot account.

    Uses only Bot API read methods (getMe, getUserProfilePhotos, getFile) and
    caches at most 25 recent pictures. It never changes the bot's Telegram
    profile photo as a side effect.
    """
    if not TOKEN:
        raise HTTPException(400, 'Configure the Telegram bot token in the Home Assistant add-on options first.')
    import httpx

    api_base = f'https://api.telegram.org/bot{TOKEN}'
    file_base = f'https://api.telegram.org/file/bot{TOKEN}'
    timeout = httpx.Timeout(20.0, connect=6.0)
    imported: list[str] = []
    total_count = 0
    bot_name = 'Mikasa'
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            me_response = await client.get(f'{api_base}/getMe')
            me = _telegram_response_data(me_response, 'getMe').get('result') or {}
            bot_id = me.get('id')
            if not isinstance(bot_id, int) or bot_id <= 0:
                raise RuntimeError('Telegram did not return a valid bot ID.')
            bot_name = str(me.get('first_name') or 'Mikasa')[:80]

            photos_response = await client.post(
                f'{api_base}/getUserProfilePhotos',
                json={'user_id': bot_id, 'offset': 0, 'limit': 25},
            )
            photo_data = _telegram_response_data(photos_response, 'getUserProfilePhotos').get('result') or {}
            groups = photo_data.get('photos') or []
            total_count = int(photo_data.get('total_count') or 0)

            for group in groups[:25]:
                if not isinstance(group, list) or not group:
                    continue
                variants = [item for item in group if isinstance(item, dict) and item.get('file_id')]
                if not variants:
                    continue
                best = max(variants, key=lambda item: (
                    int(item.get('file_size') or 0),
                    int(item.get('width') or 0) * int(item.get('height') or 0),
                ))
                stable_key = str(best.get('file_unique_id') or best['file_id'])
                cached_filename = _mikasa_telegram_photo_filename(stable_key)
                cached_path = MIKASA_PHOTO_DIR / cached_filename
                if cached_path.is_file() and not cached_path.is_symlink() and 0 < cached_path.stat().st_size <= MIKASA_PHOTO_MAX_BYTES:
                    imported.append(cached_filename)
                    continue
                file_response = await client.post(
                    f'{api_base}/getFile', json={'file_id': str(best['file_id'])}
                )
                file_info = _telegram_response_data(file_response, 'getFile').get('result') or {}
                file_path = str(file_info.get('file_path') or '')
                parts = Path(file_path).parts
                if not file_path or file_path.startswith('/') or '..' in parts or len(file_path) > 512:
                    continue
                if int(file_info.get('file_size') or 0) > MIKASA_PHOTO_MAX_BYTES:
                    continue
                image_response = await client.get(f'{file_base}/{file_path}')
                image_response.raise_for_status()
                content = image_response.content
                if len(content) > MIKASA_PHOTO_MAX_BYTES:
                    continue
                saved = _save_mikasa_telegram_photo(stable_key, content)
                imported.append(saved['filename'])
    except HTTPException:
        raise
    except Exception as exc:
        # Never include the request URL in the API error: it contains the bot token.
        print(f'Telegram profile-photo sync failed ({type(exc).__name__}).', flush=True)
        raise HTTPException(502, 'Telegram profile-photo sync failed. Check the bot token, Telegram connection and add-on log.') from None

    selected = _mikasa_selected_avatar_file()
    if imported and not selected:
        selected = imported[0]
        _telegram_setting_set('mikasa_avatar_file', selected)
    elif imported and not _telegram_setting_get('mikasa_avatar_file', ''):
        # Telegram returns the newest profile photo first; use it as the
        # default avatar only when the user has not selected one before.
        selected = imported[0]
        _telegram_setting_set('mikasa_avatar_file', selected)

    message = (
        f'Synced {len(imported)} Telegram profile photo(s) for {bot_name}.'
        if imported else
        'Telegram did not return profile photos for this bot. The current avatar was left unchanged. You can still upload a JPG to the local gallery.'
    )
    return {
        'synced': len(imported), 'total_count': total_count,
        'bot_name': bot_name, 'selected_avatar': selected or None,
        'message': message, **_mikasa_photo_gallery_payload(),
    }


@app.post('/api/mikasa/photos/sync-telegram')
async def sync_mikasa_telegram_photos():
    return await _sync_mikasa_telegram_profile_photos()


@app.get('/api/mikasa/photos')
def list_mikasa_photos():
    return _mikasa_photo_gallery_payload()


@app.get('/api/mikasa/photos/file/{filename}')
def get_mikasa_photo_file(filename: str):
    if Path(filename).name != filename or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}(?:_[0-9]+)?\.jpg', filename):
        raise HTTPException(404, 'Photo not found.')
    target = MIKASA_PHOTO_DIR / filename
    if target.is_symlink() or not target.is_file():
        raise HTTPException(404, 'Photo not found.')
    return FileResponse(target, media_type='image/jpeg', headers={'Cache-Control': 'private, max-age=3600'})


@app.post('/api/mikasa/photos/upload')
async def upload_mikasa_photo(request: Request, filename: str = Query(..., min_length=1, max_length=180)):
    """Upload raw JPG bytes; no multipart parser or extra dependency is required."""
    content_length = request.headers.get('content-length')
    if content_length:
        try:
            if int(content_length) > MIKASA_PHOTO_MAX_BYTES:
                raise HTTPException(413, 'Each photo must be 10 MB or smaller.')
        except ValueError as exc:
            raise HTTPException(400, 'Invalid Content-Length header.') from exc
    content = await request.body()
    saved = _save_mikasa_photo(filename, content)
    return {'uploaded': True, **saved, **{'count': _mikasa_photo_gallery_payload()['count']}}


@app.delete('/api/mikasa/photos/{filename}')
def delete_mikasa_photo(filename: str):
    if Path(filename).name != filename or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}(?:_[0-9]+)?\.jpg', filename):
        raise HTTPException(404, 'Photo not found.')
    target = MIKASA_PHOTO_DIR / filename
    if target.is_symlink() or not target.is_file():
        raise HTTPException(404, 'Photo not found.')
    try:
        target.unlink()
    except OSError as exc:
        raise HTTPException(500, f'Could not remove the photo: {exc}') from exc
    if _telegram_setting_get('mikasa_avatar_file', '') == filename:
        _telegram_setting_set('mikasa_avatar_file', '')
    if _telegram_setting_get('mikasa_photo_active_file', '') == filename:
        _telegram_setting_set('mikasa_photo_active_file', '')
    return {'deleted': True, 'filename': filename, 'count': _mikasa_photo_gallery_payload()['count']}


# Mikasa single-file updater ---------------------------------------------------
def _mikasa_version_tuple(value: str) -> tuple[int, int, int, int]:
    """Normalize numeric versions so 9.7.0 equals 9.7.0.0."""
    match = re.fullmatch(r'\s*(\d+(?:\.\d+){1,3})\s*', str(value or ''))
    if not match:
        raise ValueError('The Mikasa persona must declare a numeric version such as 9.8.0.')
    parts = tuple(int(part) for part in match.group(1).split('.'))
    return (parts + (0, 0, 0, 0))[:4]


def _mikasa_update_status() -> dict[str, Any]:
    return {
        'current_version': str(getattr(mikasa_persona, 'PERSONA_VERSION', 'unknown')),
        'source': MIKASA_PERSONA_SOURCE,
        'github_file': 'xrob-assistant/rootfs/mikasa_persona.py',
        'engine_version': str(getattr(mikasa_persona, 'MIKASA_PERSONA_ENGINE_VERSION', 'unknown')),
        'github_url': MIKASA_GITHUB_RAW_URL,
        'last_checked': _telegram_setting_get('mikasa_update_last_checked', ''),
        'last_result': _telegram_setting_get('mikasa_update_last_result', ''),
    }


async def _fetch_mikasa_persona_file() -> bytes:
    import httpx
    parsed = urlparse(MIKASA_GITHUB_RAW_URL)
    if parsed.scheme != 'https' or parsed.hostname != MIKASA_GITHUB_RAW_HOST:
        raise RuntimeError('Mikasa update URL is not the trusted HTTPS GitHub raw host.')
    chunks: list[bytes] = []
    total = 0
    async with httpx.AsyncClient(timeout=25, follow_redirects=False) as client:
        async with client.stream(
            'GET', MIKASA_GITHUB_RAW_URL,
            headers={'Accept': 'text/plain', 'Cache-Control': 'no-cache'},
        ) as response:
            if response.status_code == 404:
                raise RuntimeError(
                    'GitHub returned 404 for xrob-assistant/rootfs/mikasa_persona.py. '
                    'Check that the file exists at that exact path on the main branch.'
                )
            if response.status_code in (401, 403):
                raise RuntimeError(
                    'GitHub denied access to xrob-assistant/rootfs/mikasa_persona.py. '
                    'If the repository is private, the updater needs authenticated access.'
                )
            response.raise_for_status()
            final_url = urlparse(str(response.url))
            if final_url.scheme != 'https' or final_url.hostname != MIKASA_GITHUB_RAW_HOST:
                raise RuntimeError('GitHub redirected the Mikasa update outside the trusted raw host.')
            content_length = response.headers.get('content-length')
            if content_length and content_length.isdigit() and int(content_length) > MIKASA_PERSONA_MAX_BYTES:
                raise RuntimeError('The Mikasa Python file exceeds the 1 MB limit.')
            async for chunk in response.aiter_bytes():
                total += len(chunk)
                if total > MIKASA_PERSONA_MAX_BYTES:
                    raise RuntimeError('The Mikasa Python file exceeds the 1 MB limit.')
                chunks.append(chunk)
    raw = b''.join(chunks)
    if not raw:
        raise RuntimeError('The GitHub Mikasa Python file is empty.')
    try:
        source = raw.decode('utf-8')
        compile(source, 'mikasa_persona.py', 'exec')
    except (UnicodeDecodeError, SyntaxError) as exc:
        raise RuntimeError(f'The GitHub Mikasa file is not valid UTF-8 Python: {exc}') from exc
    return raw

async def _check_and_install_mikasa_update() -> dict[str, Any]:
    """Fetch, validate and atomically install exactly one Python file."""
    global mikasa_persona, MIKASA_PERSONA_SOURCE
    checked_at = datetime.now().astimezone().isoformat(timespec='seconds')
    async with _MIKASA_UPDATE_LOCK:
        stage: Path | None = None
        target = DATA / 'mikasa_persona.py'
        backup_path: Path | None = None
        previous_module = mikasa_persona
        previous_source = MIKASA_PERSONA_SOURCE
        replaced = False
        try:
            raw = await _fetch_mikasa_persona_file()
            DATA.mkdir(parents=True, exist_ok=True)
            stage = DATA / f'.mikasa_persona.{os.getpid()}.{clock.time_ns()}.candidate.py'
            stage.write_bytes(raw)
            candidate = _load_persona_file(stage, f'xrob_mikasa_candidate_{os.getpid()}')
            remote_version = str(getattr(candidate, 'PERSONA_VERSION', '')).strip()
            remote_order = _mikasa_version_tuple(remote_version)
            current_version = str(getattr(previous_module, 'PERSONA_VERSION', 'unknown'))
            current_order = _mikasa_version_tuple(current_version)
            if remote_order <= current_order:
                message = f'Mikasa is already up to date ({current_version}).'
                try:
                    _telegram_setting_set('mikasa_update_last_checked', checked_at)
                    _telegram_setting_set('mikasa_update_last_result', message)
                except Exception as status_error:
                    print(f'Mikasa update status could not be saved: {type(status_error).__name__}', flush=True)
                return {'checked': True, 'updated': False, 'message': message, **_mikasa_update_status()}

            if target.is_symlink():
                raise RuntimeError('The local Mikasa destination is a symbolic link; update cancelled.')
            backup_dir = DATA / 'backups' / 'mikasa_persona'
            backup_dir.mkdir(parents=True, exist_ok=True)
            active_source = target if target.is_file() else Path(
                getattr(previous_module, '__xrob_source_path__', getattr(previous_module, '__file__', ''))
            )
            if active_source.is_file() and not active_source.is_symlink():
                stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
                backup_path = backup_dir / f'mikasa_persona-{current_version}-{stamp}.py'
                shutil.copy2(active_source, backup_path)

            # The candidate has already been imported and API-validated from a staging file.
            # Replacing the same-directory target is atomic; no other Mikasa files are touched.
            os.replace(stage, target)
            stage = None
            replaced = True
            if target.read_bytes() != raw:
                raise RuntimeError('The installed Mikasa file does not match the validated download.')

            candidate.__file__ = str(target)
            candidate.__xrob_source_path__ = str(target)
            MIKASA_PERSONA_SOURCE = 'GitHub single file'
            _bind_mikasa_persona_engine(candidate)
            try:
                _record_mikasa_learning_persona_version(remote_version)
            except Exception as learning_error:
                # Version history is informational; it must not invalidate a sound persona update.
                print(f'Mikasa version history could not be recorded: {type(learning_error).__name__}', flush=True)

            message = f'Mikasa was updated to {remote_version}. Only mikasa_persona.py was changed; Mikasa’s persona, replies, command handling and learning logic were updated together without upgrading XROB or your database.'
            try:
                _telegram_setting_set('mikasa_update_last_checked', checked_at)
                _telegram_setting_set('mikasa_update_last_result', message)
            except Exception as status_error:
                print(f'Mikasa update status could not be saved: {type(status_error).__name__}', flush=True)
            return {
                'checked': True, 'updated': True,
                'backup': backup_path.name if backup_path else '',
                'message': message, **_mikasa_update_status(),
            }
        except HTTPException:
            raise
        except Exception as exc:
            mikasa_persona = previous_module
            MIKASA_PERSONA_SOURCE = previous_source
            if replaced:
                try:
                    if backup_path and backup_path.is_file():
                        rollback = DATA / f'.mikasa_persona.rollback.{os.getpid()}.py'
                        shutil.copy2(backup_path, rollback)
                        os.replace(rollback, target)
                    else:
                        target.unlink(missing_ok=True)
                    _bind_mikasa_persona_engine(previous_module)
                except Exception as rollback_error:
                    print(f'CRITICAL: Mikasa persona rollback failed: {type(rollback_error).__name__}', flush=True)
            try:
                _telegram_setting_set('mikasa_update_last_checked', checked_at)
                _telegram_setting_set('mikasa_update_last_result', f'Update failed safely · {str(exc)[:220]}')
            except Exception as status_error:
                print(f'Mikasa update failure status could not be saved: {type(status_error).__name__}', flush=True)
            raise HTTPException(502, f'Mikasa update failed safely; her current file was preserved: {exc}') from exc
        finally:
            if stage and stage.exists():
                stage.unlink(missing_ok=True)


@app.get('/api/mikasa/update-status')
def read_mikasa_update_status():
    return _mikasa_update_status()


@app.post('/api/mikasa/update/check')
async def check_mikasa_update():
    return await _check_and_install_mikasa_update()


def _retire_legacy_mikasa_runtime_file() -> None:
    """Back up and remove the obsolete second module only after its code is present in persona."""
    legacy = DATA / 'mikasa_runtime.py'
    if legacy.is_symlink():
        print('Legacy Mikasa runtime path is a symlink; leaving it untouched and inactive.', flush=True)
        return
    if not legacy.is_file():
        return
    engine_exports = tuple(getattr(mikasa_persona, 'MIKASA_ENGINE_EXPORTS', ()))
    if not engine_exports or any(not callable(getattr(mikasa_persona, name, None)) for name in engine_exports):
        print('Legacy Mikasa runtime was not removed because the single-file persona engine is not fully validated.', flush=True)
        return
    backup_dir = DATA / 'backups' / 'retired_mikasa_runtime'
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    backup = backup_dir / f'mikasa_runtime-legacy-{stamp}.py'
    shutil.copy2(legacy, backup)
    legacy.unlink()
    print(f'Retired obsolete Mikasa runtime file; backup saved as {backup.name}.', flush=True)



# Mikasa unmatched-message history (legacy storage retained) ----------------
# Unmatched messages are captured after the command engine reaches its generic
# fallback. Historical rows remain local for compatibility and are not exposed
# as an editable phrase-teaching interface.
def _mikasa_learning_counts() -> dict[str, int]:
    result = {'new': 0, 'learned': 0, 'ignored': 0}
    with connect() as c:
        for row in c.execute('SELECT status,COUNT(*) AS total FROM mikasa_learning_log GROUP BY status'):
            result[str(row['status'])] = int(row['total'])
    return result


@app.get('/api/mikasa/learning')
def list_mikasa_learning(status: str = 'open', limit: int = Query(100, ge=1, le=500)):
    allowed = {'open', 'new', 'learned', 'ignored', 'all'}
    selected = str(status or 'open').lower()
    if selected not in allowed:
        raise HTTPException(400, 'Choose open, new, learned, ignored or all.')
    where = "status='new'" if selected == 'open' else ('1=1' if selected == 'all' else 'status=?')
    params: tuple[Any, ...] = () if selected in ('open', 'all') else (selected,)
    items = rows(f'''SELECT id,sample_text,normalized_text,occurrences,status,teaching_reply,intent_note,
                            first_seen_at,last_seen_at,updated_at
                     FROM mikasa_learning_log WHERE {where}
                     ORDER BY CASE status WHEN 'new' THEN 0 WHEN 'learned' THEN 1 ELSE 2 END,
                              last_seen_at DESC,id DESC LIMIT ?''', (*params, limit))
    for item in items:
        item['sample_text'] = mikasa_persona.to_english_text(item.get('sample_text') or '')
        item['teaching_reply'] = mikasa_persona.to_english_text(item.get('teaching_reply') or '')
    counts = _mikasa_learning_counts()
    return {'items': items, 'counts': counts, 'total': sum(counts.values()), 'capture_enabled': _telegram_setting_get('mikasa_learning_enabled', '1') == '1'}


@app.get('/api/mikasa/learning/export.txt')
def export_mikasa_missed_messages():
    """Download the missed-message inbox as plain text for a future persona update."""
    items = rows('''SELECT sample_text,occurrences,first_seen_at,last_seen_at
                       FROM mikasa_learning_log WHERE status='new'
                       ORDER BY first_seen_at,id''')
    lines = [
        'MIKASA — MISSED TELEGRAM MESSAGES',
        'Copy or send this text log with the XROB project when requesting persona improvements.',
        '',
    ]
    if not items:
        lines.append('No missed text messages have been recorded.')
    else:
        for index, item in enumerate(items, 1):
            occurrences = max(1, int(item.get('occurrences') or 1))
            lines.append(f'{index}. Seen {occurrences} time' + ('s' if occurrences != 1 else ''))
            lines.append(f"   First seen: {item.get('first_seen_at') or 'unknown'}")
            lines.append(f"   Last seen:  {item.get('last_seen_at') or 'unknown'}")
            lines.append('   Message:')
            safe_message = mikasa_persona.to_english_text(str(item.get('sample_text') or ''))
            lines.extend('   ' + part for part in safe_message.splitlines())
            lines.append('')
    return PlainTextResponse(
        '\n'.join(lines).rstrip() + '\n',
        headers={'Content-Disposition': 'attachment; filename="mikasa-missed-messages.txt"'},
    )


@app.get('/api/mikasa/coverage.txt')
def export_mikasa_coverage_report():
    """Export a versioned map of supported intents, known limitations and missed text."""
    counts = _mikasa_learning_counts()
    missed = rows("""SELECT sample_text,occurrences,first_seen_at,last_seen_at
                    FROM mikasa_learning_log WHERE status='new'
                    ORDER BY last_seen_at DESC,id DESC LIMIT 500""")
    learned = rows("""SELECT sample_text,occurrences,updated_at FROM mikasa_learning_log
                     WHERE status='learned' ORDER BY updated_at DESC,id DESC LIMIT 200""")
    ignored = rows("""SELECT sample_text,occurrences,updated_at FROM mikasa_learning_log
                     WHERE status='ignored' ORDER BY updated_at DESC,id DESC LIMIT 200""")
    lines = [
        'XROB ASSISTANT — MIKASA MESSAGE COVERAGE REPORT',
        f'App version: {APP_VERSION} ({APP_RELEASE_CHANNEL})',
        f'Persona version: {getattr(mikasa_persona, "PERSONA_VERSION", "unknown")}',
        f'Generated: {datetime.now().astimezone().isoformat(timespec="seconds")}',
        '',
        'HOW TO READ THIS REPORT',
        'The examples below are verified command/social patterns and representative natural-language aliases.',
        'They are not an exhaustive list of every sentence Mikasa can interpret.',
        'Mikasa uses deterministic local rules and supported command patterns only. There is no cloud AI provider or local LLM. Unmatched requests are recorded in the local Activity log for later review.',
        '',
        'SUPPORTED APP INTENTS AND EXAMPLES',
    ]
    for name, examples in mikasa_persona.MIKASA_CAPABILITY_CATALOG:
        lines.append(f'[{name}]')
        lines.extend(f'  - {example}' for example in examples)
        lines.append('')
    lines.extend(['TELEGRAM ATTACHMENT HANDLING'])
    for name, description in mikasa_persona.MIKASA_ATTACHMENT_CAPABILITIES:
        lines.append(f'- {name}: {description}')
    lines.extend([
        '',
        'LOCAL MESSAGE COVERAGE COUNTS',
        f'- Unresolved messages needing review: {counts.get("new", 0)}',
        f'- Previously reviewed entries: {counts.get("learned", 0)}',
        f'- Ignored entries: {counts.get("ignored", 0)}',
        '',
        'UNRESOLVED MESSAGES TO IMPROVE',
    ])
    if missed:
        for index, item in enumerate(missed, 1):
            lines.append(f'{index}. Seen {max(1, int(item.get("occurrences") or 1))} time(s) · last {item.get("last_seen_at") or "unknown"}')
            lines.extend('   ' + part for part in str(item.get('sample_text') or '').splitlines())
    else:
        lines.append('None currently recorded.')
    lines.extend(['', 'PREVIOUSLY REVIEWED ENTRIES'])
    if learned:
        lines.extend(f'- {item.get("sample_text")} (seen {max(1, int(item.get("occurrences") or 1))} time(s))' for item in learned)
    else:
        lines.append('None.')
    lines.extend(['', 'IGNORED ENTRIES'])
    if ignored:
        lines.extend(f'- {item.get("sample_text")}' for item in ignored)
    else:
        lines.append('None.')
    lines.extend([
        '',
        'NOTES',
        '- Only text messages that reach Mikasa’s explicit unhandled fallback enter the unresolved list.',
        '- Messages with captions are handled as text. Media without captions may be acknowledged but not analysed.',
        '- User data and this report are stored locally in the XROB add-on configuration directory.',
    ])
    return PlainTextResponse(
        '\n'.join(lines).rstrip() + '\n',
        headers={'Content-Disposition': 'attachment; filename="mikasa-message-coverage-v1.5.38.txt"'},
    )


@app.patch('/api/mikasa/learning/{item_id}')
def update_mikasa_learning(item_id: int, payload: Payload):
    current = one('SELECT * FROM mikasa_learning_log WHERE id=?', (item_id,))
    if not current:
        raise HTTPException(404, 'Learning entry not found.')
    data = payload.data
    status = str(data.get('status', current['status']) or current['status']).strip().lower()
    if status not in ('new', 'learned', 'ignored'):
        raise HTTPException(400, 'Status must be new, learned or ignored.')
    reply = mikasa_persona.to_english_text(str(data.get('teaching_reply', current['teaching_reply']) or '').strip())
    note = str(data.get('intent_note', current['intent_note']) or '').strip()
    if len(reply) > 1200:
        raise HTTPException(400, 'Mikasa’s learned reply must be 1,200 characters or fewer.')
    if len(note) > 500:
        raise HTTPException(400, 'The learning note must be 500 characters or fewer.')
    if status == 'learned' and not reply:
        raise HTTPException(400, 'Add an English reply before enabling this custom entry.')
    if status == 'learned':
        duplicate = one("SELECT id FROM mikasa_learning_log WHERE status='learned' AND normalized_text=? AND id<>?", (current['normalized_text'], item_id))
        if duplicate:
            raise HTTPException(409, 'A custom reply for this exact request already exists.')
    with connect() as c:
        c.execute('''UPDATE mikasa_learning_log
                     SET status=?,teaching_reply=?,intent_note=?,updated_at=CURRENT_TIMESTAMP
                     WHERE id=?''', (status, reply, note, item_id))
    return one('''SELECT id,sample_text,normalized_text,occurrences,status,teaching_reply,intent_note,
                         first_seen_at,last_seen_at,updated_at
                  FROM mikasa_learning_log WHERE id=?''', (item_id,))


@app.delete('/api/mikasa/learning/{item_id}')
def delete_mikasa_learning(item_id: int):
    with connect() as c:
        cur = c.execute('DELETE FROM mikasa_learning_log WHERE id=?', (item_id,))
    if cur.rowcount == 0:
        raise HTTPException(404, 'Learning entry not found.')
    return {'deleted': True, 'id': item_id}


# Mikasa built-in intelligence settings. No external model runtime is used.
MIKASA_BUILTIN_DEFAULTS = {
    'mikasa_language': 'english',
    'mikasa_tone': 'warm',
    'mikasa_custom_instructions': '',
    'mikasa_activity_logging_enabled': '1',
}


def get_mikasa_brain_settings() -> dict[str, Any]:
    """Expose the bundled, deterministic assistant configuration."""
    values = {key: _telegram_setting_get(key, default) for key, default in MIKASA_BUILTIN_DEFAULTS.items()}
    if values.get('mikasa_language') != 'english':
        _telegram_setting_set('mikasa_language', 'english')
    return {
        'runtime': 'built_in',
        'intelligence_mode': 'bundled_rules_and_live_records',
        'memory_retrieval': 'disabled',
        'analysis_mode': 'local_saved_data_analytics',
        'language': 'english',
        'tone': values['mikasa_tone'],
        'custom_instructions': mikasa_persona.to_english_text(values['mikasa_custom_instructions']),
        'activity_logging_enabled': values['mikasa_activity_logging_enabled'] == '1',
        'learning_enabled': _telegram_setting_get('mikasa_learning_enabled', '1') == '1',
        'analysis_available': True,
    }


@app.get('/api/mikasa/brain')
def read_mikasa_brain_settings():
    settings = get_mikasa_brain_settings()
    settings['persona_version'] = str(getattr(mikasa_persona, 'PERSONA_VERSION', 'unknown'))
    settings['knowledge_count'] = int(one('SELECT COUNT(*) AS n FROM mikasa_knowledge WHERE enabled=1')['n'])
    settings['learned_count'] = int(one("SELECT COUNT(*) AS n FROM mikasa_learning_log WHERE status='learned'")['n'])
    settings['activity_count'] = int(one('SELECT COUNT(*) AS n FROM mikasa_activity_log')['n'])
    return settings


@app.post('/api/mikasa/brain')
def save_mikasa_brain_settings(payload: Payload):
    data = payload.data
    updates: dict[str, str] = {'mikasa_language': 'english'}
    if 'language' in data and str(data['language'] or '').strip().lower() not in ('', 'english'):
        raise HTTPException(400, 'Mikasa supports English only.')
    if 'tone' in data:
        tone = str(data['tone'] or '').strip().lower()
        if tone not in ('warm', 'balanced', 'direct'):
            raise HTTPException(400, 'Tone must be warm, balanced or direct.')
        updates['mikasa_tone'] = tone
    if 'custom_instructions' in data:
        instructions = str(data['custom_instructions'] or '').strip()
        if len(instructions) > 1800:
            raise HTTPException(400, 'Custom instructions must be 1,800 characters or fewer.')
        if mikasa_persona.normalize_english_command(instructions) == '__english_only_input__':
            raise HTTPException(400, 'Custom instructions must be written in English.')
        updates['mikasa_custom_instructions'] = instructions
    if 'activity_logging_enabled' in data:
        if not isinstance(data['activity_logging_enabled'], bool):
            raise HTTPException(400, 'activity_logging_enabled must be true or false.')
        updates['mikasa_activity_logging_enabled'] = '1' if data['activity_logging_enabled'] else '0'
    if 'learning_enabled' in data:
        if not isinstance(data['learning_enabled'], bool):
            raise HTTPException(400, 'learning_enabled must be true or false.')
        updates['mikasa_learning_enabled'] = '1' if data['learning_enabled'] else '0'
    for key, value in updates.items():
        _telegram_setting_set(key, value)
    return read_mikasa_brain_settings()






@app.get('/api/mikasa/knowledge')
def list_mikasa_knowledge(limit: int = Query(300, ge=1, le=1000)):
    items = rows('SELECT id,phrase,normalized_phrase,reply,locale,category,enabled,notes,created_at,updated_at FROM mikasa_knowledge ORDER BY category,phrase COLLATE NOCASE LIMIT ?', (limit,))
    for item in items:
        item['reply'] = mikasa_persona.to_english_text(item.get('reply') or '')
    return {'items': items, 'total': len(items)}


@app.post('/api/mikasa/knowledge')
def create_mikasa_knowledge(payload: Payload):
    data = payload.data
    phrase = str(data.get('phrase') or '').strip()
    raw_reply = str(data.get('reply') or '').strip()
    if mikasa_persona.normalize_english_command(raw_reply) == '__english_only_input__':
        raise HTTPException(400, 'Mikasa knowledge replies must be written in English.')
    reply = mikasa_persona.to_english_text(raw_reply)
    normalized = _normalize_mikasa_knowledge_phrase(phrase)
    if not normalized:
        raise HTTPException(400, 'Add a phrase that Mikasa should recognise.')
    if len(phrase) > 300 or len(reply) > 2000:
        raise HTTPException(400, 'Phrase limit is 300 characters and reply limit is 2,000 characters.')
    if not reply:
        raise HTTPException(400, 'Add the exact reply Mikasa should send.')
    locale = str(data.get('locale') or 'english').lower()
    if locale != 'english' or mikasa_persona.normalize_english_command(phrase) == '__english_only_input__' or mikasa_persona.normalize_english_command(reply) == '__english_only_input__':
        raise HTTPException(400, 'Mikasa knowledge entries must be written in English.')
    category = str(data.get('category') or 'custom').strip()[:60] or 'custom'
    notes = str(data.get('notes') or '').strip()[:500]
    if 'enabled' in data and not isinstance(data['enabled'], bool):
        raise HTTPException(400, 'enabled must be true or false.')
    enabled = 1 if data.get('enabled', True) else 0
    try:
        with connect() as c:
            cur = c.execute("""INSERT INTO mikasa_knowledge(phrase,normalized_phrase,reply,locale,category,enabled,notes)
                               VALUES(?,?,?,?,?,?,?)""", (phrase, normalized, reply, locale, category, enabled, notes))
            item_id = cur.lastrowid
    except sqlite3.IntegrityError:
        raise HTTPException(409, 'That phrase already exists. Edit the existing database entry instead.')
    return one('SELECT * FROM mikasa_knowledge WHERE id=?', (item_id,))


@app.patch('/api/mikasa/knowledge/{item_id}')
def update_mikasa_knowledge(item_id: int, payload: Payload):
    current = one('SELECT * FROM mikasa_knowledge WHERE id=?', (item_id,))
    if not current:
        raise HTTPException(404, 'Knowledge entry not found.')
    data = payload.data
    phrase = str(data.get('phrase', current['phrase']) or '').strip()
    raw_reply = str(data.get('reply', current['reply']) or '').strip()
    if mikasa_persona.normalize_english_command(raw_reply) == '__english_only_input__':
        raise HTTPException(400, 'Mikasa knowledge replies must be written in English.')
    reply = mikasa_persona.to_english_text(raw_reply)
    normalized = _normalize_mikasa_knowledge_phrase(phrase)
    locale = str(data.get('locale', current['locale']) or current['locale']).lower()
    category = str(data.get('category', current['category']) or current['category']).strip()[:60]
    notes = str(data.get('notes', current['notes']) or '').strip()[:500]
    if not normalized or len(phrase) > 300 or not reply or len(reply) > 2000:
        raise HTTPException(400, 'A valid phrase (max 300 characters) and reply (max 2,000 characters) are required.')
    if locale != 'english' or mikasa_persona.normalize_english_command(phrase) == '__english_only_input__' or mikasa_persona.normalize_english_command(reply) == '__english_only_input__':
        raise HTTPException(400, 'Mikasa knowledge entries must be written in English.')
    if 'enabled' in data and not isinstance(data['enabled'], bool):
        raise HTTPException(400, 'enabled must be true or false.')
    enabled = int(bool(data.get('enabled', current['enabled'])))
    try:
        with connect() as c:
            c.execute("""UPDATE mikasa_knowledge SET phrase=?,normalized_phrase=?,reply=?,locale=?,category=?,enabled=?,notes=?,updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                      (phrase, normalized, reply, locale, category, enabled, notes, item_id))
    except sqlite3.IntegrityError:
        raise HTTPException(409, 'That phrase already exists in another entry.')
    return one('SELECT * FROM mikasa_knowledge WHERE id=?', (item_id,))


@app.delete('/api/mikasa/knowledge/{item_id}')
def delete_mikasa_knowledge(item_id: int):
    with connect() as c:
        cur = c.execute('DELETE FROM mikasa_knowledge WHERE id=?', (item_id,))
    if cur.rowcount == 0:
        raise HTTPException(404, 'Knowledge entry not found.')
    return {'deleted': True, 'id': item_id}


MIKASA_ACTIVITY_LOG_MAX_ROWS = 5000


def _record_mikasa_activity(
    source: str, event_type: str, intent: str, operation: str,
    outcome: str, user_text: str, response_text: str, error_type: str = '',
) -> int | None:
    # Persist a bounded, local-only trace of Mikasa input, routing and response.
    if _telegram_setting_get('mikasa_activity_logging_enabled', '1') != '1':
        return None
    try:
        with connect() as c:
            cur = c.execute('''
                INSERT INTO mikasa_activity_log(
                    source,event_type,intent,operation,outcome,user_text,response_text,error_type,persona_version
                ) VALUES(?,?,?,?,?,?,?,?,?)
            ''', (
                str(source or 'telegram')[:20], str(event_type or 'conversation')[:24],
                str(intent or '')[:80], str(operation or '')[:80], str(outcome or 'processed')[:32],
                str(user_text or '')[:1200], mikasa_persona.to_english_text(str(response_text or ''))[:4000],
                str(error_type or '')[:120], str(getattr(mikasa_persona, 'PERSONA_VERSION', 'unknown'))[:40],
            ))
            c.execute('''DELETE FROM mikasa_activity_log WHERE id NOT IN (
                SELECT id FROM mikasa_activity_log ORDER BY id DESC LIMIT ?
            )''', (MIKASA_ACTIVITY_LOG_MAX_ROWS,))
            return int(cur.lastrowid)
    except Exception as exc:
        # Activity logging must never break a working assistant command.
        print(f'Mikasa activity log warning: {type(exc).__name__}', flush=True)
        return None


@app.get('/api/mikasa/activity/export.txt')
def export_mikasa_activity_log():
    items = rows('''SELECT id,source,event_type,intent,operation,outcome,user_text,response_text,error_type,persona_version,created_at
                    FROM mikasa_activity_log ORDER BY id DESC LIMIT ?''', (MIKASA_ACTIVITY_LOG_MAX_ROWS,))
    lines = [
        'XROB MIKASA LOCAL ACTIVITY LOG',
        f'Exported: {datetime.now().astimezone().isoformat(timespec="seconds")}',
        'All entries below are read from the local XROB SQLite database.',
        '',
    ]
    if not items:
        lines.append('No activity has been recorded yet.')
    for item in reversed(items):
        lines.extend([
            f'[{item.get("id")}] {item.get("created_at")} · {item.get("event_type")} · {item.get("outcome")}',
            f'Source: {item.get("source")} · Intent: {item.get("intent")} · Operation: {item.get("operation")}',
            f'Persona: {item.get("persona_version")}',
            'User: ' + mikasa_persona.to_english_text(str(item.get('user_text') or '')).replace('\n', '\n  '),
            'Mikasa: ' + mikasa_persona.to_english_text(str(item.get('response_text') or '')).replace('\n', '\n  '),
            ('Error type: ' + str(item.get('error_type'))) if item.get('error_type') else '',
            '',
        ])
    return PlainTextResponse(
        '\n'.join(lines).rstrip() + '\n',
        headers={'Content-Disposition': 'attachment; filename="mikasa-local-activity-log.txt"'},
    )


@app.get('/api/mikasa/activity')
def list_mikasa_activity(
    event_type: str = 'all', limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=10000), q: str = Query('', max_length=120),
):
    allowed = {'all', 'action', 'command', 'conversation', 'missed', 'error'}
    selected = str(event_type or 'all').lower()
    if selected not in allowed:
        raise HTTPException(400, 'Unknown activity filter.')
    clauses: list[str] = []
    params: list[Any] = []
    if selected != 'all':
        clauses.append('event_type=?')
        params.append(selected)
    query = str(q or '').strip()
    if query:
        clauses.append('(user_text LIKE ? OR response_text LIKE ? OR operation LIKE ? OR intent LIKE ?)')
        like = f'%{query}%'
        params.extend((like, like, like, like))
    where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
    total = int(one(f'SELECT COUNT(*) AS n FROM mikasa_activity_log{where}', tuple(params))['n'])
    items = rows(f'''SELECT id,source,event_type,intent,operation,outcome,user_text,response_text,error_type,persona_version,created_at
                     FROM mikasa_activity_log{where} ORDER BY id DESC LIMIT ? OFFSET ?''', (*params, limit, offset))
    for item in items:
        item['user_text'] = mikasa_persona.to_english_text(item.get('user_text') or '')
        item['response_text'] = mikasa_persona.to_english_text(item.get('response_text') or '')
    counts = {kind: int(one('SELECT COUNT(*) AS n FROM mikasa_activity_log WHERE event_type=?', (kind,))['n'])
              for kind in ('action', 'command', 'conversation', 'missed', 'error')}
    return {'items': items, 'total': total, 'counts': counts, 'limit': limit, 'offset': offset,
            'logging_enabled': _telegram_setting_get('mikasa_activity_logging_enabled', '1') == '1'}


@app.delete('/api/mikasa/activity/{item_id}')
def delete_mikasa_activity(item_id: int):
    with connect() as c:
        cur = c.execute('DELETE FROM mikasa_activity_log WHERE id=?', (item_id,))
    if cur.rowcount == 0:
        raise HTTPException(404, 'Activity entry not found.')
    return {'deleted': True, 'id': item_id}


@app.post('/api/mikasa/activity/clear')
def clear_mikasa_activity(payload: Payload):
    if str(payload.data.get('confirm') or '') != 'CLEAR':
        raise HTTPException(400, 'Send confirm=CLEAR to remove the local activity history.')
    with connect() as c:
        cur = c.execute('DELETE FROM mikasa_activity_log')
    return {'cleared': True, 'deleted': int(cur.rowcount)}


@app.post('/api/mikasa/history/clear')
def clear_mikasa_history(payload: Payload):
    """Clear exported assistant history while preserving XROB records and learned replies."""
    if str(payload.data.get('confirm') or '') != 'CLEAR':
        raise HTTPException(400, 'Send confirm=CLEAR to remove Mikasa history exports.')
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        activity = int(c.execute('DELETE FROM mikasa_activity_log').rowcount)
        conversations = int(c.execute('DELETE FROM mikasa_conversation_log').rowcount)
        # Unresolved and ignored samples are disposable history. Learned phrases
        # are active assistant knowledge, so keep them working across cleanup.
        missed = int(c.execute("DELETE FROM mikasa_learning_log WHERE status!='learned'").rowcount)
    return {
        'cleared': True,
        'deleted': {'activity': activity, 'conversations': conversations, 'missed': missed},
        'learned_replies_preserved': True,
        'app_records_preserved': True,
    }




@app.get('/api/mikasa/memories')
def list_mikasa_memories(limit: int = Query(40, ge=1, le=100)):
    return rows('SELECT id,category,content,source,created_at,updated_at FROM mikasa_memory ORDER BY COALESCE(updated_at,created_at) DESC,id DESC LIMIT ?', (limit,))


@app.post('/api/mikasa/memories')
def create_mikasa_memory(payload: Payload):
    item = _mikasa_store_memory(str(payload.data.get('content') or ''), str(payload.data.get('category') or 'context'), 'web-panel')
    return item


@app.delete('/api/mikasa/memories/{item_id}')
def delete_mikasa_memory(item_id: int):
    with connect() as c:
        cur = c.execute('DELETE FROM mikasa_memory WHERE id=?', (item_id,))
    if not cur.rowcount:
        raise HTTPException(404, 'Saved memory not found.')
    return {'deleted': True, 'id': item_id}

@app.get('/api/mikasa/conversations')
def list_mikasa_conversations(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0, le=1000)):
    items = rows('SELECT id,source,user_text,reply_text,intent,created_at FROM mikasa_conversation_log ORDER BY id DESC LIMIT ? OFFSET ?', (limit, offset))
    for item in items:
        item['user_text'] = mikasa_persona.to_english_text(item.get('user_text') or '')
        item['reply_text'] = mikasa_persona.to_english_text(item.get('reply_text') or '')
    return items


@app.delete('/api/mikasa/conversations/{item_id}')
def delete_mikasa_conversation(item_id: int):
    with connect() as c:
        cur = c.execute('DELETE FROM mikasa_conversation_log WHERE id=?', (item_id,))
    if cur.rowcount == 0:
        raise HTTPException(404, 'Conversation entry not found.')
    return {'deleted': True, 'id': item_id}


def _record_mikasa_conversation(source: str, user_text: str, reply_text: str, intent: str = '') -> None:
    try:
        with connect() as c:
            c.execute('INSERT INTO mikasa_conversation_log(source,user_text,reply_text,intent) VALUES(?,?,?,?)',
                      (source, user_text[:1200], reply_text[:8000], intent[:120]))
        event_type, operation = _mikasa_activity_operation(user_text, intent)
        outcome = _mikasa_activity_outcome(intent, reply_text)
        _record_mikasa_activity(source, event_type, intent, operation, outcome, user_text, reply_text)
    except Exception as exc:
        print(f'Mikasa conversation log warning: {type(exc).__name__}', flush=True)




def _mikasa_normalize_memory(value: str) -> str:
    text = unicodedata.normalize('NFKC', str(value or '')).casefold()
    return re.sub(r'\s+', ' ', re.sub(r'[^\w\s-]', ' ', text, flags=re.UNICODE)).strip()


def _mikasa_store_memory(content: str, category: str = 'context', source: str = 'user') -> dict[str, Any]:
    clean = re.sub(r'\s+', ' ', str(content or '')).strip()[:300]
    normalized = _mikasa_normalize_memory(clean)
    if len(normalized) < 3:
        raise HTTPException(400, 'Add a little more detail to save as a memory.')
    safe_category = re.sub(r'[^a-z0-9 _-]', '', str(category or 'context').casefold()).strip()[:32] or 'context'
    with connect() as c:
        c.execute('''INSERT INTO mikasa_memory(category,content,normalized_content,source,updated_at)
                     VALUES(?,?,?,?,CURRENT_TIMESTAMP)
                     ON CONFLICT(normalized_content) DO UPDATE SET content=excluded.content,category=excluded.category,source=excluded.source,updated_at=CURRENT_TIMESTAMP''',
                  (safe_category, clean, normalized, str(source or 'user')[:40]))
        row = c.execute('SELECT id,category,content,source,created_at,updated_at FROM mikasa_memory WHERE normalized_content=?', (normalized,)).fetchone()
    return dict(row) if row else {}


def _mikasa_handle_memory_command(raw: str) -> str | None:
    text_value = str(raw or '').strip()
    low = _normalize_telegram_command_text(text_value)
    list_commands = {'/memory','/memories','my memories','show my memories','show saved memories','list memories',
                     'what do you remember','what do you remember about me','do you remember anything about me',
                     'what did i ask you to remember','what have i asked you to remember'}
    if low in list_commands:
        items = rows('SELECT id,category,content,created_at FROM mikasa_memory ORDER BY COALESCE(updated_at,created_at) DESC,id DESC LIMIT 12')
        if not items:
            return "I don't have any saved personal notes yet. Tell me “remember that …” or add one in my Memory panel. 💗"
        return 'Here are the things you explicitly asked me to remember, love:\n' + '\n'.join(
            f"• {item['content']}" for item in items
        ) + '\n\nYou can ask me to forget any one of them, or manage them in the Mikasa Memory panel. 💗'

    remember = re.match(r'(?is)^(?:remember(?: that)?|save to memory(?: that)?|keep in mind(?: that)?)\s+(.+)$', text_value)
    if remember:
        item = _mikasa_store_memory(remember.group(1), 'context', 'user-command')
        return f"I'll keep this in mind: “{item['content']}” 💗"

    forget = re.match(r'(?is)^(?:forget(?: that)?|forget|remove from memory|delete memory)\s+(.+)$', text_value)
    if forget:
        phrase = _mikasa_normalize_memory(forget.group(1))
        if not phrase:
            return 'Tell me which saved note you want me to forget, love.'
        candidates = rows('SELECT id,content,normalized_content FROM mikasa_memory ORDER BY id DESC LIMIT 100')
        matches = [item for item in candidates if phrase == item['normalized_content'] or phrase in item['normalized_content']]
        if len(matches) == 1:
            with connect() as c:
                c.execute('DELETE FROM mikasa_memory WHERE id=?', (int(matches[0]['id']),))
            return f"Done, love. I removed “{matches[0]['content']}” from saved memory. 💗"
        if len(matches) > 1:
            preview = '\n'.join(f"• {item['content']}" for item in matches[:5])
            return f"I found more than one matching note. Which exact one should I forget?\n{preview}"
        return "I couldn't find a saved note matching that. Nothing was deleted. 💗"
    return None


def _mikasa_saved_context(raw: str, source: str = 'web') -> dict[str, Any]:
    """Return a few recent turns and explicitly saved notes relevant to this message."""
    safe_source = str(source or 'web')[:40]
    recent = rows('SELECT user_text,reply_text,intent,created_at FROM mikasa_conversation_log WHERE source=? ORDER BY id DESC LIMIT 4', (safe_source,))
    words = {word for word in re.findall(r'[a-z0-9]{3,}', _mikasa_normalize_memory(raw))
             if word not in {'the','and','for','you','your','that','this','with','what','when','where','how','why','about','please','mikasa'}}
    memories = rows('SELECT id,category,content,normalized_content FROM mikasa_memory ORDER BY COALESCE(updated_at,created_at) DESC,id DESC LIMIT 60')
    scored = []
    for item in memories:
        tokens = set(re.findall(r'[a-z0-9]{3,}', str(item.get('normalized_content') or '')))
        score = len(words & tokens)
        if score:
            scored.append((score, item))
    scored.sort(key=lambda entry: (-entry[0], -int(entry[1].get('id') or 0)))
    return {'recent_turns': recent, 'saved_memories': [item for _score, item in scored[:3]],
            'previous_turn': recent[0] if recent else None}

def _record_mikasa_progress_event(event_type: str, event_key: str, title: str,
                                  details: dict[str, Any] | None = None,
                                  event_day: str | None = None) -> int | None:
    key = str(event_key or '').strip()[:180]
    if not key:
        return None
    safe_details = details if isinstance(details, dict) else {}
    try:
        payload = json.dumps(safe_details, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    except (TypeError, ValueError):
        payload = '{}'
    day_key = str(event_day or date.today().isoformat())[:10]
    try:
        date.fromisoformat(day_key)
    except ValueError:
        day_key = date.today().isoformat()
    with connect() as c:
        c.execute('''INSERT OR IGNORE INTO mikasa_progress_events
                     (event_key,event_type,title,details_json,event_date) VALUES(?,?,?,?,?)''',
                  (key, str(event_type or 'activity')[:40], str(title or 'Progress update')[:180], payload, day_key))
        row = c.execute('SELECT id FROM mikasa_progress_events WHERE event_key=?', (key,)).fetchone()
        # Keep progress history bounded without deleting pending celebrations.
        c.execute('''DELETE FROM mikasa_progress_events WHERE acknowledged_at IS NOT NULL
                     AND id NOT IN (SELECT id FROM mikasa_progress_events
                                    ORDER BY event_date DESC,id DESC LIMIT 500)''')
    return int(row['id']) if row else None


def _mikasa_progress_event(event_id: int) -> dict[str, Any] | None:
    row = one('SELECT * FROM mikasa_progress_events WHERE id=?', (int(event_id),))
    if not row:
        return None
    try:
        details = json.loads(str(row.get('details_json') or '{}'))
        row['details'] = details if isinstance(details, dict) else {}
    except (TypeError, ValueError, json.JSONDecodeError):
        row['details'] = {}
    return row


def _mikasa_pending_progress_events(limit: int = 4) -> list[dict[str, Any]]:
    safe_limit = max(1, min(int(limit), 10))
    items = rows('''SELECT * FROM mikasa_progress_events WHERE acknowledged_at IS NULL
                   ORDER BY event_date DESC,id DESC LIMIT ?''', (safe_limit,))
    for item in items:
        try:
            decoded = json.loads(str(item.get('details_json') or '{}'))
            item['details'] = decoded if isinstance(decoded, dict) else {}
        except (TypeError, ValueError, json.JSONDecodeError):
            item['details'] = {}
    return items


def _mikasa_ack_progress_events(event_ids: list[int] | None = None) -> None:
    ids = [int(value) for value in (event_ids or []) if str(value).isdigit()]
    if not ids:
        return
    marks = ','.join('?' for _ in ids)
    with connect() as c:
        c.execute(f'UPDATE mikasa_progress_events SET acknowledged_at=CURRENT_TIMESTAMP WHERE id IN ({marks})', ids)






@app.get('/api/mikasa/context-preview')
def mikasa_context_preview():
    domains = []
    for resource, (table, _fields) in TABLES.items():
        try:
            count = int(one(f'SELECT COUNT(*) AS n FROM {table}')['n'])
        except Exception:
            count = 0
        domains.append({'resource': resource, 'count': count})
    return {
        'domains': domains,
        'weight_progress': build_weight_progress(),
        'conversation_count': int(one('SELECT COUNT(*) AS n FROM mikasa_conversation_log')['n']),
        'knowledge_count': int(one('SELECT COUNT(*) AS n FROM mikasa_knowledge')['n']),
        'learned_count': int(one("SELECT COUNT(*) AS n FROM mikasa_learning_log WHERE status='learned'")['n']),
        'privacy': 'local_database',
        'activity_log_count': int(one('SELECT COUNT(*) AS n FROM mikasa_activity_log')['n']),
        'activity_logging_enabled': get_mikasa_brain_settings()['activity_logging_enabled'],
        'consistency': _mikasa_coaching_snapshot(),
        'pending_progress': _mikasa_pending_progress_events(5),
    }


# Local evidence-based data analysis for Mikasa (no external model required).






@app.get('/api/mikasa/analysis')
def mikasa_analysis(days: int = Query(default=7, ge=7, le=90)):
    report = _mikasa_build_analysis_report(days)
    return {'analysis': report, 'message': _mikasa_analysis_text(days), 'mode': 'local_saved_data_analysis'}


@app.post('/api/mikasa/chat')
async def mikasa_web_chat(payload: Payload):
    message = str(payload.data.get('message') or '').strip()
    if not message:
        raise HTTPException(400, 'Type a message first.')
    if len(message) > 1200:
        raise HTTPException(400, 'Keep messages under 1,200 characters.')
    try:
        raw_reply = await telegram_command(message, source='web')
        language = get_mikasa_brain_settings()['language']
    except sqlite3.Error as exc:
        _LOGGER.warning('Mikasa web chat could not complete a local database operation (%s).', type(exc).__name__)
        raise HTTPException(503, 'Mikasa is temporarily waiting for the local database. Please retry your message.') from None
    reply = raw_reply[len(mikasa_persona.MIKASA_INTERNAL_PREFIX):].strip() if raw_reply.startswith(mikasa_persona.MIKASA_INTERNAL_PREFIX) else raw_reply
    verification = _MIKASA_ACTION_VERIFICATION.get()
    return {'message': message, 'reply': reply, 'language': language,
            'action_verification': verification if verification and verification.get('status') != 'not_applicable' else None}


@app.get('/api/{resource}')
def list_resource(resource: str, limit: int = Query(250, ge=1, le=10000)):
    # /api/summary is a virtual read-only resource served through this route.
    if resource == 'summary': return summary()
    if resource not in TABLES: raise HTTPException(404,'Unknown resource')
    table,_=TABLES[resource]
    if resource == 'meal_plans':
        return rows('''SELECT mp.*, r.name AS recipe_name, r.meal_type AS recipe_category, r.prep_min, r.cook_min
                       FROM meal_plans mp LEFT JOIN recipes r ON r.id=mp.recipe_id
                       ORDER BY mp.plan_date, CASE mp.meal_type WHEN 'breakfast' THEN 1 WHEN 'lunch' THEN 2 WHEN 'dinner' THEN 3 ELSE 4 END, mp.id LIMIT ?''', (limit,))
    if resource == 'daily_meals':
        return rows('''SELECT dm.*, r.name AS recipe_name, r.calories_kcal, r.ingredients_json,
                              r.eating_interval_days, r.batch_plates, r.meal_source, r.plates_ready
                       FROM daily_meals dm JOIN recipes r ON r.id=dm.recipe_id
                       ORDER BY dm.plan_date, dm.id LIMIT ?''', (limit,))
    if resource == 'meal_cook_reminders':
        return rows('''SELECT mcr.*,r.name AS recipe_name,r.meal_source,r.remind_when_empty,r.plates_ready FROM meal_cook_reminders mcr
                       JOIN recipes r ON r.id=mcr.recipe_id WHERE mcr.status='open' AND r.meal_source='home' AND r.remind_when_empty=1 AND COALESCE(r.plates_ready,0)=0
                       ORDER BY mcr.due_date,r.name COLLATE NOCASE LIMIT ?''', (limit,))
    if resource == 'recipes':
        result = rows('''SELECT id,name,calories_kcal,eating_interval_days,batch_plates,meal_source,plates_ready,next_routine_date,excluded_weekdays_json,ingredients_json,remind_when_empty,created_at
                        FROM recipes WHERE is_active=1 ORDER BY meal_source,name COLLATE NOCASE LIMIT ?''', (limit,))
        for item in result:
            item['ingredients'] = _recipe_ingredient_names(item.pop('ingredients_json', '[]'))
            item['excluded_weekdays'] = _decode_excluded_weekdays(item.pop('excluded_weekdays_json', '[]'))
        return result
    if resource == 'shopping_items':
        return rows('SELECT id,name,checked,source FROM shopping_items ORDER BY checked, name COLLATE NOCASE, id DESC LIMIT ?', (limit,))
    if resource == 'ingredients':
        result = rows('SELECT id,name,photo_data,calories_kcal,calories_basis,quantity_left,quantity_unit,notes,created_at,updated_at FROM meal_ingredients ORDER BY name COLLATE NOCASE,id LIMIT ?', (limit,))
        for ingredient in result:
            ingredient['remaining_kcal'] = _ingredient_remaining_kcal(ingredient)
        return result
    if resource == 'routines':
        result = rows('''SELECT * FROM routines
                       ORDER BY CASE WHEN next_due<=? THEN 0 ELSE 1 END,
                                next_due,COALESCE(routine_time,'23:59'),id DESC LIMIT ?''',
                    (date.today().isoformat(), limit))
        for routine in result:
            scan = one("SELECT scanned_at FROM ha_tag_scans WHERE tag_id=? AND result IN ('completed','already_completed') ORDER BY id DESC LIMIT 1", (routine.get('nfc_tag_id') or '',)) if routine.get('nfc_tag_id') else None
            routine['nfc_last_scanned_at'] = scan['scanned_at'] if scan else None
        return result
    return rows(f'SELECT * FROM {table} ORDER BY id DESC LIMIT ?', (limit,))

MEAL_TYPES = ('breakfast', 'lunch', 'dinner', 'snack')
WEEKDAY_NAMES = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')
WEEKDAY_LOOKUP = {name.casefold(): index for index, name in enumerate(WEEKDAY_NAMES)}

def _decode_excluded_weekdays(raw: Any) -> list[int]:
    """Return normalized Monday=0..Sunday=6 weekday numbers from stored JSON."""
    try:
        values = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError, json.JSONDecodeError):
        values = []
    if not isinstance(values, list):
        return []
    result = set()
    for value in values:
        if isinstance(value, str) and value.strip().casefold() in WEEKDAY_LOOKUP:
            result.add(WEEKDAY_LOOKUP[value.strip().casefold()])
            continue
        try:
            day = int(value)
            if str(value).strip() == str(day) and 0 <= day <= 6:
                result.add(day)
        except (TypeError, ValueError):
            continue
    return sorted(result)

def _normalize_excluded_weekdays(raw: Any) -> str:
    """Validate user-supplied weekday names or indices and return canonical JSON."""
    try:
        values = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError, json.JSONDecodeError):
        raise ValueError('Choose valid weekdays to exclude.')
    if values in (None, ''):
        values = []
    if not isinstance(values, list):
        raise ValueError('Choose valid weekdays to exclude.')
    result = set()
    for value in values:
        if isinstance(value, str) and value.strip().casefold() in WEEKDAY_LOOKUP:
            result.add(WEEKDAY_LOOKUP[value.strip().casefold()])
            continue
        try:
            day = int(value)
            if str(value).strip() != str(day) or not 0 <= day <= 6:
                raise ValueError()
            result.add(day)
        except (TypeError, ValueError):
            raise ValueError('Choose valid weekdays to exclude.')
    if len(result) == 7:
        raise ValueError('A meal must be available on at least one day of the week.')
    return json.dumps(sorted(result))

MEAL_CATEGORIES = {'produce': 'Produce', 'fruit': 'Produce', 'vegetable': 'Produce', 'meat': 'Meat & seafood', 'fish': 'Meat & seafood', 'seafood': 'Meat & seafood', 'dairy': 'Dairy & eggs', 'egg': 'Dairy & eggs', 'eggs': 'Dairy & eggs', 'bread': 'Bakery', 'grain': 'Grains & pasta', 'pasta': 'Grains & pasta', 'rice': 'Grains & pasta', 'spice': 'Spices & seasonings', 'oil': 'Oils & condiments'}

INGREDIENT_AISLES = {
    'Produce': ('tomato','onion','garlic','potato','carrot','cucumber','lettuce','spinach','pepper','zucchini','courgette','eggplant','aubergine','broccoli','cauliflower','lemon','lime','orange','apple','banana','parsley','cilantro','coriander leaves','mint','ginger','mushroom','avocado'),
    'Meat & seafood': ('chicken','beef','lamb','meat','turkey','fish','salmon','tuna','shrimp','prawn','sausage','mince','bacon'),
    'Dairy & eggs': ('milk','cheese','yogurt','yoghurt','butter','cream','egg','mozzarella','feta'),
    'Bakery': ('bread','pita','baguette','bun','croissant','tortilla'),
    'Grains & pasta': ('rice','pasta','noodle','spaghetti','couscous','flour','oat','quinoa','semolina'),
    'Pantry & canned': ('chickpea','lentil','bean','canned','can of','tomato paste','stock','broth','sugar','honey'),
    'Spices & seasonings': ('salt','cumin','paprika','turmeric','cinnamon','peppercorn','chili powder','chilli powder','saffron','oregano','thyme','curry','seasoning'),
    'Oils & condiments': ('oil','vinegar','mayonnaise','mustard','soy sauce','ketchup','harissa','sauce')
}

def _ingredient_category(name: str, fallback: str = 'Other') -> str:
    low = str(name or '').lower()
    # Protect common spice names from the produce keyword "pepper".
    if any(term in low for term in ('black pepper', 'white pepper', 'peppercorn', 'pepper powder')):
        return 'Spices & seasonings'
    if 'bell pepper' in low or 'sweet pepper' in low:
        return 'Produce'
    for aisle, keywords in INGREDIENT_AISLES.items():
        # Accept common plural spellings (onion/onions, tomato/tomatoes,
        # chickpea/chickpeas) so aisle grouping stays useful for natural entries.
        if any(re.search(rf'\b{re.escape(word)}(?:s|es)?\b', low) for word in keywords):
            return aisle
    return fallback or 'Other'


def _decode_ingredients(raw: Any) -> list[dict]:
    try:
        value = json.loads(raw or '[]') if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []

def _clean_ingredient_name(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get('name', '')
    text = str(value or '').strip().lstrip('-•').strip()
    if not text:
        return ''
    try:
        parsed = _parse_ingredient_line(text)
        text = parsed.get('name', text) if parsed else text
    except (TypeError, ValueError, ZeroDivisionError):
        pass
    return re.sub(r'\s+', ' ', text).strip(' ,;')[:120]


def _recipe_ingredient_names(raw: Any) -> list[str]:
    names = []
    for item in _decode_ingredients(raw):
        name = _clean_ingredient_name(item)
        if name and _ingredient_key(name) not in {_ingredient_key(x) for x in names}:
            names.append(name)
    return names


def _parse_quantity(value: str) -> float:
    value = str(value or '').strip().replace(',', '.')
    fractions = {'½': 0.5, '⅓': 1/3, '⅔': 2/3, '¼': 0.25, '¾': 0.75, '⅛': 0.125}
    if value in fractions:
        return fractions[value]
    if '/' in value:
        a, b = value.split('/', 1)
        return float(a) / float(b)
    return float(value)


def _parse_ingredient_line(line: str) -> dict | None:
    text = str(line or '').strip().lstrip('-•').strip()
    if not text:
        return None
    pattern = r'^(?P<qty>\d+(?:[.,]\d+)?|\d+\/\d+|[½⅓⅔¼¾⅛])\s*(?P<unit>kg|g|mg|l|ml|cl|tbsp|tbsps|tablespoons?|tsp|tsps|teaspoons?|cups?|pcs?|pieces?|cloves?|slices?|cans?|packs?|pinch(?:es)?|bunch(?:es)?)?\s+(?P<name>.+)$'
    match = re.match(pattern, text, re.I)
    if match:
        qty = _parse_quantity(match.group('qty'))
        unit = (match.group('unit') or '').lower()
        name = match.group('name').strip()
    else:
        qty, unit, name = 1.0, '', text
    if qty <= 0 or not name:
        raise ValueError(f'Invalid ingredient: {text}')
    unit_map = {'tbsps':'tbsp','tablespoon':'tbsp','tablespoons':'tbsp','tsps':'tsp','teaspoon':'tsp','teaspoons':'tsp','piece':'pcs','pc':'pcs','clove':'cloves','slice':'slices','can':'cans','pack':'packs','bunch':'bunches','pinch':'pinches'}
    unit = unit_map.get(unit, unit)
    category = _ingredient_category(name)
    return {'name': name, 'quantity': round(qty, 3), 'unit': unit, 'category': category}


def _ingredient_key(name: str) -> str:
    return re.sub(r'\s+', ' ', re.sub(r'[\W_]+', ' ', str(name or '').lower(), flags=re.UNICODE)).strip()


def _suggest_meals(days: int, meal_types: list[str], start_date: date, dietary: str = '', exclude: str = '', max_prep: int | None = None) -> list[dict]:
    recipes = rows('SELECT * FROM recipes WHERE is_active=1 ORDER BY name COLLATE NOCASE')
    if not recipes:
        return []
    meal_types = [x for x in meal_types if x in MEAL_TYPES]
    if not meal_types:
        raise ValueError('Choose at least one meal type.')
    excluded = {_ingredient_key(x) for x in re.split(r'[,;\n]+', exclude) if _ingredient_key(x)}
    diet_terms = {_ingredient_key(x) for x in re.split(r'[,;]+', dietary) if _ingredient_key(x)}
    recent_rows = rows('SELECT recipe_id, meal_type, COUNT(*) AS uses FROM meal_plans WHERE plan_date>=? GROUP BY recipe_id, meal_type', ((start_date - timedelta(days=14)).isoformat(),))
    recent = {(int(x['recipe_id']), x['meal_type']): int(x['uses']) for x in recent_rows if x['recipe_id'] is not None}
    result = []
    used_in_plan: set[int] = set()
    for offset in range(days):
        day = start_date + timedelta(days=offset)
        for meal_type in meal_types:
            candidates = []
            for recipe in recipes:
                category = (recipe.get('meal_type') or 'any').lower()
                if category not in (meal_type, 'any', 'all'):
                    continue
                prep_total = int(recipe.get('prep_min') or 0) + int(recipe.get('cook_min') or 0)
                if max_prep and prep_total > max_prep:
                    continue
                ingredients = _decode_ingredients(recipe.get('ingredients_json'))
                if excluded and any(any(term in _ingredient_key(i.get('name', '')) for term in excluded) for i in ingredients):
                    continue
                tags = {_ingredient_key(x) for x in re.split(r'[,;]+', recipe.get('dietary_tags') or '') if _ingredient_key(x)}
                if diet_terms and not diet_terms.issubset(tags):
                    continue
                used = int(recipe['id']) in used_in_plan
                recent_uses = recent.get((int(recipe['id']), meal_type), 0)
                exact_match = 0 if category == meal_type else 1
                candidates.append(((used, recent_uses, exact_match, -int(recipe.get('favorite') or 0), prep_total, str(recipe['name']).lower()), recipe))
            if not candidates:
                continue
            candidates.sort(key=lambda pair: pair[0])
            # Randomize equally-ranked candidates so repeated plans don't always favor
            # the same alphabetically-first recipe when other signals are equal.
            best_key = candidates[0][0][:5]
            tied = [r for key, r in candidates if key[:5] == best_key]
            chosen = random.choice(tied)
            used_in_plan.add(int(chosen['id']))
            result.append({'plan_date': day.isoformat(), 'meal_type': meal_type, 'recipe_id': int(chosen['id']),
                           'recipe_name': chosen['name'], 'servings': float(chosen.get('servings') or 2),
                           'reason': ('Matches your ' + meal_type + ' preference') if chosen.get('meal_type') == meal_type else 'Flexible recipe; fits this meal slot'})
    return result


@app.post('/api/meals/suggest')
def suggest_meals(payload: Payload):
    data = payload.data
    try:
        days_raw = data.get('days', 1)
        days = int(days_raw)
        if float(days_raw) != days or not 1 <= days <= 30: raise ValueError()
        start = date.fromisoformat(str(data.get('start_date') or date.today().isoformat()))
        max_prep_raw = data.get('max_prep')
        max_prep = int(max_prep_raw) if max_prep_raw not in (None, '', 0, '0') else None
        if max_prep is not None and (float(max_prep_raw) != max_prep or not 1 <= max_prep <= 1440): raise ValueError()
    except (TypeError, ValueError):
        raise HTTPException(400, 'Choose 1–30 days, a valid start date and a valid maximum preparation time.')
    meal_types = data.get('meal_types') or ['lunch', 'dinner']
    if not isinstance(meal_types, list) or any(x not in MEAL_TYPES for x in meal_types):
        raise HTTPException(400, 'Choose valid meal types.')
    meal_types = list(dict.fromkeys(meal_types))
    try:
        suggestions = _suggest_meals(days, meal_types, start, str(data.get('dietary') or ''), str(data.get('exclude') or ''), max_prep)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    expected = days * len(meal_types)
    return {'suggestions': suggestions, 'requested': expected, 'suggested': len(suggestions), 'missing': expected - len(suggestions)}


@app.post('/api/meals/apply')
def apply_meal_suggestions(payload: Payload):
    data = payload.data
    plan = data.get('plan') or []
    replace_value = data.get('replace_existing', False)
    replace_existing = replace_value is True or str(replace_value).strip().lower() in ('1', 'true', 'yes', 'on')
    if not isinstance(plan, list) or not plan:
        raise HTTPException(400, 'There are no meal suggestions to save.')
    clean = []
    seen_slots = set()
    for item in plan:
        if not isinstance(item, dict): continue
        try:
            day = date.fromisoformat(str(item.get('plan_date')))
            meal_type = str(item.get('meal_type'))
            recipe_id = int(item.get('recipe_id'))
            servings = float(item.get('servings', 2))
            if meal_type not in MEAL_TYPES or not 0.25 <= servings <= 100: raise ValueError()
            if (day.isoformat(), meal_type) in seen_slots: raise ValueError()
            seen_slots.add((day.isoformat(), meal_type))
            if not one('SELECT id FROM recipes WHERE id=?', (recipe_id,)): raise ValueError()
        except (TypeError, ValueError):
            raise HTTPException(400, 'A suggested meal contains an invalid date, category, recipe or serving count.')
        clean.append((day.isoformat(), meal_type, recipe_id, servings, str(item.get('notes') or '')[:1000]))
    if not clean: raise HTTPException(400, 'No valid meal suggestions were supplied.')
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        for day, meal_type, recipe_id, servings, notes in clean:
            existing = c.execute('SELECT id FROM meal_plans WHERE plan_date=? AND meal_type=?', (day, meal_type)).fetchone()
            if existing and not replace_existing:
                raise HTTPException(409, f'A {meal_type} is already planned for {day}. Choose replace existing to overwrite it.')
            c.execute('''INSERT INTO meal_plans(plan_date,meal_type,recipe_id,servings,notes) VALUES(?,?,?,?,?)
                         ON CONFLICT(plan_date,meal_type) DO UPDATE SET recipe_id=excluded.recipe_id, servings=excluded.servings, notes=excluded.notes''',
                      (day, meal_type, recipe_id, servings, notes))
    return {'saved': len(clean)}


def _ensure_cook_reminder(c: sqlite3.Connection, recipe_id: int, due_date: date) -> None:
    """Create one cooking reminder only when this Home meal explicitly opts in."""
    recipe = c.execute('SELECT meal_source,plates_ready,remind_when_empty FROM recipes WHERE id=? AND is_active=1', (recipe_id,)).fetchone()
    if not recipe:
        return
    opted_in = bool(int(recipe['remind_when_empty'] or 0)) and recipe['meal_source'] == 'home'
    stock_empty = int(recipe['plates_ready'] or 0) <= 0
    if not opted_in:
        c.execute("UPDATE meal_cook_reminders SET status='cancelled' WHERE recipe_id=? AND status IN ('open','snoozed')", (recipe_id,))
        return
    if not stock_empty:
        c.execute("UPDATE meal_cook_reminders SET status='done' WHERE recipe_id=? AND status IN ('open','snoozed')", (recipe_id,))
        return
    # A snooze is a latch for the current empty-stock cycle. Do not recreate an
    # open reminder until stock becomes positive (which closes the snoozed row).
    snoozed = c.execute("SELECT 1 FROM meal_cook_reminders WHERE recipe_id=? AND status='snoozed' LIMIT 1", (recipe_id,)).fetchone()
    if snoozed:
        return
    c.execute("""INSERT INTO meal_cook_reminders(recipe_id,due_date,status) VALUES(?,?,'open')
                 ON CONFLICT(recipe_id,due_date) DO UPDATE SET status='open'
                 WHERE meal_cook_reminders.status IN ('cancelled','done')""",
              (recipe_id, due_date.isoformat()))


def _recalculate_recipe_due(c: sqlite3.Connection, recipe_id: int) -> None:
    """Set the next due date from the latest retained occurrence of this meal."""
    row = c.execute('SELECT eating_interval_days FROM recipes WHERE id=?', (recipe_id,)).fetchone()
    if not row:
        return
    latest = c.execute('SELECT MAX(plan_date) AS last_date FROM daily_meals WHERE recipe_id=?', (recipe_id,)).fetchone()
    next_due = (date.fromisoformat(latest['last_date']) + timedelta(days=max(1, int(row['eating_interval_days'] or 1)))).isoformat() if latest and latest['last_date'] else date.today().isoformat()
    c.execute('UPDATE recipes SET next_routine_date=? WHERE id=?', (next_due, recipe_id))


def _validate_recipe_interval_for_date(c: sqlite3.Connection, recipe_id: int, plan_day: date) -> None:
    """Reject a manual repeat that is earlier than the meal's saved minimum gap."""
    recipe = c.execute('SELECT name,eating_interval_days FROM recipes WHERE id=? AND is_active=1', (recipe_id,)).fetchone()
    if not recipe:
        raise ValueError('This meal is no longer available. Refresh the page and choose another.')
    interval = max(1, int(recipe['eating_interval_days'] or 1))
    previous = c.execute(
        "SELECT MAX(plan_date) AS last_date FROM daily_meals WHERE recipe_id=? AND plan_date<? AND status IN ('pending','eaten')",
        (recipe_id, plan_day.isoformat()),
    ).fetchone()
    if previous and previous['last_date']:
        earliest = date.fromisoformat(previous['last_date']) + timedelta(days=interval)
        if plan_day < earliest:
            raise ValueError(
                f"{recipe['name']} was last planned for {previous['last_date']}. "
                f"Its every-{interval}-day interval means it can be scheduled again from {earliest.isoformat()} or later."
            )
    # A later manual choice is just as important as an earlier occurrence.
    # Future automatic suggestions are intentionally ignored here because the
    # weekly replan will replace them; explicit user choices are never silently moved.
    following = c.execute(
        "SELECT MIN(plan_date) AS next_date FROM daily_meals WHERE recipe_id=? AND plan_date>? "
        "AND (status='eaten' OR (status='pending' AND assignment_source='manual'))",
        (recipe_id, plan_day.isoformat()),
    ).fetchone()
    if following and following['next_date']:
        next_day = date.fromisoformat(following['next_date'])
        latest_allowed = next_day - timedelta(days=interval)
        if plan_day > latest_allowed:
            earliest_after = next_day + timedelta(days=interval)
            raise ValueError(
                f"{recipe['name']} is already manually planned for {next_day.isoformat()}. "
                f"With its every-{interval}-day interval, choose a date on or before {latest_allowed.isoformat()}, "
                f"or on or after {earliest_after.isoformat()}. Change the later manual choice first if needed."
            )


def _rebase_recipe_schedule_after_manual(c: sqlite3.Connection, recipe_id: int, plan_day: date) -> int:
    """Restart this meal's repeat interval from an explicit user choice.

    Future automatic suggestions are disposable and are rebuilt from the latest
    retained occurrence plus the saved interval. Manual choices and eaten history
    are never moved or deleted.
    """
    removed = c.execute("DELETE FROM daily_meals WHERE recipe_id=? AND status='pending' AND plan_date>? AND assignment_source IN ('automatic','unknown')", (recipe_id, plan_day.isoformat())).rowcount
    _recalculate_recipe_due(c, recipe_id)
    return int(removed)


def _rebuild_automatic_meal_schedule(
    start: date,
    *,
    clear_skips: bool = False,
    replace_manual: bool = False,
) -> dict:
    """Rebuild future automatic plates after a user changes the weekly plan.

    Past records, eaten plates and future manual choices remain fixed. Normal
    weekly edits preserve day-off markers; the explicit Reset action may clear
    them and replace all pending choices.
    """
    today = date.today()
    start = max(start, today)
    horizon_end = today + timedelta(days=44)
    if start > horizon_end:
        return {'cleared_automatic': 0, 'created': 0, 'meals': [], 'start_date': start.isoformat()}

    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        if replace_manual:
            cleared = c.execute(
                "DELETE FROM daily_meals WHERE status='pending' AND plan_date>=?",
                (start.isoformat(),),
            ).rowcount
        else:
            cleared = c.execute(
                "DELETE FROM daily_meals WHERE status='pending' AND plan_date>=? AND assignment_source IN ('automatic','unknown')",
                (start.isoformat(),),
            ).rowcount
        if clear_skips:
            c.execute('DELETE FROM meal_schedule_skips WHERE plan_date>=?', (start.isoformat(),))
        recipe_ids = [int(row['id']) for row in c.execute('SELECT id FROM recipes WHERE is_active=1').fetchall()]
        for recipe_id in recipe_ids:
            _recalculate_recipe_due(c, recipe_id)

    days = (horizon_end - start).days + 1
    generated = _generate_daily_meals(days, start)
    return {
        'start_date': start.isoformat(),
        'cleared_automatic': int(cleared),
        'created': int(generated.get('created', 0)),
        'meals': generated.get('meals', []),
    }


def _sync_home_stock(c: sqlite3.Connection, recipe_id: int, plates_ready: int) -> None:
    recipe = c.execute('SELECT meal_source,eating_interval_days FROM recipes WHERE id=?', (recipe_id,)).fetchone()
    if not recipe:
        raise ValueError('Meal not found.')
    if recipe['meal_source'] == 'outside':
        plates_ready = 0
    c.execute('UPDATE recipes SET plates_ready=? WHERE id=?', (plates_ready, recipe_id))
    if recipe['meal_source'] == 'outside':
        c.execute("UPDATE meal_cook_reminders SET status='done' WHERE recipe_id=? AND status IN ('open','snoozed')", (recipe_id,))
        return
    # A stock reduction cannot leave more promised plates than are physically ready.
    pending = c.execute("SELECT id FROM daily_meals WHERE recipe_id=? AND status='pending' ORDER BY plan_date DESC,id DESC", (recipe_id,)).fetchall()
    removed_any = False
    for row in pending[max(0, plates_ready):]:
        c.execute("DELETE FROM daily_meals WHERE id=?", (int(row['id']),))
        removed_any = True
    if removed_any:
        _recalculate_recipe_due(c, recipe_id)
    if plates_ready > 0:
        c.execute("UPDATE meal_cook_reminders SET status='done' WHERE recipe_id=? AND status IN ('open','snoozed')", (recipe_id,))
        _recalculate_recipe_due(c, recipe_id)
    else:
        _ensure_cook_reminder(c, recipe_id, date.today() + timedelta(days=1))


def _ensure_home_plate_available(c: sqlite3.Connection, recipe_id: int, plan_day: date) -> str | None:
    """Make one physical Home plate available, moving only an automatic later reservation.

    Manual selections are never silently displaced. The database transaction keeps the
    stock reservation transfer atomic with the new assignment.
    """
    recipe = c.execute("SELECT name,plates_ready,meal_source FROM recipes WHERE id=? AND is_active=1", (recipe_id,)).fetchone()
    if not recipe:
        raise ValueError('This meal is no longer available. Refresh the page and try again.')
    if recipe['meal_source'] != 'home':
        return None
    ready = max(0, int(recipe['plates_ready'] or 0))
    if ready <= 0:
        raise ValueError(f"{recipe['name']} has no ready plates. Update its stock first.")
    target_iso = plan_day.isoformat()
    reserved = int(c.execute("SELECT COUNT(*) FROM daily_meals WHERE recipe_id=? AND status='pending' AND plan_date>=? AND plan_date!=?",
                              (recipe_id, date.today().isoformat(), target_iso)).fetchone()[0])
    if ready > reserved:
        return None
    # Move only a later automatic or pre-0.4.10 unclassified reservation. A
    # user's explicit future choice remains protected from an invisible change.
    movable = c.execute("""SELECT id,plan_date FROM daily_meals
        WHERE recipe_id=? AND status='pending' AND assignment_source IN ('automatic','unknown') AND plan_date>?
        ORDER BY plan_date DESC,id DESC LIMIT 1""", (recipe_id, target_iso)).fetchone()
    if not movable:
        raise ValueError(f"{recipe['name']} has no unreserved plates ready. All existing reservations are protected manual choices; update stock or change a later day first.")
    c.execute("DELETE FROM daily_meals WHERE id=? AND status='pending' AND assignment_source IN ('automatic','unknown')", (int(movable['id']),))
    _recalculate_recipe_due(c, recipe_id)
    return str(movable['plan_date'])


def _shift_pending_meal_sequence(c: sqlite3.Connection, moving_rows: list[dict], base_delta: int, first_target: date) -> dict[int, date]:
    """Shift an ordered pending sequence forward without violating closures or explicit day-offs."""
    ordered = sorted((dict(row) for row in moving_rows), key=lambda row: (row['plan_date'], int(row['id'])))
    if not ordered:
        return {}
    moving_ids = {int(row['id']) for row in ordered}
    marks = ','.join('?' for _ in moving_ids)
    fixed_rows = [dict(row) for row in c.execute(
        f"SELECT id,plan_date,recipe_id FROM daily_meals WHERE id NOT IN ({marks})", tuple(moving_ids)).fetchall()]
    fixed_dates = {row['plan_date'] for row in fixed_rows}
    fixed_dates_by_recipe: dict[int, list[date]] = {}
    for fixed in fixed_rows:
        fixed_dates_by_recipe.setdefault(int(fixed['recipe_id']), []).append(date.fromisoformat(fixed['plan_date']))
    skipped_dates = {row['plan_date'] for row in c.execute('SELECT plan_date FROM meal_schedule_skips').fetchall()}
    excluded_by_recipe: dict[int, set[int]] = {}
    interval_by_recipe: dict[int, int] = {}
    for recipe_id in {int(row['recipe_id']) for row in ordered}:
        recipe = c.execute('SELECT excluded_weekdays_json,eating_interval_days FROM recipes WHERE id=?', (recipe_id,)).fetchone()
        excluded_by_recipe[recipe_id] = set(_decode_excluded_weekdays(recipe['excluded_weekdays_json'] if recipe else '[]'))
        interval_by_recipe[recipe_id] = max(1, int(recipe['eating_interval_days'] or 1)) if recipe else 1

    destinations: dict[int, date] = {}
    previous_target: date | None = None
    previous_target_by_recipe: dict[int, date] = {}
    for row in ordered:
        recipe_id = int(row['recipe_id'])
        interval = interval_by_recipe.get(recipe_id, 1)
        original = date.fromisoformat(row['plan_date'])
        candidate = max(original + timedelta(days=base_delta), first_target)
        if previous_target is not None:
            candidate = max(candidate, previous_target + timedelta(days=1))
        if recipe_id in previous_target_by_recipe:
            candidate = max(candidate, previous_target_by_recipe[recipe_id] + timedelta(days=interval))
        excluded = excluded_by_recipe.get(recipe_id, set())
        fixed_for_recipe = fixed_dates_by_recipe.get(recipe_id, [])
        for _ in range(3660):
            iso = candidate.isoformat()
            if candidate.weekday() in excluded or iso in skipped_dates or iso in fixed_dates:
                candidate += timedelta(days=1)
                continue
            # A fixed historical/future occurrence is also an interval boundary.
            # If this move lands too close on either side, place it after that
            # occurrence plus the configured delay rather than compressing repeats.
            conflicts = [fixed_day for fixed_day in fixed_for_recipe
                         if abs((candidate - fixed_day).days) < interval]
            if conflicts:
                candidate = max(conflicts) + timedelta(days=interval)
                continue
            break
        else:
            raise ValueError('Could not find an available date for the pending meal sequence. Review weekday exclusions, skipped days and meal intervals.')
        destinations[int(row['id'])] = candidate
        previous_target = candidate
        previous_target_by_recipe[recipe_id] = candidate

    # Update in reverse chronological order so the UNIQUE(plan_date) constraint
    # never collides with a later row that has not yet moved out of its old date.
    for row in reversed(ordered):
        meal_id = int(row['id'])
        c.execute('''UPDATE daily_meals SET plan_date=?,notified_date=NULL,
            suggestion_notified_date=NULL,checkin_notified_date=NULL WHERE id=? AND status='pending' ''',
            (destinations[meal_id].isoformat(), meal_id))
    for recipe_id in excluded_by_recipe:
        _recalculate_recipe_due(c, recipe_id)
    return destinations


def _trim_excess_automatic_outside_meals(c: sqlite3.Connection, start: date, days: int) -> int:
    """Remove excess automatic pending Outside plates in the weeks being rebuilt.

    Eaten history, explicit manual choices and legacy unclassified rows are protected.
    A week can retain one automatic pending reservation alongside manual extras; an
    already-eaten automatic plate or legacy reservation consumes that automatic slot.
    """
    last_day = start + timedelta(days=max(0, int(days) - 1))
    week_starts = set()
    cursor = start - timedelta(days=start.weekday())
    while cursor <= last_day:
        week_starts.add(cursor)
        cursor += timedelta(days=7)

    deleted = 0
    touched_recipes: set[int] = set()
    for week_start in sorted(week_starts):
        week_end = week_start + timedelta(days=7)
        outside_rows = c.execute('''SELECT dm.id,dm.recipe_id,dm.status,dm.assignment_source
            FROM daily_meals dm JOIN recipes r ON r.id=dm.recipe_id
            WHERE r.meal_source='outside' AND dm.status IN ('pending','eaten')
              AND dm.plan_date>=? AND dm.plan_date<?
            ORDER BY dm.plan_date,dm.id''',
            (week_start.isoformat(), week_end.isoformat())).fetchall()
        nonmanual_usage_already_consumed = any(
            row['assignment_source'] != 'manual'
            and (row['status'] == 'eaten' or row['assignment_source'] != 'automatic')
            for row in outside_rows
        )
        automatic_pending = [row for row in outside_rows
                             if row['status'] == 'pending' and row['assignment_source'] == 'automatic']
        automatic_allowance = 0 if nonmanual_usage_already_consumed else 1
        for row in automatic_pending[automatic_allowance:]:
            c.execute("DELETE FROM daily_meals WHERE id=? AND status='pending' AND assignment_source='automatic'",
                      (int(row['id']),))
            deleted += 1
            touched_recipes.add(int(row['recipe_id']))

    for recipe_id in touched_recipes:
        _recalculate_recipe_due(c, recipe_id)
    return deleted


def _generate_daily_meals(days: int, start: date) -> dict:
    if not 1 <= int(days) <= 90:
        raise ValueError('Choose between 1 and 90 days.')
    if start < date.today():
        raise ValueError('The meal plan cannot start in the past. Choose today or a future date.')
    created = []
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        repaired = _trim_excess_automatic_outside_meals(c, start, int(days))
        recipes = c.execute("SELECT id FROM recipes WHERE is_active=1").fetchall()
        if not recipes:
            return {'created': 0, 'meals': [], 'repaired_automatic_outside': repaired,
                    'message': 'Add at least one meal first.'}
        skipped_dates = {row['plan_date'] for row in c.execute('SELECT plan_date FROM meal_schedule_skips WHERE plan_date>=?', (start.isoformat(),)).fetchall()}
        for offset in range(int(days)):
            day = start + timedelta(days=offset)
            day_iso = day.isoformat()
            if day_iso in skipped_dates or c.execute('SELECT 1 FROM daily_meals WHERE plan_date=?', (day_iso,)).fetchone():
                continue
            week_start = day - timedelta(days=day.weekday())
            week_end = week_start + timedelta(days=7)
            outside_used = int(c.execute('''SELECT COUNT(*) FROM daily_meals dm
                JOIN recipes r ON r.id=dm.recipe_id
                WHERE r.meal_source='outside' AND dm.status IN ('pending','eaten')
                  AND dm.plan_date>=? AND dm.plan_date<?''',
                (week_start.isoformat(), week_end.isoformat())).fetchone()[0])
            candidates = c.execute('''SELECT r.*,COUNT(dm.id) AS reserved_plates
                FROM recipes r LEFT JOIN daily_meals dm ON dm.recipe_id=r.id AND dm.status='pending'
                WHERE r.is_active=1 AND COALESCE(r.next_routine_date,date('now'))<=?
                  GROUP BY r.id
                HAVING (r.meal_source='outside' AND ? < 1)
                    OR (r.meal_source='home' AND r.plates_ready>COUNT(dm.id))
                ORDER BY COALESCE(r.next_routine_date,date('now')),
                         CASE r.meal_source WHEN 'home' THEN 0 ELSE 1 END,
                         r.name COLLATE NOCASE,r.id''', (day_iso, outside_used)).fetchall()
            eligible = next((candidate for candidate in candidates
                             if day.weekday() not in _decode_excluded_weekdays(candidate['excluded_weekdays_json'])), None)
            if not eligible:
                continue
            cur = c.execute("INSERT INTO daily_meals(plan_date,recipe_id,batch_id,status,assignment_source) VALUES(?,?,NULL,'pending','automatic')",
                            (day_iso, int(eligible['id'])))
            next_due = day + timedelta(days=max(1, int(eligible['eating_interval_days'] or 1)))
            c.execute('UPDATE recipes SET next_routine_date=? WHERE id=?', (next_due.isoformat(), int(eligible['id'])))
            created.append({'id': int(cur.lastrowid), 'plan_date': day_iso, 'recipe_id': int(eligible['id']),
                            'recipe_name': eligible['name'], 'calories_kcal': eligible['calories_kcal'], 'status': 'pending'})
        meals = [dict(r) for r in c.execute('''SELECT dm.*,r.name AS recipe_name,r.calories_kcal,r.ingredients_json,r.meal_source,r.plates_ready
            FROM daily_meals dm JOIN recipes r ON r.id=dm.recipe_id
            WHERE dm.plan_date BETWEEN ? AND ? ORDER BY dm.plan_date''',
            (start.isoformat(), (start+timedelta(days=days-1)).isoformat())).fetchall()]
    for meal in meals:
        meal['ingredients'] = _recipe_ingredient_names(meal.pop('ingredients_json', '[]'))
    return {'created': len(created), 'meals': meals, 'repaired_automatic_outside': repaired,
            'message': f'{len(created)} daily plate(s) planned.'}


def _roll_forward_unconfirmed_meals(today: date) -> int:
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        overdue = c.execute("SELECT id,plan_date,recipe_id FROM daily_meals WHERE status='pending' AND plan_date<? ORDER BY plan_date,id LIMIT 1", (today.isoformat(),)).fetchone()
        if not overdue:
            return 0
        old_day = date.fromisoformat(overdue['plan_date'])
        delta = (today - old_day).days
        later = c.execute("SELECT id,plan_date,recipe_id FROM daily_meals WHERE plan_date>? AND status='pending' ORDER BY plan_date,id", (old_day.isoformat(),)).fetchall()
        moving = [dict(overdue)] + [dict(row) for row in later]
        _shift_pending_meal_sequence(c, moving, delta, today)
        return 1

def maintain_meal_schedule() -> dict:
    today = date.today()
    rolled = _roll_forward_unconfirmed_meals(today)
    result = _generate_daily_meals(45, today)
    result['rolled_forward'] = rolled
    return result


async def meal_schedule_loop():
    while True:
        _worker_heartbeat('meal-schedule', phase='maintaining')
        success = True
        try:
            result = await asyncio.to_thread(maintain_meal_schedule)
            if result.get('created') or result.get('rolled_forward'):
                print(f"Meal schedule updated: {result.get('created', 0)} new plate(s), {result.get('rolled_forward', 0)} overdue plate(s) rolled forward.", flush=True)
        except Exception as exc:
            success = False
            _worker_mark_error('meal-schedule', exc, phase='schedule-error')
            _LOGGER.exception('Meal schedule maintenance failed')
        await _worker_sleep('meal-schedule', 300, last_cycle_succeeded=success)


def _outside_meal_week_status(reference_day: date | None = None) -> dict[str, Any]:
    """Count planned and eaten Outside plates by their scheduled ISO-week date."""
    day = reference_day or date.today()
    week_start = day - timedelta(days=day.weekday())
    week_end = week_start + timedelta(days=7)
    row = one('''SELECT
                   COUNT(*) AS total,
                   SUM(CASE WHEN dm.status='pending' THEN 1 ELSE 0 END) AS planned,
                   SUM(CASE WHEN dm.status='eaten' THEN 1 ELSE 0 END) AS eaten,
                   SUM(CASE WHEN dm.assignment_source='manual' THEN 1 ELSE 0 END) AS manual,
                   SUM(CASE WHEN dm.assignment_source='automatic' THEN 1 ELSE 0 END) AS automatic
                 FROM daily_meals dm JOIN recipes r ON r.id=dm.recipe_id
                 WHERE dm.status IN ('pending','eaten') AND r.meal_source='outside'
                   AND dm.plan_date>=? AND dm.plan_date<?''',
              (week_start.isoformat(), week_end.isoformat())) or {}
    count = int(row.get('total') or 0)
    planned = int(row.get('planned') or 0)
    eaten = int(row.get('eaten') or 0)
    return {
        'outside_plates_this_week': count,
        'outside_plates_planned_this_week': planned,
        'outside_plates_eaten_this_week': eaten,
        'outside_manual_plates_this_week': int(row.get('manual') or 0),
        'outside_automatic_plates_this_week': int(row.get('automatic') or 0),
        'outside_plates_limit': 1,
        'outside_limit_exceeded': count > 1,
        'outside_plates_remaining': max(0, 1-count),
        'outside_week_start': week_start.isoformat(),
        'outside_week_end': (week_end-timedelta(days=1)).isoformat(),
    }


def _outside_meal_warning(count: int) -> str:
    return (f"You chose {count} Outside plates this Monday–Sunday week. I've kept your manual choices; "
            "the automatic planner won't add another Outside plate this week. 💗")


def _confirm_daily_meal(meal_id: int, eaten: bool) -> dict:
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        meal = c.execute('''SELECT dm.*,r.meal_source,r.name AS recipe_name
                            FROM daily_meals dm JOIN recipes r ON r.id=dm.recipe_id
                            WHERE dm.id=?''', (meal_id,)).fetchone()
        if not meal:
            raise ValueError('Meal not found.')
        if meal['status'] != 'pending':
            updated = dict(meal)
            delta = 0
        else:
            recipe_id = int(meal['recipe_id'])
            delta = 0
            if eaten:
                c.execute("UPDATE daily_meals SET status='eaten',confirmed_at=?,notified_date=?,checkin_notified_date=? WHERE id=?",
                          (datetime.now().isoformat(timespec='seconds'), date.today().isoformat(), date.today().isoformat(), meal_id))
                if meal['meal_source'] == 'home':
                    recipe = c.execute('SELECT meal_source,plates_ready FROM recipes WHERE id=?', (recipe_id,)).fetchone()
                    remaining = max(0, int(recipe['plates_ready'] or 0) - 1)
                    c.execute('UPDATE recipes SET plates_ready=? WHERE id=?', (remaining, recipe_id))
                    pending_left = c.execute("SELECT COUNT(*) FROM daily_meals WHERE recipe_id=? AND status='pending'", (recipe_id,)).fetchone()[0]
                    if remaining == 0 and pending_left == 0:
                        _ensure_cook_reminder(c, recipe_id, date.today() + timedelta(days=1))
                    elif remaining > 0:
                        c.execute("UPDATE meal_cook_reminders SET status='done' WHERE recipe_id=? AND status IN ('open','snoozed')", (recipe_id,))
            else:
                old_day = date.fromisoformat(meal['plan_date'])
                destination = max(old_day + timedelta(days=1), date.today() + timedelta(days=1))
                delta = (destination - old_day).days
                later = c.execute("SELECT id,plan_date,recipe_id FROM daily_meals WHERE plan_date>? AND status='pending' ORDER BY plan_date,id",
                                  (old_day.isoformat(),)).fetchall()
                moving = [dict(meal)] + [dict(row) for row in later]
                destinations = _shift_pending_meal_sequence(c, moving, delta, destination)
                delta = (destinations[int(meal_id)] - old_day).days
            if eaten:
                _recalculate_recipe_due(c, recipe_id)
            updated = dict(c.execute('SELECT * FROM daily_meals WHERE id=?', (meal_id,)).fetchone())
    result = {**updated, 'shift_days': 0 if eaten else delta}
    if eaten:
        weekly = _outside_meal_week_status(date.today())
        result.update(weekly)
        if meal['meal_source'] == 'outside' and weekly['outside_limit_exceeded']:
            result['outside_warning'] = _outside_meal_warning(weekly['outside_plates_this_week'])
    return result


def _undo_daily_meal_confirmation(meal_id: int) -> dict:
    """Undo an accidental eaten confirmation without moving the planned plate."""
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        meal = c.execute(
            '''SELECT dm.*,r.meal_source,r.plates_ready FROM daily_meals dm
               JOIN recipes r ON r.id=dm.recipe_id WHERE dm.id=?''',
            (meal_id,),
        ).fetchone()
        if not meal:
            raise ValueError('Meal not found.')
        if meal['status'] != 'eaten':
            raise ValueError('This plate is not marked as eaten, so there is nothing to undo.')
        recipe_id = int(meal['recipe_id'])
        c.execute("""UPDATE daily_meals
                     SET status='pending',confirmed_at=NULL,notified_date=NULL,
                         suggestion_notified_date=NULL,checkin_notified_date=NULL
                     WHERE id=? AND status='eaten'""", (meal_id,))
        if meal['meal_source'] == 'home':
            c.execute('UPDATE recipes SET plates_ready=MIN(1000,COALESCE(plates_ready,0)+1) WHERE id=?', (recipe_id,))
            c.execute("UPDATE meal_cook_reminders SET status='done' WHERE recipe_id=? AND status IN ('open','snoozed')", (recipe_id,))
        _recalculate_recipe_due(c, recipe_id)
        updated = c.execute('SELECT * FROM daily_meals WHERE id=?', (meal_id,)).fetchone()
        return {**dict(updated), 'undone': True}


@app.post('/api/recipes/{recipe_id}/stock')
def update_recipe_stock(recipe_id: int, payload: Payload):
    try:
        raw = payload.data.get('plates_ready')
        value = int(raw)
        if str(raw).strip() != str(value) or not 0 <= value <= 1000:
            raise ValueError()
    except (TypeError, ValueError):
        raise HTTPException(400, 'Ready plates must be a whole number from 0 to 1000.')
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        recipe = c.execute('SELECT id,meal_source FROM recipes WHERE id=? AND is_active=1', (recipe_id,)).fetchone()
        if not recipe:
            raise HTTPException(404, 'Meal not found.')
        if recipe['meal_source'] != 'home':
            raise HTTPException(400, 'Only Home meals have ready-plate stock.')
        _sync_home_stock(c, recipe_id, value)
    _rebuild_automatic_meal_schedule(date.today() + timedelta(days=1))
    return one('SELECT id,name,meal_source,plates_ready,next_routine_date FROM recipes WHERE id=?', (recipe_id,))


def _select_daily_meal(recipe_id: int, plan_day: date, replace_pending: bool = False) -> dict:
    """Choose a meal for a date and restart its repeat interval from that choice."""
    _roll_forward_unconfirmed_meals(date.today())
    if plan_day < date.today():
        raise ValueError('A meal can only be selected for today or a future date.')
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        existing = c.execute('SELECT id,recipe_id,status FROM daily_meals WHERE plan_date=?', (plan_day.isoformat(),)).fetchone()
        if existing:
            if existing['status'] != 'pending':
                raise ValueError('This plate is already confirmed as eaten and cannot be changed.')
            if not replace_pending:
                raise ValueError('A plate is already scheduled for this date. Change it from the weekly meal plan.')
        recipe = c.execute("SELECT id,name,meal_source,plates_ready,eating_interval_days,calories_kcal,excluded_weekdays_json FROM recipes WHERE id=? AND is_active=1", (recipe_id,)).fetchone()
        if not recipe:
            raise ValueError('This meal is no longer available. Refresh the Meals page and choose another.')
        if plan_day.weekday() in _decode_excluded_weekdays(recipe['excluded_weekdays_json']):
            raise ValueError(f"{recipe['name']} is not available on {WEEKDAY_NAMES[plan_day.weekday()]}s. Choose another meal.")
        _validate_recipe_interval_for_date(c, recipe_id, plan_day)

        old_recipe_id = int(existing['recipe_id']) if existing else None
        reallocated_from = _ensure_home_plate_available(c, recipe_id, plan_day) if recipe['meal_source'] == 'home' and old_recipe_id != recipe_id else None
        if existing:
            meal_id = int(existing['id'])
            c.execute("UPDATE daily_meals SET recipe_id=?,batch_id=NULL,assignment_source='manual',notified_date=NULL,suggestion_notified_date=NULL,checkin_notified_date=NULL WHERE id=? AND status='pending'", (recipe_id, meal_id))
        else:
            cursor = c.execute("INSERT INTO daily_meals(plan_date,recipe_id,batch_id,status,assignment_source) VALUES(?,?,NULL,'pending','manual')", (plan_day.isoformat(), recipe_id))
            meal_id = int(cursor.lastrowid)
        c.execute('DELETE FROM meal_schedule_skips WHERE plan_date=?', (plan_day.isoformat(),))
        if old_recipe_id and old_recipe_id != recipe_id:
            _recalculate_recipe_due(c, old_recipe_id)
        replanned = _rebase_recipe_schedule_after_manual(c, recipe_id, plan_day)
        result = dict(recipe)
        result.pop('excluded_weekdays_json', None)
        result.update({'id': meal_id, 'plan_date': plan_day.isoformat(), 'status': 'pending', 'assignment_source': 'manual', 'reallocated_from': reallocated_from, 'replanned_automatic': replanned})
    # Any weekly edit refreshes the whole upcoming plan, not only dates after
    # the edited card. Today is already decided; future manual choices remain fixed.
    rebuilt = _rebuild_automatic_meal_schedule(date.today() + timedelta(days=1))
    result['replanned_schedule'] = rebuilt
    return result


@app.post('/api/daily-meals/select')
def select_daily_meal(payload: Payload):
    try:
        recipe_id = int(payload.data.get('recipe_id'))
        raw_day = str(payload.data.get('plan_date') or date.today().isoformat())
        plan_day = date.fromisoformat(raw_day)
        result = _select_daily_meal(recipe_id, plan_day)
        recipe_state = one('SELECT next_routine_date FROM recipes WHERE id=?', (recipe_id,))
        result['next_routine_date'] = recipe_state.get('next_routine_date') if recipe_state else None
        next_plan = one("SELECT MIN(plan_date) AS next_date FROM daily_meals WHERE recipe_id=? AND status='pending' AND plan_date>?", (recipe_id, plan_day.isoformat()))
        result['next_planned_date'] = next_plan.get('next_date') if next_plan else None
        result['message'] = 'Meal selected for ' + plan_day.isoformat() + '.'
        return result
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, str(exc) or 'Choose a valid meal.')


def _assign_or_skip_daily_meal(plan_day: date, recipe_id: int | None) -> dict:
    """Assign/replace one plate and rebuild all upcoming automatic suggestions."""
    _roll_forward_unconfirmed_meals(date.today())
    if plan_day < date.today():
        raise ValueError('Past dates are read-only in the weekly meal plan.')
    day_iso = plan_day.isoformat()
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        current = c.execute('SELECT id,recipe_id,status FROM daily_meals WHERE plan_date=?', (day_iso,)).fetchone()
        if current and current['status'] != 'pending':
            raise ValueError('This plate is already confirmed as eaten and cannot be changed.')
        old_recipe_id = int(current['recipe_id']) if current else None
        if recipe_id is None:
            if current:
                c.execute("DELETE FROM daily_meals WHERE id=? AND status='pending'", (int(current['id']),))
            c.execute('INSERT OR IGNORE INTO meal_schedule_skips(plan_date) VALUES(?)', (day_iso,))
            if old_recipe_id:
                _recalculate_recipe_due(c, old_recipe_id)
            result = {'plan_date': day_iso, 'skipped': True, 'recipe_id': None}
        else:
            recipe = c.execute('SELECT id,name,meal_source,plates_ready,excluded_weekdays_json FROM recipes WHERE id=? AND is_active=1', (recipe_id,)).fetchone()
            if not recipe:
                raise ValueError('This meal option is no longer available. Refresh the page and try again.')
            if plan_day.weekday() in _decode_excluded_weekdays(recipe['excluded_weekdays_json']):
                raise ValueError(f"{recipe['name']} is excluded on {WEEKDAY_NAMES[plan_day.weekday()]}s.")
            _validate_recipe_interval_for_date(c, recipe_id, plan_day)
            reallocated_from = _ensure_home_plate_available(c, recipe_id, plan_day) if recipe['meal_source'] == 'home' and old_recipe_id != recipe_id else None
            if current:
                c.execute("UPDATE daily_meals SET recipe_id=?,batch_id=NULL,assignment_source='manual',notified_date=NULL,suggestion_notified_date=NULL,checkin_notified_date=NULL WHERE id=? AND status='pending'", (recipe_id, int(current['id'])))
                meal_id = int(current['id'])
            else:
                cursor = c.execute("INSERT INTO daily_meals(plan_date,recipe_id,batch_id,status,assignment_source) VALUES(?,?,NULL,'pending','manual')", (day_iso, recipe_id))
                meal_id = int(cursor.lastrowid)
            c.execute('DELETE FROM meal_schedule_skips WHERE plan_date=?', (day_iso,))
            if old_recipe_id and old_recipe_id != recipe_id:
                _recalculate_recipe_due(c, old_recipe_id)
            replanned = _rebase_recipe_schedule_after_manual(c, recipe_id, plan_day)
            result = {'id': meal_id, 'plan_date': day_iso, 'recipe_id': recipe_id, 'recipe_name': recipe['name'], 'meal_source': recipe['meal_source'], 'status': 'pending', 'skipped': False, 'reallocated_from': reallocated_from, 'replanned_automatic': replanned}
    # A week edit rebuilds every upcoming automatic suggestion from tomorrow.
    rebuilt = _rebuild_automatic_meal_schedule(date.today() + timedelta(days=1))
    result['replanned_schedule'] = rebuilt
    result['replanned_automatic'] = int(result.get('replanned_automatic', 0) or 0) + int(rebuilt.get('cleared_automatic', 0) or 0)
    result['replanned_created'] = int(rebuilt.get('created', 0) or 0)
    if recipe_id is not None:
        recipe_state = one('SELECT next_routine_date FROM recipes WHERE id=?', (recipe_id,))
        result['next_routine_date'] = recipe_state.get('next_routine_date') if recipe_state else None
        next_plan = one("SELECT MIN(plan_date) AS next_date FROM daily_meals WHERE recipe_id=? AND status='pending' AND plan_date>?", (recipe_id, plan_day.isoformat()))
        result['next_planned_date'] = next_plan.get('next_date') if next_plan else None
    return result


@app.post('/api/daily-meals/assign')
def assign_daily_meal(payload: Payload):
    data = payload.data
    try:
        plan_day = date.fromisoformat(str(data.get('plan_date') or ''))
        raw_recipe_id = data.get('recipe_id')
        recipe_id = None if raw_recipe_id in (None, '', 0, '0') else int(raw_recipe_id)
        return _assign_or_skip_daily_meal(plan_day, recipe_id)
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, str(exc) or 'Choose a valid date and meal.')


@app.post('/api/daily-meals/reset-week')
def reset_weekly_meal_plan():
    """Rebuild future pending meals while keeping today's plate and history untouched."""
    today = date.today()
    start = today + timedelta(days=1)
    rolled_forward = _roll_forward_unconfirmed_meals(today)
    with connect() as c:
        skips_before = c.execute('SELECT COUNT(*) FROM meal_schedule_skips WHERE plan_date>=?', (start.isoformat(),)).fetchone()[0]
    rebuilt = _rebuild_automatic_meal_schedule(start, clear_skips=True, replace_manual=True)
    return {
        'reset': True,
        'start_date': start.isoformat(),
        'cleared_pending': int(rebuilt.get('cleared_automatic', 0)),
        'cleared_day_offs': int(skips_before),
        'rolled_forward': int(rolled_forward),
        'created': int(rebuilt.get('created', 0)),
        'meals': rebuilt.get('meals', []),
        'message': f"Upcoming plan refreshed from tomorrow. Today's plate, past history and confirmed eaten records were preserved; {int(rebuilt.get('created', 0))} future plate(s) generated."
    }


@app.post('/api/daily-meals/generate')
def generate_daily_meals(payload: Payload):
    data = payload.data
    try:
        days_raw = data.get('days', 7)
        days = int(days_raw)
        if float(days_raw) != days:
            raise ValueError('Choose a whole number of days.')
        start = date.fromisoformat(str(data.get('start_date') or date.today().isoformat()))
        return _generate_daily_meals(days, start)
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, str(exc) or 'Enter a valid meal planning range.')


@app.post('/api/daily-meals/{meal_id}/confirm')
def confirm_daily_meal(meal_id: int, payload: Payload):
    decision = str(payload.data.get('decision') or '').strip().lower()
    if decision in ('undo', 'not_eaten', 'cancel_eaten'):
        try:
            return _undo_daily_meal_confirmation(meal_id)
        except ValueError as exc:
            status = 404 if str(exc) == 'Meal not found.' else 409
            raise HTTPException(status, str(exc))
    if decision not in ('yes', 'no', 'eaten', 'not_today'):
        raise HTTPException(400, 'Decision must be yes, no or undo.')
    try:
        result = _confirm_daily_meal(meal_id, decision in ('yes', 'eaten'))
        if result.get('outside_warning'):
            _record_mikasa_activity(
                'web', 'action', 'outside_meal_limit', 'meal.outside_limit', 'warn',
                f"Confirmed an Outside plate · {result.get('outside_plates_this_week', 0)} this week",
                result['outside_warning'],
            )
        return result
    except ValueError as exc:
        raise HTTPException(404, str(exc))


@app.post('/api/meals/shopping-list')
def add_meal_ingredients_to_shopping(payload: Payload):
    data = payload.data
    start = validate_date_field(data.get('start_date') or date.today().isoformat(), 'Start date')
    end = validate_date_field(data.get('end_date') or (date.today()+timedelta(days=30)).isoformat(), 'End date')
    if not start or not end or end < start or (date.fromisoformat(end)-date.fromisoformat(start)).days > 89:
        raise HTTPException(400, 'Choose a valid shopping-list date range (maximum 90 days).')
    meal_rows = rows('''SELECT r.ingredients_json FROM daily_meals dm JOIN recipes r ON r.id=dm.recipe_id
                        WHERE dm.plan_date BETWEEN ? AND ? AND dm.status='pending' ''', (start, end))
    names = {}
    for meal in meal_rows:
        for name in _recipe_ingredient_names(meal.get('ingredients_json')):
            names.setdefault(_ingredient_key(name), name)
    if not names:
        raise HTTPException(400, 'No ingredients found in the planned meals for this date range.')
    added = 0
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        existing = {_ingredient_key(r['name']) for r in c.execute('SELECT name FROM shopping_items WHERE checked=0').fetchall()}
        for key, name in names.items():
            if key in existing:
                continue
            c.execute("INSERT INTO shopping_items(name,quantity,unit,category,checked,source) VALUES(?,1,'','',0,'meal plan')", (name,))
            existing.add(key)
            added += 1
    return {'items_processed': len(names), 'new_items': added, 'meals': len(meal_rows), 'idempotent': True}


def validate_clock_time(value: Any, label: str) -> str | None:
    value = str(value or '').strip()
    if not value:
        return None
    if not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', value):
        raise HTTPException(400, f'{label} must use 24-hour HH:MM time (00:00–23:59).')
    return value

def validate_task_schedule(data: dict[str, Any], existing: dict[str, Any] | None = None) -> None:
    existing = existing or {}
    if 'due_time' in data:
        value = str(data.get('due_time') or '').strip()
        if value:
            if not data.get('due_date', existing.get('due_date')):
                raise HTTPException(400, 'Choose a due date before setting a reminder time.')
            data['due_time'] = validate_clock_time(value, 'Task reminder time')
        else:
            data['due_time'] = None

def validate_routine_schedule(data: dict[str, Any], existing: dict[str, Any] | None = None) -> None:
    existing = existing or {}
    if 'routine_time' in data:
        data['routine_time'] = validate_clock_time(data.get('routine_time'), 'Routine time')
    if 'routine_late_time' in data:
        data['routine_late_time'] = validate_clock_time(data.get('routine_late_time'), 'Routine late reminder time')
    routine_time = data.get('routine_time', existing.get('routine_time') or '10:00')
    late_time = data.get('routine_late_time', existing.get('routine_late_time'))
    if routine_time and late_time and late_time <= routine_time:
        raise HTTPException(400, 'Late reminder time must be later than the routine time.')


def _routine_flag(value: Any) -> int:
    return 1 if (value is True or str(value).strip().lower() in ('1', 'true', 'yes', 'on')) else 0


def normalize_routine_rollover(data: dict[str, Any], existing: dict[str, Any] | None = None) -> None:
    """Allow next-day rollover only with a late reminder and without cadence-lock mode."""
    existing = existing or {}
    late_time = data.get('routine_late_time', existing.get('routine_late_time'))
    keep_schedule = _routine_flag(data.get('keep_schedule_on_late', existing.get('keep_schedule_on_late', 0)))
    enabled = _routine_flag(data.get('routine_rollover_after_late', existing.get('routine_rollover_after_late', 0)))
    # These settings conflict: cadence-lock must retain the original due-date
    # anchor until completion, while rollover deliberately replaces it.
    data['routine_rollover_after_late'] = 1 if late_time and enabled and not keep_schedule else 0
    data['keep_schedule_on_late'] = keep_schedule


def routine_next_due_after_completion(
    routine: dict[str, Any], completed_on: date, anchor_date: str | None = None,
) -> str:
    """Return the next due date, optionally preserving the original interval cadence.

    With keep_schedule_on_late enabled, completing an overdue routine advances
    from its scheduled due date by whole intervals until the next occurrence is
    strictly after the completion date. A late Friday completion on Saturday
    therefore remains due next Friday instead of drifting to Saturday.
    Early and on-time completions retain the normal completion-date + interval
    behavior.
    """
    interval = max(1, int(routine.get('interval_days') or 1))
    keep_schedule = _routine_flag(routine.get('keep_schedule_on_late', 0))
    raw_anchor = anchor_date or routine.get('next_due')
    if keep_schedule and raw_anchor:
        try:
            scheduled = date.fromisoformat(str(raw_anchor))
        except (TypeError, ValueError):
            scheduled = None
        if scheduled is not None and scheduled < completed_on:
            while scheduled <= completed_on:
                scheduled += timedelta(days=interval)
            return scheduled.isoformat()
    return (completed_on + timedelta(days=interval)).isoformat()


def validate_date_field(value: Any, label: str) -> str | None:
    if value in (None, ''):
        return None
    try:
        return date.fromisoformat(str(value)).isoformat()
    except (TypeError, ValueError):
        raise HTTPException(400, f'{label} must be a valid YYYY-MM-DD date.')

def validate_event_schedule(data: dict[str, Any], existing: dict[str, Any] | None = None) -> None:
    existing = existing or {}
    start = data.get('start_at', existing.get('start_at'))
    end = data.get('end_at', existing.get('end_at'))
    if not start:
        raise HTTPException(400, 'Event start date/time is required.')
    try:
        parsed_start = datetime.fromisoformat(str(start))
    except (TypeError, ValueError):
        raise HTTPException(400, 'Event start must be a valid date/time.')
    if end:
        try:
            parsed_end = datetime.fromisoformat(str(end))
        except (TypeError, ValueError):
            raise HTTPException(400, 'Event end must be a valid date/time.')
        if parsed_end <= parsed_start:
            raise HTTPException(400, 'Event end must be after its start.')

def is_weight_routine(routine: dict[str, Any]) -> bool:
    name = str(routine.get('name') or '').lower()
    return 'weight' in name or 'weigh' in name

def is_treadmill_routine(routine: dict[str, Any]) -> bool:
    name = str(routine.get('name') or '').lower()
    return 'treadmill' in name

def auto_complete_matching_routines(completed_on: date, matcher) -> int:
    """Check matching routines when the corresponding activity is logged.

    A log is stored against the activity's date. Backdated entries are retained
    without moving a routine's current schedule backwards. Same-day duplicate
    activity logs never create duplicate routine completion records.
    """
    day = completed_on.isoformat()
    completed_count = 0
    for routine in rows('SELECT * FROM routines'):
        if not matcher(routine):
            continue
        next_due = routine_next_due_after_completion(routine, completed_on, routine.get('next_due'))
        with connect() as c:
            c.execute('BEGIN IMMEDIATE')
            source = 'weight' if matcher is is_weight_routine else 'treadmill'
            c.execute('INSERT OR IGNORE INTO routine_logs(routine_id,completed_at,source) VALUES(?,?,?)',
                      (routine['id'], day, source))
            current = c.execute('SELECT last_done FROM routines WHERE id=?', (routine['id'],)).fetchone()
            current_last = current['last_done'] if current else None
            if not current_last or day >= current_last:
                c.execute('UPDATE routines SET last_done=?,next_due=? WHERE id=?', (day, next_due, routine['id']))
            completed_count += 1
    return completed_count

def auto_complete_weight_routines(completed_on: date) -> int:
    return auto_complete_matching_routines(completed_on, is_weight_routine)

def auto_complete_treadmill_routines(completed_on: date) -> int:
    return auto_complete_matching_routines(completed_on, is_treadmill_routine)

def build_routine_reminders(now: datetime) -> list[tuple[str, int, str, str]]:
    """Send both routine and late reminders on the same due day.

    The routine time is the first notification. The late time is the follow-up
    later that same day, not the next calendar day. If a routine is overdue
    because the service was offline, it is treated as due today and catches up
    without skipping today's occurrence.
    """
    today = now.date()
    current_hm = now.strftime('%H:%M')
    reminders: list[tuple[str, int, str, str]] = []
    for routine in rows('SELECT * FROM routines WHERE next_due IS NOT NULL'):
        try:
            due = date.fromisoformat(routine['next_due'])
            if due > today:
                continue
            # A weight log itself satisfies a Weight/Weigh-in routine.
            if is_weight_routine(routine) and one('SELECT id FROM weights WHERE date=? LIMIT 1', (today.isoformat(),)):
                auto_complete_weight_routines(today)
                continue
            routine_time = validate_clock_time(routine.get('routine_time'), 'Routine time')
            late_time = validate_clock_time(routine.get('routine_late_time'), 'Routine late reminder time')
            name = routine['name']
            if routine_time and current_hm >= routine_time:
                reminders.append(('routine-time', routine['id'], today.isoformat(),
                                  mikasa_persona.reminder_routine(name)))
            if late_time and current_hm >= late_time:
                days_late = max(0, (today - due).days)
                late_label = f" · {days_late}d overdue" if days_late else ''
                reminders.append(('routine-late', routine['id'], today.isoformat(),
                                  mikasa_persona.reminder_routine(name, late_label)))
        except Exception as exc:
            print(f'Routine reminder skipped for {routine.get("name", routine.get("id"))}: {exc}', flush=True)
    return reminders


def roll_forward_late_routine(routine_id: int, reminder_day: date) -> bool:
    """Move an uncompleted opted-in routine to tomorrow after today's late alert."""
    tomorrow = (reminder_day + timedelta(days=1)).isoformat()
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        current = c.execute('SELECT next_due,routine_late_time,routine_rollover_after_late,keep_schedule_on_late FROM routines WHERE id=?', (routine_id,)).fetchone()
        if (not current or not current['routine_late_time']
                or not int(current['routine_rollover_after_late'] or 0)
                or int(current['keep_schedule_on_late'] or 0)):
            return False
        try:
            due = date.fromisoformat(current['next_due']) if current['next_due'] else None
        except (TypeError, ValueError):
            return False
        # A completion from the website or Telegram changes next_due. Only roll
        # forward if it is still due today or earlier; never overwrite a newer
        # completion or a future schedule.
        if due is None or due > reminder_day:
            return False
        cur = c.execute('UPDATE routines SET next_due=? WHERE id=? AND next_due=?', (tomorrow, routine_id, current['next_due']))
        return cur.rowcount == 1


def normalize_overdue_routine_dates(current_day: date) -> int:
    """Rebase opted-in overdue routines to today before issuing today's reminders.

    This handles a service restart or missed midnight boundary without leaving
    a routine parked on yesterday (or an older date). The late alert still moves
    an unfinished routine to tomorrow after it is successfully delivered.
    """
    day = current_day.isoformat()
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        cur = c.execute('''UPDATE routines SET next_due=?
                           WHERE next_due IS NOT NULL AND next_due<?
                             AND routine_late_time IS NOT NULL
                             AND TRIM(routine_late_time)!=''
                             AND routine_rollover_after_late=1
                             AND COALESCE(keep_schedule_on_late,0)=0''', (day, day))
        return cur.rowcount


def _recalculate_routine_after_activity_removal(c: sqlite3.Connection, routine_id: int) -> None:
    """Rebuild a routine's last/next dates after an auto-completing activity is removed."""
    routine = c.execute('SELECT * FROM routines WHERE id=?', (routine_id,)).fetchone()
    if not routine:
        return
    latest = c.execute('SELECT MAX(completed_at) FROM routine_logs WHERE routine_id=?', (routine_id,)).fetchone()[0]
    if latest:
        next_due = routine_next_due_after_completion(dict(routine), date.fromisoformat(latest), routine['next_due'])
    else:
        next_due = date.today().isoformat()
    c.execute('UPDATE routines SET last_done=?,next_due=? WHERE id=?', (latest, next_due, routine_id))


def _undo_activity_routine_completion(c: sqlite3.Connection, source: str, activity_day: str) -> int:
    """Remove only activity-generated checks and keep manually completed routines."""
    if source == 'weight':
        matcher = "(lower(name) LIKE '%weight%' OR lower(name) LIKE '%weigh%')"
    elif source == 'treadmill':
        matcher = "lower(name) LIKE '%treadmill%'"
    else:
        return 0
    linked = c.execute(f'''SELECT rl.routine_id FROM routine_logs rl
                           JOIN routines r ON r.id=rl.routine_id
                           WHERE rl.completed_at=? AND rl.source=? AND {matcher}''',
                       (activity_day, source)).fetchall()
    c.execute(f'''DELETE FROM routine_logs WHERE completed_at=? AND source=?
                  AND routine_id IN (SELECT id FROM routines WHERE {matcher})''', (activity_day, source))
    for row in linked:
        _recalculate_routine_after_activity_removal(c, int(row['routine_id']))
    return len(linked)

@app.post('/api/{resource}')
def create_resource(resource: str, payload: Payload):
    if resource not in TABLES: raise HTTPException(404,'Unknown resource')
    table, allowed=TABLES[resource]
    data={k:v for k,v in payload.data.items() if k in allowed}
    if resource == 'ingredients':
        data = _normalize_ingredient_payload(data)
        duplicate = one('SELECT id FROM meal_ingredients WHERE lower(name)=lower(?) LIMIT 1', (data['name'],))
        if duplicate:
            raise HTTPException(409, 'This ingredient is already in your inventory. Edit the existing item instead.')
    if resource == 'tasks':
        data.setdefault('priority','normal')
        data.setdefault('status','open')
        data.setdefault('category','general')
        if str(data.get('status') or '').lower() == 'done':
            data.setdefault('completed_at', date.today().isoformat())
        data['due_date'] = validate_date_field(data.get('due_date'), 'Task due date')
        validate_task_schedule(data)
    if resource == 'events':
        validate_event_schedule(data)
    if resource in ('weights','workouts','treadmill') and 'date' in data:
        data['date'] = validate_date_field(data.get('date'), 'Record date')
    if resource == 'weights':
        try:
            kg = float(data.get('kg'))
            if not 20 <= kg <= 350: raise ValueError()
            data['kg'] = round(kg, 2)
        except (TypeError, ValueError):
            raise HTTPException(400, 'Weight must be between 20 and 350 kg.')
    if resource == 'bills':
        data['name'] = str(data.get('name') or '').strip()[:160]
        if not data['name']:
            raise HTTPException(400, 'Bill name is required.')
        data.setdefault('recurrence','none')
        data.setdefault('reminder_days',3)
        data.setdefault('show_in_finance', 1)
        raw_visibility = data.get('show_in_finance', 1)
        data['show_in_finance'] = 1 if raw_visibility is True or str(raw_visibility).strip().lower() in ('1','true','yes','on') else 0
        data['due_date'] = validate_date_field(data.get('due_date'), 'Bill due date')
        if not data['due_date']:
            raise HTTPException(400, 'Bill due date is required.')
        raw_amount = data.get('amount_mad')
        if raw_amount in ('', None):
            data['amount_mad'] = None
        else:
            try:
                amount = float(raw_amount)
                if not math.isfinite(amount) or amount < 0:
                    raise ValueError()
                data['amount_mad'] = amount
            except (TypeError, ValueError, OverflowError):
                raise HTTPException(400, 'Bill amount must be a finite, non-negative number when supplied.')
        try:
            reminder_raw = float(data.get('reminder_days', 3))
            reminder_days = int(reminder_raw)
            if not math.isfinite(reminder_raw) or reminder_days < 0 or reminder_raw != reminder_days:
                raise ValueError()
            data['reminder_days'] = reminder_days
        except (TypeError, ValueError, OverflowError):
            raise HTTPException(400, 'Reminder days must be a non-negative whole number.')
    if resource == 'documents':
        data['expiry_date'] = validate_date_field(data.get('expiry_date'), 'Document expiry date')
        if not data.get('expiry_date'): raise HTTPException(400, 'Document expiry date is required.')
    if resource == 'routines':
        data.setdefault('nfc_tag_id', '')
        data['nfc_tag_id'] = _normalize_nfc_tag_id(data.get('nfc_tag_id'))
        if data['nfc_tag_id'] and one('SELECT id FROM routines WHERE nfc_tag_id=? LIMIT 1', (data['nfc_tag_id'],)):
            raise HTTPException(409, 'This Home Assistant NFC tag is already linked to another routine.')
        data.setdefault('routine_time', '10:00')
        data.setdefault('routine_late_time', None)
        data.setdefault('ha_action_type', 'none')
        data.setdefault('ha_entity_id', '')
        data.setdefault('ha_action_timing', 'due')
        # Backward compatibility: an explicitly configured HA action without
        # a group means a Mikasa routine. Otherwise new routines are personal.
        if 'routine_group' not in data:
            data['routine_group'] = 'mikasa' if data['ha_action_type'] != 'none' else 'personal'
        data.setdefault('ha_notification_message', '')
        data.setdefault('ha_notify_telegram', 1)
        if data['routine_group'] not in ('mikasa', 'personal'):
            raise HTTPException(400, 'Routine group must be Mikasa routines or My routines.')
        data['ha_notification_message'] = str(data.get('ha_notification_message') or '').strip()[:500]
        data['ha_notify_telegram'] = 1 if data.get('ha_notify_telegram') is True or str(data.get('ha_notify_telegram')).strip().lower() in ('1','true','yes','on') else 0
        # Home Assistant is exclusively a Mikasa-routine capability. Ignore
        # stale/forged hidden form values for personal routines before validation.
        if data['routine_group'] == 'personal':
            data['ha_action_type'] = 'none'
            data['ha_entity_id'] = ''
            data['ha_action_timing'] = 'due'
            data['ha_notification_message'] = ''
            data['ha_notify_telegram'] = 0
        data.setdefault('interval_days', 1)
        data.setdefault('next_due', date.today().isoformat())
        try:
            raw_interval = float(data.get('interval_days', 1))
            interval_days = int(raw_interval)
            if not math.isfinite(raw_interval) or raw_interval != interval_days or not 1 <= interval_days <= 365:
                raise ValueError()
            data['interval_days'] = interval_days
        except (TypeError, ValueError, OverflowError):
            raise HTTPException(400, 'Routine repeat interval must be a whole number from 1 to 365 days.')
        data['next_due'] = validate_date_field(data.get('next_due'), 'Routine next due date')
        if data.get('last_done'): data['last_done'] = validate_date_field(data.get('last_done'), 'Routine last completed date')
        validate_routine_schedule(data)
        normalize_routine_rollover(data)
        data['ha_action_type'], data['ha_entity_id'] = _ha_validate_target(data.get('ha_action_type'), data.get('ha_entity_id'))
        if data.get('ha_action_timing') not in ('due', 'completed', 'both'):
            raise HTTPException(400, 'Home Assistant trigger must be due, completed or both.')
        if data['keep_schedule_on_late'] and data['interval_days'] < 2:
            raise HTTPException(400, 'Keeping a scheduled cycle requires a repeat interval of at least 2 days.')
    treadmill_day = None
    if resource == 'treadmill':
        try:
            treadmill_day = date.fromisoformat(str(data.get('date', '')))
            duration = float(data.get('duration_min', 0))
            if not 1 <= duration <= 1440: raise ValueError()
        except (TypeError, ValueError):
            raise HTTPException(400, 'Enter a valid treadmill date and duration (1–1440 minutes).')
        latest = one('SELECT kg FROM weights ORDER BY date DESC,id DESC LIMIT 1')
        body_weight = float(latest['kg']) if latest else 70.0
        data.update({'date': treadmill_day.isoformat(), 'speed_kmh': 5.0, 'incline': 0.0,
                     'distance_km': round(5.0 * duration / 60.0, 2),
                     'calories_kcal': round(3.5 * 3.5 * body_weight / 200.0 * duration)})
    if resource == 'recipes':
        data.setdefault('meal_source', 'home')
        raw_remind = data.get('remind_when_empty', False)
        if isinstance(raw_remind, bool):
            data['remind_when_empty'] = int(raw_remind)
        elif str(raw_remind).strip().lower() in ('1','true','yes','on'):
            data['remind_when_empty'] = 1
        elif str(raw_remind).strip().lower() in ('0','false','no','off',''):
            data['remind_when_empty'] = 0
        else:
            raise HTTPException(400, 'Remind when empty must be true or false.')
        try:
            data['excluded_weekdays_json'] = _normalize_excluded_weekdays(data.get('excluded_weekdays_json', []))
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        if data['meal_source'] not in ('home','outside'):
            raise HTTPException(400, 'Meal type must be home or outside.')
        data.setdefault('plates_ready', data.get('batch_plates', 1) if data['meal_source']=='home' else 0)
        try:
            raw_stock = float(data['plates_ready'])
            stock = int(raw_stock)
            if not math.isfinite(raw_stock) or raw_stock != stock or not 0 <= stock <= 1000:
                raise ValueError()
            data['plates_ready'] = stock
        except (TypeError, ValueError):
            raise HTTPException(400, 'Ready plates must be a whole number from 0 to 1000.')
        if data['meal_source']=='outside':
            data['plates_ready']=0
            data['remind_when_empty']=0
        data.setdefault('next_routine_date', date.today().isoformat())
        name = str(data.get('name') or '').strip()
        if not name:
            raise HTTPException(400, 'Meal name is required.')
        data['name'] = name[:160]
        raw_kcal = data.get('calories_kcal')
        if raw_kcal in ('', None):
            data['calories_kcal'] = None
        else:
            try:
                kcal = float(raw_kcal)
                if not math.isfinite(kcal) or not 0 <= kcal <= 10000:
                    raise ValueError()
                data['calories_kcal'] = kcal
            except (TypeError, ValueError):
                raise HTTPException(400, 'Calories per plate must be between 0 and 10000 kcal.')
        try:
            interval_raw = float(data.get('eating_interval_days', 1))
            interval = int(interval_raw)
            plates_raw = float(data.get('batch_plates', 7))
            plates = int(plates_raw)
            if interval_raw != interval or not 1 <= interval <= 90:
                raise ValueError()
            if plates_raw != plates or not 1 <= plates <= 1000:
                raise ValueError()
        except (TypeError, ValueError):
            raise HTTPException(400, 'Eating interval must be 1–90 whole days and batch plates must be 1–1000.')
        data['eating_interval_days'] = interval
        data['batch_plates'] = plates
        try:
            raw_ingredients = data.get('ingredients_json', '[]')
            ingredients = json.loads(raw_ingredients) if isinstance(raw_ingredients, str) else raw_ingredients
            if not isinstance(ingredients, list):
                raise ValueError()
            clean = []
            seen = set()
            for ingredient in ingredients:
                name_part = _clean_ingredient_name(ingredient)
                key = _ingredient_key(name_part)
                if name_part and key not in seen:
                    clean.append(name_part)
                    seen.add(key)
            if not clean and data['meal_source'] == 'home':
                raise ValueError()
            data['ingredients_json'] = json.dumps(clean, ensure_ascii=False)
        except (TypeError, ValueError, json.JSONDecodeError):
            raise HTTPException(400, 'Home meals need at least one valid ingredient name. Ingredients are optional for Outside meals.')
    if resource == 'meal_plans':
        data['plan_date'] = validate_date_field(data.get('plan_date'), 'Meal date')
        if not data.get('plan_date'): raise HTTPException(400, 'Meal date is required.')
        if data.get('meal_type') not in MEAL_TYPES: raise HTTPException(400, 'Choose breakfast, lunch, dinner or snack.')
        try:
            recipe_id = int(data.get('recipe_id'))
            servings = float(data.get('servings', 2))
            if not one('SELECT id FROM recipes WHERE id=?', (recipe_id,)) or not 0.25 <= servings <= 100: raise ValueError()
            data['recipe_id'] = recipe_id; data['servings'] = servings
        except (TypeError, ValueError): raise HTTPException(400, 'Choose a saved recipe and a valid serving count.')
    if resource == 'shopping_items':
        data['name'] = str(data.get('name') or '').strip()[:160]
        if not data['name']:
            raise HTTPException(400, 'Shopping item name is required.')
        data['checked'] = 1 if str(data.get('checked', 0)).lower() in ('1','true','yes','on') else 0
        data.setdefault('source', 'manual')
    if not data: raise HTTPException(400,'No valid fields supplied')
    if resource in ('events','tasks','workouts','bills','documents','routines','workout_plan') and not data.get('title' if resource in ('events','tasks') else 'name'):
        raise HTTPException(400,'A title/name is required')
    if resource == 'workouts' and not data.get('date'):
        raise HTTPException(400, 'Workout date is required.')
    if resource == 'workout_plan' and data.get('weekday') not in ('Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday'):
        raise HTTPException(400, 'Choose a valid weekday.')
    if resource == 'tasks' and data.get('priority') not in ('low','normal','high'):
        raise HTTPException(400, 'Choose a valid task priority.')
    if resource == 'tasks' and data.get('status') not in ('open','done'):
        raise HTTPException(400, 'Task status must be open or done.')
    if resource == 'bills' and not data.get('due_date'):
        raise HTTPException(400, 'Bill due date is required.')
    if resource == 'bills' and data.get('recurrence') not in ('none','monthly','quarterly','yearly'):
        raise HTTPException(400, 'Choose a valid bill recurrence.')
    if resource == 'routines':
        try:
            interval_raw = float(data.get('interval_days', 1))
            interval = int(interval_raw)
            if interval < 1 or interval_raw != interval: raise ValueError()
            data['interval_days'] = interval
        except (TypeError, ValueError):
            raise HTTPException(400, 'Routine interval must be at least one day.')
    keys=list(data); marks=','.join('?' for _ in keys)
    previous_weight = None
    with connect() as c:
        if resource == 'weights':
            try:
                weight_day = date.fromisoformat(str(data.get('date', '')))
            except (TypeError, ValueError):
                raise HTTPException(400, 'Enter a valid weight date (YYYY-MM-DD).')
            try:
                kg = float(data.get('kg'))
                if not math.isfinite(kg) or not 20 <= kg <= 350:
                    raise ValueError()
                data['kg'] = round(kg, 2)
            except (TypeError, ValueError):
                raise HTTPException(400, 'Weight must be between 20 and 350 kg.')
            # Acquire the SQLite write lock before checking so two near-simultaneous
            # submissions cannot create two records for the same calendar day.
            c.execute('BEGIN IMMEDIATE')
            existing = c.execute('SELECT kg FROM weights WHERE date=? ORDER BY id DESC LIMIT 1', (weight_day.isoformat(),)).fetchone()
            if existing:
                pretty = weight_day.strftime('%d/%m/%Y')
                raise HTTPException(409, f'Weight already recorded for {pretty} ({float(existing["kg"]):.2f} kg). No new entry was added.')
            previous_row = c.execute('SELECT kg FROM weights WHERE date<? ORDER BY date DESC,id DESC LIMIT 1', (weight_day.isoformat(),)).fetchone()
            previous_weight = float(previous_row['kg']) if previous_row else None
        cur=c.execute(f"INSERT INTO {table} ({','.join(keys)}) VALUES ({marks})", [data[k] for k in keys])
        new_id=cur.lastrowid
        if resource == 'bills':
            c.execute('UPDATE bills SET series_id=? WHERE id=?', (int(new_id), int(new_id)))
    if resource == 'weights':
        auto_complete_weight_routines(weight_day)
    elif resource == 'treadmill':
        auto_complete_treadmill_routines(treadmill_day)
    result = one(f'SELECT * FROM {table} WHERE id=?',(new_id,))
    if resource == 'weights' and result:
        _record_mikasa_progress_event('weight', f'weight:{new_id}:created', 'Weight logged',
                                      {'kg': result.get('kg'), 'previous_kg': previous_weight, 'date': result.get('date')},
                                      str(result.get('date') or date.today().isoformat()))
    elif resource == 'treadmill' and result:
        coaching = _mikasa_coaching_snapshot(7)
        _record_mikasa_progress_event('treadmill', f'treadmill:{new_id}:created', 'Treadmill session logged',
                                      {'minutes': result.get('duration_min'), 'distance_km': result.get('distance_km'),
                                       'calories_kcal': result.get('calories_kcal'), 'weekly_minutes': coaching.get('treadmill_minutes')},
                                      str(result.get('date') or date.today().isoformat()))
    elif resource == 'workouts' and result:
        _record_mikasa_progress_event('workout', f'workout:{new_id}:created', str(result.get('name') or 'Gym workout'),
                                      {'minutes': result.get('duration_min'), 'date': result.get('date')},
                                      str(result.get('date') or date.today().isoformat()))
    elif resource == 'tasks' and result and str(result.get('status') or '').lower() == 'done':
        _record_mikasa_progress_event('task', f'task:{new_id}:done', str(result.get('title') or 'Task completed'),
                                      {'completed_today': int(one("SELECT COUNT(*) AS n FROM tasks WHERE lower(status)='done' AND substr(COALESCE(completed_at,''),1,10)=?", (date.today().isoformat(),))['n'] or 0)})
    if resource == 'recipes' and result:
        if result.get('meal_source') == 'home' and int(result.get('plates_ready') or 0) == 0:
            with connect() as c: _ensure_cook_reminder(c, int(new_id), date.today()+timedelta(days=1))
        # A newly added option should be considered in the existing upcoming plan,
        # not wait until the currently pre-generated horizon has run out.
        _rebuild_automatic_meal_schedule(date.today() + timedelta(days=1))
        result = one('SELECT * FROM recipes WHERE id=?', (new_id,))
        result = {k: result.get(k) for k in ('id','name','calories_kcal','eating_interval_days','batch_plates','meal_source','plates_ready','next_routine_date','remind_when_empty','created_at')}
        result['excluded_weekdays'] = _decode_excluded_weekdays(one('SELECT excluded_weekdays_json FROM recipes WHERE id=?',(new_id,))['excluded_weekdays_json'])
        result['ingredients'] = _recipe_ingredient_names(one('SELECT ingredients_json FROM recipes WHERE id=?',(new_id,))['ingredients_json'])
    return result

@app.post('/api/ingredients/{item_id}/use')
def use_meal_ingredient(item_id: int, payload: Payload):
    raw = payload.data.get('amount')
    try:
        amount = float(raw)
        if not math.isfinite(amount) or amount <= 0 or amount > 1_000_000_000:
            raise ValueError()
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(400, 'Enter a positive amount to use.')
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        ingredient = c.execute('SELECT id,name,quantity_left,quantity_unit FROM meal_ingredients WHERE id=?', (item_id,)).fetchone()
        if not ingredient:
            raise HTTPException(404, 'Ingredient not found.')
        current = float(ingredient['quantity_left'] or 0)
        if amount - current > 0.0005:
            raise HTTPException(400, f'Only {current:g} {ingredient["quantity_unit"]} of {ingredient["name"]} left.')
        remaining = max(0.0, round(current - amount, 3))
        c.execute('UPDATE meal_ingredients SET quantity_left=?,updated_at=CURRENT_TIMESTAMP WHERE id=?', (remaining, item_id))
    updated = one('SELECT id,name,photo_data,calories_kcal,calories_basis,quantity_left,quantity_unit,notes,created_at,updated_at FROM meal_ingredients WHERE id=?', (item_id,))
    updated['remaining_kcal'] = _ingredient_remaining_kcal(updated)
    return updated


@app.patch('/api/{resource}/{item_id}')
def update_resource(resource: str, item_id: int, payload: Payload):
    if resource not in TABLES: raise HTTPException(404,'Unknown resource')
    table,allowed=TABLES[resource]; data={k:v for k,v in payload.data.items() if k in allowed}
    if resource == 'ingredients':
        existing_ingredient = one('SELECT * FROM meal_ingredients WHERE id=?', (item_id,))
        if not existing_ingredient:
            raise HTTPException(404, 'Ingredient not found.')
        data = _normalize_ingredient_payload(data, existing=existing_ingredient)
        duplicate = one('SELECT id FROM meal_ingredients WHERE lower(name)=lower(?) AND id!=? LIMIT 1', (data['name'], item_id))
        if duplicate:
            raise HTTPException(409, 'Another ingredient already has this name.')
    rebuild_recipe_future = False
    if resource in ('weights','workouts','treadmill') and 'date' in data:
        data['date'] = validate_date_field(data.get('date'), 'Record date')
    previous_activity_day = None
    if resource in ('weights', 'treadmill') and 'date' in data:
        previous = one(f'SELECT date FROM {table} WHERE id=?', (item_id,))
        if not previous:
            raise HTTPException(404, 'Record not found')
        previous_activity_day = previous['date']
    if resource == 'weights':
        if 'kg' in data:
            try:
                kg=float(data['kg'])
                if not 20 <= kg <= 350: raise ValueError()
                data['kg']=round(kg,2)
            except (TypeError,ValueError): raise HTTPException(400, 'Weight must be between 20 and 350 kg.')
        if 'date' in data:
            duplicate=one('SELECT id FROM weights WHERE date=? AND id!=?',(data['date'],item_id))
            if duplicate: raise HTTPException(409, 'A weight record already exists for this date.')
    existing_bill = None
    if resource == 'bills':
        existing_bill = one('SELECT * FROM bills WHERE id=?', (item_id,))
        if not existing_bill:
            raise HTTPException(404, 'Bill not found')
        if 'name' in data:
            data['name'] = str(data.get('name') or '').strip()[:160]
            if not data['name']:
                raise HTTPException(400, 'Bill name is required.')
        if 'due_date' in data:
            data['due_date'] = validate_date_field(data.get('due_date'), 'Bill due date')
            if not data['due_date']:
                raise HTTPException(400, 'Bill due date is required.')
            if data['due_date'] != existing_bill['due_date']:
                # A deliberate due-date edit also changes the recurrence anchor.
                data['recurrence_day'] = date.fromisoformat(data['due_date']).day
        if 'recurrence' in data and data['recurrence'] not in ('none','monthly','quarterly','yearly'):
            raise HTTPException(400, 'Choose a valid bill recurrence.')
        if 'show_in_finance' in data:
            raw_visibility = data.get('show_in_finance')
            data['show_in_finance'] = 1 if raw_visibility is True or str(raw_visibility).strip().lower() in ('1','true','yes','on') else 0
        if 'status' in data and data['status'] not in ('unpaid', 'paid'):
            raise HTTPException(400, 'Bill status must be unpaid or paid.')
        if 'amount_mad' in data:
            if data['amount_mad'] in ('', None):
                data['amount_mad'] = None
            else:
                try:
                    amount = float(data['amount_mad'])
                    if not math.isfinite(amount) or amount < 0: raise ValueError()
                    data['amount_mad'] = amount
                except (TypeError, ValueError, OverflowError):
                    raise HTTPException(400, 'Bill amount must be a finite, non-negative number when supplied.')
        if 'reminder_days' in data:
            try:
                raw_days = float(data['reminder_days'])
                days = int(raw_days)
                if not math.isfinite(raw_days) or days < 0 or raw_days != days: raise ValueError()
                data['reminder_days'] = days
            except (TypeError, ValueError, OverflowError): raise HTTPException(400, 'Reminder days must be a non-negative whole number.')
        if 'paid_at' in data:
            raw_paid_at = str(data.get('paid_at') or '').strip()
            if not raw_paid_at:
                data['paid_at'] = None
            else:
                try:
                    paid_at = datetime.fromisoformat(raw_paid_at.replace('Z', '+00:00'))
                    data['paid_at'] = paid_at.isoformat(timespec='minutes')
                except (TypeError, ValueError):
                    raise HTTPException(400, 'Payment date must be a valid date and time (YYYY-MM-DDTHH:MM).')
    if resource == 'events':
        existing_event = one('SELECT * FROM events WHERE id=?',(item_id,))
        if not existing_event:
            raise HTTPException(404, 'Event not found')
        validate_event_schedule(data, existing_event)
    if resource == 'tasks':
        if 'priority' in data and data['priority'] not in ('low','normal','high'):
            raise HTTPException(400, 'Choose a valid task priority.')
        if 'status' in data and data['status'] not in ('open','done'):
            raise HTTPException(400, 'Task status must be open or done.')
        if 'due_date' in data:
            data['due_date'] = validate_date_field(data.get('due_date'), 'Task due date')
        existing_task = one('SELECT * FROM tasks WHERE id=?',(item_id,))
        if not existing_task:
            raise HTTPException(404, 'Task not found')
        if data.get('status') == 'done' and existing_task.get('status') != 'done':
            data['completed_at'] = date.today().isoformat()
        elif data.get('status') == 'open':
            data['completed_at'] = None
        if 'due_date' in data and not data.get('due_date') and existing_task.get('due_time') and 'due_time' not in data:
            data['due_time'] = None
        validate_task_schedule(data, existing_task)
    if resource == 'documents':
        if 'expiry_date' in data: data['expiry_date']=validate_date_field(data.get('expiry_date'),'Document expiry date')
    if resource == 'routines':
        if 'next_due' in data: data['next_due']=validate_date_field(data.get('next_due'),'Routine next due date')
        if 'last_done' in data and data.get('last_done'): data['last_done']=validate_date_field(data.get('last_done'),'Routine last completed date')
        existing_routine = one('SELECT * FROM routines WHERE id=?',(item_id,))
        if not existing_routine:
            raise HTTPException(404, 'Routine not found')
        if 'nfc_tag_id' in data:
            data['nfc_tag_id'] = _normalize_nfc_tag_id(data.get('nfc_tag_id'))
            if data['nfc_tag_id'] and one('SELECT id FROM routines WHERE nfc_tag_id=? AND id!=? LIMIT 1', (data['nfc_tag_id'], item_id)):
                raise HTTPException(409, 'This Home Assistant NFC tag is already linked to another routine.')
        if 'routine_group' in data and data['routine_group'] not in ('mikasa','personal'):
            raise HTTPException(400, 'Routine group must be Mikasa routines or My routines.')
        if 'ha_notification_message' in data:
            data['ha_notification_message'] = str(data.get('ha_notification_message') or '').strip()[:500]
        if 'ha_notify_telegram' in data:
            raw_notify = data['ha_notify_telegram']
            data['ha_notify_telegram'] = 1 if raw_notify is True or str(raw_notify).strip().lower() in ('1','true','yes','on') else 0
        if 'interval_days' in data:
            try:
                raw_interval = float(data['interval_days'])
                interval_days = int(raw_interval)
                if not math.isfinite(raw_interval) or raw_interval != interval_days or not 1 <= interval_days <= 365:
                    raise ValueError()
                data['interval_days'] = interval_days
            except (TypeError, ValueError, OverflowError):
                raise HTTPException(400, 'Routine repeat interval must be a whole number from 1 to 365 days.')
        validate_routine_schedule(data, existing_routine)
        normalize_routine_rollover(data, existing_routine)
        effective_group = data.get('routine_group', existing_routine.get('routine_group') or 'personal')
        if effective_group == 'personal':
            # Personal routines never carry or execute Home Assistant actions,
            # including when editing a legacy row with stale HA configuration.
            data.update({'ha_action_type': 'none', 'ha_entity_id': '',
                         'ha_action_timing': 'due', 'ha_notification_message': '',
                         'ha_notify_telegram': 0})
            effective_action_type, effective_entity_id = 'none', ''
        else:
            effective_action_type = data.get('ha_action_type', existing_routine.get('ha_action_type') or 'none')
            effective_entity_id = data.get('ha_entity_id', existing_routine.get('ha_entity_id') or '')
        data['ha_action_type'], data['ha_entity_id'] = _ha_validate_target(effective_action_type, effective_entity_id)
        effective_timing = data.get('ha_action_timing', existing_routine.get('ha_action_timing') or 'due')
        if effective_timing not in ('due', 'completed', 'both'):
            raise HTTPException(400, 'Home Assistant trigger must be due, completed or both.')
        data['ha_action_timing'] = effective_timing
        effective_interval = int(data.get('interval_days', existing_routine.get('interval_days') or 1))
        if data['keep_schedule_on_late'] and effective_interval < 2:
            raise HTTPException(400, 'Keeping a scheduled cycle requires a repeat interval of at least 2 days.')
        # Earlier releases could roll overdue routines forward one day at a time.
        # When cadence preservation is enabled for the first time, recover the
        # original cycle from the last actual completion where possible.
        was_preserving = _routine_flag(existing_routine.get('keep_schedule_on_late', 0))
        if data['keep_schedule_on_late'] and not was_preserving and 'next_due' not in data:
            previous_done = existing_routine.get('last_done')
            # If there is no completion history, recover the first cycle date
            # from creation only when the old automatic rollover was enabled.
            anchor_seed = previous_done
            if not anchor_seed and existing_routine.get('routine_late_time') and _routine_flag(existing_routine.get('routine_rollover_after_late', 0)):
                anchor_seed = str(existing_routine.get('created_at') or '')[:10]
            if anchor_seed:
                try:
                    data['next_due'] = (date.fromisoformat(anchor_seed) + timedelta(days=effective_interval)).isoformat()
                except (TypeError, ValueError):
                    pass
    if resource == 'recipes':
        existing_recipe = one('SELECT * FROM recipes WHERE id=?', (item_id,))
        if not existing_recipe:
            raise HTTPException(404, 'Meal not found.')
        if 'meal_source' in data and data['meal_source'] not in ('home','outside'):
            raise HTTPException(400, 'Meal type must be home or outside.')
        if 'excluded_weekdays_json' in data:
            try:
                data['excluded_weekdays_json'] = _normalize_excluded_weekdays(data['excluded_weekdays_json'])
            except ValueError as exc:
                raise HTTPException(400, str(exc))
        effective_meal_source = data.get('meal_source', existing_recipe.get('meal_source', 'home'))
        if effective_meal_source == 'outside':
            data['plates_ready'] = 0
            data['remind_when_empty'] = 0
        if 'remind_when_empty' in data:
            raw_remind = data['remind_when_empty']
            if isinstance(raw_remind, bool):
                data['remind_when_empty'] = int(raw_remind)
            elif str(raw_remind).strip().lower() in ('1','true','yes','on'):
                data['remind_when_empty'] = 1
            elif str(raw_remind).strip().lower() in ('0','false','no','off',''):
                data['remind_when_empty'] = 0
            else:
                raise HTTPException(400, 'Remind when empty must be true or false.')
        if 'plates_ready' in data:
            try:
                raw_stock=float(data['plates_ready']); stock=int(raw_stock)
                if raw_stock != stock or not 0 <= stock <= 1000: raise ValueError()
                data['plates_ready']=stock
            except (TypeError,ValueError): raise HTTPException(400, 'Ready plates must be a whole number from 0 to 1000.')
        if 'name' in data:
            data['name'] = str(data['name'] or '').strip()[:160]
            if not data['name']:
                raise HTTPException(400, 'Meal name is required.')
        if 'calories_kcal' in data:
            raw_kcal = data['calories_kcal']
            if raw_kcal in ('', None):
                data['calories_kcal'] = None
            else:
                try:
                    kcal = float(raw_kcal)
                    if not math.isfinite(kcal) or not 0 <= kcal <= 10000:
                        raise ValueError()
                    data['calories_kcal'] = kcal
                except (TypeError, ValueError):
                    raise HTTPException(400, 'Calories per plate must be between 0 and 10000 kcal.')
        for field, default, low, high in (('eating_interval_days', 1, 1, 90), ('batch_plates', 7, 1, 1000)):
            if field in data:
                try:
                    raw_value = float(data[field])
                    value = int(raw_value)
                    if raw_value != value or not low <= value <= high:
                        raise ValueError()
                    data[field] = value
                except (TypeError, ValueError):
                    raise HTTPException(400, f'{field.replace("_", " ").title()} must be a whole number from {low} to {high}.')
        if 'ingredients_json' in data:
            try:
                raw_ingredients = data['ingredients_json']
                ingredients = json.loads(raw_ingredients) if isinstance(raw_ingredients, str) else raw_ingredients
                if not isinstance(ingredients, list):
                    raise ValueError()
                clean = []
                seen = set()
                for ingredient in ingredients:
                    name_part = _clean_ingredient_name(ingredient)
                    key = _ingredient_key(name_part)
                    if name_part and key not in seen:
                        clean.append(name_part)
                        seen.add(key)
                effective_source = data.get('meal_source', existing_recipe.get('meal_source', 'home'))
                if not clean and effective_source == 'home':
                    raise ValueError()
                data['ingredients_json'] = json.dumps(clean, ensure_ascii=False)
            except (TypeError, ValueError, json.JSONDecodeError):
                raise HTTPException(400, 'Home meals need at least one valid ingredient name. Ingredients are optional for Outside meals.')
        if 'eating_interval_days' in data and int(data['eating_interval_days']) != int(existing_recipe.get('eating_interval_days') or 1):
            rebuild_recipe_future = True
        if 'excluded_weekdays_json' in data:
            old_days = _decode_excluded_weekdays(existing_recipe.get('excluded_weekdays_json', '[]'))
            new_days = _decode_excluded_weekdays(data['excluded_weekdays_json'])
            if old_days != new_days:
                rebuild_recipe_future = True
        if 'meal_source' in data and data['meal_source'] != existing_recipe.get('meal_source'):
            rebuild_recipe_future = True
        if 'plates_ready' in data and int(data['plates_ready']) != int(existing_recipe.get('plates_ready') or 0):
            rebuild_recipe_future = True
    if resource == 'meal_plans':
        if 'plan_date' in data: data['plan_date'] = validate_date_field(data['plan_date'], 'Meal date')
        if 'meal_type' in data and data['meal_type'] not in MEAL_TYPES: raise HTTPException(400, 'Choose breakfast, lunch, dinner or snack.')
        if 'recipe_id' in data:
            try:
                data['recipe_id'] = int(data['recipe_id'])
                if not one('SELECT id FROM recipes WHERE id=?', (data['recipe_id'],)): raise ValueError()
            except (TypeError, ValueError): raise HTTPException(400, 'Choose a saved recipe.')
        if 'servings' in data:
            try:
                data['servings'] = float(data['servings'])
                if not 0.25 <= data['servings'] <= 100: raise ValueError()
            except (TypeError, ValueError): raise HTTPException(400, 'Servings must be between 0.25 and 100.')
    if resource == 'shopping_items':
        if 'name' in data:
            data['name'] = str(data['name'] or '').strip()[:160]
            if not data['name']:
                raise HTTPException(400, 'Shopping item name is required.')
        if 'checked' in data:
            data['checked'] = 1 if str(data['checked']).lower() in ('1','true','yes','on') else 0
    if not data: raise HTTPException(400,'No valid fields supplied')
    if resource == 'treadmill' and ('duration_min' in data or 'date' in data):
        existing_tread = one('SELECT * FROM treadmill WHERE id=?', (item_id,))
        if not existing_tread: raise HTTPException(404, 'Treadmill session not found')
        try:
            duration = float(data.get('duration_min', existing_tread['duration_min']))
            if not 1 <= duration <= 1440: raise ValueError()
        except (TypeError,ValueError): raise HTTPException(400, 'Duration must be between 1 and 1440 minutes.')
        latest = one('SELECT kg FROM weights ORDER BY date DESC,id DESC LIMIT 1')
        body_weight = float(latest['kg']) if latest else 70.0
        data.update({'duration_min':duration,'speed_kmh':5.0,'incline':0.0,'distance_km':round(5.0*duration/60.0,2),'calories_kcal':round(3.5*3.5*body_weight/200.0*duration)})
    if resource == 'routines' and 'interval_days' in data:
        try:
            interval_raw=float(data['interval_days'])
            interval=int(interval_raw)
            if not math.isfinite(interval_raw) or interval_raw != interval or not 1 <= interval <= 365:
                raise ValueError()
        except (TypeError,ValueError,OverflowError):
            raise HTTPException(400,'Repeat interval must be a whole number from 1 to 365 days.')
        data['interval_days']=interval
        existing=one('SELECT * FROM routines WHERE id=?',(item_id,))
        keep_schedule = _routine_flag(data.get('keep_schedule_on_late', existing.get('keep_schedule_on_late', 0))) if existing else False
        if not keep_schedule:
            reference=date.fromisoformat(existing['last_done']) if existing and existing.get('last_done') else date.today()
            data['next_due']=(reference+timedelta(days=interval)).isoformat()
        elif 'next_due' not in data and existing:
            # In cadence mode, preserve the next scheduled date when no previous
            # completion/legacy rollover anchor is available. Otherwise rebuild
            # it from the last completion (or the creation date after old rollover).
            anchor_seed=existing.get('last_done')
            if not anchor_seed and existing.get('routine_late_time') and _routine_flag(existing.get('routine_rollover_after_late', 0)):
                anchor_seed=str(existing.get('created_at') or '')[:10]
            if anchor_seed:
                try:
                    data['next_due']=(date.fromisoformat(anchor_seed)+timedelta(days=interval)).isoformat()
                except (TypeError,ValueError):
                    pass
    with connect() as c:
        cur=c.execute(f"UPDATE {table} SET {','.join(k+'=?' for k in data)} WHERE id=?", [*data.values(),item_id])
        if cur.rowcount == 0: raise HTTPException(404,'Record not found')
        if resource == 'ingredients':
            c.execute('UPDATE meal_ingredients SET updated_at=CURRENT_TIMESTAMP WHERE id=?', (item_id,))
        if resource == 'bills' and existing_bill:
            due_date_changed = data.get('due_date', existing_bill['due_date']) != existing_bill['due_date']
            effective_status = data.get('status', existing_bill['status'])
            status_changed_to_unpaid = effective_status == 'unpaid' and existing_bill['status'] != 'unpaid'
            if due_date_changed or status_changed_to_unpaid:
                c.execute("DELETE FROM notification_log WHERE kind IN ('bill-3day','bill-4h','bill') AND item_id=?", (item_id,))
            # Keep the linked ledger entry synchronized when a paid bill is edited,
            # and remove it if the user deliberately reopens the bill.
            linked_payment = c.execute('SELECT id,account_id FROM finance_transactions WHERE related_bill_id=?', (item_id,)).fetchone()
            effective_visibility = int(data.get('show_in_finance', existing_bill.get('show_in_finance', 1)) or 0)
            if effective_status != 'paid' or not effective_visibility:
                if linked_payment:
                    c.execute('DELETE FROM finance_transactions WHERE related_bill_id=?', (item_id,))
            else:
                paid_amount = float(data.get('amount_mad', existing_bill.get('amount_mad')) or 0)
                if paid_amount <= 0:
                    c.execute('DELETE FROM finance_transactions WHERE related_bill_id=?', (item_id,))
                else:
                    paid_at_value = data.get('paid_at', existing_bill.get('paid_at')) or datetime.now().isoformat(timespec='minutes')
                    try:
                        payment_day = datetime.fromisoformat(str(paid_at_value).replace('Z', '+00:00')).date().isoformat()
                    except (TypeError, ValueError):
                        payment_day = date.today().isoformat()
                    if linked_payment:
                        c.execute('''UPDATE finance_transactions SET amount_mad=?,description=?,transaction_date=?,
                                     notes='Linked to paid bill; synchronized from the Bills page.' WHERE related_bill_id=?''',
                                  (round(paid_amount, 2), str(data.get('name', existing_bill.get('name')) or 'Bill')[:160], payment_day, item_id))
                    else:
                        account = c.execute('SELECT id FROM finance_accounts WHERE archived=0 ORDER BY id LIMIT 1').fetchone()
                        if account:
                            c.execute('''INSERT OR IGNORE INTO finance_transactions(account_id,transaction_type,amount_mad,category,description,transaction_date,notes,related_bill_id)
                                         VALUES(?,'expense',?,'Bills',?,?,?,?)''',
                                      (int(account['id']), round(paid_amount, 2), str(data.get('name', existing_bill.get('name')) or 'Bill')[:160], payment_day,
                                       'Created automatically when the paid bill was saved.', item_id))
        if previous_activity_day and data.get('date') != previous_activity_day:
            if resource == 'weights':
                _undo_activity_routine_completion(c, 'weight', previous_activity_day)
            elif resource == 'treadmill':
                remaining = c.execute('SELECT COUNT(*) FROM treadmill WHERE date=?', (previous_activity_day,)).fetchone()[0]
                if not remaining:
                    _undo_activity_routine_completion(c, 'treadmill', previous_activity_day)
        if resource == 'recipes':
            if 'excluded_weekdays_json' in data:
                excluded = set(_decode_excluded_weekdays(data['excluded_weekdays_json']))
                pending = c.execute("SELECT id,plan_date FROM daily_meals WHERE recipe_id=? AND status='pending' AND plan_date>=?", (item_id, date.today().isoformat())).fetchall()
                for scheduled in pending:
                    try:
                        if date.fromisoformat(scheduled['plan_date']).weekday() in excluded:
                            c.execute("DELETE FROM daily_meals WHERE id=? AND status='pending'", (int(scheduled['id']),))
                    except ValueError:
                        continue
                if pending:
                    _recalculate_recipe_due(c, item_id)
            if 'eating_interval_days' in data and int(data['eating_interval_days']) != int(existing_recipe.get('eating_interval_days') or 1):
                # Keep today's plate and explicit manual choices. Rebuild only future
                # automatic suggestions using the newly saved repeat interval.
                c.execute("DELETE FROM daily_meals WHERE recipe_id=? AND status='pending' AND plan_date>? AND assignment_source IN ('automatic','unknown')", (item_id, date.today().isoformat()))
                _recalculate_recipe_due(c, item_id)
    if previous_activity_day and data.get('date') and data.get('date') != previous_activity_day:
        new_activity_day = date.fromisoformat(data['date'])
        if resource == 'weights':
            auto_complete_weight_routines(new_activity_day)
        elif resource == 'treadmill':
            auto_complete_treadmill_routines(new_activity_day)
    result = one(f'SELECT * FROM {table} WHERE id=?',(item_id,))
    if resource == 'tasks' and result and existing_task and str(existing_task.get('status') or '').lower() != 'done' and str(result.get('status') or '').lower() == 'done':
        completed_today = int(one("SELECT COUNT(*) AS n FROM tasks WHERE lower(status)='done' AND substr(COALESCE(completed_at,''),1,10)=?", (date.today().isoformat(),))['n'] or 0)
        _record_mikasa_progress_event('task', f'task:{item_id}:done', str(result.get('title') or 'Task completed'), {'completed_today': completed_today})
    if resource == 'recipes' and result:
        if any(field in data for field in ('meal_source','plates_ready','remind_when_empty')):
            with connect() as c:
                current = c.execute('SELECT meal_source,plates_ready,remind_when_empty FROM recipes WHERE id=?', (item_id,)).fetchone()
                if current and current['meal_source']=='home':
                    _sync_home_stock(c, item_id, int(current['plates_ready'] or 0))
                    if int(current['remind_when_empty'] or 0) and int(current['plates_ready'] or 0) == 0:
                        _ensure_cook_reminder(c, item_id, date.today() + timedelta(days=1))
                elif current:
                    c.execute("UPDATE meal_cook_reminders SET status='cancelled' WHERE recipe_id=? AND status IN ('open','snoozed')", (item_id,))
        if rebuild_recipe_future:
            _rebuild_automatic_meal_schedule(date.today() + timedelta(days=1))
        else:
            maintain_meal_schedule()
        result = {k: result.get(k) for k in ('id','name','calories_kcal','eating_interval_days','batch_plates','meal_source','plates_ready','next_routine_date','remind_when_empty','created_at')}
        result['excluded_weekdays'] = _decode_excluded_weekdays(one('SELECT excluded_weekdays_json FROM recipes WHERE id=?',(item_id,))['excluded_weekdays_json'])
        ingredients_row = one('SELECT ingredients_json FROM recipes WHERE id=?',(item_id,))
        result['ingredients'] = _recipe_ingredient_names(ingredients_row['ingredients_json'] if ingredients_row else '[]')
    return result

def _remove_recipe_option(item_id: int) -> dict:
    """Remove a meal option while preserving confirmed meal history."""
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        recipe = c.execute('SELECT id,name,is_active FROM recipes WHERE id=?', (item_id,)).fetchone()
        if not recipe or not int(recipe['is_active'] or 0):
            raise ValueError('Meal option not found.')
        c.execute("DELETE FROM daily_meals WHERE recipe_id=? AND status='pending'", (item_id,))
        c.execute("UPDATE meal_cook_reminders SET status='cancelled' WHERE recipe_id=? AND status IN ('open','snoozed')", (item_id,))
        has_history = c.execute("SELECT 1 FROM daily_meals WHERE recipe_id=? AND status='eaten' LIMIT 1", (item_id,)).fetchone()
        has_legacy_plan = c.execute('SELECT 1 FROM meal_plans WHERE recipe_id=? LIMIT 1', (item_id,)).fetchone()
        history_preserved = bool(has_history or has_legacy_plan)
        if history_preserved:
            c.execute('UPDATE recipes SET is_active=0,plates_ready=0 WHERE id=?', (item_id,))
        else:
            c.execute('DELETE FROM recipes WHERE id=?', (item_id,))
    _rebuild_automatic_meal_schedule(date.today() + timedelta(days=1))
    return {
        'deleted': True,
        'id': item_id,
        'name': recipe['name'],
        'history_preserved': history_preserved,
        'message': 'Meal option removed. Confirmed eating history was kept.' if history_preserved else 'Meal option deleted.'
    }


@app.delete('/api/{resource}/{item_id}')
def delete_resource(resource: str, item_id: int, delete_series: bool = Query(False)):
    if resource not in TABLES: raise HTTPException(404,'Unknown resource')
    table,_=TABLES[resource]
    if resource == 'recipes':
        try:
            return _remove_recipe_option(item_id)
        except ValueError as exc:
            raise HTTPException(404, str(exc))
    refresh_meal_schedule = resource == 'daily_meals'
    with connect() as c:
        activity_day = None
        if resource in ('weights', 'treadmill'):
            activity = c.execute(f'SELECT date FROM {table} WHERE id=?', (item_id,)).fetchone()
            if not activity:
                raise HTTPException(404, 'Record not found')
            activity_day = activity['date']
        if resource == 'bills' and delete_series:
            bill = c.execute('SELECT id,series_id,name FROM bills WHERE id=?', (item_id,)).fetchone()
            if not bill:
                raise HTTPException(404, 'Bill not found')
            series_id = int(bill['series_id'] or bill['id'])
            bill_ids = [int(row['id']) for row in c.execute('SELECT id FROM bills WHERE COALESCE(series_id,id)=?', (series_id,)).fetchall()]
            if bill_ids:
                marks = ','.join('?' for _ in bill_ids)
                c.execute(f'DELETE FROM finance_transactions WHERE related_bill_id IN ({marks})', tuple(bill_ids))
                c.execute(f'DELETE FROM notification_log WHERE kind IN (\'bill\',\'bill-3day\',\'bill-4h\') AND item_id IN ({marks})', tuple(bill_ids))
                c.execute(f'DELETE FROM bills WHERE id IN ({marks})', tuple(bill_ids))
            return {'deleted': True, 'id': item_id, 'series_deleted': True, 'records_deleted': len(bill_ids), 'name': bill['name']}
        if resource == 'daily_meals':
            meal = c.execute('SELECT id,batch_id,status,plan_date,recipe_id FROM daily_meals WHERE id=?', (item_id,)).fetchone()
            if not meal:
                raise HTTPException(404, 'Plate not found.')
            if meal['status'] != 'pending':
                raise HTTPException(409, 'A confirmed eaten plate is part of your history and cannot be removed.')
            cur = c.execute("DELETE FROM daily_meals WHERE id=? AND status='pending'", (item_id,))
            # A manual removal means the user wants this date left open; persist
            # that choice so the automatic scheduler does not immediately refill it.
            c.execute('INSERT OR IGNORE INTO meal_schedule_skips(plan_date) VALUES(?)', (meal['plan_date'],))
            # Removing a pending plate is a schedule cancellation, not an eaten
            # plate: keep kitchen stock unchanged and preserve confirmed history.
            if meal['batch_id'] is not None:
                batch_id = int(meal['batch_id'])
                c.execute("""UPDATE meal_batches
                             SET plates_scheduled=MAX(0,plates_scheduled-1),
                                 last_scheduled_date=(SELECT MAX(plan_date) FROM daily_meals WHERE batch_id=?)
                             WHERE id=?""", (batch_id, batch_id))
            recipe = c.execute('SELECT eating_interval_days,next_routine_date FROM recipes WHERE id=?', (int(meal['recipe_id']),)).fetchone()
            if recipe:
                min_next = (date.fromisoformat(meal['plan_date']) + timedelta(days=max(1,int(recipe['eating_interval_days'] or 1)))).isoformat()
                current_next = recipe['next_routine_date'] or min_next
                if current_next <= meal['plan_date']:
                    c.execute('UPDATE recipes SET next_routine_date=? WHERE id=?', (min_next, int(meal['recipe_id'])))
        else:
            if resource == 'bills':
                c.execute('DELETE FROM finance_transactions WHERE related_bill_id=?', (item_id,))
            cur=c.execute(f'DELETE FROM {table} WHERE id=?',(item_id,))
        if cur.rowcount == 0: raise HTTPException(404,'Record not found')
        if resource == 'weights':
            _undo_activity_routine_completion(c, 'weight', activity_day)
        elif resource == 'treadmill':
            remaining = c.execute('SELECT COUNT(*) FROM treadmill WHERE date=?', (activity_day,)).fetchone()[0]
            if not remaining:
                _undo_activity_routine_completion(c, 'treadmill', activity_day)
        reminder_kinds={'tasks':['task','task-time'],'bills':['bill','bill-3day','bill-4h'],'routines':['routine-time','routine-late']}
        for kind in reminder_kinds.get(resource,[]):
            c.execute('DELETE FROM notification_log WHERE kind=? AND item_id=?',(kind,item_id))
    if refresh_meal_schedule:
        maintain_meal_schedule()
    result = {'deleted':True,'id':item_id}
    if refresh_meal_schedule:
        result['stock_changed'] = False
    return result

# Legacy exercises table is retained to protect existing records; no UI currently uses it.

async def _complete_routine_record(routine_id: int, source: str = 'manual') -> dict[str, Any]:
    # Complete a routine from the dashboard or a signed iPhone Shortcuts NFC request.
    if source not in ('manual', 'mikasa', 'nfc', 'home_assistant'):
        source = 'manual'
    routine = one('SELECT * FROM routines WHERE id=?', (routine_id,))
    if not routine:
        raise HTTPException(404, 'Routine not found')
    today = date.today()
    day_key = today.isoformat()
    existing_log = one('SELECT id,source FROM routine_logs WHERE routine_id=? AND completed_at=?',
                       (routine_id, day_key))
    if existing_log:
        updated = one('SELECT * FROM routines WHERE id=?', (routine_id,)) or dict(routine)
        updated['already_completed_today'] = True
        return updated
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        # A same-day completion from another client must not be overwritten.
        c.execute('''INSERT OR IGNORE INTO routine_logs(routine_id,completed_at,source)
                     VALUES(?,?,?)''', (routine_id, day_key, source))
        inserted = c.execute('SELECT changes()').fetchone()[0] > 0
        if not inserted:
            updated = dict(c.execute('SELECT * FROM routines WHERE id=?', (routine_id,)).fetchone())
            updated['already_completed_today'] = True
            return updated
        latest = c.execute('SELECT MAX(completed_at) FROM routine_logs WHERE routine_id=?', (routine_id,)).fetchone()[0] or day_key
        latest_date = date.fromisoformat(latest)
        next_due = routine_next_due_after_completion(dict(routine), latest_date, routine.get('next_due'))
        c.execute('UPDATE routines SET last_done=?,next_due=? WHERE id=?', (latest, next_due, routine_id))
    updated = one('SELECT * FROM routines WHERE id=?', (routine_id,))
    ha_result = None
    if str(routine.get('ha_action_timing') or 'due') in ('completed', 'both') and str(routine.get('ha_action_type') or 'none') != 'none':
        already_ran_due = str(routine.get('ha_action_timing') or 'due') == 'both' and bool(one(
            "SELECT action_key FROM routine_ha_action_log WHERE routine_id=? AND timing='due' AND run_date=? AND status IN ('pending','success') LIMIT 1",
            (routine_id, day_key),
        ))
        if already_ran_due:
            ha_result = {'executed': False, 'skipped': True,
                         'reason': 'Home Assistant already ran for this scheduled occurrence.'}
        else:
            ha_result = await _execute_routine_ha_action(routine_id, 'completed', day_key)
    _record_mikasa_progress_event('routine', f'routine:{routine_id}:{day_key}', str(routine['name']),
                                  {'date': day_key, 'source': source, 'home_assistant_action': ha_result}, day_key)
    if updated is not None and ha_result is not None:
        updated['home_assistant_action'] = ha_result
    updated['completion_source'] = source
    return updated


@app.post('/api/routines/{routine_id}/complete')
async def complete_routine(routine_id: int):
    return await _complete_routine_record(routine_id, 'manual')


@app.post('/api/routines/{routine_id}/tomorrow')
def move_routine_to_tomorrow(routine_id: int):
    """Move the next due date to tomorrow without creating or changing a completion log."""
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        routine = c.execute('SELECT id,name,next_due FROM routines WHERE id=?', (routine_id,)).fetchone()
        if not routine:
            raise HTTPException(404, 'Routine not found.')
        c.execute('UPDATE routines SET next_due=? WHERE id=?', (tomorrow, routine_id))
    return {'id': routine_id, 'name': str(routine['name']), 'next_due': tomorrow, 'scheduled_for': 'tomorrow'}


@app.post('/api/routines/{routine_id}/skip')
def skip_routine_this_time(routine_id: int):
    """Skip this occurrence without marking it done or writing a routine log.

    Advance from the scheduled occurrence by the routine interval. For overdue
    routines, keep advancing by whole intervals until the next occurrence is
    after today, so a skipped overdue item does not remain overdue in Planner.
    """
    today = date.today()
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        routine = c.execute('SELECT * FROM routines WHERE id=?', (routine_id,)).fetchone()
        if not routine:
            raise HTTPException(404, 'Routine not found.')
        try:
            scheduled = date.fromisoformat(str(routine['next_due'])) if routine['next_due'] else today
        except (TypeError, ValueError):
            scheduled = today
        interval = max(1, int(routine['interval_days'] or 1))
        next_due = scheduled + timedelta(days=interval)
        while next_due <= today:
            next_due += timedelta(days=interval)
        c.execute('UPDATE routines SET next_due=? WHERE id=?', (next_due.isoformat(), routine_id))
    return {'id': routine_id, 'name': str(routine['name']), 'next_due': next_due.isoformat(), 'skipped': True, 'completed': False}


@app.patch('/api/routines/{routine_id}/last-record')
def edit_routine_last_record(routine_id: int, payload: Payload):
    r=one('SELECT * FROM routines WHERE id=?',(routine_id,))
    if not r: raise HTTPException(404,'Routine not found')
    raw=payload.data.get('completed_at')
    try:
        completed=date.fromisoformat(str(raw)).isoformat()
    except (TypeError,ValueError):
        raise HTTPException(400,'Enter a valid completion date (YYYY-MM-DD).')
    interval=max(1,int(r['interval_days'] or 1))
    with connect() as c:
        latest=c.execute('SELECT id FROM routine_logs WHERE routine_id=? ORDER BY completed_at DESC,id DESC LIMIT 1',(routine_id,)).fetchone()
        if latest and c.execute('SELECT 1 FROM routine_logs WHERE routine_id=? AND completed_at=? AND id!=?',
                                 (routine_id, completed, latest['id'])).fetchone():
            raise HTTPException(409, 'This routine already has a completion record for that date.')
        if latest:
            c.execute("UPDATE routine_logs SET completed_at=?,source='manual' WHERE id=?",(completed,latest['id']))
        else:
            c.execute("INSERT INTO routine_logs(routine_id,completed_at,source) VALUES(?,?,'manual')",(routine_id,completed))
        latest_after=c.execute('SELECT MAX(completed_at) AS completed_at FROM routine_logs WHERE routine_id=?',(routine_id,)).fetchone()['completed_at']
        latest_after=latest_after or completed
        next_due=routine_next_due_after_completion(dict(r), date.fromisoformat(latest_after), r.get('next_due'))
        c.execute('UPDATE routines SET last_done=?,next_due=? WHERE id=?',(latest_after,next_due,routine_id))
    return one('SELECT * FROM routines WHERE id=?',(routine_id,))


def next_recurrence_date(due: date, recurrence: str, anchor_day: int | None = None) -> date | None:
    anchor = max(1, min(31, int(anchor_day or due.day)))
    if recurrence == 'monthly':
        year = due.year + (1 if due.month == 12 else 0)
        month = 1 if due.month == 12 else due.month + 1
        # Clamp to the last day of the target month (Jan 31 -> Feb 28/29).
        import calendar
        return date(year, month, min(anchor, calendar.monthrange(year, month)[1]))
    if recurrence == 'quarterly':
        month_index = due.month - 1 + 3
        year = due.year + month_index // 12
        month = month_index % 12 + 1
        import calendar
        return date(year, month, min(anchor, calendar.monthrange(year, month)[1]))
    if recurrence == 'yearly':
        year = due.year + 1
        import calendar
        return date(year, due.month, min(anchor, calendar.monthrange(year, due.month)[1]))
    return None


def active_bill_occurrences() -> list[dict]:
    '''Return one actionable unpaid occurrence per logical bill series.

    If legacy/manual data contains multiple unpaid rows in one series, the
    earliest due occurrence is the one shown and reminded first. The others
    remain stored and are visible in the bill's review/history details.
    '''
    by_series: dict[int, dict] = {}
    for bill in rows("SELECT * FROM bills WHERE status!='paid'"):
        series_id = int(bill.get('series_id') or bill['id'])
        previous = by_series.get(series_id)
        if previous is None or (bill['due_date'], int(bill['id'])) < (previous['due_date'], int(previous['id'])):
            by_series[series_id] = bill
    return sorted(by_series.values(), key=lambda bill: (bill['due_date'], int(bill['id'])))


def mark_bill_paid(bill_id: int) -> dict:
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        bill_row = c.execute('SELECT * FROM bills WHERE id=?', (bill_id,)).fetchone()
        if not bill_row:
            raise HTTPException(404, 'Bill not found')
        bill = dict(bill_row)
        if bill.get('status') == 'paid':
            return bill
        now = datetime.now().isoformat(timespec='minutes')
        due_date = date.fromisoformat(bill['due_date'])
        anchor_day = int(bill.get('recurrence_day') or due_date.day)
        recurrence = bill.get('recurrence') or 'none'
        series_id = int(bill.get('series_id') or bill_id)
        next_due = next_recurrence_date(due_date, recurrence, anchor_day)
        # If payment is late, roll to the first cycle strictly after today.
        while next_due and next_due <= date.today():
            next_due = next_recurrence_date(next_due, recurrence, anchor_day)
        c.execute("UPDATE bills SET status='paid',paid_at=?,series_id=? WHERE id=? AND status!='paid'",
                  (now, series_id, bill_id))
        amount_paid = float(bill.get('amount_mad') or 0)
        if amount_paid > 0 and int(bill.get('show_in_finance', 1) or 0):
            account = c.execute('SELECT id FROM finance_accounts WHERE archived=0 ORDER BY id LIMIT 1').fetchone()
            if account:
                c.execute('''INSERT OR IGNORE INTO finance_transactions(account_id,transaction_type,amount_mad,category,description,transaction_date,notes,related_bill_id)
                             VALUES(?,'expense',?,'Bills',?,?,?,?)''',
                          (int(account['id']), amount_paid, str(bill['name'])[:160], now[:10], 'Created automatically when bill was marked paid.', bill_id))
        if next_due:
            # Never create a second open installment for the same logical bill.
            existing_open = c.execute(
                "SELECT id FROM bills WHERE series_id=? AND status!='paid' ORDER BY due_date,id LIMIT 1",
                (series_id,),
            ).fetchone()
            if not existing_open:
                c.execute("INSERT INTO bills (name,amount_mad,due_date,recurrence,reminder_days,status,notes,recurrence_day,series_id,show_in_finance) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (bill['name'], bill['amount_mad'], next_due.isoformat(), recurrence,
                     bill['reminder_days'], 'unpaid', bill['notes'], anchor_day, series_id, int(bill.get('show_in_finance', 1) or 0)))
    return one('SELECT * FROM bills WHERE id=?', (bill_id,))

@app.post('/api/bills/{bill_id}/pay')
def pay_bill(bill_id:int):
    return mark_bill_paid(bill_id)

def count_expiring_documents(today: date | None = None) -> int:
    today = today or date.today()
    count = 0
    for document in rows('SELECT expiry_date,reminder_days FROM documents'):
        try:
            expiry = date.fromisoformat(document['expiry_date'])
            lead = max(0, int(document.get('reminder_days') if document.get('reminder_days') is not None else 30))
            if expiry <= today + timedelta(days=lead): count += 1
        except (TypeError, ValueError):
            continue
    return count

def build_today_agenda(day: date | None = None) -> dict[str, Any]:
    """Build the single source-of-truth agenda shared by the app, Telegram and Home Assistant.

    Open items that are overdue remain visible until they are completed or paid;
    date-specific records (events, meals and activity logs) appear only on their
    actual date. This prevents each client from inventing its own definition of
    what belongs in today's view.
    """
    day = day or date.today()
    day_key = day.isoformat()
    items: list[dict[str, Any]] = []

    def add(kind: str, item_id: int | None, title: str, detail: str,
            status: str, *, item_date: str | None = None, item_time: str | None = None) -> None:
        items.append({
            'type': kind, 'id': item_id, 'title': str(title or ''),
            'detail': str(detail or ''), 'status': status,
            'date': item_date or day_key, 'time': item_time,
        })

    def parse_agenda_date(value: Any) -> date | None:
        try:
            return date.fromisoformat(str(value or ''))
        except (TypeError, ValueError):
            return None

    # Events scheduled for this date.
    for event in rows('SELECT id,title,start_at,category FROM events WHERE substr(start_at,1,10)=? ORDER BY start_at,id', (day_key,)):
        start_at = str(event.get('start_at') or '')
        event_time = start_at[11:16] if len(start_at) >= 16 and start_at[10:11] == 'T' else None
        category = f" · {event['category']}" if event.get('category') else ''
        add('event', int(event['id']), event['title'], f'Event{category}', 'scheduled', item_time=event_time)

    # Open tasks due today or earlier stay in view until marked complete.
    for task in rows("SELECT id,title,due_date,due_time,priority FROM tasks WHERE status!='done' AND due_date IS NOT NULL AND due_date<=? ORDER BY due_date,due_time,id", (day_key,)):
        due = parse_agenda_date(task.get('due_date'))
        if due is None:
            continue
        late_days = (day - due).days
        state = 'overdue' if late_days > 0 else 'due'
        timing = f'Overdue {late_days}d' if late_days else 'Due today'
        priority = str(task.get('priority') or 'normal').title()
        add('task', int(task['id']), task['title'], f'{timing} · {priority} priority', state,
            item_date=task['due_date'], item_time=task.get('due_time'))

    # Routines include any still-open due date, even when it predates today.
    for routine in rows('''SELECT id,name,next_due,routine_time,interval_days
                           FROM routines
                           WHERE next_due IS NOT NULL AND next_due<=?
                             AND NOT (lower(name) LIKE '%treadmill%' AND EXISTS (
                                 SELECT 1 FROM treadmill t WHERE t.date=?
                             ))
                             AND NOT ((lower(name) LIKE '%weight%' OR lower(name) LIKE '%weigh%') AND EXISTS (
                                 SELECT 1 FROM weights w WHERE w.date=?
                             ))
                           ORDER BY next_due,COALESCE(routine_time,'23:59'),name,id''', (day_key, day_key, day_key)):
        due = parse_agenda_date(routine.get('next_due'))
        if due is None:
            continue
        late_days = (day - due).days
        state = 'overdue' if late_days > 0 else 'due'
        timing = f'Overdue {late_days}d' if late_days else 'Due today'
        interval = max(1, int(routine.get('interval_days') or 1))
        add('routine', int(routine['id']), routine['name'],
            f'Routine · {timing} · every {interval}d', state,
            item_date=routine['next_due'], item_time=routine.get('routine_time'))

    # Bills enter the agenda when their 3-day Telegram reminder becomes due.
    # Keep one active occurrence per logical series, matching the Bills page.
    for bill in active_bill_occurrences():
        try:
            due = date.fromisoformat(str(bill.get('due_date') or ''))
        except (TypeError, ValueError):
            continue
        days_left = (due - day).days
        if days_left > 3:
            continue
        amount = float(bill.get('amount_mad') or 0)
        if days_left < 0:
            state, timing = 'overdue', f'Overdue {abs(days_left)}d'
        elif days_left == 0:
            state, timing = 'due', 'Due today'
        else:
            state, timing = 'upcoming', f'Due in {days_left}d'
        add('bill', int(bill['id']), bill['name'], f'Bill · {timing}', state,
            item_date=bill['due_date'])

    # Documents appear as soon as their configured reminder window begins.
    # Expired documents remain visible until their expiry date is corrected.
    for document in rows('SELECT id,name,expiry_date,reminder_days FROM documents ORDER BY expiry_date,id'):
        try:
            expiry = date.fromisoformat(str(document.get('expiry_date') or ''))
            lead = max(0, int(document.get('reminder_days') if document.get('reminder_days') is not None else 30))
        except (TypeError, ValueError):
            continue
        days_left = (expiry - day).days
        if days_left > lead:
            continue
        if days_left < 0:
            state, timing = 'overdue', f'Expired {abs(days_left)}d ago'
        elif days_left == 0:
            state, timing = 'due', 'Expires today'
        else:
            state, timing = 'upcoming', f'Expires in {days_left}d'
        add('document', int(document['id']), document['name'], timing, state,
            item_date=document['expiry_date'])

    # Today's meal is pending until confirmed, then remains as completed history.
    meal = one('''SELECT dm.id,dm.plan_date,dm.status,r.name AS recipe_name,r.calories_kcal
                  FROM daily_meals dm JOIN recipes r ON r.id=dm.recipe_id
                  WHERE dm.plan_date=?''', (day_key,))
    if meal:
        eaten = meal.get('status') == 'eaten'
        kcal = f" · {float(meal['calories_kcal']):g} kcal" if meal.get('calories_kcal') is not None else ''
        add('meal', int(meal['id']), meal['recipe_name'],
            ('Meal · confirmed' if eaten else 'Meal · waiting for your check-in') + kcal,
            'completed' if eaten else 'pending')

    # An open cook reminder remains visible while the home-meal batch is empty.
    for cook in rows('''SELECT mcr.id,mcr.due_date,r.name AS recipe_name
                        FROM meal_cook_reminders mcr JOIN recipes r ON r.id=mcr.recipe_id
                        WHERE mcr.status='open' AND mcr.due_date<=? AND r.meal_source='home' AND r.remind_when_empty=1 AND COALESCE(r.plates_ready,0)=0
                        ORDER BY mcr.due_date,r.name''', (day_key,)):
        due = parse_agenda_date(cook.get('due_date'))
        if due is None:
            continue
        late_days = (day - due).days
        state = 'overdue' if late_days > 0 else 'due'
        timing = f'Overdue {late_days}d' if late_days else 'Due today'
        add('cook', int(cook['id']), f"Prepare {cook['recipe_name']}",
            f'Home meal stock · {timing}', state, item_date=cook['due_date'])

    # A planned workout and its matching logged session are one agenda item,
    # not two separate obligations. Unmatched sessions remain visible as logs.
    weekday = WEEKDAY_NAMES[day.weekday()]
    planned_workouts = rows('SELECT id,name,notes FROM workout_plan WHERE weekday=? ORDER BY id', (weekday,))
    logged_workouts = rows('SELECT id,name,duration_min FROM workouts WHERE date=? ORDER BY id', (day_key,))
    consumed_workout_ids: set[int] = set()
    def workout_key(value: Any) -> str:
        return re.sub(r'\s+', ' ', str(value or '')).strip().casefold()
    for planned in planned_workouts:
        match = next((workout for workout in logged_workouts
                      if workout_key(workout.get('name')) == workout_key(planned.get('name'))
                      and int(workout['id']) not in consumed_workout_ids), None)
        if match:
            consumed_workout_ids.add(int(match['id']))
            duration = f" · {int(match.get('duration_min') or 0)} min" if int(match.get('duration_min') or 0) > 0 else ''
            add('workout', int(match['id']), planned['name'], f'Planned · completed{duration}', 'completed')
        else:
            detail = 'Workout plan' + (f" · {planned['notes']}" if planned.get('notes') else '')
            add('workout-plan', int(planned['id']), planned['name'], detail, 'scheduled')

    # Tasks completed today are kept in the daily recap. Old records with no
    # completion timestamp remain unchanged rather than being assigned a guess.
    for task in rows('''SELECT id,title,due_date,completed_at FROM tasks
                       WHERE status='done' AND substr(completed_at,1,10)=?
                       ORDER BY completed_at,id''', (day_key,)):
        detail = 'Task completed'
        if task.get('due_date'):
            detail += f" · Due {task['due_date']}"
        completed_time = str(task.get('completed_at') or '')
        time_label = completed_time[11:16] if len(completed_time) >= 16 else None
        add('task-done', int(task['id']), task['title'], detail, 'completed', item_time=time_label)

    # Completions and fitness entries are visible as done, not mixed with open actions.
    for log in rows('''SELECT rl.id,r.name,rl.source FROM routine_logs rl
                       JOIN routines r ON r.id=rl.routine_id WHERE rl.completed_at=?
                         AND NOT (lower(r.name) LIKE '%treadmill%' AND EXISTS (SELECT 1 FROM treadmill t WHERE t.date=rl.completed_at))
                         AND NOT ((lower(r.name) LIKE '%weight%' OR lower(r.name) LIKE '%weigh%')
                                  AND EXISTS (SELECT 1 FROM weights w WHERE w.date=rl.completed_at))
                       ORDER BY r.name,rl.id''', (day_key,)):
        source = str(log.get('source') or 'manual').strip().lower()
        source_label = {
            'manual': 'You', 'mikasa': 'Mikasa', 'nfc': 'iPhone NFC',
            'home_assistant': 'Home Assistant', 'weight': 'Fitness log',
            'treadmill': 'Fitness log',
        }.get(source, source.replace('_', ' ').title() or 'You')
        add('routine-done', int(log['id']), log['name'], f'Routine completed by {source_label}', 'completed')

    for workout in logged_workouts:
        if int(workout['id']) in consumed_workout_ids:
            continue
        duration = f" · {int(workout.get('duration_min') or 0)} min" if int(workout.get('duration_min') or 0) > 0 else ''
        add('workout', int(workout['id']), workout['name'], f'Gym logged{duration}', 'completed')

    treadmill = one('''SELECT COUNT(*) AS sessions,COALESCE(SUM(duration_min),0) AS minutes
                       FROM treadmill WHERE date=?''', (day_key,)) or {}
    if int(treadmill.get('sessions') or 0):
        minutes = round(float(treadmill.get('minutes') or 0))
        sessions = int(treadmill['sessions'])
        add('treadmill', None, f'Treadmill · {minutes} min',
            f'{sessions} session' + ('' if sessions == 1 else 's') + ' logged', 'completed')

    weight = one('SELECT id,kg FROM weights WHERE date=? ORDER BY id DESC LIMIT 1', (day_key,))
    if weight:
        add('weight', int(weight['id']), f"Weight · {float(weight['kg']):g} kg",
            'Weigh-in logged', 'completed')

    status_order = {'overdue': 0, 'due': 1, 'pending': 2, 'scheduled': 3, 'upcoming': 4, 'completed': 5}
    items.sort(key=lambda x: (status_order.get(x['status'], 6), x.get('time') or '99:99', x['title'].casefold(), int(x.get('id') or 0)))
    open_count = sum(1 for entry in items if entry['status'] in ('overdue', 'due', 'pending'))
    scheduled_count = sum(1 for entry in items if entry['status'] in ('scheduled', 'upcoming'))
    completed_count = sum(1 for entry in items if entry['status'] == 'completed')
    return {
        'date': day_key, 'count': len(items), 'open_count': open_count,
        'scheduled_count': scheduled_count, 'completed_count': completed_count,
        'items': items,
    }


@app.get('/api/agenda/today')
def today_agenda_endpoint():
    return build_today_agenda()


@app.get('/api/planner/calendar-entries')
def planner_calendar_entries(start_date: str, end_date: str):
    # Read-only and range-limited: Planner loads only the currently visible month.
    start = validate_date_field(start_date, 'Calendar start date')
    end = validate_date_field(end_date, 'Calendar end date')
    if start > end:
        raise HTTPException(400, 'Calendar start date must be on or before its end date.')
    if (date.fromisoformat(end) - date.fromisoformat(start)).days > 62:
        raise HTTPException(400, 'Calendar range cannot exceed 63 days.')

    with connect() as c:
        routine_rows = c.execute('''
            SELECT rl.id,rl.routine_id,rl.completed_at,r.name,COALESCE(rl.source,'manual') AS source
            FROM routine_logs rl JOIN routines r ON r.id=rl.routine_id
            WHERE substr(rl.completed_at,1,10) BETWEEN ? AND ?
              AND COALESCE(rl.source,'manual') NOT IN ('weight','treadmill')
            ORDER BY rl.completed_at,rl.id
        ''', (start, end)).fetchall()
        finance_rows = c.execute('''
            SELECT t.id,t.transaction_date,t.transaction_time,t.transaction_type,t.amount_mad,t.category,
                   t.description,a.name AS account_name
            FROM finance_transactions t
            JOIN finance_accounts a ON a.id=t.account_id
            WHERE t.transaction_date BETWEEN ? AND ?
              AND t.transaction_type IN ('income','expense')
            ORDER BY t.transaction_date,t.id
        ''', (start, end)).fetchall()

    actor_labels = {
        'manual': 'You', 'mikasa': 'Mikasa', 'nfc': 'iPhone NFC',
        'home_assistant': 'Home Assistant',
    }
    routines = []
    for row in routine_rows:
        item = dict(row)
        source = str(item.get('source') or 'manual').strip().lower()
        item['actor'] = actor_labels.get(source, source.replace('_', ' ').title() or 'You')
        item['date'] = str(item.get('completed_at') or '')[:10]
        routines.append(item)
    finance = []
    for row in finance_rows:
        item = dict(row)
        item['amount_mad'] = round(float(item.get('amount_mad') or 0), 2)
        finance.append(item)
    return {'start_date': start, 'end_date': end, 'routine_completions': routines,
            'financial_transactions': finance}


def build_weight_progress() -> dict[str, Any]:
    """Build a consistent weigh-in comparison from the saved daily records.

    Older databases may contain multiple entries for a date from pre-validation
    versions. Match the UI's historical behavior by keeping the latest ID for
    each day, then compare the latest day with the preceding recorded day.
    """
    history = rows('SELECT id,date,kg FROM weights ORDER BY date ASC,id ASC')
    by_day: dict[str, dict[str, Any]] = {}
    for entry in history:
        day = str(entry.get('date') or '')
        try:
            date.fromisoformat(day)
            kg = float(entry.get('kg'))
            if not math.isfinite(kg):
                continue
        except (TypeError, ValueError):
            continue
        by_day[day] = {'id': int(entry['id']), 'date': day, 'kg': round(kg, 2)}

    daily = sorted(by_day.values(), key=lambda item: item['date'])
    if not daily:
        return {
            'count': 0, 'latest': None, 'previous': None, 'change_kg': None,
            'direction': 'unknown', 'days_between': None, 'first': None,
            'all_time_change_kg': None,
        }

    latest = daily[-1]
    previous = daily[-2] if len(daily) > 1 else None
    change = round(float(latest['kg']) - float(previous['kg']), 2) if previous else None
    direction = 'unknown'
    days_between = None
    if previous:
        days_between = (date.fromisoformat(latest['date']) - date.fromisoformat(previous['date'])).days
        direction = 'increased' if change > 0.01 else 'decreased' if change < -0.01 else 'stable'

    first = daily[0]
    all_time_change = round(float(latest['kg']) - float(first['kg']), 2) if len(daily) > 1 else None
    return {
        'count': len(daily),
        'latest': latest,
        'previous': previous,
        'change_kg': change,
        'direction': direction,
        'days_between': days_between,
        'first': first,
        'all_time_change_kg': all_time_change,
    }


@app.get('/api/fitness/weight-progress')
def weight_progress_endpoint():
    return build_weight_progress()


def summary():
    today_date = date.today()
    today = today_date.isoformat()
    agenda = build_today_agenda(today_date)
    open_bills = active_bill_occurrences()
    future_bills = sorted((b for b in open_bills if b['due_date'] >= today), key=lambda b: (b['due_date'], int(b['id'])))
    overdue_bills = sorted((b for b in open_bills if b['due_date'] < today), key=lambda b: (b['due_date'], int(b['id'])), reverse=True)
    next_bill_row = (future_bills or overdue_bills)
    next_bill = ({'name': next_bill_row[0]['name'], 'due_date': next_bill_row[0]['due_date'],
                  'amount_mad': next_bill_row[0]['amount_mad']} if next_bill_row else None)
    days_to_next_bill = (date.fromisoformat(next_bill['due_date']) - today_date).days if next_bill else None
    return {
      'today': today,
      'outside_meal_week_status': _outside_meal_week_status(today_date),
      'today_agenda': agenda,
      'today_agenda_count': agenda['count'],
      'today_open_items': agenda['open_count'],
      'events_today':len(rows('SELECT id FROM events WHERE substr(start_at,1,10)=?',(today,))),
      'routines_due_today':one('SELECT COUNT(*) n FROM routines WHERE next_due<=?',(today,))['n'],
      'open_tasks':one("SELECT COUNT(*) n FROM tasks WHERE status!='done'")['n'],
      'latest_weight':one('SELECT kg,date FROM weights ORDER BY date DESC,id DESC LIMIT 1'),
      'weight_progress':build_weight_progress(),
      'unpaid_bills':len(open_bills),
      'unpaid_total_mad':sum(float(b.get('amount_mad') or 0) for b in open_bills),
      'upcoming_bill':({**next_bill, 'days_left': days_to_next_bill} if next_bill else None),
      'expiring_documents':count_expiring_documents(today_date),
      'next_routine':one('SELECT * FROM routines ORDER BY next_due LIMIT 1'),
      'recent_treadmill':one('SELECT * FROM treadmill ORDER BY date DESC,id DESC LIMIT 1'),
      'today_meal':one('''SELECT dm.id,dm.plan_date,dm.status,r.name AS recipe_name,r.calories_kcal
                         FROM daily_meals dm JOIN recipes r ON r.id=dm.recipe_id WHERE dm.plan_date=? LIMIT 1''',(today,)),
      'next_meal':one('''SELECT dm.id,dm.plan_date,dm.status,r.name AS recipe_name,r.calories_kcal
                        FROM daily_meals dm JOIN recipes r ON r.id=dm.recipe_id
                        WHERE dm.status='pending' AND dm.plan_date>=? ORDER BY dm.plan_date LIMIT 1''',(today,))
    }

# -----------------------------------------------------------------------------
# Personal finance and safe Home Assistant routine actions (1.5.39)
# -----------------------------------------------------------------------------
FINANCE_CATEGORIES = {
    'income': ['Salary', 'Business', 'Freelance', 'Gift', 'Refund', 'Interest', 'Other income'],
    # Concise user-facing expense categories. Historical labels remain readable.
    'expense': ['Cafés / Restaurants', 'Groceries', 'Clothes', 'Housing', 'Personal care',
                'Bills', 'Motorcycle and car', 'Shopping', 'Other'],
}

# Preserve historical categories when an existing transaction or schedule is edited.
LEGACY_EXPENSE_CATEGORIES = {
    'Food & groceries', 'Restaurants', 'Transport', 'Utilities', 'Internet & phone',
    'Health', 'Entertainment', 'Subscriptions', 'Education', 'Motorcycle & vehicle', 'Travel',
}


def _finance_month(value: str | None) -> str:
    raw = str(value or date.today().strftime('%Y-%m')).strip()
    if not re.fullmatch(r'\d{4}-\d{2}', raw):
        raise HTTPException(400, 'Month must use YYYY-MM format.')
    try:
        datetime.strptime(raw, '%Y-%m')
    except ValueError:
        raise HTTPException(400, 'Enter a valid month.')
    return raw


def _finance_amount(value: Any, label: str = 'Amount') -> float:
    try:
        amount = float(value)
        if not math.isfinite(amount) or amount <= 0 or amount > 1_000_000_000:
            raise ValueError()
        return round(amount, 2)
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(400, f'{label} must be greater than zero and no more than 1,000,000,000 MAD.')


def _finance_account_balance(c: sqlite3.Connection, account_id: int) -> float:
    account = c.execute('SELECT opening_balance FROM finance_accounts WHERE id=?', (account_id,)).fetchone()
    if not account:
        raise HTTPException(404, 'Financial account not found.')
    opening = float(account['opening_balance'] or 0)
    totals = c.execute('''SELECT
        COALESCE(SUM(CASE WHEN transaction_type='income' AND account_id=? THEN amount_mad
                          WHEN transaction_type='expense' AND account_id=? THEN -amount_mad
                          WHEN transaction_type='transfer' AND account_id=? THEN -amount_mad
                          WHEN transaction_type='transfer' AND to_account_id=? THEN amount_mad
                          ELSE 0 END),0) AS balance
        FROM finance_transactions WHERE account_id=? OR to_account_id=?''',
        (account_id, account_id, account_id, account_id, account_id, account_id)).fetchone()
    return round(opening + float(totals['balance'] or 0), 2)


def _finance_transaction_dict(row: sqlite3.Row | dict) -> dict:
    result = dict(row)
    result['amount_mad'] = round(float(result.get('amount_mad') or 0), 2)
    return result


@app.post('/api/finance/accounts/{account_id}/archive')
def archive_finance_account(account_id: int):
    with connect() as c:
        account = c.execute('SELECT id FROM finance_accounts WHERE id=? AND archived=0', (account_id,)).fetchone()
        if not account:
            raise HTTPException(404, 'Active account not found.')
        if c.execute('SELECT COUNT(*) FROM finance_accounts WHERE archived=0').fetchone()[0] <= 1:
            raise HTTPException(409, 'Keep at least one active financial account.')
        if abs(_finance_account_balance(c, account_id)) >= 0.005:
            raise HTTPException(409, 'This account has a remaining balance. Transfer or reconcile it before archiving.')
        if c.execute('SELECT 1 FROM finance_recurring_transactions WHERE is_active=1 AND (account_id=? OR to_account_id=?) LIMIT 1', (account_id, account_id)).fetchone():
            raise HTTPException(409, 'This account is used by an active automatic transaction. Pause or edit that schedule first.')
        c.execute('UPDATE finance_accounts SET archived=1 WHERE id=? AND archived=0', (account_id,))
    return {'archived': True, 'id': account_id}


@app.get('/api/finance/categories')
def finance_categories():
    return FINANCE_CATEGORIES


@app.get('/api/finance/accounts')
def finance_accounts():
    with connect() as c:
        accounts = c.execute('SELECT * FROM finance_accounts WHERE archived=0 ORDER BY id').fetchall()
        result = []
        for account in accounts:
            item = dict(account)
            item['balance_mad'] = _finance_account_balance(c, int(item['id']))
            result.append(item)
    return result


@app.post('/api/finance/accounts')
def create_finance_account(payload: Payload):
    data = payload.data
    name = str(data.get('name') or '').strip()[:80]
    account_type = str(data.get('account_type') or 'cash').strip().lower()
    if not name:
        raise HTTPException(400, 'Account name is required.')
    if account_type not in ('cash', 'bank', 'savings', 'wallet', 'credit', 'other'):
        raise HTTPException(400, 'Choose a valid account type.')
    try:
        opening = float(data.get('opening_balance', 0) or 0)
        if not math.isfinite(opening) or abs(opening) > 1_000_000_000:
            raise ValueError()
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(400, 'Opening balance must be a valid amount.')
    with connect() as c:
        cur = c.execute('INSERT INTO finance_accounts(name,account_type,currency,opening_balance,notes) VALUES(?,?,?,?,?)',
                        (name, account_type, 'MAD', round(opening, 2), str(data.get('notes') or '')[:500]))
        account_id = int(cur.lastrowid)
        item = dict(c.execute('SELECT * FROM finance_accounts WHERE id=?', (account_id,)).fetchone())
        item['balance_mad'] = _finance_account_balance(c, account_id)
    return item


@app.patch('/api/finance/accounts/{account_id}/balance')
def set_finance_account_balance(account_id: int, payload: Payload):
    """Set an account's current balance while keeping its transaction ledger intact.

    This adjusts the opening-balance baseline by the exact amount needed after
    existing income, expense and transfer movements have been accounted for.
    """
    if 'balance_mad' not in payload.data:
        raise HTTPException(400, 'Current balance is required.')
    try:
        target_balance = float(payload.data.get('balance_mad'))
        if not math.isfinite(target_balance) or abs(target_balance) > 1_000_000_000:
            raise ValueError()
        target_balance = round(target_balance, 2)
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(400, 'Current balance must be a valid amount between -1,000,000,000 and 1,000,000,000 MAD.')
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        account = c.execute('SELECT opening_balance FROM finance_accounts WHERE id=? AND archived=0', (account_id,)).fetchone()
        if not account:
            raise HTTPException(404, 'Active financial account not found.')
        opening_balance = float(account['opening_balance'] or 0)
        previous_balance = _finance_account_balance(c, account_id)
        recorded_movements = round(previous_balance - opening_balance, 2)
        new_opening_balance = round(target_balance - recorded_movements, 2)
        c.execute('UPDATE finance_accounts SET opening_balance=? WHERE id=? AND archived=0',
                  (new_opening_balance, account_id))
        result = dict(c.execute('SELECT * FROM finance_accounts WHERE id=?', (account_id,)).fetchone())
        result['balance_mad'] = _finance_account_balance(c, account_id)
    return {
        'account': result,
        'previous_balance_mad': previous_balance,
        'balance_mad': result['balance_mad'],
    }


@app.patch('/api/finance/accounts/{account_id}')
def update_finance_account(account_id: int, payload: Payload):
    data = payload.data
    allowed = {key: data[key] for key in ('name', 'account_type', 'opening_balance', 'notes') if key in data}
    if not allowed:
        raise HTTPException(400, 'No account changes supplied.')
    if 'name' in allowed:
        allowed['name'] = str(allowed['name'] or '').strip()[:80]
        if not allowed['name']:
            raise HTTPException(400, 'Account name is required.')
    if 'account_type' in allowed and str(allowed['account_type']).lower() not in ('cash', 'bank', 'savings', 'wallet', 'credit', 'other'):
        raise HTTPException(400, 'Choose a valid account type.')
    if 'opening_balance' in allowed:
        try:
            amount = float(allowed['opening_balance'])
            if not math.isfinite(amount) or abs(amount) > 1_000_000_000:
                raise ValueError()
            allowed['opening_balance'] = round(amount, 2)
        except (TypeError, ValueError, OverflowError):
            raise HTTPException(400, 'Opening balance must be a valid amount.')
    if 'notes' in allowed:
        allowed['notes'] = str(allowed['notes'] or '')[:500]
    with connect() as c:
        if not c.execute('SELECT 1 FROM finance_accounts WHERE id=? AND archived=0', (account_id,)).fetchone():
            raise HTTPException(404, 'Financial account not found.')
        c.execute('UPDATE finance_accounts SET ' + ','.join(f'{key}=?' for key in allowed) + ' WHERE id=?',
                  (*allowed.values(), account_id))
        result = dict(c.execute('SELECT * FROM finance_accounts WHERE id=?', (account_id,)).fetchone())
        result['balance_mad'] = _finance_account_balance(c, account_id)
    return result


@app.delete('/api/finance/accounts/{account_id}')
def delete_finance_account(account_id: int):
    with connect() as c:
        account = c.execute('SELECT id,name FROM finance_accounts WHERE id=? AND archived=0', (account_id,)).fetchone()
        if not account:
            raise HTTPException(404, 'Financial account not found.')
        if c.execute('SELECT COUNT(*) FROM finance_accounts WHERE archived=0').fetchone()[0] <= 1:
            raise HTTPException(409, 'Keep at least one active account.')
        if c.execute('SELECT 1 FROM finance_transactions WHERE account_id=? OR to_account_id=? LIMIT 1', (account_id, account_id)).fetchone():
            raise HTTPException(409, 'This account has transactions. Archive it or move its transactions before deleting it.')
        if c.execute('SELECT 1 FROM finance_recurring_transactions WHERE account_id=? OR to_account_id=? LIMIT 1', (account_id, account_id)).fetchone():
            raise HTTPException(409, 'This account is used by an automatic transaction. Delete that schedule first.')
        c.execute('UPDATE finance_accounts SET archived=1 WHERE id=?', (account_id,))
    return {'deleted': True, 'id': account_id}


def _validate_finance_transaction(data: dict, existing: dict | None = None) -> dict:
    merged = {**(existing or {}), **data}
    kind = str(merged.get('transaction_type') or '').lower()
    if kind not in ('income', 'expense', 'transfer'):
        raise HTTPException(400, 'Transaction type must be income, expense or transfer.')
    amount = _finance_amount(merged.get('amount_mad'))
    description = str(merged.get('description') or '').strip()[:160]
    if not description:
        if kind == 'transfer':
            description = 'Transfer'
        else:
            raise HTTPException(400, 'Add a transaction description.')
    day = validate_date_field(merged.get('transaction_date'), 'Transaction date')
    if not day:
        raise HTTPException(400, 'Transaction date is required.')
    try:
        account_id = int(merged.get('account_id'))
    except (TypeError, ValueError):
        raise HTTPException(400, 'Select an account.')
    category = str(merged.get('category') or ('Transfer' if kind == 'transfer' else 'Other')).strip()[:80]
    if kind == 'transfer':
        try:
            to_account_id = int(merged.get('to_account_id'))
        except (TypeError, ValueError):
            raise HTTPException(400, 'Select the destination account.')
        if to_account_id == account_id:
            raise HTTPException(400, 'A transfer must use two different accounts.')
    else:
        to_account_id = None
        allowed_categories = FINANCE_CATEGORIES[kind]
        legacy_existing_category = (
            kind == 'expense' and existing is not None
            and category == str(existing.get('category') or '')
            and category in LEGACY_EXPENSE_CATEGORIES
        )
        if category not in allowed_categories and not legacy_existing_category:
            category = 'Other income' if kind == 'income' else 'Other'
    return {'account_id': account_id, 'to_account_id': to_account_id, 'transaction_type': kind,
            'amount_mad': amount, 'category': category, 'description': description,
            'transaction_date': day, 'notes': str(merged.get('notes') or '')[:1000]}




def _finance_recent_duplicate(c: sqlite3.Connection, data: dict[str, Any], exclude_id: int | None = None):
    """Find an exact user-entered duplicate created in the last two minutes.

    This guards rapid double-submits only. Older same-day purchases remain valid;
    the UI can still group exact matching ledger rows without deleting records.
    """
    sql = '''SELECT id,description,amount_mad,transaction_type,transaction_date,created_at
             FROM finance_transactions
             WHERE account_id=? AND COALESCE(to_account_id,0)=COALESCE(?,0)
               AND transaction_type=? AND ROUND(amount_mad,2)=ROUND(?,2)
               AND lower(trim(category))=lower(trim(?))
               AND lower(trim(description))=lower(trim(?))
               AND transaction_date=?
               AND related_bill_id IS NULL AND recurring_template_id IS NULL
               AND created_at>=datetime('now','-2 minutes')
    '''
    params = [data['account_id'], data.get('to_account_id'), data['transaction_type'],
              data['amount_mad'], data['category'], data['description'], data['transaction_date']]
    if exclude_id is not None:
        sql += ' AND id<>?'
        params.append(int(exclude_id))
    sql += ' ORDER BY id DESC LIMIT 1'
    return c.execute(sql, tuple(params)).fetchone()


@app.get('/api/finance/merchant-suggestions')
def finance_merchant_suggestions(transaction_type: str = 'expense', q: str = '', limit: int = Query(16, ge=1, le=40)):
    kind = str(transaction_type or '').lower().strip()
    if kind not in ('income', 'expense'):
        return []
    needle = str(q or '').strip()[:60].casefold()
    like = '%' + needle.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
    return rows('''SELECT description,category,transaction_type,MAX(transaction_date) AS last_used,COUNT(*) AS use_count
                  FROM finance_transactions
                  WHERE transaction_type=? AND related_bill_id IS NULL
                    AND (?='' OR lower(description) LIKE ? ESCAPE '\\')
                  GROUP BY lower(trim(description)),category,transaction_type
                  ORDER BY last_used DESC,use_count DESC,description COLLATE NOCASE
                  LIMIT ?''', (kind, needle, like, limit))

@app.get('/api/finance/transactions')
def finance_transactions(month: str | None = None, start_date: str | None = None, end_date: str | None = None):
    month_key = _finance_month(month) if month else None
    if bool(start_date) != bool(end_date):
        raise HTTPException(400, 'Both start_date and end_date are required for a date range.')
    start = validate_date_field(start_date, 'Start date') if start_date else None
    end = validate_date_field(end_date, 'End date') if end_date else None
    if start and end and start > end:
        raise HTTPException(400, 'Start date must be on or before end date.')
    if month_key and start:
        raise HTTPException(400, 'Choose a month or a date range, not both.')
    sql = '''SELECT t.*,a.name AS account_name,ta.name AS to_account_name
             FROM finance_transactions t JOIN finance_accounts a ON a.id=t.account_id
             LEFT JOIN finance_accounts ta ON ta.id=t.to_account_id'''
    params: tuple = ()
    if start:
        sql += ' WHERE t.transaction_date BETWEEN ? AND ?'
        params = (start, end)
    elif month_key:
        month_start = f'{month_key}-01'
        month_date = datetime.strptime(month_key, '%Y-%m').date()
        month_end = (month_date.replace(day=28) + timedelta(days=4)).replace(day=1).isoformat()
        sql += ' WHERE t.transaction_date>=? AND t.transaction_date<?'
        params = (month_start, month_end)
    sql += ' ORDER BY t.transaction_date DESC,t.id DESC LIMIT 1000'
    return [_finance_transaction_dict(row) for row in rows(sql, params)]


@app.get('/api/finance/transactions/export.csv')
def export_finance_transactions(month: str | None = None, start_date: str | None = None, end_date: str | None = None):
    import csv
    import io
    month_key = _finance_month(month) if month else None
    if bool(start_date) != bool(end_date):
        raise HTTPException(400, 'Both start_date and end_date are required for a date range.')
    start = validate_date_field(start_date, 'Start date') if start_date else None
    end = validate_date_field(end_date, 'End date') if end_date else None
    if start and end and start > end:
        raise HTTPException(400, 'Start date must be on or before end date.')
    if month_key and start:
        raise HTTPException(400, 'Choose a month or a date range, not both.')
    sql = '''SELECT t.transaction_date,t.transaction_type,t.category,t.description,t.amount_mad,
                    a.name AS account_name,ta.name AS to_account_name,t.notes
             FROM finance_transactions t JOIN finance_accounts a ON a.id=t.account_id
             LEFT JOIN finance_accounts ta ON ta.id=t.to_account_id'''
    params: tuple = ()
    if start:
        sql += ' WHERE t.transaction_date BETWEEN ? AND ?'
        params = (start, end)
    elif month_key:
        month_start = f'{month_key}-01'
        month_date = datetime.strptime(month_key, '%Y-%m').date()
        month_end = (month_date.replace(day=28) + timedelta(days=4)).replace(day=1).isoformat()
        sql += ' WHERE t.transaction_date>=? AND t.transaction_date<?'
        params = (month_start, month_end)
    sql += ' ORDER BY t.transaction_date DESC,t.id DESC'
    with connect() as c:
        records = c.execute(sql, params).fetchall()
    output = io.StringIO(newline='')
    writer = csv.writer(output)
    writer.writerow(['Date', 'Type', 'Category', 'Description', 'Amount (MAD)', 'From account', 'To account', 'Notes'])
    def safe_cell(value: Any) -> Any:
        if value is None:
            return ''
        text_value = str(value)
        if text_value.lstrip().startswith(('=', '+', '-', '@', '\t', '\r')):
            return "'" + text_value
        return text_value
    for record in records:
        writer.writerow([safe_cell(record['transaction_date']), safe_cell(record['transaction_type']),
                         safe_cell(record['category']), safe_cell(record['description']),
                         f"{float(record['amount_mad'] or 0):.2f}", safe_cell(record['account_name']),
                         safe_cell(record['to_account_name']), safe_cell(record['notes'])])
    filename = f'xrob-finances-{start or month_key or date.today().strftime("%Y-%m-%d")}.csv'
    return Response(content='\ufeff' + output.getvalue(), media_type='text/csv; charset=utf-8',
                    headers={'Content-Disposition': f'attachment; filename="{filename}"', 'Cache-Control': 'no-store'})


@app.post('/api/finance/transactions')
def create_finance_transaction(payload: Payload):
    allow_duplicate = bool(payload.data.get('allow_duplicate', False))
    data = _validate_finance_transaction(payload.data)
    with connect() as c:
        for account_id in (data['account_id'], data.get('to_account_id')):
            if account_id is not None and not c.execute('SELECT 1 FROM finance_accounts WHERE id=? AND archived=0', (account_id,)).fetchone():
                raise HTTPException(404, 'Selected financial account is unavailable.')
        duplicate = _finance_recent_duplicate(c, data)
        if duplicate and not allow_duplicate:
            raise HTTPException(409, detail={
                'code': 'possible_duplicate',
                'message': f"A matching {data['transaction_type']} for {data['amount_mad']:.2f} DH at {data['description']} was just saved. Save another copy anyway?",
                'existing_id': int(duplicate['id']),
            })
        cur = c.execute('''INSERT INTO finance_transactions(account_id,to_account_id,transaction_type,amount_mad,category,description,transaction_date,notes)
                           VALUES(?,?,?,?,?,?,?,?)''', tuple(data[key] for key in ('account_id','to_account_id','transaction_type','amount_mad','category','description','transaction_date','notes')))
        item = c.execute('''SELECT t.*,a.name AS account_name,ta.name AS to_account_name
                            FROM finance_transactions t JOIN finance_accounts a ON a.id=t.account_id
                            LEFT JOIN finance_accounts ta ON ta.id=t.to_account_id WHERE t.id=?''', (int(cur.lastrowid),)).fetchone()
    return _finance_transaction_dict(item)


@app.patch('/api/finance/transactions/{transaction_id}')
def update_finance_transaction(transaction_id: int, payload: Payload):
    existing = one('SELECT * FROM finance_transactions WHERE id=?', (transaction_id,))
    if not existing:
        raise HTTPException(404, 'Transaction not found.')
    if existing.get('related_bill_id') is not None:
        raise HTTPException(409, 'This expense is linked to a bill. Edit the bill payment record instead.')
    data = _validate_finance_transaction(payload.data, existing)
    with connect() as c:
        for account_id in (data['account_id'], data.get('to_account_id')):
            if account_id is not None and not c.execute('SELECT 1 FROM finance_accounts WHERE id=? AND archived=0', (account_id,)).fetchone():
                raise HTTPException(404, 'Selected financial account is unavailable.')
        c.execute('''UPDATE finance_transactions SET account_id=?,to_account_id=?,transaction_type=?,amount_mad=?,category=?,description=?,transaction_date=?,notes=? WHERE id=?''',
                  tuple(data[key] for key in ('account_id','to_account_id','transaction_type','amount_mad','category','description','transaction_date','notes')) + (transaction_id,))
        item = c.execute('''SELECT t.*,a.name AS account_name,ta.name AS to_account_name
                            FROM finance_transactions t JOIN finance_accounts a ON a.id=t.account_id
                            LEFT JOIN finance_accounts ta ON ta.id=t.to_account_id WHERE t.id=?''', (transaction_id,)).fetchone()
    return _finance_transaction_dict(item)


@app.delete('/api/finance/transactions/{transaction_id}')
def delete_finance_transaction(transaction_id: int):
    with connect() as c:
        cur = c.execute('DELETE FROM finance_transactions WHERE id=? AND related_bill_id IS NULL', (transaction_id,))
    if not cur.rowcount:
        if one('SELECT 1 FROM finance_transactions WHERE id=?', (transaction_id,)):
            raise HTTPException(409, 'This expense is linked to a bill. Delete or edit the bill record instead.')
        raise HTTPException(404, 'Transaction not found.')
    return {'deleted': True, 'id': transaction_id}


@app.get('/api/finance/overview')
def finance_overview(month: str | None = None):
    month_key = _finance_month(month)
    start = f'{month_key}-01'
    month_date = datetime.strptime(month_key, '%Y-%m').date()
    next_month = (month_date.replace(day=28) + timedelta(days=4)).replace(day=1)
    end = next_month.isoformat()
    with connect() as c:
        accounts = []
        for row in c.execute('SELECT * FROM finance_accounts WHERE archived=0 ORDER BY id').fetchall():
            account = dict(row)
            account['balance_mad'] = _finance_account_balance(c, int(account['id']))
            accounts.append(account)
        totals = c.execute('''SELECT
            COALESCE(SUM(CASE WHEN transaction_type='income' THEN amount_mad ELSE 0 END),0) AS income,
            COALESCE(SUM(CASE WHEN transaction_type='expense' THEN amount_mad ELSE 0 END),0) AS expense,
            COALESCE(SUM(CASE WHEN transaction_type='transfer' THEN amount_mad ELSE 0 END),0) AS transfers,
            COUNT(*) AS count
            FROM finance_transactions WHERE transaction_date>=? AND transaction_date<?''', (start, end)).fetchone()
        categories = [dict(r) for r in c.execute('''SELECT category,SUM(amount_mad) AS total,COUNT(*) AS count
            FROM finance_transactions WHERE transaction_type='expense' AND transaction_date>=? AND transaction_date<?
            GROUP BY category ORDER BY total DESC''', (start, end)).fetchall()]
        trend = []
        for offset in range(5, -1, -1):
            month_index = month_date.year * 12 + (month_date.month - 1) - offset
            trend_year, month_zero = divmod(month_index, 12)
            point_month = date(trend_year, month_zero + 1, 1)
            key = point_month.strftime('%Y-%m')
            row = c.execute('''SELECT
                COALESCE(SUM(CASE WHEN transaction_type='income' THEN amount_mad ELSE 0 END),0) AS income,
                COALESCE(SUM(CASE WHEN transaction_type='expense' THEN amount_mad ELSE 0 END),0) AS expense
                FROM finance_transactions WHERE substr(transaction_date,1,7)=?''', (key,)).fetchone()
            trend.append({'month': key, 'income_mad': round(float(row['income'] or 0),2), 'expense_mad': round(float(row['expense'] or 0),2)})
        recent = [dict(r) for r in c.execute('''SELECT t.*,a.name AS account_name,ta.name AS to_account_name
            FROM finance_transactions t JOIN finance_accounts a ON a.id=t.account_id
            LEFT JOIN finance_accounts ta ON ta.id=t.to_account_id
            ORDER BY t.transaction_date DESC,t.id DESC LIMIT 12''').fetchall()]
        unpaid = c.execute("SELECT COUNT(*) AS n,COALESCE(SUM(amount_mad),0) AS total FROM bills WHERE status!='paid' AND COALESCE(show_in_finance,1)=1").fetchone()
        # Daily cash-flow rows are useful for charts without requiring a charting library.
        daily = [dict(r) for r in c.execute('''SELECT transaction_date AS day,
            SUM(CASE WHEN transaction_type='income' THEN amount_mad ELSE 0 END) AS income_mad,
            SUM(CASE WHEN transaction_type='expense' THEN amount_mad ELSE 0 END) AS expense_mad
            FROM finance_transactions WHERE transaction_date>=? AND transaction_date<?
            GROUP BY transaction_date ORDER BY transaction_date''', (start, end)).fetchall()]
    income = round(float(totals['income'] or 0), 2)
    expense = round(float(totals['expense'] or 0), 2)
    return {'month': month_key, 'currency': 'MAD', 'income_mad': income, 'expense_mad': expense,
            'net_mad': round(income-expense,2), 'account_balance_mad': round(sum(a['balance_mad'] for a in accounts),2),
            'accounts': accounts, 'categories': categories, 'trend': trend, 'daily': daily,
            'recent_transactions': recent,
            'unpaid_bills_count': int(unpaid['n'] or 0), 'unpaid_bills_mad': round(float(unpaid['total'] or 0),2),
            'transaction_count': int(totals['count'] or 0), 'category_options': FINANCE_CATEGORIES}



def _finance_percent_change(current: float, previous: float) -> float | None:
    # Return a percentage delta only when the previous period is non-zero.
    if abs(previous) < 0.005:
        return None
    return round(((current - previous) / abs(previous)) * 100, 1)


def _finance_analytics_data(month: str | None = None) -> dict[str, Any]:
    """Build auditable monthly analytics from the saved ledger only.

    Transfers are excluded from income and expense totals; they are reported
    separately so moving money between owned accounts cannot inflate cash flow.
    """
    month_key = _finance_month(month)
    month_date = datetime.strptime(month_key, '%Y-%m').date().replace(day=1)
    next_month = (month_date.replace(day=28) + timedelta(days=4)).replace(day=1)
    previous_month = month_date - timedelta(days=1)
    previous_month = previous_month.replace(day=1)
    start, end = month_date.isoformat(), next_month.isoformat()
    previous_start = previous_month.isoformat()
    previous_end = month_date.isoformat()
    days_in_month = calendar.monthrange(month_date.year, month_date.month)[1]
    today = date.today()
    current_month = month_date.year == today.year and month_date.month == today.month
    future_month = month_date > today.replace(day=1)
    elapsed_days = min(today.day, days_in_month) if current_month else (days_in_month if month_date < today.replace(day=1) else 0)

    with connect() as c:
        totals = c.execute('''SELECT
            COALESCE(SUM(CASE WHEN transaction_type='income' THEN amount_mad ELSE 0 END),0) AS income,
            COALESCE(SUM(CASE WHEN transaction_type='expense' THEN amount_mad ELSE 0 END),0) AS expense,
            COALESCE(SUM(CASE WHEN transaction_type='transfer' THEN amount_mad ELSE 0 END),0) AS transfers,
            COUNT(*) AS count,
            SUM(CASE WHEN transaction_type='income' THEN 1 ELSE 0 END) AS income_count,
            SUM(CASE WHEN transaction_type='expense' THEN 1 ELSE 0 END) AS expense_count
            FROM finance_transactions WHERE transaction_date>=? AND transaction_date<?''', (start, end)).fetchone()
        previous = c.execute('''SELECT
            COALESCE(SUM(CASE WHEN transaction_type='income' THEN amount_mad ELSE 0 END),0) AS income,
            COALESCE(SUM(CASE WHEN transaction_type='expense' THEN amount_mad ELSE 0 END),0) AS expense,
            COALESCE(SUM(CASE WHEN transaction_type='transfer' THEN amount_mad ELSE 0 END),0) AS transfers,
            COUNT(*) AS count
            FROM finance_transactions WHERE transaction_date>=? AND transaction_date<?''', (previous_start, previous_end)).fetchone()
        category_rows = c.execute('''SELECT category, SUM(amount_mad) AS total, COUNT(*) AS count
            FROM finance_transactions WHERE transaction_type='expense' AND transaction_date>=? AND transaction_date<?
            GROUP BY category ORDER BY total DESC, category COLLATE NOCASE LIMIT 12''', (start, end)).fetchall()
        biggest_expense_row = c.execute('''SELECT amount_mad,category,description,transaction_date
            FROM finance_transactions WHERE transaction_type='expense' AND transaction_date>=? AND transaction_date<?
            ORDER BY amount_mad DESC,transaction_date DESC,id DESC LIMIT 1''', (start, end)).fetchone()
        daily_rows = c.execute('''SELECT transaction_date AS day,
            COALESCE(SUM(CASE WHEN transaction_type='income' THEN amount_mad ELSE 0 END),0) AS income,
            COALESCE(SUM(CASE WHEN transaction_type='expense' THEN amount_mad ELSE 0 END),0) AS expense,
            COUNT(*) AS count
            FROM finance_transactions WHERE transaction_date>=? AND transaction_date<?
            GROUP BY transaction_date ORDER BY transaction_date''', (start, end)).fetchall()
        accounts = []
        for row in c.execute('SELECT * FROM finance_accounts WHERE archived=0 ORDER BY id').fetchall():
            account = dict(row)
            account['balance_mad'] = _finance_account_balance(c, int(account['id']))
            accounts.append(account)
        recurring_rows = c.execute('''SELECT transaction_type, amount_mad, recurrence
            FROM finance_recurring_transactions WHERE is_active=1 AND (end_date IS NULL OR end_date>=?)''', (today.isoformat(),)).fetchall()
        trend_rows = []
        for offset in range(5, -1, -1):
            month_index = month_date.year * 12 + month_date.month - 1 - offset
            trend_year, month_zero = divmod(month_index, 12)
            trend_month = date(trend_year, month_zero + 1, 1)
            trend_next = (trend_month.replace(day=28) + timedelta(days=4)).replace(day=1)
            totals_row = c.execute('''SELECT
                COALESCE(SUM(CASE WHEN transaction_type='income' THEN amount_mad ELSE 0 END),0) AS income,
                COALESCE(SUM(CASE WHEN transaction_type='expense' THEN amount_mad ELSE 0 END),0) AS expense
                FROM finance_transactions WHERE transaction_date>=? AND transaction_date<?''',
                (trend_month.isoformat(), trend_next.isoformat())).fetchone()
            trend_rows.append({'month': trend_month.strftime('%Y-%m'),
                               'income_mad': round(float(totals_row['income'] or 0), 2),
                               'expense_mad': round(float(totals_row['expense'] or 0), 2)})

    income = round(float(totals['income'] or 0), 2)
    expense = round(float(totals['expense'] or 0), 2)
    net = round(income - expense, 2)
    previous_income = round(float(previous['income'] or 0), 2)
    previous_expense = round(float(previous['expense'] or 0), 2)
    previous_net = round(previous_income - previous_expense, 2)
    categories = []
    for row in category_rows:
        total = round(float(row['total'] or 0), 2)
        categories.append({'category': str(row['category'] or 'Other'), 'total_mad': total,
                           'transaction_count': int(row['count'] or 0),
                           'share_percent': round((total / expense * 100), 1) if expense > 0 else 0.0})
    recurring_monthly = 0.0
    recurring_breakdown = []
    recurrence_factor = {'weekly': 52 / 12, 'biweekly': 26 / 12, 'monthly': 1.0,
                         'quarterly': 1 / 3, 'yearly': 1 / 12}
    for row in recurring_rows:
        if str(row['transaction_type'] or '').lower() != 'expense':
            continue
        recurrence = str(row['recurrence'] or '').lower()
        factor = recurrence_factor.get(recurrence)
        if factor is None:
            continue
        monthly_amount = round(float(row['amount_mad'] or 0) * factor, 2)
        recurring_monthly += monthly_amount
        recurring_breakdown.append({'recurrence': recurrence, 'monthly_equivalent_mad': monthly_amount})
    total_balance = round(sum(float(account.get('balance_mad') or 0) for account in accounts), 2)
    average_daily_expense = round(expense / elapsed_days, 2) if elapsed_days else 0.0
    average_daily_income = round(income / elapsed_days, 2) if elapsed_days else 0.0
    projected_expense = round(average_daily_expense * days_in_month, 2) if current_month and elapsed_days else None
    expense_transaction_count = int(totals['expense_count'] or 0)
    income_transaction_count = int(totals['income_count'] or 0)
    average_expense_transaction = round(expense / expense_transaction_count, 2) if expense_transaction_count else 0.0
    average_income_transaction = round(income / income_transaction_count, 2) if income_transaction_count else 0.0
    expense_days_count = sum(1 for row in daily_rows
                             if float(row['expense'] or 0) > 0
                             and (not current_month or str(row['day']) <= today.isoformat()))
    no_spend_days = max(0, elapsed_days - expense_days_count) if elapsed_days else 0
    biggest_expense = ({'amount_mad': round(float(biggest_expense_row['amount_mad'] or 0), 2),
                        'category': str(biggest_expense_row['category'] or 'Other'),
                        'description': str(biggest_expense_row['description'] or ''),
                        'transaction_date': str(biggest_expense_row['transaction_date'] or '')}
                       if biggest_expense_row else None)
    return {
        'month': month_key, 'previous_month': previous_month.strftime('%Y-%m'), 'currency': 'MAD',
        'period_start': start, 'period_end_exclusive': end, 'days_in_month': days_in_month,
        'elapsed_days': elapsed_days, 'is_current_month': current_month, 'is_future_month': future_month,
        'income_mad': income, 'expense_mad': expense, 'net_mad': net,
        'savings_rate_percent': round(net / income * 100, 1) if income > 0 else None,
        'average_daily_expense_mad': average_daily_expense,
        'average_daily_income_mad': average_daily_income,
        'average_expense_transaction_mad': average_expense_transaction,
        'average_income_transaction_mad': average_income_transaction,
        'expense_days_count': expense_days_count, 'no_spend_days': no_spend_days,
        'biggest_expense': biggest_expense,
        'expense_to_income_percent': round(expense / income * 100, 1) if income > 0 else None,
        'projected_month_end_expense_mad': projected_expense,
        'projection_label': 'Estimate based on month-to-date average' if projected_expense is not None else ('Closed month actual' if month_date < today.replace(day=1) else 'Future month'),
        'income_change_percent': _finance_percent_change(income, previous_income),
        'expense_change_percent': _finance_percent_change(expense, previous_expense),
        'net_change_mad': round(net - previous_net, 2),
        'previous': {'income_mad': previous_income, 'expense_mad': previous_expense,
                     'net_mad': previous_net, 'transaction_count': int(previous['count'] or 0)},
        'transaction_count': int(totals['count'] or 0),
        'income_transaction_count': income_transaction_count,
        'expense_transaction_count': expense_transaction_count,
        'transfer_total_mad': round(float(totals['transfers'] or 0), 2),
        'categories': categories,
        'daily': [{'day': str(row['day']), 'income_mad': round(float(row['income'] or 0), 2),
                   'expense_mad': round(float(row['expense'] or 0), 2), 'transaction_count': int(row['count'] or 0)} for row in daily_rows],
        'trend': trend_rows,
        'account_balance_mad': total_balance, 'accounts': accounts,
        'monthly_recurring_expense_mad': round(recurring_monthly, 2),
        'active_recurring_expense_count': len(recurring_breakdown),
        'method': 'Calculated from saved XROB transactions and active recurring expense schedules. Projection is a simple run-rate estimate, not a guarantee.'
    }


@app.get('/api/finance/analytics')
def finance_analytics(month: str | None = None):
    """Financial analytics endpoint for the Finance insights cards."""
    return _finance_analytics_data(month)


# Weekly Financials view and recurring transaction engine.
FINANCE_RECURRENCES = {'weekly', 'biweekly', 'monthly', 'quarterly', 'yearly'}


def _finance_week_start(value: str | None = None) -> date:
    selected = validate_date_field(value or date.today().isoformat(), 'Week date')
    parsed = date.fromisoformat(selected)
    return parsed - timedelta(days=(parsed.weekday() - 3) % 7)


def _finance_advance_date(current: date, recurrence: str, anchor_day: int | None = None) -> date:
    if recurrence == 'weekly':
        return current + timedelta(days=7)
    if recurrence == 'biweekly':
        return current + timedelta(days=14)
    if recurrence in ('monthly', 'quarterly'):
        month_index = current.year * 12 + current.month - 1 + (3 if recurrence == 'quarterly' else 1)
        year, month_zero = divmod(month_index, 12)
        month = month_zero + 1
        day = min(int(anchor_day or current.day), calendar.monthrange(year, month)[1])
        return date(year, month, day)
    if recurrence == 'yearly':
        year = current.year + 1
        day = min(int(anchor_day or current.day), calendar.monthrange(year, current.month)[1])
        return date(year, current.month, day)
    raise HTTPException(400, 'Choose a supported recurrence.')


def _validate_finance_recurring_template(data: dict, existing: dict | None = None) -> dict:
    merged = {**(existing or {}), **data}
    name = str(merged.get('name') or merged.get('description') or '').strip()[:100]
    if not name:
        raise HTTPException(400, 'Add a name for this automatic transaction.')
    # Keep the form simple: the schedule name is also the generated ledger label.
    # Legacy description/notes columns remain for database compatibility only.
    description = name[:160]
    kind = str(merged.get('transaction_type') or 'expense').strip().lower()
    if kind not in ('income', 'expense', 'transfer'):
        raise HTTPException(400, 'Choose income, expense or transfer.')
    amount = _finance_amount(merged.get('amount_mad'))
    try:
        account_id = int(merged.get('account_id'))
    except (TypeError, ValueError):
        raise HTTPException(400, 'Select an account.')
    if kind == 'transfer':
        try:
            to_account_id = int(merged.get('to_account_id'))
        except (TypeError, ValueError):
            raise HTTPException(400, 'Select a destination account.')
        if to_account_id == account_id:
            raise HTTPException(400, 'A transfer must use two different accounts.')
        category = 'Transfer'
    else:
        to_account_id = None
        category = str(merged.get('category') or ('Other income' if kind == 'income' else 'Other')).strip()[:80]
        legacy_existing_category = (
            kind == 'expense' and existing is not None
            and category == str(existing.get('category') or '')
            and category in LEGACY_EXPENSE_CATEGORIES
        )
        if category not in FINANCE_CATEGORIES[kind] and not legacy_existing_category:
            category = 'Other income' if kind == 'income' else 'Other'
    recurrence = str(merged.get('recurrence') or 'weekly').strip().lower()
    if recurrence not in FINANCE_RECURRENCES:
        raise HTTPException(400, 'Choose weekly, every 2 weeks, monthly, quarterly or yearly.')
    start_date = validate_date_field(merged.get('start_date') or date.today().isoformat(), 'Start date')
    run_time = _validate_clock_time(merged.get('run_time') or '09:00', 'Transaction time')
    notify_value = merged.get('notify_telegram', True)
    if isinstance(notify_value, str):
        notify_value = notify_value.strip().lower() in ('1', 'true', 'yes', 'on')
    notify_telegram = bool(notify_value)
    notification_message = str(merged.get('notification_message') or '').strip()[:350]
    # Automatic schedules are intentionally simple: they start today (or preserve
    # their original start date when edited) and continue until paused or deleted.
    # The old optional end_date column remains in SQLite for compatibility only.
    end_date = None
    try:
        active_value = merged.get('is_active', True)
        if isinstance(active_value, str):
            active_value = active_value.strip().lower() in ('1', 'true', 'yes', 'on')
        is_active = 1 if bool(active_value) else 0
    except Exception:
        is_active = 1
    return {
        'name': name, 'transaction_type': kind, 'amount_mad': amount,
        'account_id': account_id, 'to_account_id': to_account_id,
        'category': category, 'description': description, 'recurrence': recurrence,
        'start_date': start_date, 'end_date': end_date,
        'anchor_day': date.fromisoformat(start_date).day,
        'run_time': run_time, 'notify_telegram': notify_telegram,
        'notification_message': notification_message,
        'notes': '', 'is_active': is_active,
    }


def _finance_recurring_item(row: sqlite3.Row | dict) -> dict:
    item = dict(row)
    item['amount_mad'] = round(float(item.get('amount_mad') or 0), 2)
    item['is_active'] = bool(item.get('is_active'))
    item['notify_telegram'] = bool(item.get('notify_telegram', True))
    item['run_time'] = str(item.get('run_time') or '09:00')
    item['telegram_configured'] = bool(TOKEN and ALLOWED_CHAT)
    item['generated_count'] = int(item.get('generated_count') or 0)
    return item


@app.get('/api/finance/weekly-overview')
def finance_weekly_overview(week_start: str | None = None):
    start_day = _finance_week_start(week_start)
    end_day = start_day + timedelta(days=6)
    start, end = start_day.isoformat(), end_day.isoformat()
    previous_start = start_day - timedelta(days=7)
    trend = []
    with connect() as c:
        accounts = c.execute('SELECT * FROM finance_accounts WHERE archived=0 ORDER BY id').fetchall()
        balance = round(sum(_finance_account_balance(c, int(row['id'])) for row in accounts), 2)
        cash_balance = round(sum(_finance_account_balance(c, int(row['id'])) for row in accounts
                                if str(row['account_type'] or '').strip().lower() == 'cash'), 2)
        totals = c.execute('''SELECT
            COALESCE(SUM(CASE WHEN transaction_type='income' THEN amount_mad ELSE 0 END),0) AS income,
            COALESCE(SUM(CASE WHEN transaction_type='expense' THEN amount_mad ELSE 0 END),0) AS expense,
            COUNT(*) AS count FROM finance_transactions WHERE transaction_date BETWEEN ? AND ?''', (start, end)).fetchone()
        daily_rows = c.execute('''SELECT transaction_date,
            COALESCE(SUM(CASE WHEN transaction_type='income' THEN amount_mad ELSE 0 END),0) AS income,
            COALESCE(SUM(CASE WHEN transaction_type='expense' THEN amount_mad ELSE 0 END),0) AS expense,
            COUNT(*) AS count
            FROM finance_transactions WHERE transaction_date BETWEEN ? AND ?
            GROUP BY transaction_date''', (start, end)).fetchall()
        daily_by_date = {str(row['transaction_date']): row for row in daily_rows}
        daily = []
        for offset in range(7):
            day = start_day + timedelta(days=offset)
            row = daily_by_date.get(day.isoformat())
            day_income = round(float(row['income'] or 0), 2) if row else 0.0
            day_expense = round(float(row['expense'] or 0), 2) if row else 0.0
            daily.append({'day': day.isoformat(), 'weekday': day.strftime('%A'),
                          'short_label': day.strftime('%a'), 'income_mad': day_income,
                          'expense_mad': day_expense, 'net_mad': round(day_income-day_expense, 2),
                          'transaction_count': int(row['count'] or 0) if row else 0})
        previous = c.execute('''SELECT
            COALESCE(SUM(CASE WHEN transaction_type='income' THEN amount_mad ELSE 0 END),0) AS income,
            COALESCE(SUM(CASE WHEN transaction_type='expense' THEN amount_mad ELSE 0 END),0) AS expense,
            COUNT(*) AS count FROM finance_transactions WHERE transaction_date BETWEEN ? AND ?''',
            (previous_start.isoformat(), (start_day - timedelta(days=1)).isoformat())).fetchone()
        for offset in range(7, -1, -1):
            point_start = start_day - timedelta(days=7 * offset)
            point_end = point_start + timedelta(days=6)
            row = c.execute('''SELECT
                COALESCE(SUM(CASE WHEN transaction_type='income' THEN amount_mad ELSE 0 END),0) AS income,
                COALESCE(SUM(CASE WHEN transaction_type='expense' THEN amount_mad ELSE 0 END),0) AS expense
                FROM finance_transactions WHERE transaction_date BETWEEN ? AND ?''',
                (point_start.isoformat(), point_end.isoformat())).fetchone()
            trend.append({'week_start': point_start.isoformat(), 'week_end': point_end.isoformat(),
                          'income_mad': round(float(row['income'] or 0), 2),
                          'expense_mad': round(float(row['expense'] or 0), 2)})
        # Include overdue unpaid bills as well as bills due within the selected
        # week. Normalise due_date through SQLite's date() so legacy timestamp
        # values (YYYY-MM-DDTHH:MM:SS) are not lost by a lexical BETWEEN check.
        bills = [dict(row) for row in c.execute('''SELECT id,name,amount_mad,due_date,status,recurrence,series_id,show_in_finance
            FROM bills
            WHERE LOWER(TRIM(COALESCE(status,'unpaid')))!='paid'
              AND COALESCE(show_in_finance,1)=1
              AND date(due_date) IS NOT NULL
              AND date(due_date)<=date(?)
            ORDER BY date(due_date),id LIMIT 200''', (end,)).fetchall()]
        today_local = date.today()
        for bill in bills:
            try:
                due_day = date.fromisoformat(str(bill.get('due_date') or '')[:10])
                bill['is_overdue'] = due_day < today_local
            except (TypeError, ValueError):
                bill['is_overdue'] = False
        transactions = [dict(row) for row in c.execute('''SELECT t.*,a.name AS account_name,ta.name AS to_account_name
            FROM finance_transactions t JOIN finance_accounts a ON a.id=t.account_id
            LEFT JOIN finance_accounts ta ON ta.id=t.to_account_id
            WHERE t.transaction_date BETWEEN ? AND ?
            ORDER BY t.transaction_date DESC,COALESCE(t.transaction_time,'00:00') DESC,t.id DESC LIMIT 100''',
            (start, end)).fetchall()]
        scheduled = c.execute('SELECT COUNT(*) AS n FROM finance_recurring_transactions WHERE is_active=1').fetchone()
        transactions_count = int(totals['count'] or 0)
    income = round(float(totals['income'] or 0), 2)
    expense = round(float(totals['expense'] or 0), 2)
    prev_income = round(float(previous['income'] or 0), 2)
    prev_expense = round(float(previous['expense'] or 0), 2)
    return {
        'period': 'weekly', 'week_start': start, 'week_end': end,
        'week_label': f'{start_day.strftime("%d %b")} – {end_day.strftime("%d %b %Y")}',
        'currency': 'MAD', 'income_mad': income, 'expense_mad': expense,
        'net_mad': round(income - expense, 2), 'account_balance_mad': balance,
        'cash_balance_mad': cash_balance,
        'previous_week': {'income_mad': prev_income, 'expense_mad': prev_expense,
                          'net_mad': round(prev_income - prev_expense, 2), 'transaction_count': int(previous['count'] or 0)},
        'trend': trend, 'daily': daily, 'transactions': transactions, 'bills_due': bills, 'bills_due_total_mad': round(sum(float(b['amount_mad'] or 0) for b in bills), 2),
        'bills_due_count': len(bills), 'transaction_count': transactions_count,
        'active_recurring_count': int(scheduled['n'] or 0), 'category_options': FINANCE_CATEGORIES,
    }


def _finance_recurring_dict(row: sqlite3.Row | dict) -> dict:
    return _finance_recurring_item(row)


@app.get('/api/finance/recurring-transactions')
def list_finance_recurring_transactions():
    return [_finance_recurring_dict(row) for row in rows('''SELECT r.*,a.name AS account_name,ta.name AS to_account_name,
        (SELECT COUNT(*) FROM finance_transactions t WHERE t.recurring_template_id=r.id) AS generated_count
        FROM finance_recurring_transactions r JOIN finance_accounts a ON a.id=r.account_id
        LEFT JOIN finance_accounts ta ON ta.id=r.to_account_id
        ORDER BY r.is_active DESC,r.next_run_date,r.id''')]


@app.post('/api/finance/recurring-transactions')
def create_finance_recurring_transaction(payload: Payload):
    data = _validate_finance_recurring_template(payload.data)
    with connect() as c:
        for account_id in (data['account_id'], data.get('to_account_id')):
            if account_id is not None and not c.execute('SELECT 1 FROM finance_accounts WHERE id=? AND archived=0', (account_id,)).fetchone():
                raise HTTPException(404, 'Selected financial account is unavailable.')
        cur = c.execute('''INSERT INTO finance_recurring_transactions
            (name,transaction_type,amount_mad,account_id,to_account_id,category,description,recurrence,start_date,next_run_date,run_time,notify_telegram,notification_message,anchor_day,end_date,notes,is_active)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            (data['name'],data['transaction_type'],data['amount_mad'],data['account_id'],data['to_account_id'],data['category'],data['description'],data['recurrence'],data['start_date'],data['start_date'],data['run_time'],int(data['notify_telegram']),data['notification_message'],data['anchor_day'],data['end_date'],data['notes'],data['is_active']))
        item = c.execute('''SELECT r.*,a.name AS account_name,ta.name AS to_account_name,0 AS generated_count
            FROM finance_recurring_transactions r JOIN finance_accounts a ON a.id=r.account_id
            LEFT JOIN finance_accounts ta ON ta.id=r.to_account_id WHERE r.id=?''', (int(cur.lastrowid),)).fetchone()
    return _finance_recurring_dict(item)


@app.patch('/api/finance/recurring-transactions/{template_id}')
def update_finance_recurring_transaction(template_id: int, payload: Payload):
    existing = one('SELECT * FROM finance_recurring_transactions WHERE id=?', (template_id,))
    if not existing:
        raise HTTPException(404, 'Automatic transaction not found.')
    data = _validate_finance_recurring_template(payload.data, existing)
    start_date_changed = data['start_date'] != str(existing['start_date'])
    # The edit form always submits its current start date. Do not mistake an
    # unchanged value for a reset request or replay every historical occurrence.
    next_run = data['start_date'] if start_date_changed else existing['next_run_date']
    with connect() as c:
        for account_id in (data['account_id'], data.get('to_account_id')):
            if account_id is not None and not c.execute('SELECT 1 FROM finance_accounts WHERE id=? AND archived=0', (account_id,)).fetchone():
                raise HTTPException(404, 'Selected financial account is unavailable.')
        c.execute('''UPDATE finance_recurring_transactions SET name=?,transaction_type=?,amount_mad=?,account_id=?,to_account_id=?,category=?,description=?,recurrence=?,start_date=?,next_run_date=?,run_time=?,notify_telegram=?,notification_message=?,anchor_day=?,end_date=?,notes=?,is_active=?,last_error='',updated_at=CURRENT_TIMESTAMP WHERE id=?''',
            (data['name'],data['transaction_type'],data['amount_mad'],data['account_id'],data['to_account_id'],data['category'],data['description'],data['recurrence'],data['start_date'],next_run,data['run_time'],int(data['notify_telegram']),data['notification_message'],data['anchor_day'],data['end_date'],data['notes'],data['is_active'],template_id))
        item = c.execute('''SELECT r.*,a.name AS account_name,ta.name AS to_account_name,
            (SELECT COUNT(*) FROM finance_transactions t WHERE t.recurring_template_id=r.id) AS generated_count
            FROM finance_recurring_transactions r JOIN finance_accounts a ON a.id=r.account_id
            LEFT JOIN finance_accounts ta ON ta.id=r.to_account_id WHERE r.id=?''', (template_id,)).fetchone()
    return _finance_recurring_dict(item)


@app.delete('/api/finance/recurring-transactions/{template_id}')
def delete_finance_recurring_transaction(template_id: int):
    with connect() as c:
        existing = c.execute('SELECT id FROM finance_recurring_transactions WHERE id=?', (template_id,)).fetchone()
        if not existing:
            raise HTTPException(404, 'Automatic transaction not found.')
        generated = int(c.execute('SELECT COUNT(*) FROM finance_transactions WHERE recurring_template_id=?', (template_id,)).fetchone()[0])
        c.execute('DELETE FROM finance_recurring_transactions WHERE id=?', (template_id,))
    return {'deleted': True, 'id': template_id, 'generated_transactions_kept': generated}


def _process_due_finance_recurring_transactions(today: date | None = None, now: datetime | None = None) -> int:
    """Post scheduled ledger entries once the local date *and* time are due."""
    current = now or datetime.now()
    current_day = today or current.date()
    # A date-only call is retained for deterministic legacy tests: all times on
    # that explicit date are considered due. The live scheduler uses real HH:MM.
    current_clock = current.strftime('%H:%M') if today is None else '23:59'
    day_key = current_day.isoformat()
    processed = 0
    due_ids = [int(row['id']) for row in rows(
        "SELECT id FROM finance_recurring_transactions WHERE is_active=1 "
        "AND (next_run_date<? OR (next_run_date=? AND COALESCE(run_time,'09:00')<=?)) "
        "ORDER BY next_run_date,run_time,id LIMIT 100",
        (day_key, day_key, current_clock),
    )]
    for template_id in due_ids:
        for _ in range(100):
            try:
                with connect() as c:
                    c.execute('BEGIN IMMEDIATE')
                    template = c.execute(
                        'SELECT * FROM finance_recurring_transactions WHERE id=? AND is_active=1',
                        (template_id,),
                    ).fetchone()
                    if not template:
                        break
                    occurrence = str(template['next_run_date'])
                    scheduled_time = str(template['run_time'] or '09:00')
                    if occurrence > day_key or (occurrence == day_key and scheduled_time > current_clock):
                        break
                    if template['end_date'] and occurrence > str(template['end_date']):
                        c.execute('UPDATE finance_recurring_transactions SET is_active=0,updated_at=CURRENT_TIMESTAMP WHERE id=?', (template_id,))
                        break
                    account_ok = c.execute('SELECT 1 FROM finance_accounts WHERE id=? AND archived=0', (template['account_id'],)).fetchone()
                    destination_ok = True if not template['to_account_id'] else c.execute(
                        'SELECT 1 FROM finance_accounts WHERE id=? AND archived=0', (template['to_account_id'],)
                    ).fetchone()
                    if not account_ok or not destination_ok:
                        c.execute("UPDATE finance_recurring_transactions SET last_error='Selected account is unavailable; update the schedule.',is_active=0,updated_at=CURRENT_TIMESTAMP WHERE id=?", (template_id,))
                        break
                    cur = c.execute('''INSERT OR IGNORE INTO finance_transactions
                        (account_id,to_account_id,transaction_type,amount_mad,category,description,
                         transaction_date,transaction_time,telegram_notify_enabled,telegram_notification_message,
                         notes,recurring_template_id,recurring_occurrence_date)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                        (template['account_id'], template['to_account_id'], template['transaction_type'],
                         template['amount_mad'], template['category'], template['name'], occurrence,
                         scheduled_time, int(template['notify_telegram'] or 0),
                         str(template['notification_message'] or ''), '', template_id, occurrence))
                    if cur.rowcount:
                        processed += 1
                    next_day = _finance_advance_date(date.fromisoformat(occurrence), str(template['recurrence']), int(template['anchor_day'] or 1))
                    active = 1
                    if template['end_date'] and next_day.isoformat() > str(template['end_date']):
                        active = 0
                    c.execute('''UPDATE finance_recurring_transactions
                        SET last_run_date=?,next_run_date=?,is_active=?,last_error='',updated_at=CURRENT_TIMESTAMP
                        WHERE id=?''', (occurrence, next_day.isoformat(), active, template_id))
                    if not active:
                        break
            except sqlite3.OperationalError as exc:
                print(f'Finance recurring scheduler database warning for {template_id}: {exc}', flush=True)
                break
    return processed


def _pending_finance_recurring_notifications(limit: int = 50) -> list[dict]:
    safe_limit = max(1, min(int(limit), 100))
    return [dict(row) for row in rows('''SELECT t.*,a.name AS account_name,ta.name AS to_account_name
        FROM finance_transactions t
        JOIN finance_accounts a ON a.id=t.account_id
        LEFT JOIN finance_accounts ta ON ta.id=t.to_account_id
        WHERE t.recurring_template_id IS NOT NULL
          AND t.telegram_notify_enabled=1
          AND t.telegram_notified_at IS NULL
        ORDER BY t.transaction_date,t.transaction_time,t.id LIMIT ?''', (safe_limit,))]


def _finance_recurring_notification_message(item: dict) -> str:
    kind = str(item.get('transaction_type') or 'expense').capitalize()
    amount = f"{float(item.get('amount_mad') or 0):,.2f} MAD"
    name = str(item.get('description') or item.get('name') or 'Automatic transaction')
    account = str(item.get('account_name') or 'Account')
    destination = str(item.get('to_account_name') or '')
    time_value = str(item.get('transaction_time') or '09:00')
    date_value = str(item.get('transaction_date') or '')
    try:
        date_label = date.fromisoformat(date_value).strftime('%A, %d %B %Y')
    except ValueError:
        date_label = date_value or 'Date unavailable'
    sign = '+' if item.get('transaction_type') == 'income' else '−' if item.get('transaction_type') == 'expense' else ''
    lines = [
        '✅ AUTOMATIC TRANSACTION RECORDED',
        name,
        f'{kind} · {sign}{amount}',
        f'📅 Date · {date_label}',
        f'🕒 Time · {time_value}',
        f'🏦 Account · {account}' + (f' → {destination}' if destination else ''),
        '',
        'The entry is now saved in your XROB Financials ledger. No real money was moved.',
    ]
    custom = str(item.get('telegram_notification_message') or '').strip()
    if custom:
        replacements = {
            '{name}': name, '{amount}': amount, '{date}': date_label,
            '{time}': time_value, '{type}': kind, '{account}': account,
        }
        for key, value in replacements.items():
            custom = custom.replace(key, value)
        lines.extend(['', custom])
    return '\n'.join(lines)


def _mark_finance_recurring_notification_sent(transaction_id: int) -> bool:
    with connect() as c:
        cur = c.execute('''UPDATE finance_transactions SET telegram_notified_at=?
            WHERE id=? AND telegram_notify_enabled=1 AND telegram_notified_at IS NULL''',
            (datetime.now().isoformat(timespec='seconds'), int(transaction_id)))
    return cur.rowcount == 1


async def _deliver_finance_recurring_notifications() -> int:
    """Deliver Telegram receipts and only mark them sent after Telegram accepts them."""
    if not TOKEN or not ALLOWED_CHAT:
        return 0
    pending = await asyncio.to_thread(_pending_finance_recurring_notifications)
    if not pending:
        return 0
    import httpx
    sent_count = 0
    async with httpx.AsyncClient(timeout=15) as client:
        for item in pending:
            try:
                await _send_telegram_text(
                    client, _finance_recurring_notification_message(item),
                    context='finance_recurring', add_voice=False,
                )
                marked = await asyncio.to_thread(_mark_finance_recurring_notification_sent, int(item['id']))
                sent_count += int(marked)
            except Exception as exc:
                print(f"Finance Telegram confirmation failed for transaction {item.get('id')}: {type(exc).__name__}: {exc}", flush=True)
    return sent_count


async def finance_recurring_loop():
    while True:
        _worker_heartbeat('finance-recurring', phase='processing')
        try:
            count = await asyncio.to_thread(_process_due_finance_recurring_transactions)
            if count:
                print(f'Finance recurring scheduler posted {count} transaction(s).', flush=True)
            notified = await _deliver_finance_recurring_notifications()
            if notified:
                print(f'Finance recurring scheduler sent {notified} Telegram confirmation(s).', flush=True)
            await _worker_sleep('finance-recurring', 30, last_cycle_succeeded=True)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            _worker_mark_error('finance-recurring', exc, phase='scheduler-error')
            _LOGGER.exception('Finance recurring scheduler failed')
            await _worker_sleep('finance-recurring', 30)

# Weekly Financials report settings and configurable weekday scheduler.
def _validate_clock_time(value: Any, label: str = 'Report time') -> str:
    raw = str(value or '').strip()
    try:
        datetime.strptime(raw, '%H:%M')
    except ValueError:
        raise HTTPException(400, f'{label} must use 24-hour HH:MM format.')
    return raw


def _finance_report_weekday() -> int:
    raw = _telegram_setting_get('finance_weekly_report_weekday', '4')
    try:
        value = int(raw)
        return value if 0 <= value <= 6 else 4
    except (TypeError, ValueError):
        return 4


@app.get('/api/finance/report-settings')
def get_finance_report_settings():
    enabled = _telegram_setting_get('finance_weekly_report_enabled', '1') == '1'
    report_time = _telegram_setting_get('finance_weekly_report_time', '18:00')
    try:
        datetime.strptime(report_time, '%H:%M')
    except ValueError:
        report_time = '18:00'
    weekday_index = _finance_report_weekday()
    today = date.today()
    days_until_report = (weekday_index - today.weekday()) % 7
    next_report = today + timedelta(days=days_until_report)
    if days_until_report == 0 and datetime.now().strftime('%H:%M') >= report_time:
        next_report += timedelta(days=7)
    return {'enabled': enabled, 'frequency': 'weekly', 'weekday': WEEKDAY_NAMES[weekday_index],
            'weekday_index': weekday_index, 'time': report_time,
            'next_report_date': next_report.isoformat(), 'telegram_configured': bool(TOKEN and ALLOWED_CHAT)}


@app.post('/api/finance/report-settings')
def save_finance_report_settings(payload: Payload):
    data = payload.data
    if 'enabled' in data:
        if not isinstance(data['enabled'], bool):
            raise HTTPException(400, 'enabled must be true or false.')
        _telegram_setting_set('finance_weekly_report_enabled', '1' if data['enabled'] else '0')
    if 'time' in data:
        _telegram_setting_set('finance_weekly_report_time', _validate_clock_time(data['time']))
    if 'weekday' in data or 'weekday_index' in data:
        raw = data.get('weekday_index', data.get('weekday'))
        if isinstance(raw, str) and raw.strip().casefold() in {name.casefold() for name in WEEKDAY_NAMES}:
            weekday_index = next(i for i, name in enumerate(WEEKDAY_NAMES) if name.casefold() == raw.strip().casefold())
        elif isinstance(raw, bool) or not isinstance(raw, (int, str)):
            raise HTTPException(400, 'Choose a valid weekday.')
        else:
            try:
                # Accept integer strings (for HTML selects), but reject decimal values
                # and other coercions so an accidental payload cannot choose a day.
                text_value = str(raw).strip()
                if not text_value or not text_value.lstrip('+-').isdigit():
                    raise ValueError('not an integer')
                weekday_index = int(text_value)
            except (TypeError, ValueError, OverflowError):
                raise HTTPException(400, 'Choose a valid weekday.')
        if not 0 <= weekday_index <= 6:
            raise HTTPException(400, 'Weekday must be between Monday (0) and Sunday (6).')
        _telegram_setting_set('finance_weekly_report_weekday', str(weekday_index))
    return get_finance_report_settings()


def _routine_weekly_completion_summary(period_start: date, period_end: date) -> dict[str, int]:
    '''Estimate scheduled routine occurrences and count completed check-ins in a week.

    Routine cadence is reconstructed from next_due and interval_days. The created_at
    date bounds the first possible occurrence. Existing completion logs remain the
    source of truth for the numerator; the denominator represents due opportunities.
    '''
    if period_end < period_start:
        raise ValueError('Routine summary end date must not precede its start date.')
    scheduled = 0
    for routine in rows('SELECT id,interval_days,next_due,created_at FROM routines WHERE next_due IS NOT NULL'):
        try:
            interval = max(1, int(routine.get('interval_days') or 1))
            anchor = date.fromisoformat(str(routine.get('next_due') or '')[:10])
            created_raw = str(routine.get('created_at') or '')[:10]
            created = date.fromisoformat(created_raw) if created_raw else period_start
        except (TypeError, ValueError):
            continue
        if created > period_end:
            continue
        lower = max(period_start, created)
        # Align the cadence to the *first* occurrence inside the requested window.
        # next_due normally points into the future, so simply walking forward from it
        # would miss all prior occurrences and under-count the denominator.
        if anchor > period_end:
            steps = (anchor - period_end).days // interval
            anchor -= timedelta(days=steps * interval)
            while anchor > period_end:
                anchor -= timedelta(days=interval)
        if anchor < lower:
            steps = (lower - anchor).days // interval
            anchor += timedelta(days=steps * interval)
            if anchor < lower:
                anchor += timedelta(days=interval)
        else:
            steps = (anchor - lower).days // interval
            anchor -= timedelta(days=steps * interval)
            if anchor < lower:
                anchor += timedelta(days=interval)
        while anchor <= period_end:
            scheduled += 1
            anchor += timedelta(days=interval)

    completion_row = one("SELECT COUNT(*) AS n FROM (SELECT DISTINCT routine_id,completed_at FROM routine_logs WHERE substr(COALESCE(completed_at,''),1,10) BETWEEN ? AND ? AND COALESCE(source,'manual') NOT IN ('weight','treadmill'))", (period_start.isoformat(), period_end.isoformat()))
    completed_raw = int(completion_row.get('n') or 0) if completion_row else 0
    # Legacy/manual check-ins may predate a recoverable schedule anchor. Preserve them
    # rather than displaying a completed count larger than the planned denominator.
    scheduled = max(scheduled, completed_raw)
    completed = min(completed_raw, scheduled)
    percentage = round(completed / scheduled * 100) if scheduled else 0
    return {'completed': completed, 'scheduled': scheduled, 'percentage': percentage}


def build_finance_weekly_report(report_day: date) -> str:
    """Build an itemised, emoji-led weekly finance digest from saved ledger rows."""
    period_end = report_day - timedelta(days=1)
    period_start = period_end - timedelta(days=6)
    period_start_iso, period_end_iso = period_start.isoformat(), period_end.isoformat()
    next_week_end = (report_day + timedelta(days=6)).isoformat()

    with connect() as c:
        totals = c.execute('''SELECT
            COALESCE(SUM(CASE WHEN transaction_type='income' THEN amount_mad ELSE 0 END),0) AS income,
            COALESCE(SUM(CASE WHEN transaction_type='expense' THEN amount_mad ELSE 0 END),0) AS expenses,
            COUNT(*) AS total_count,
            COALESCE(SUM(CASE WHEN transaction_type IN ('income','expense') THEN 1 ELSE 0 END),0) AS cash_count,
            COALESCE(SUM(CASE WHEN transaction_type='transfer' THEN 1 ELSE 0 END),0) AS transfer_count
            FROM finance_transactions WHERE transaction_date BETWEEN ? AND ?''',
            (period_start_iso, period_end_iso)).fetchone()
        balances = c.execute('''SELECT COALESCE(SUM(
            a.opening_balance + COALESCE((SELECT SUM(CASE
              WHEN t.transaction_type='income' AND t.account_id=a.id THEN t.amount_mad
              WHEN t.transaction_type='expense' AND t.account_id=a.id THEN -t.amount_mad
              WHEN t.transaction_type='transfer' AND t.account_id=a.id THEN -t.amount_mad
              WHEN t.transaction_type='transfer' AND t.to_account_id=a.id THEN t.amount_mad
              ELSE 0 END) FROM finance_transactions t),0)),0)
            FROM finance_accounts a WHERE a.archived=0''').fetchone()[0]
        account_rows = c.execute('''SELECT a.name,a.account_type,
            a.opening_balance + COALESCE((SELECT SUM(CASE
              WHEN t.transaction_type='income' AND t.account_id=a.id THEN t.amount_mad
              WHEN t.transaction_type='expense' AND t.account_id=a.id THEN -t.amount_mad
              WHEN t.transaction_type='transfer' AND t.account_id=a.id THEN -t.amount_mad
              WHEN t.transaction_type='transfer' AND t.to_account_id=a.id THEN t.amount_mad
              ELSE 0 END) FROM finance_transactions t),0) AS balance
            FROM finance_accounts a WHERE a.archived=0 ORDER BY a.id''').fetchall()
        transaction_rows = c.execute('''SELECT t.id,t.transaction_type,t.amount_mad,t.category,t.description,
                t.transaction_date,t.transaction_time,a.name AS account_name,ta.name AS to_account_name
            FROM finance_transactions t
            LEFT JOIN finance_accounts a ON a.id=t.account_id
            LEFT JOIN finance_accounts ta ON ta.id=t.to_account_id
            WHERE t.transaction_date BETWEEN ? AND ?
            ORDER BY t.transaction_date DESC,COALESCE(t.transaction_time,'') DESC,t.id DESC''',
            (period_start_iso, period_end_iso)).fetchall()
        categories = c.execute('''SELECT category,COALESCE(SUM(amount_mad),0) AS total,COUNT(*) AS count
            FROM finance_transactions WHERE transaction_type='expense' AND transaction_date BETWEEN ? AND ?
            GROUP BY category ORDER BY total DESC,category LIMIT 3''',
            (period_start_iso, period_end_iso)).fetchall()
        bills_due = c.execute('''SELECT name,due_date,amount_mad FROM bills
            WHERE status!='paid' AND COALESCE(show_in_finance,1)=1
              AND date(due_date) BETWEEN date(?) AND date(?)
            ORDER BY date(due_date),name LIMIT 8''',
            (report_day.isoformat(), next_week_end)).fetchall()
        overdue_bills = c.execute('''SELECT name,due_date,amount_mad FROM bills
            WHERE status!='paid' AND COALESCE(show_in_finance,1)=1
              AND date(due_date)<date(?)
            ORDER BY date(due_date),name LIMIT 8''',
            (report_day.isoformat(),)).fetchall()

    income = round(float(totals['income'] or 0), 2)
    expenses = round(float(totals['expenses'] or 0), 2)
    net = round(income - expenses, 2)
    transaction_count = int(totals['total_count'] or 0)
    cash_count = int(totals['cash_count'] or 0)
    transfer_count = int(totals['transfer_count'] or 0)
    balance = float(balances or 0)
    expense_ratio = (expenses / income * 100) if income > 0 else None
    saved_percent = (net / income * 100) if income > 0 else None

    # Collapse truly identical saved entries for readability, but show the unit
    # amount, repeat count and combined total so ×2 cannot hide the actual spend.
    grouped: list[dict[str, Any]] = []
    group_index: dict[tuple[Any, ...], dict[str, Any]] = {}
    for row in transaction_rows:
        item = dict(row)
        kind = str(item.get('transaction_type') or 'expense')
        amount = round(float(item.get('amount_mad') or 0), 2)
        description = re.sub(r'\s+', ' ', str(item.get('description') or item.get('category') or 'Transaction').strip())
        identity = (kind, amount, description.casefold(), str(item.get('account_name') or ''),
                    str(item.get('to_account_name') or ''), str(item.get('category') or ''))
        if identity not in group_index:
            group = {'item': item, 'count': 0, 'amount': amount, 'description': description}
            group_index[identity] = group
            grouped.append(group)
        group_index[identity]['count'] += 1

    lines = [
        '💰 WEEKLY FINANCIAL REPORT',
        f'📅 {period_start.strftime("%d %b")} – {period_end.strftime("%d %b %Y")}',
        '',
        f'🟢 Income                 {income:,.2f} MAD',
        f'🔴 Expenses              {expenses:,.2f} MAD',
        f'{"🟢" if net >= 0 else "⚠️"} Net cash flow          {net:+,.2f} MAD',
        f'🏦 Active account balance {balance:,.2f} MAD',
        f'🧾 Transactions           {transaction_count} ({cash_count} income/expense · {transfer_count} transfers)',
    ]
    if expense_ratio is not None:
        lines.append(f'📊 Expenses used {expense_ratio:.1f}% of income · {saved_percent:+.1f}% net cash-flow margin')
    elif expenses > 0:
        lines.append('📊 No income was recorded in this period, so an expense-to-income ratio is unavailable.')

    lines.extend(['', '🧾 TRANSACTION DETAILS'])
    if grouped:
        shown = 0
        for group in grouped:
            item = group['item']
            kind = str(item.get('transaction_type') or 'expense')
            amount = float(group['amount'])
            count = int(group['count'])
            label = str(group['description'])[:75]
            if kind == 'income':
                unit_text, prefix, total_text = f'+{amount:,.2f} MAD', '🟢', f'+{amount * count:,.2f} MAD'
            elif kind == 'expense':
                unit_text, prefix, total_text = f'−{amount:,.2f} MAD', '🔴', f'−{amount * count:,.2f} MAD'
            else:
                prefix, unit_text, total_text = '🔁', f'{amount:,.2f} MAD', f'{amount * count:,.2f} MAD'
                source = str(item.get('account_name') or 'Account')
                destination = str(item.get('to_account_name') or 'another account')
                label = f'{label} · {source} → {destination}'
            repeat = f' ×{count}' if count > 1 else ''
            total_note = f' ({total_text} total)' if count > 1 else ''
            candidate = f'{prefix} {unit_text} · {label}{repeat}{total_note}'
            if len('\n'.join(lines + [candidate])) > 3450:
                remaining = len(grouped) - shown
                if remaining > 0:
                    lines.append(f'… plus {remaining} more transaction group(s). Open Financials for the complete ledger.')
                break
            lines.append(candidate)
            shown += 1
    else:
        lines.append('No transactions were recorded in this period.')

    if categories:
        lines.extend(['', '🏷️ TOP SPENDING CATEGORIES'])
        for category in categories:
            label = re.sub(r'\s+', ' ', str(category['category'] or 'Other').strip())
            lines.append(f'• {label}: {float(category["total"] or 0):,.2f} MAD ({int(category["count"] or 0)} entries)')

    if account_rows and len(account_rows) > 1:
        lines.extend(['', '👛 ACCOUNT BREAKDOWN'])
        for account in account_rows[:6]:
            account_label = str(account["name"] or "Account") + f' ({str(account["account_type"] or "account")})'
            lines.append(f'• {account_label}: {float(account["balance"] or 0):,.2f} MAD')

    if overdue_bills:
        lines.extend(['', '🚨 OVERDUE BILLS'])
        for bill in overdue_bills[:5]:
            due = date.fromisoformat(str(bill['due_date'])[:10]).strftime('%d %b')
            lines.append(f'• {str(bill["name"])} · {float(bill["amount_mad"] or 0):,.2f} MAD · due {due}')
    if bills_due:
        lines.extend(['', '⏰ BILLS DUE IN THE NEXT 7 DAYS'])
        for bill in bills_due[:5]:
            due = date.fromisoformat(str(bill['due_date'])[:10]).strftime('%d %b')
            lines.append(f'• {str(bill["name"])} · {float(bill["amount_mad"] or 0):,.2f} MAD · {due}')
    else:
        lines.extend(['', '✅ No Financials-visible bills are due in the next 7 days.'])

    lines.extend(['', '📌 Based only on transactions, accounts and bills saved in XROB.'])
    report_text = '\n'.join(lines)
    # Telegram text messages have a 4,096-character limit. Keep a safety margin
    # and trim only at a line boundary, never in the middle of a money figure.
    if len(report_text) > 3900:
        report_text = report_text[:3820].rsplit('\n', 1)[0]
        report_text += '\n… Report shortened to fit Telegram. Open Financials for the complete ledger.'
    return report_text


async def _send_finance_weekly_report_if_due(client, now: datetime) -> None:
    if _telegram_setting_get('finance_weekly_report_enabled', '1') != '1':
        return
    if not TOKEN or not ALLOWED_CHAT or now.weekday() != _finance_report_weekday():
        return
    report_time = _telegram_setting_get('finance_weekly_report_time', '18:00')
    try:
        scheduled = datetime.strptime(report_time, '%H:%M').time()
    except ValueError:
        scheduled = time(18, 0)
    if now.time() < scheduled:
        return
    report_key = now.date().isoformat()
    if _telegram_setting_get('finance_weekly_report_last_sent', '') == report_key:
        return
    try:
        message = build_finance_weekly_report(now.date())
        await _send_telegram_text(client, message, context='finance_report', add_voice=False)
        _telegram_setting_set('finance_weekly_report_last_sent', report_key)
    except Exception as exc:
        print(f'Weekly Financials report delivery warning: {type(exc).__name__}: {str(exc)[:180]}', flush=True)


# Home Assistant uses the supported Supervisor proxy to Core. The token is never
# returned to clients or included in diagnostics.
def _ha_api_ready() -> bool:
    return bool(os.getenv('SUPERVISOR_TOKEN', '').strip())


def _ha_validate_target(action_type: str, entity_id: str) -> tuple[str, str]:
    action_type = str(action_type or 'none').strip().lower()
    entity_id = str(entity_id or '').strip().lower()
    expected = {'scene': 'scene', 'automation': 'automation', 'script': 'script'}
    # 'none' is a valid state for personal routines; handle it before the
    # entity-domain allowlist, which intentionally contains only HA domains.
    if action_type == 'none':
        return action_type, ''
    if action_type not in expected:
        raise HTTPException(400, 'Choose scene, automation, script or none.')
    if not re.fullmatch(r'[a-z0-9_]+\.[a-z0-9_]+', entity_id) or entity_id.split('.',1)[0] != expected[action_type]:
        raise HTTPException(400, f'Choose a valid {expected[action_type]}. entity_id.')
    return action_type, entity_id


async def _ha_core_request(method: str, path: str, json_body: dict | None = None, client=None):
    import httpx
    token = os.getenv('SUPERVISOR_TOKEN', '').strip()
    if not token:
        raise RuntimeError('Home Assistant access is not enabled. Add homeassistant_api: true to the XROB add-on configuration, then rebuild and restart it.')
    url = 'http://supervisor/core/api/' + path.lstrip('/')
    own_client = client is None
    session = client or httpx.AsyncClient(timeout=12.0)
    try:
        response = await session.request(method, url, headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}, json=json_body)
        response.raise_for_status()
        if response.status_code == 204 or not response.content:
            return None
        try:
            return response.json()
        except ValueError:
            return {'message': 'Home Assistant accepted the request.'}
    finally:
        if own_client:
            await session.aclose()


ENERGY_SENSOR_FIELDS = (
    'pv_power', 'load_power', 'grid_power',
    'battery_voltage', 'battery_current', 'battery_soc', 'battery_charging_power', 'battery_discharging_power',
    'battery_power', 'pv_energy_today', 'load_energy_today', 'pv_forecast_today', 'total_energy',
)
ENERGY_SENSOR_LABELS = {
    'pv_power': 'Solar / PV power',
    'load_power': 'House / load power',
    'grid_power': 'Grid power',
    'battery_voltage': 'Battery voltage',
    'battery_current': 'Battery current (+ discharge / − charge)',
    'battery_soc': 'Battery SOC reference (Home Assistant reported)',
    'battery_charging_power': 'Battery charging power',
    'battery_discharging_power': 'Battery discharging power',
    'battery_power': 'Battery power (signed fallback)',
    'pv_energy_today': 'Solar energy today (measured)',
    'load_energy_today': 'Consumption today',
    'pv_forecast_today': 'Solar forecast today (estimated)',
    'total_energy': 'Total energy (lifetime meter)',
}
ENERGY_CONFIG_DEFAULTS = {key: '' for key in ENERGY_SENSOR_FIELDS}


def _normalize_nfc_tag_id(value: Any) -> str:
    tag_id = str(value or '').strip()
    if not tag_id:
        return ''
    if len(tag_id) > 128 or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,127}', tag_id):
        raise HTTPException(400, 'NFC tag ID may contain letters, numbers, dots, colons, underscores and hyphens (up to 128 characters).')
    return tag_id


def _energy_config() -> dict[str, Any]:
    config = {key: _telegram_setting_get(f'energy_{key}_sensor', '') for key in ENERGY_SENSOR_FIELDS}
    numeric_defaults = {
        'battery_usable_kwh': ('energy_battery_usable_kwh', '3.0', 0.1, 100.0, 3.0),
        'battery_min_soc_pct': ('energy_battery_min_soc_pct', '50', 0.0, 95.0, 50.0),
        'battery_nominal_ah': ('energy_battery_nominal_ah', '250', 20.0, 2000.0, 250.0),
        'battery_nominal_voltage_v': ('energy_battery_nominal_voltage_v', '24', 12.0, 48.0, 24.0),
        'battery_charge_efficiency_pct': ('energy_battery_charge_efficiency_pct', '95', 70.0, 100.0, 95.0),
        'battery_charge_taper_pct': ('energy_battery_charge_taper_pct', '0.5', 0.2, 2.0, 0.5),
        'battery_peukert_exponent': ('energy_battery_peukert_exponent', '1.25', 1.0, 1.5, 1.25),
        'battery_capacity_rate_hours': ('energy_battery_capacity_rate_hours', '20', 5.0, 100.0, 20.0),
        'battery_float_voltage_v': ('energy_battery_float_voltage_v', '27.4', 24.0, 29.2, 27.4),
        'pv_capacity_kw': ('energy_pv_capacity_kw', '2.32', 0.1, 100.0, 2.32),
        'pv_panel_tilt_deg': ('energy_pv_panel_tilt_deg', '25', 0.0, 90.0, 25.0),
        'pv_panel_azimuth_deg': ('energy_pv_panel_azimuth_deg', '180', 0.0, 360.0, 180.0),
        'pv_performance_ratio': ('energy_pv_performance_ratio', '0.78', 0.3, 1.0, 0.78),
        'location_lat': ('energy_location_lat', '34.68', -90.0, 90.0, 34.68),
        'location_lon': ('energy_location_lon', '-1.91', -180.0, 180.0, -1.91),
    }
    for field, (setting, default, minimum, maximum, fallback) in numeric_defaults.items():
        try:
            value = float(_telegram_setting_get(setting, default))
            if not math.isfinite(value) or not minimum <= value <= maximum:
                raise ValueError()
        except (TypeError, ValueError, OverflowError):
            value = fallback
        config[field] = value
    grid_import_sign = str(_telegram_setting_get('energy_grid_import_sign', 'negative') or 'negative').lower()
    config['grid_import_sign'] = grid_import_sign if grid_import_sign in ('negative', 'positive') else 'negative'
    config['location_name'] = _telegram_setting_get('energy_location_name', 'Oujda, Morocco')[:80]
    return config


def _ha_numeric_state(item: dict[str, Any] | None) -> tuple[float | None, str, dict[str, Any]]:
    if not isinstance(item, dict):
        return None, '', {}
    attributes = item.get('attributes') or {}
    raw = str(item.get('state') or '').strip()
    try:
        value = float(raw)
        if not math.isfinite(value):
            raise ValueError()
    except (TypeError, ValueError, OverflowError):
        value = None
    return value, str(attributes.get('unit_of_measurement') or '').strip(), attributes


def _energy_sensor_candidates(states: list[dict[str, Any]]) -> list[dict[str, Any]]:
    candidates = []
    for item in states if isinstance(states, list) else []:
        entity_id = str(item.get('entity_id') or '')
        if not entity_id.startswith('sensor.'):
            continue
        value, unit, attributes = _ha_numeric_state(item)
        if value is None:
            continue
        candidates.append({
            'entity_id': entity_id,
            'name': str(attributes.get('friendly_name') or entity_id)[:120],
            'unit': unit[:24],
            'device_class': str(attributes.get('device_class') or '')[:40],
            'state_class': str(attributes.get('state_class') or '')[:40],
            'state': value,
        })
    candidates.sort(key=lambda item: (item['name'].casefold(), item['entity_id']))
    return candidates[:500]


def _detect_energy_sensors(candidates: list[dict[str, Any]]) -> dict[str, str]:
    '''Suggest sensible power/battery entities using names, units and device classes.'''
    chosen: dict[str, str] = {}
    used: set[str] = set()
    preferred_entities = {
        'pv_power': 'sensor.pv_power',
        'load_power': 'sensor.load_power',
        'grid_power': 'sensor.grid_power',
        'battery_charging_power': 'sensor.battery_charging',
        'battery_discharging_power': 'sensor.battery_discharging',
        'battery_power': 'sensor.battery_power',
        'battery_soc': 'sensor.battery_soc',
        'total_energy': 'sensor.breaker_total_energy',
    }
    for field in ENERGY_SENSOR_FIELDS:
        scored: list[tuple[int, str]] = []
        for item in candidates:
            entity = str(item.get('entity_id') or '')
            if entity in used:
                continue
            label = f"{entity} {item.get('name','')}".casefold().replace('_', ' ').replace('-', ' ')
            unit = str(item.get('unit') or '').casefold().replace(' ', '')
            dc = str(item.get('device_class') or '').casefold()
            score = 0
            if field in ('pv_power', 'load_power', 'grid_power', 'battery_charging_power', 'battery_discharging_power', 'battery_power'):
                if unit not in ('w', 'kw', 'mw') and dc != 'power':
                    continue
                if field == 'pv_power' and any(token in label for token in ('solar', 'photovoltaic', ' pv ', 'pv ', ' pv')):
                    score += 8
                if field == 'load_power' and any(token in label for token in ('load', 'consumption', 'house power', 'home power', 'ac output', 'output power')):
                    score += 8
                if field == 'grid_power' and any(token in label for token in ('grid', 'mains', 'utility')):
                    score += 8
                    if 'import' in label: score += 7
                if field == 'battery_charging_power' and 'battery' in label and any(token in label for token in ('charging', 'charge', 'chg')):
                    score += 12
                if field == 'battery_discharging_power' and 'battery' in label and any(token in label for token in ('discharging', 'discharge', 'dchg')):
                    score += 12
                if field == 'battery_power' and 'battery' in label and 'power' in label:
                    score += 8
                if field == 'load_power' and 'power' in label: score += 1
            elif field == 'battery_voltage':
                if unit != 'v' and dc != 'voltage': continue
                if 'battery' in label and 'voltage' in label: score += 10
                elif 'battery' in label: score += 4
            elif field == 'battery_current':
                if unit not in ('a', 'ma') and dc != 'current': continue
                if 'battery' in label and 'current' in label: score += 10
                elif 'battery' in label: score += 4
            elif field == 'battery_soc':
                if not 0.0 <= float(item.get('state')) <= 100.0: continue
                if unit not in ('%', 'percent', '') and dc != 'battery': continue
                if 'battery' in label and any(token in label for token in ('soc', 'state of charge', 'charge level', 'percentage')): score += 12
                elif entity == 'sensor.battery_soc': score += 10
            elif field in ('pv_energy_today', 'load_energy_today'):
                if unit not in ('kwh', 'wh', 'mwh') or dc not in ('', 'energy'):
                    continue
                # Forecasts and estimates are not measured production. They
                # have their own field so the UI never reports them as actual.
                tokens = set(re.findall(r'[a-z0-9]+', label))
                forecast_named = bool(tokens.intersection({'forecast', 'predicted', 'prediction', 'estimate', 'estimated', 'solcast'}))
                daily_named = bool(tokens.intersection({'today', 'daily', 'day'}))
                lifetime_named = bool(tokens.intersection({'lifetime', 'cumulative', 'ever', 'since', 'installed'}))
                if not daily_named or lifetime_named or forecast_named:
                    continue
                if field == 'pv_energy_today':
                    solar_named = bool(tokens.intersection({'solar', 'photovoltaic', 'pv'}))
                    if not solar_named:
                        continue
                    score += 13
                else:
                    load_named = bool(tokens.intersection({'load', 'consumption', 'house', 'home'}))
                    if not load_named:
                        continue
                    score += 13
                if dc == 'energy': score += 2
                if 'today' in tokens: score += 3
                if str(item.get('state_class') or '').casefold() in ('total', 'total_increasing'):
                    score += 2
            elif field == 'pv_forecast_today':
                if unit not in ('kwh', 'wh', 'mwh') or dc not in ('', 'energy'):
                    continue
                tokens = set(re.findall(r'[a-z0-9]+', label))
                forecast_named = bool(tokens.intersection({'forecast', 'predicted', 'prediction', 'estimate', 'estimated', 'solcast'}))
                daily_named = bool(tokens.intersection({'today', 'daily', 'day'}))
                solar_named = bool(tokens.intersection({'solar', 'photovoltaic', 'pv', 'solcast'}))
                lifetime_named = bool(tokens.intersection({'lifetime', 'cumulative', 'ever', 'since', 'installed'}))
                if not (forecast_named and daily_named and solar_named) or lifetime_named:
                    continue
                score += 16
                if 'today' in tokens: score += 3
                if 'solcast' in tokens: score += 5
            elif field == 'total_energy':
                if unit not in ('kwh', 'wh', 'mwh'): continue
                if any(token in label for token in ('today', 'daily', 'day')): continue
                if any(token in label for token in ('total energy', 'lifetime energy', 'cumulative energy', 'total import')): score += 12
                elif dc == 'energy' and 'total' in label: score += 8
            if entity == preferred_entities.get(field):
                score += 20
            if score:
                scored.append((score, entity))
        if scored:
            scored.sort(key=lambda entry: (-entry[0], entry[1]))
            chosen[field] = scored[0][1]
            used.add(chosen[field])
    return chosen


def _energy_daily_mapping_error(item: dict[str, Any] | None) -> str:
    if not isinstance(item, dict):
        return ''
    attributes = item.get('attributes') or {}
    entity = str(item.get('entity_id') or '')
    name = str(attributes.get('friendly_name') or '')
    label = f'{entity} {name}'.casefold().replace('_', ' ').replace('-', ' ')
    tokens = set(re.findall(r'[a-z0-9]+', label))
    lifetime_named = bool(tokens.intersection({'lifetime', 'cumulative', 'ever', 'installed'}))
    forecast_named = bool(tokens.intersection({'forecast', 'predicted', 'prediction', 'estimate', 'estimated', 'solcast'}))
    daily_named = bool(tokens.intersection({'today', 'daily', 'day'}))
    state_class = str(attributes.get('state_class') or '').casefold()
    if forecast_named:
        return 'This is a forecast/estimated value, not measured solar production. Map it to Solar forecast today (estimated).'
    if lifetime_named or ('total' in tokens and not daily_named):
        return 'This looks like a lifetime/cumulative energy counter, not a today-only sensor.'
    # Home Assistant's total_increasing sensors are normally cumulative meters.
    # Require an explicit daily/reset-period name before accepting one as a
    # today-only field, otherwise a valid-looking kWh value can be misleading.
    if not daily_named:
        if state_class in ('total', 'total_increasing'):
            return 'This energy counter does not identify a daily reset period. Select a sensor named Today or Daily, or leave this field empty.'
        return 'The sensor name does not identify a daily reset period. Select a sensor named Today or Daily, or leave this field empty.'
    return ''


def _energy_forecast_mapping_error(item: dict[str, Any] | None) -> str:
    if not isinstance(item, dict):
        return ''
    attributes = item.get('attributes') or {}
    entity = str(item.get('entity_id') or '')
    name = str(attributes.get('friendly_name') or '')
    label = f'{entity} {name}'.casefold().replace('_', ' ').replace('-', ' ')
    tokens = set(re.findall(r'[a-z0-9]+', label))
    forecast_named = bool(tokens.intersection({'forecast', 'predicted', 'prediction', 'estimate', 'estimated', 'solcast'}))
    daily_named = bool(tokens.intersection({'today', 'daily', 'day'}))
    solar_named = bool(tokens.intersection({'solar', 'photovoltaic', 'pv', 'solcast'}))
    lifetime_named = bool(tokens.intersection({'lifetime', 'cumulative', 'ever', 'since', 'installed'}))
    if not forecast_named:
        return 'This does not appear to be a forecast sensor. Choose an entity named Forecast, Predicted or Solcast.'
    if not daily_named:
        return 'This forecast does not identify today. Choose a Today/Daily forecast or leave this field empty.'
    if not solar_named:
        return 'This forecast does not appear to describe solar/PV production.'
    if lifetime_named:
        return 'A lifetime/cumulative counter cannot be used as a daily forecast.'
    return ''



def _energy_effective_sensor_config(saved: dict[str, Any], detected: dict[str, str],
                                    states_by_id: dict[str, dict[str, Any]]) -> dict[str, str]:
    """Return usable mappings; invalid legacy mappings fall back to safe suggestions."""
    config = {field: str(saved.get(field) or detected.get(field) or '') for field in ENERGY_SENSOR_FIELDS}
    for field, validator in (
        ('pv_energy_today', _energy_daily_mapping_error),
        ('load_energy_today', _energy_daily_mapping_error),
        ('pv_forecast_today', _energy_forecast_mapping_error),
    ):
        entity_id = config.get(field, '')
        if entity_id and validator(states_by_id.get(entity_id)):
            config[field] = str(detected.get(field) or '')
    return config


def _energy_read_value(states_by_id: dict[str, dict[str, Any]], entity_id: str, kind: str) -> float | None:
    if not entity_id:
        return None
    value, unit, _attributes = _ha_numeric_state(states_by_id.get(entity_id))
    if value is None:
        return None
    unit = unit.casefold().replace(' ', '')
    if kind in ('pv_power', 'load_power', 'grid_power', 'battery_charging_power', 'battery_discharging_power', 'battery_power'):
        if unit == 'w': return value
        if unit == 'kw': return value * 1000
        if unit == 'mw': return value * 1_000_000
        return None
    if kind == 'battery_voltage':
        if unit == 'v': return value
        if unit == 'mv': return value / 1000
        return None
    if kind == 'battery_current':
        if unit == 'a': return value
        if unit == 'ma': return value / 1000
        return None
    if kind == 'battery_soc':
        return value if 0.0 <= value <= 100.0 else None
    if kind in ('pv_energy_today', 'load_energy_today', 'pv_forecast_today', 'total_energy'):
        if unit == 'kwh': return max(0.0, value)
        if unit == 'wh': return max(0.0, value / 1000)
        if unit == 'mwh': return max(0.0, value * 1000)
        return None
    return None


ENERGY_SENSOR_FRESHNESS_SECONDS = {
    'pv_power': 600, 'load_power': 600, 'grid_power': 600,
    'battery_charging_power': 600, 'battery_discharging_power': 600, 'battery_power': 600,
    'battery_voltage': 1800, 'battery_current': 1800, 'battery_soc': 1800,
    'pv_energy_today': 86400, 'load_energy_today': 86400,
    'pv_forecast_today': 86400, 'total_energy': 86400,
}

def _energy_sensor_freshness(item: dict[str, Any] | None, entity_id: str, kind: str,
                             now: datetime | None = None) -> dict[str, Any]:
    """Describe HA sample availability and age without changing its numeric reading.

    Prefer last_reported because it records that an integration reported a value
    even when the value itself did not change; fall back to last_updated for older
    Home Assistant responses. last_changed alone is not a freshness signal.
    An unknown timestamp is not falsely called stale.
    """
    if not entity_id:
        return {'status': 'unmapped', 'entity_id': '', 'updated_at': None,
                'age_seconds': None, 'max_age_seconds': ENERGY_SENSOR_FRESHNESS_SECONDS.get(kind, 600)}
    if not isinstance(item, dict):
        return {'status': 'unavailable', 'entity_id': entity_id, 'updated_at': None,
                'age_seconds': None, 'max_age_seconds': ENERGY_SENSOR_FRESHNESS_SECONDS.get(kind, 600)}
    value, _unit, _attributes = _ha_numeric_state(item)
    if value is None:
        return {'status': 'unavailable', 'entity_id': entity_id, 'updated_at': None,
                'age_seconds': None, 'max_age_seconds': ENERGY_SENSOR_FRESHNESS_SECONDS.get(kind, 600)}
    updated_at = item.get('last_reported') or item.get('last_updated')
    limit = ENERGY_SENSOR_FRESHNESS_SECONDS.get(kind, 600)
    if not updated_at:
        return {'status': 'unknown', 'entity_id': entity_id, 'updated_at': None,
                'age_seconds': None, 'max_age_seconds': limit}
    try:
        observed = datetime.fromisoformat(str(updated_at).replace('Z', '+00:00'))
        reference = now or datetime.now().astimezone()
        if observed.tzinfo is None:
            observed = observed.replace(tzinfo=reference.tzinfo)
        age = max(0, int((reference - observed.astimezone(reference.tzinfo)).total_seconds()))
    except (TypeError, ValueError, OverflowError):
        return {'status': 'unknown', 'entity_id': entity_id, 'updated_at': str(updated_at),
                'age_seconds': None, 'max_age_seconds': limit}
    return {'status': 'stale' if age > limit else 'fresh', 'entity_id': entity_id,
            'updated_at': str(updated_at), 'age_seconds': age, 'max_age_seconds': limit}


def _energy_battery_voltage_soc_estimate(readings: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    """Return battery voltage and direction for diagnostics, never a voltage-derived SOC.

    Lead-acid/GEL terminal voltage is strongly affected by charge current, load,
    surface charge, temperature and rest time. The previous linear curves produced
    implausible 75-100% values while this installation was still charging at 6-28 A.
    SOC is anchored only by an explicit user-confirmed charge-complete or reserve
    endpoint, after guarded telemetry checks. Taper evidence only enables the manual
    confirmation action; it never changes SOC by itself.
    """
    values = readings if isinstance(readings, dict) else {}
    meta = values.get('sensor_meta') if isinstance(values.get('sensor_meta'), dict) else {}
    entities = values.get('entities') if isinstance(values.get('entities'), dict) else {}
    try:
        voltage = float(values.get('battery_voltage'))
        if not math.isfinite(voltage):
            voltage = None
    except (TypeError, ValueError, OverflowError):
        voltage = None
    voltage_fresh = bool(entities.get('battery_voltage')) and str((meta.get('battery_voltage') or {}).get('status') or '') == 'fresh'
    flow = _energy_battery_flow(values)
    if voltage is None or not voltage_fresh:
        return {'percentage': None, 'direction': flow.get('direction', 'unknown'), 'voltage_v': voltage,
                'status': 'unavailable', 'source': 'voltage_diagnostic',
                'note': 'Fresh battery voltage is unavailable. Voltage is diagnostic only and is not converted into SOC.'}
    return {'percentage': None, 'direction': flow.get('direction', 'unknown'),
            'voltage_v': round(voltage, 2), 'status': 'diagnostic_only',
            'source': 'voltage_diagnostic',
            'note': 'Terminal voltage is shown for context only. It is not converted into battery SOC because charge/load current and surface voltage distort GEL voltage readings.'}


BATTERY_ESTIMATOR_MODEL_VERSION = 'hybrid-coulomb-learning-v6'


def _battery_number(value: Any) -> float | None:
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError, OverflowError):
        return None


def _battery_sensor_map_fingerprint(readings: dict[str, Any]) -> str:
    """Identify the battery sensor mapping so Ah integration never crosses remaps."""
    entities = readings.get('entities') if isinstance(readings.get('entities'), dict) else {}
    mapped = {field: str(entities.get(field) or '') for field in (
        'battery_voltage', 'battery_current', 'battery_charging_power',
        'battery_discharging_power', 'battery_power')}
    encoded = json.dumps(mapped, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(encoded.encode('utf-8')).hexdigest()[:24]


def _energy_battery_flow(readings: dict[str, Any]) -> dict[str, Any]:
    """Normalize battery flow so positive means discharge and negative means charge.

    The XROB inverter mapping convention is: positive current/power = discharge;
    negative signed battery power/current = charge. Dedicated charge/discharge
    sensors are positive magnitudes. Contradictory fresh sensors are rejected.
    """
    values = readings if isinstance(readings, dict) else {}
    meta = values.get('sensor_meta') if isinstance(values.get('sensor_meta'), dict) else {}
    entities = values.get('entities') if isinstance(values.get('entities'), dict) else {}

    def is_fresh(field: str) -> bool:
        return bool(entities.get(field)) and str((meta.get(field) or {}).get('status') or '') == 'fresh'

    voltage = _battery_number(values.get('battery_voltage')) if is_fresh('battery_voltage') else None
    current_raw = _battery_number(values.get('battery_current')) if is_fresh('battery_current') else None
    charge_raw = _battery_number(values.get('battery_charging_power')) if is_fresh('battery_charging_power') else None
    discharge_raw = _battery_number(values.get('battery_discharging_power')) if is_fresh('battery_discharging_power') else None
    signed_power_raw = _battery_number(values.get('battery_power')) if is_fresh('battery_power') else None

    charge_active = charge_raw is not None and charge_raw > 5
    discharge_active = discharge_raw is not None and discharge_raw > 5
    split_conflict = charge_active and discharge_active
    split_direction = 'conflict' if split_conflict else 'charging' if charge_active else 'discharging' if discharge_active else 'standby'
    current_deadband = max(0.15, 5.0 / voltage) if voltage and voltage > 0 else 0.2
    current_direction = ('discharging' if current_raw > current_deadband else
                         'charging' if current_raw < -current_deadband else 'standby') if current_raw is not None else 'unknown'
    power_direction = ('discharging' if signed_power_raw > 5 else
                        'charging' if signed_power_raw < -5 else 'standby') if signed_power_raw is not None else 'unknown'

    if split_conflict:
        direction = 'conflict'
    elif current_direction not in ('unknown', 'standby') and split_direction in ('charging', 'discharging') and current_direction != split_direction:
        direction = 'conflict'
    elif current_direction not in ('unknown', 'standby') and power_direction not in ('unknown', 'standby') and current_direction != power_direction:
        direction = 'conflict'
    elif current_direction == 'standby' and power_direction in ('charging', 'discharging'):
        direction = 'conflict'
    elif split_direction in ('charging', 'discharging'):
        direction = split_direction
    elif current_direction != 'unknown':
        direction = current_direction
    elif power_direction != 'unknown':
        direction = power_direction
    else:
        direction = 'unknown'

    signed_current = current_raw
    power_from_split = (float(discharge_raw or 0) - float(charge_raw or 0)) if (discharge_raw is not None or charge_raw is not None) else None
    signed_power = signed_power_raw if signed_power_raw is not None else power_from_split
    if signed_power is None and current_raw is not None and voltage is not None:
        signed_power = current_raw * voltage
    if signed_current is None and signed_power is not None and voltage is not None and voltage > 0:
        signed_current = signed_power / voltage
    if direction == 'conflict':
        signed_current = None
        signed_power = None
        quality = 'conflict'
    elif signed_current is not None and direction != 'unknown':
        quality = 'current'
    elif signed_power is not None and voltage is not None and direction != 'unknown':
        quality = 'power-derived-current'
    elif direction == 'standby':
        quality = 'standby'
    else:
        quality = 'direction-unconfirmed'
    # Remove tiny sensor noise around zero without changing the underlying raw fields.
    if signed_current is not None and abs(signed_current) <= current_deadband:
        signed_current = 0.0
    if signed_power is not None and abs(signed_power) <= 5:
        signed_power = 0.0
    return {
        'direction': direction,
        'signed_current_a': round(signed_current, 4) if signed_current is not None and math.isfinite(signed_current) else None,
        'signed_power_w': round(signed_power, 1) if signed_power is not None and math.isfinite(signed_power) else None,
        'voltage_v': voltage,
        'quality': quality,
        'has_current_sensor': current_raw is not None,
        'has_power_sensor': signed_power_raw is not None or power_from_split is not None,
    }


def _battery_parse_timestamp(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value or '').replace('Z', '+00:00'))
        if parsed.tzinfo is None:
            parsed = parsed.astimezone()
        return parsed
    except (TypeError, ValueError, OverflowError):
        return None


def _battery_manual_full_charge_evidence(sample_rows: list[dict[str, Any]], nominal_ah: float,
                                         nominal_v: float, float_voltage_v: float, taper_pct: float = 0.5,
                                         expected_model_version: str | None = None, expected_config_hash: str | None = None) -> dict[str, Any]:
    """Validate a user-attested completed GEL charge at the configured float voltage.

    Voltage is a gate for the manual action, never an SOC calculation. The float
    target is configurable because GEL charging specifications differ by battery
    family and MUST inverter model. Five fresh direct-current readings must show
    a stable float-level voltage and a conservative current taper for >=18 min.
    The user must still attest that the charger completed its normal programme.
    """
    rows = list(sample_rows or [])[:5]
    if len(rows) < 5:
        return {'available': False, 'reason': 'Need five recent battery samples before manual confirmation.'}
    rows = list(reversed(rows))
    taper_fraction = max(0.2, min(2.0, float(taper_pct or 0.5))) / 100.0
    taper_limit_a = max(0.5, min(3.0, float(nominal_ah or 250.0) * taper_fraction))
    float_target = float(float_voltage_v or (nominal_v or 24.0) * (27.4 / 24.0))
    voltage_floor = float_target - 0.4
    voltage_ceiling = float_target + 0.45
    times: list[datetime] = []
    voltages: list[float] = []
    map_hashes: set[str] = set()
    model_versions: set[str] = set()
    config_hashes: set[str] = set()
    for item in rows:
        stamp = _battery_parse_timestamp(item.get('sampled_at'))
        current = _battery_number(item.get('battery_signed_current_a'))
        raw_current = _battery_number(item.get('battery_current_a'))
        voltage = _battery_number(item.get('battery_voltage_v'))
        quality = str(item.get('battery_quality') or '')
        direction = str(item.get('battery_direction') or '')
        map_hash = str(item.get('battery_sensor_map_hash') or '')
        model_version = str(item.get('battery_model_version') or '')
        config_hash = str(item.get('battery_config_hash') or '')
        if stamp is None or current is None or raw_current is None or voltage is None:
            return {'available': False, 'reason': 'Fresh direct battery voltage and raw current-sensor readings are required.'}
        if quality not in ('current', 'standby'):
            return {'available': False, 'reason': 'Only direct battery-current samples can verify a charge taper; power-derived or conflicting readings are not accepted.'}
        if direction not in ('charging', 'standby') or current > 0.15:
            return {'available': False, 'reason': 'Battery must be charging or at standby, not discharging.'}
        if abs(current) > taper_limit_a:
            return {'available': False, 'reason': f'Battery current has not tapered yet (must be at or below {taper_limit_a:.1f} A).'}
        if not (voltage_floor <= voltage <= voltage_ceiling):
            return {'available': False, 'reason': f'Battery voltage is outside the configured float window ({voltage_floor:.1f}–{voltage_ceiling:.1f} V). Check the correct float setting for your inverter and GEL battery.'}
        if not map_hash:
            return {'available': False, 'reason': 'Battery sensor mapping is not identified; take fresh samples first.'}
        if expected_model_version and model_version != expected_model_version:
            return {'available': False, 'reason': 'These readings were recorded by an older estimator. Wait for five fresh samples from the current model.'}
        if expected_config_hash and config_hash != expected_config_hash:
            return {'available': False, 'reason': 'Battery settings changed during the evidence window. Wait for five fresh samples using the current settings.'}
        model_versions.add(model_version)
        config_hashes.add(config_hash)
        times.append(stamp)
        voltages.append(voltage)
        map_hashes.add(map_hash)
    now = datetime.now().astimezone()
    age = (now - times[-1]).total_seconds()
    if age < -60 or age > 900:
        return {'available': False, 'reason': 'Battery telemetry is stale. Wait for a fresh sample.'}
    if len(map_hashes) != 1:
        return {'available': False, 'reason': 'Battery sensor mapping changed during the evidence window; wait for a consistent set of samples.'}
    if expected_model_version and (model_versions != {expected_model_version}):
        return {'available': False, 'reason': 'The evidence window must contain only samples from the current estimator version.'}
    if expected_config_hash and (config_hashes != {expected_config_hash}):
        return {'available': False, 'reason': 'The evidence window must contain only samples from the current battery settings.'}
    gaps = [(times[i] - times[i-1]).total_seconds() for i in range(1, len(times))]
    span = (times[-1] - times[0]).total_seconds()
    if any(gap < 180 or gap > 420 for gap in gaps) or span < 1080:
        return {'available': False, 'reason': 'Need five consecutive samples spanning at least 18 minutes, about 3–7 minutes apart.'}
    if max(voltages) - min(voltages) > 0.45:
        return {'available': False, 'reason': 'Battery voltage is not stable enough during the float/taper window.'}
    return {
        'available': True,
        'reason': 'Five fresh direct-current samples show stable voltage near the configured float target and a low-current taper. User confirmation is still required.',
        'taper_limit_a': round(taper_limit_a, 2),
        'taper_limit_pct_of_rated_ah': round(taper_fraction * 100.0, 2),
        'float_target_v': round(float_target, 2),
        'voltage_floor_v': round(voltage_floor, 2),
        'voltage_ceiling_v': round(voltage_ceiling, 2),
        'window_minutes': round(span / 60.0, 1),
        'voltage_min_v': round(min(voltages), 2),
        'voltage_max_v': round(max(voltages), 2),
        'latest_current_a': round(_battery_number(rows[-1].get('battery_signed_current_a')) or 0.0, 2),
        'latest_at': times[-1].isoformat(timespec='seconds'),
    }


def _battery_soc_equivalent_delta_ah(previous_current_a: float, current_current_a: float,
                                    elapsed_seconds: float, nominal_capacity_ah: float, capacity_rate_hours: float,
                                    charge_efficiency_pct: float, peukert_exponent: float) -> float:
    """Convert terminal Ah into approximate configured-rate-equivalent SOC Ah.

    Positive current is discharge. Discharge uses Peukert's law relative to the
    current implied by the battery's configured rated-capacity time basis; negative
    charge current is multiplied by coulombic efficiency. The interval is divided into
    short midpoint slices so
    a sign change inside an interval does not cancel charge and discharge before
    applying the nonlinear Peukert correction.

    This is a lead-acid model prior, not a battery-specific electrochemical model.
    """
    values = (previous_current_a, current_current_a, elapsed_seconds, nominal_capacity_ah, capacity_rate_hours,
              charge_efficiency_pct, peukert_exponent)
    if not all(math.isfinite(float(v)) for v in values):
        raise ValueError('Non-finite battery integration input.')
    if elapsed_seconds <= 0 or nominal_capacity_ah <= 0 or not 5.0 <= capacity_rate_hours <= 100.0:
        raise ValueError('Battery integration interval and nominal capacity must be positive.')
    if not 70.0 <= charge_efficiency_pct <= 100.0 or not 1.0 <= peukert_exponent <= 1.5:
        raise ValueError('Battery model parameters are outside supported bounds.')

    reference_current_a = nominal_capacity_ah / capacity_rate_hours
    efficiency = charge_efficiency_pct / 100.0
    steps = max(1, min(60, int(math.ceil(elapsed_seconds / 30.0))))
    slice_hours = (elapsed_seconds / steps) / 3600.0
    total_equivalent_ah = 0.0
    for index in range(steps):
        midpoint_fraction = (index + 0.5) / steps
        current = previous_current_a + (current_current_a - previous_current_a) * midpoint_fraction
        if current > 0.0:
            rate_factor = max(0.05, current / reference_current_a) ** (peukert_exponent - 1.0)
            total_equivalent_ah += current * rate_factor * slice_hours
        elif current < 0.0:
            total_equivalent_ah += current * efficiency * slice_hours
    return total_equivalent_ah


def _battery_integration_config_hash(config: dict[str, Any]) -> str:
    """Fingerprint only parameters that affect SOC/capacity cycle interpretation."""
    material = {
        'nominal_ah': round(float(config.get('battery_nominal_ah') or 250.0), 3),
        'nominal_voltage_v': round(float(config.get('battery_nominal_voltage_v') or 24.0), 3),
        'reserve_soc_pct': round(float(config.get('battery_min_soc_pct') if config.get('battery_min_soc_pct') is not None else 50.0), 3),
        'charge_efficiency_pct': round(float(config.get('battery_charge_efficiency_pct') or 95.0), 3),
        'peukert_exponent': round(float(config.get('battery_peukert_exponent') or 1.25), 4),
        'capacity_rate_hours': round(float(config.get('battery_capacity_rate_hours') or 20.0), 2),
        'float_voltage_v': round(float(config.get('battery_float_voltage_v') or 27.4), 2),
        'charge_taper_pct': round(float(config.get('battery_charge_taper_pct') or 0.5), 3),
    }
    return hashlib.sha256(json.dumps(material, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()[:24]


def _battery_estimator_update(readings: dict[str, Any], previous_sample: dict[str, Any] | None,
                              stamp: str, curve_estimate: dict[str, Any] | None = None) -> dict[str, Any]:
    """Integrate signed battery current after a trustworthy user-confirmed SOC anchor.

    Terminal voltage is diagnostic only. No automatic voltage or current-taper event
    ever sets SOC to 100%. Charge-complete and reserve anchors are explicit user
    confirmations guarded by fresh telemetry. Capacity uses two separate reserve-
    safe cycles; one measured cycle is used as a provisional integration capacity.
    """
    config = _energy_config()
    nominal_ah = float(config.get('battery_nominal_ah') or 250.0)
    nominal_v = float(config.get('battery_nominal_voltage_v') or 24.0)
    min_soc = float(config.get('battery_min_soc_pct') if config.get('battery_min_soc_pct') is not None else 50.0)
    charge_efficiency = float(config.get('battery_charge_efficiency_pct') or 95.0)
    peukert = float(config.get('battery_peukert_exponent') or 1.25)
    capacity_rate_hours = float(config.get('battery_capacity_rate_hours') or 20.0)
    config_hash = _battery_integration_config_hash(config)
    flow = _energy_battery_flow(readings)
    battery_observed = bool(flow.get('voltage_v') is not None or flow.get('has_current_sensor') or flow.get('has_power_sensor'))
    if not battery_observed:
        snapshot = _battery_estimator_snapshot()
        return {'percentage': snapshot.get('soc_pct'), 'voltage_curve_pct': None,
                'direction': 'unknown', 'voltage_v': None, 'signed_current_a': None, 'signed_power_w': None,
                'quality': 'no-battery-telemetry', 'status': snapshot.get('status') or 'waiting_for_full_anchor',
                'note': 'No fresh battery telemetry in this sample; the last valid estimate is held.',
                'confidence_pct': snapshot.get('confidence_pct', 0),
                'learned_capacity_ah': snapshot.get('learned_capacity_ah'),
                'nominal_capacity_ah': snapshot.get('nominal_capacity_ah', nominal_ah),
                'capacity_confidence_pct': snapshot.get('capacity_confidence_pct', 0),
                'calibration_count': snapshot.get('calibration_count', 0),
                'full_cycles_equivalent': snapshot.get('full_cycles_equivalent', 0),
                'delta_ah': None, 'soc_delta_ah': None, 'correction_applied': False, 'seeded': False,
                'model_version': '', 'battery_config_hash': ''}

    sampled_at = _battery_parse_timestamp(stamp) or datetime.now().astimezone()
    previous_time = _battery_parse_timestamp((previous_sample or {}).get('sampled_at'))
    elapsed = (sampled_at - previous_time).total_seconds() if previous_time else None
    prev_signed_current = _battery_number((previous_sample or {}).get('battery_signed_current_a'))
    prev_quality = str((previous_sample or {}).get('battery_quality') or '')
    current_map_hash = _battery_sensor_map_fingerprint(readings)
    previous_map_hash = str((previous_sample or {}).get('battery_sensor_map_hash') or '')
    previous_model_version = str((previous_sample or {}).get('battery_model_version') or '')
    previous_config_hash = str((previous_sample or {}).get('battery_config_hash') or '')
    source_changed = previous_sample is not None and previous_map_hash != current_map_hash
    version_or_config_changed = previous_sample is not None and (previous_model_version != BATTERY_ESTIMATOR_MODEL_VERSION or previous_config_hash != config_hash)
    delta_ah = None                 # raw terminal Ah, positive = discharge
    soc_delta_ah = None             # efficiency/Peukert-adjusted configured-rate-equivalent Ah
    delta_kwh = 0.0
    good_interval = (not source_changed and not version_or_config_changed and elapsed is not None and 30 <= elapsed <= 900
                     and flow.get('signed_current_a') is not None and prev_signed_current is not None
                     and prev_quality in ('current', 'power-derived-current')
                     and flow.get('quality') in ('current', 'power-derived-current'))
    if good_interval:
        current_now = float(flow['signed_current_a'])
        delta_ah = ((prev_signed_current + current_now) / 2.0) * elapsed / 3600.0
        prev_power = _battery_number((previous_sample or {}).get('battery_power_w'))
        now_power = _battery_number(flow.get('signed_power_w'))
        if prev_power is not None and now_power is not None:
            delta_kwh = ((prev_power + now_power) / 2.0) * elapsed / 3_600_000.0

    with connect() as c:
        row = c.execute('SELECT * FROM ha_battery_estimator_state WHERE id=1').fetchone()
        if row is None:
            c.execute("""INSERT INTO ha_battery_estimator_state
                         (id,model_version,nominal_capacity_ah,learned_capacity_ah,battery_config_hash)
                         VALUES(1,?,?,?,?)""",
                      (BATTERY_ESTIMATOR_MODEL_VERSION, nominal_ah, nominal_ah, config_hash))
            row = c.execute('SELECT * FROM ha_battery_estimator_state WHERE id=1').fetchone()
        state = dict(row)
        stored_nominal = _battery_number(state.get('nominal_capacity_ah'))
        bank_changed = stored_nominal is not None and abs(stored_nominal - nominal_ah) > max(1.0, nominal_ah * 0.01)
        model_changed = str(state.get('model_version') or '') != BATTERY_ESTIMATOR_MODEL_VERSION
        prior_config_hash = str(state.get('battery_config_hash') or '')
        integration_config_changed = bool(prior_config_hash and prior_config_hash != config_hash)

        prior_anchor_quality = str(state.get('soc_anchor_quality') or 'unknown')
        old_soc = _battery_number(state.get('current_soc_pct'))
        # The only anchors worth carrying across the algorithm migration are
        # explicit user attestations. The old automatic taper proxy is discarded.
        explicit_anchor = prior_anchor_quality in ('user_confirmed_charge_complete',
                                                     'user_confirmed_full_charge',
                                                     'user_confirmed_reserve',
                                                     'external_sensor_provisional')
        anchor_quality = prior_anchor_quality
        if bank_changed:
            old_soc = None
            anchor_quality = 'unknown'
        elif model_changed:
            if not explicit_anchor:
                old_soc = None
                anchor_quality = 'unknown'
            else:
                # Preserve a human-attested state only as a provisional continuation:
                # the old release did not use the new efficiency/Peukert integration.
                anchor_quality = 'legacy_provisional'
        elif integration_config_changed:
            anchor_quality = 'configuration_changed_provisional' if old_soc is not None else 'unknown'

        reset_capacity = bank_changed or model_changed or integration_config_changed
        learned_ah = nominal_ah if reset_capacity else (_battery_number(state.get('learned_capacity_ah')) or nominal_ah)
        capacity_count = 0 if reset_capacity else int(state.get('calibration_count') or 0)
        capacity_conf = 0.0 if reset_capacity else float(state.get('capacity_confidence_pct') or 0.0)
        last_full_charge_at = None if reset_capacity else state.get('last_full_charge_at')
        cycle_start_at = None if reset_capacity else state.get('cycle_start_at')
        cycle_start_soc = None if reset_capacity else _battery_number(state.get('cycle_start_soc_pct'))
        cycle_discharge_ah = 0.0 if reset_capacity else max(0.0, _battery_number(state.get('cycle_discharge_ah')) or 0.0)
        cycle_reference_capacity_ah = (0.0 if reset_capacity or source_changed else
                                       (_battery_number(state.get('cycle_reference_capacity_ah')) or 0.0))
        if source_changed:
            cycle_start_at = None
            cycle_start_soc = None
            cycle_discharge_ah = 0.0
            cycle_reference_capacity_ah = 0.0

        # No automatic charge-taper proxy is allowed to reset SOC. Only the guarded
        # /confirm-full endpoint sets a full anchor after explicit user confirmation.
        new_soc = old_soc
        correction_applied = False
        seeded = False
        capacity_verified_before = capacity_count >= 2 and capacity_conf >= 50.0
        # After one qualifying cycle, use its measured configured-rate-equivalent candidate as a
        # provisional integration capacity. Publish usable kWh only after two cycles.
        default_integration_capacity_ah = learned_ah if capacity_count >= 1 else nominal_ah
        cycle_reference_ah = _battery_number(state.get('cycle_reference_capacity_ah'))
        integration_capacity_ah = (cycle_reference_ah if cycle_start_at and cycle_reference_ah and cycle_reference_ah > 0
                                    else default_integration_capacity_ah)
        # A cycle locks its Peukert reference at the full-charge anchor. This same
        # reference is saved with the cycle and used later to solve its C-rate-basis
        # capacity; changing reference halfway through a cycle would bias the result.
        # Never bridge a model/configuration reset with an interval computed under
        # the previous capacity basis.
        if good_interval and not reset_capacity:
            soc_delta_ah = _battery_soc_equivalent_delta_ah(
                float(prev_signed_current), float(flow['signed_current_a']), float(elapsed),
                max(20.0, float(integration_capacity_ah)), capacity_rate_hours, charge_efficiency, peukert)
        if new_soc is not None and soc_delta_ah is not None:
            new_soc = max(0.0, min(100.0, old_soc - (soc_delta_ah / max(20.0, integration_capacity_ah) * 100.0)))
        if new_soc is not None and cycle_start_at and soc_delta_ah is not None:
            cycle_discharge_ah = max(0.0, cycle_discharge_ah + soc_delta_ah)

        total_samples = (0 if reset_capacity else int(state.get('total_samples') or 0)) + 1
        valid_current_sample = flow.get('quality') == 'current' and flow.get('signed_current_a') is not None
        current_valid_samples = (0 if reset_capacity else int(state.get('current_valid_samples') or 0)) + (1 if valid_current_sample else 0)
        coverage = current_valid_samples / max(1, total_samples)
        if new_soc is None:
            confidence = 0.0
        else:
            confidence = min(55.0, 20.0 + min(25.0, current_valid_samples / 200.0 * 25.0) + coverage * 10.0)
            if anchor_quality in ('user_confirmed_charge_complete', 'user_confirmed_full_charge', 'user_confirmed_reserve'):
                confidence = min(75.0, confidence + 15.0)
            if anchor_quality in ('legacy_provisional', 'configuration_changed_provisional', 'external_sensor_provisional'):
                confidence = min(30.0, confidence)
            if flow.get('quality') in ('conflict', 'direction-unconfirmed'):
                confidence = max(0.0, confidence - 10.0)

        if new_soc is None:
            status = 'waiting_for_full_anchor'
            note = 'SOC is intentionally blank until a user-confirmed full-charge or reserve anchor is recorded. Voltage alone is diagnostic and never converted into SOC.'
        elif flow.get('quality') == 'conflict':
            status = 'sensor_conflict'
            note = 'Battery sensors disagree. Coulomb counting is paused until current and power directions agree.'
        elif source_changed:
            status = 'rebaselining'
            note = 'Battery sensor mapping changed. This interval and any active capacity cycle were discarded; integration resumes after a matching sample.'
        elif new_soc < min_soc:
            status = 'below_reserve'
            note = f'Estimated SOC is below the configured {min_soc:.0f}% reserve. Treat it cautiously; avoid further discharge and allow charging.'
        elif anchor_quality in ('legacy_provisional', 'configuration_changed_provisional'):
            status = 'provisional_soc'
            note = 'SOC is a provisional continuation from an earlier anchor/model. Confirm a fresh full charge before relying on it; confidence is limited.'
        elif anchor_quality == 'external_sensor_provisional':
            status = 'provisional_soc'
            note = 'SOC is being integrated from a user-approved Home Assistant SOC reference. It remains provisional until a confirmed full-charge anchor; capacity and battery health are unverified.'
        elif capacity_count >= 2 and capacity_conf >= 50:
            status = 'capacity_measured'
            note = 'SOC uses signed-current integration with a capacity estimate supported by two separate reserve-safe cycles.'
        elif anchor_quality in ('user_confirmed_charge_complete', 'user_confirmed_full_charge'):
            status = 'anchored_learning'
            note = 'A user-confirmed GEL charge-complete event anchors SOC at 100%. Capacity remains provisional until two separate reserve-safe cycles are recorded.'
        elif anchor_quality == 'user_confirmed_reserve':
            status = 'learning_capacity'
            note = f'SOC is anchored at your confirmed {min_soc:.0f}% reserve. Capacity remains provisional until two full-to-reserve cycles are recorded.'
        else:
            status = 'learning_capacity'
            note = 'SOC is tracked from the last user-confirmed anchor. Current usable capacity remains unverified.'

        day = sampled_at.date().isoformat()
        c.execute('DELETE FROM ha_battery_estimator_daily WHERE day=? AND model_version<>?', (day, BATTERY_ESTIMATOR_MODEL_VERSION))
        if reset_capacity:
            full_cycles = 0.0
        c.execute("""INSERT INTO ha_battery_estimator_daily(day,start_soc_pct,end_soc_pct,min_soc_pct,max_soc_pct,
                     sample_count,current_valid_samples,discharge_ah,charge_ah,discharge_kwh,charge_kwh,
                     voltage_observations,confidence_pct,learned_capacity_ah,model_version,updated_at)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                     ON CONFLICT(day) DO UPDATE SET
                     model_version=excluded.model_version,
                     start_soc_pct=COALESCE(ha_battery_estimator_daily.start_soc_pct,excluded.start_soc_pct),
                     end_soc_pct=excluded.end_soc_pct,
                     min_soc_pct=CASE WHEN ha_battery_estimator_daily.min_soc_pct IS NULL THEN excluded.min_soc_pct WHEN excluded.min_soc_pct IS NULL THEN ha_battery_estimator_daily.min_soc_pct ELSE MIN(ha_battery_estimator_daily.min_soc_pct,excluded.min_soc_pct) END,
                     max_soc_pct=CASE WHEN ha_battery_estimator_daily.max_soc_pct IS NULL THEN excluded.max_soc_pct WHEN excluded.max_soc_pct IS NULL THEN ha_battery_estimator_daily.max_soc_pct ELSE MAX(ha_battery_estimator_daily.max_soc_pct,excluded.max_soc_pct) END,
                     sample_count=ha_battery_estimator_daily.sample_count+1,
                     current_valid_samples=ha_battery_estimator_daily.current_valid_samples+excluded.current_valid_samples,
                     discharge_ah=ha_battery_estimator_daily.discharge_ah+excluded.discharge_ah,
                     charge_ah=ha_battery_estimator_daily.charge_ah+excluded.charge_ah,
                     discharge_kwh=ha_battery_estimator_daily.discharge_kwh+excluded.discharge_kwh,
                     charge_kwh=ha_battery_estimator_daily.charge_kwh+excluded.charge_kwh,
                     voltage_observations=ha_battery_estimator_daily.voltage_observations+excluded.voltage_observations,
                     confidence_pct=excluded.confidence_pct,learned_capacity_ah=excluded.learned_capacity_ah,updated_at=excluded.updated_at""", (
            day, new_soc, new_soc, new_soc, new_soc, 1,
            1 if valid_current_sample else 0,
            max(0.0, float(delta_ah or 0)), max(0.0, -float(delta_ah or 0)),
            max(0.0, float(delta_kwh or 0)), max(0.0, -float(delta_kwh or 0)),
            0, confidence, learned_ah, BATTERY_ESTIMATOR_MODEL_VERSION, stamp))

        full_cycles = float(state.get('full_cycles_equivalent') or 0.0)
        if reset_capacity:
            full_cycles = 0.0
        if soc_delta_ah is not None:
            full_cycles += max(0.0, soc_delta_ah) / max(20.0, integration_capacity_ah)
        c.execute("""UPDATE ha_battery_estimator_state SET model_version=?,nominal_capacity_ah=?,learned_capacity_ah=?,
                     capacity_confidence_pct=?,current_soc_pct=?,confidence_pct=?,status=?,updated_at=?,last_sampled_at=?,
                     last_learning_date=?,last_direction=?,cycle_start_soc_pct=?,cycle_start_at=?,cycle_discharge_ah=?,
                     calibration_count=?,total_samples=?,current_valid_samples=?,full_cycles_equivalent=?,last_calibration_at=?,
                     last_full_charge_at=?,soc_anchor_quality=?,notes=?,battery_config_hash=?,cycle_reference_capacity_ah=? WHERE id=1""", (
            BATTERY_ESTIMATOR_MODEL_VERSION, nominal_ah, learned_ah, capacity_conf,
            round(new_soc, 2) if new_soc is not None else None, round(confidence, 1), status, stamp, stamp,
            day, flow.get('direction') or 'unknown', cycle_start_soc, cycle_start_at, round(cycle_discharge_ah, 3),
            capacity_count, total_samples, current_valid_samples, round(full_cycles, 4), state.get('last_calibration_at'),
            last_full_charge_at, anchor_quality, note, config_hash, cycle_reference_capacity_ah))
        c.execute('DELETE FROM ha_battery_estimator_daily WHERE day < ?', ((sampled_at.date() - timedelta(days=180)).isoformat(),))
        c.execute('DELETE FROM ha_energy_samples WHERE sampled_at < ?', ((sampled_at.date() - timedelta(days=60)).isoformat(),))

    return {'percentage': round(new_soc, 1) if new_soc is not None else None,
            'voltage_curve_pct': None, 'direction': flow.get('direction'), 'voltage_v': flow.get('voltage_v'),
            'signed_current_a': flow.get('signed_current_a'), 'signed_power_w': flow.get('signed_power_w'),
            'quality': flow.get('quality'), 'status': status, 'note': note,
            'confidence_pct': round(confidence, 1), 'learned_capacity_ah': round(learned_ah, 1),
            'nominal_capacity_ah': round(nominal_ah, 1), 'capacity_confidence_pct': round(capacity_conf, 1),
            'calibration_count': capacity_count, 'full_cycles_equivalent': round(full_cycles, 3),
            'delta_ah': round(delta_ah, 5) if delta_ah is not None else None,
            'soc_delta_ah': round(soc_delta_ah, 5) if soc_delta_ah is not None else None,
            'correction_applied': correction_applied, 'seeded': seeded,
            'model_version': BATTERY_ESTIMATOR_MODEL_VERSION, 'battery_config_hash': config_hash}


def _battery_estimator_snapshot() -> dict[str, Any]:
    """Return separate charge, capacity and health evidence without inventing SOH."""
    config = _energy_config()
    state = one('SELECT * FROM ha_battery_estimator_state WHERE id=1') or {}
    nominal_ah = _battery_number(state.get('nominal_capacity_ah')) or float(config.get('battery_nominal_ah') or 250)
    candidate_ah = _battery_number(state.get('learned_capacity_ah')) or nominal_ah
    nominal_v = float(config.get('battery_nominal_voltage_v') or 24)
    min_soc = float(config.get('battery_min_soc_pct') if config.get('battery_min_soc_pct') is not None else 50)
    rated_reference = float(config.get('battery_usable_kwh') or 3)
    capacity_conf = float(state.get('capacity_confidence_pct') or 0)
    calibration_count = int(state.get('calibration_count') or 0)
    capacity_verified = calibration_count >= 2 and capacity_conf >= 50
    measured_usable = candidate_ah * nominal_v / 1000.0 * max(0.0, (100.0 - min_soc) / 100.0) if capacity_verified else None
    soc = _battery_number(state.get('current_soc_pct'))
    remaining_fraction = max(0.0, min(1.0, ((soc or 0) - min_soc) / max(1.0, 100.0 - min_soc))) if soc is not None else None
    remaining_usable = measured_usable * remaining_fraction if measured_usable is not None and remaining_fraction is not None else None
    last_sample = _battery_parse_timestamp(state.get('last_sampled_at'))
    sample_fresh = bool(last_sample and (datetime.now().astimezone() - last_sample).total_seconds() <= 900)
    reference_row = one('SELECT sampled_at,battery_soc_reference_pct,battery_soc_reference_entity FROM ha_energy_samples WHERE battery_soc_reference_pct IS NOT NULL ORDER BY sampled_at DESC,id DESC LIMIT 1') or {}
    reference_at = _battery_parse_timestamp(reference_row.get('sampled_at'))
    reference_age = (datetime.now().astimezone() - reference_at).total_seconds() if reference_at else None
    external_soc_fresh = bool(reference_age is not None and -60 <= reference_age <= 1800)
    external_soc_pct = _battery_number(reference_row.get('battery_soc_reference_pct')) if external_soc_fresh else None
    external_soc_entity = str(reference_row.get('battery_soc_reference_entity') or '')
    display_soc_pct = soc if soc is not None else external_soc_pct
    display_soc_source = 'xrob_coulomb_estimate' if soc is not None else 'home_assistant_reference' if external_soc_pct is not None else 'unavailable'
    cycle_ah = max(0.0, _battery_number(state.get('cycle_discharge_ah')) or 0.0)
    minimum_cycle_ah = max(10.0, nominal_ah * 0.05)
    reserve_confirmation_available = bool(state.get('cycle_start_at') and sample_fresh and cycle_ah >= minimum_cycle_ah)
    anchor_quality = str(state.get('soc_anchor_quality') or 'unknown')
    latest = one('SELECT battery_quality,battery_voltage_v,battery_signed_current_a,battery_direction FROM ha_energy_samples ORDER BY sampled_at DESC,id DESC LIMIT 1') or {}
    recent_anchor_samples = rows(
        '''SELECT sampled_at,battery_voltage_v,battery_current_a,battery_signed_current_a,battery_direction,
                  battery_quality,battery_sensor_map_hash,battery_model_version,battery_config_hash
           FROM ha_energy_samples ORDER BY sampled_at DESC,id DESC LIMIT 5'''
    )
    config_hash = _battery_integration_config_hash(config)
    manual_anchor_evidence = _battery_manual_full_charge_evidence(recent_anchor_samples, nominal_ah, nominal_v,
        float(config.get('battery_float_voltage_v') or 27.4), float(config.get('battery_charge_taper_pct') or 0.5),
        BATTERY_ESTIMATOR_MODEL_VERSION, config_hash)
    full_charge_confirmation_available = bool(manual_anchor_evidence.get('available') and not state.get('cycle_start_at'))
    capacity_cycle_history = rows('SELECT id,cycle_start_at,cycle_end_at,nominal_capacity_ah,reference_capacity_ah,measured_capacity_ah,reserve_soc_pct,accepted,variance_pct,notes FROM ha_battery_capacity_cycles ORDER BY cycle_end_at DESC LIMIT 10')
    return {
        'model_version': str(state.get('model_version') or BATTERY_ESTIMATOR_MODEL_VERSION),
        'soc_pct': round(soc, 1) if soc is not None else None,
        'external_soc_pct': round(external_soc_pct, 1) if external_soc_pct is not None else None,
        'external_soc_entity': external_soc_entity,
        'external_soc_fresh': external_soc_fresh,
        'external_soc_updated_at': reference_row.get('sampled_at') if external_soc_fresh else None,
        'display_soc_pct': round(display_soc_pct, 1) if display_soc_pct is not None else None,
        'display_soc_source': display_soc_source,
        'soc_kind': 'state_of_charge',
        'soc_anchor_quality': anchor_quality,
        'soc_is_provisional': anchor_quality in ('legacy_provisional', 'configuration_changed_provisional', 'external_sensor_provisional', 'unknown'),
        'confidence_pct': round(float(state.get('confidence_pct') or 0), 1),
        'confidence_semantics': 'telemetry coverage and anchor evidence; not SOC accuracy or battery health',
        'status': str(state.get('status') or 'waiting_for_full_anchor'),
        'status_note': str(state.get('notes') or 'Waiting for a validated SOC anchor.'),
        'direction': str(state.get('last_direction') or 'unknown'),
        'nominal_voltage_v': nominal_v,
        'nominal_capacity_ah': round(nominal_ah, 1),
        'learned_capacity_ah': round(candidate_ah, 1) if capacity_verified else None,
        'capacity_candidate_ah': round(candidate_ah, 1),
        'capacity_confidence_pct': round(capacity_conf, 1),
        'configured_usable_kwh': round(rated_reference, 2),
        'rated_reference_usable_kwh': round(rated_reference, 2),
        'estimated_usable_kwh': round(measured_usable, 2) if measured_usable is not None else None,
        'remaining_usable_kwh': round(remaining_usable, 2) if remaining_usable is not None else None,
        'capacity_verified': capacity_verified,
        'capacity_status': 'measured' if capacity_verified else 'unverified',
        'capacity_status_note': ('Based on two consistent user-confirmed reserve-safe cycles.' if capacity_verified else
                                 'Current capacity is unverified. The rated-new reference is not used as live capacity.'),
        'capacity_cycle_history': capacity_cycle_history,
        'battery_health_pct': round(candidate_ah / nominal_ah * 100.0, 1) if capacity_verified and nominal_ah > 0 else None,
        'battery_health_status': 'estimated_from_measured_capacity' if capacity_verified else 'unverified',
        'reserve_soc_pct': min_soc,
        'calibration_count': calibration_count,
        'cycle_discharge_ah': round(cycle_ah, 2),
        'cycle_reference_capacity_ah': round(float(state.get('cycle_reference_capacity_ah') or 0), 2) or None,
        'minimum_reserve_cycle_ah': round(minimum_cycle_ah, 2),
        'reserve_confirmation_available': reserve_confirmation_available,
        'full_charge_confirmation_available': full_charge_confirmation_available,
        'full_charge_confirmation_method': 'user_attested_completion_at_configured_float_voltage_with_sustained_low_current_evidence',
        'charge_efficiency_pct': float(config.get('battery_charge_efficiency_pct') or 95),
        'charge_taper_pct_of_rated_ah': float(config.get('battery_charge_taper_pct') or 0.5),
        'peukert_exponent': float(config.get('battery_peukert_exponent') or 1.25),
        'float_voltage_target_v': float(config.get('battery_float_voltage_v') or 27.4),
        'capacity_reference_rate_hours': float(config.get('battery_capacity_rate_hours') or 20.0),
        'full_charge_confirmation_note': ('A full-charge anchor already exists for this cycle. Record the normal reserve first.' if state.get('cycle_start_at') else str(manual_anchor_evidence.get('reason') or 'Waiting for recent samples.')),
        'full_charge_confirmation_evidence': {k: v for k, v in manual_anchor_evidence.items() if k not in ('available', 'reason')},
        'cycle_start_at': state.get('cycle_start_at'),
        'last_full_charge_at': state.get('last_full_charge_at'),
        'last_calibration_at': state.get('last_calibration_at'),
        'full_cycles_equivalent': round(float(state.get('full_cycles_equivalent') or 0), 2),
        'total_samples': int(state.get('total_samples') or 0),
        'current_valid_samples': int(state.get('current_valid_samples') or 0),
        'last_sampled_at': state.get('last_sampled_at'),
        'last_learning_date': state.get('last_learning_date'),
        'learning_mode': 'signed_current_integration_with_confirmed_anchors',
        'capacity_source': 'measured_cycles' if capacity_verified else 'unverified',
    }


async def _ha_read_all_states() -> list[dict[str, Any]]:
    value = await _ha_core_request('GET', 'states')
    return value if isinstance(value, list) else []




async def _capture_energy_sample(states: list[dict[str, Any]] | None = None, force: bool = False) -> dict[str, Any] | None:
    if not _ha_api_ready():
        return None
    if states is None:
        states = await _ha_read_all_states()
    candidates = _energy_sensor_candidates(states)
    saved = _energy_config()
    detected = _detect_energy_sensors(candidates)
    config = {field: saved.get(field) or detected.get(field, '') for field in ENERGY_SENSOR_FIELDS}
    grid_import_sign = str(saved.get('grid_import_sign') or 'negative')
    by_id = {str(item.get('entity_id')): item for item in states if item.get('entity_id')}
    readings = {field: _energy_read_value(by_id, str(config.get(field) or ''), field) for field in ENERGY_SENSOR_FIELDS}
    now = datetime.now().astimezone()
    readings['entities'] = config.copy()
    readings['sensor_meta'] = {
        field: _energy_sensor_freshness(by_id.get(str(config.get(field) or '')),
                                        str(config.get(field) or ''), field, now)
        for field in ('battery_voltage', 'battery_current', 'battery_soc', 'battery_charging_power', 'battery_discharging_power', 'battery_power')
    }
    battery_curve_estimate = _energy_battery_voltage_soc_estimate(readings, now)
    stamp = now.isoformat(timespec='seconds')
    previous = one('SELECT * FROM ha_energy_samples ORDER BY sampled_at DESC,id DESC LIMIT 1')
    if previous and not force:
        try:
            previous_time = datetime.fromisoformat(str(previous['sampled_at']))
            if (now - previous_time).total_seconds() < 240:
                return previous
        except (TypeError, ValueError):
            pass
    pv_delta = load_delta = grid_import_delta = grid_export_delta = 0.0
    if previous:
        try:
            previous_time = datetime.fromisoformat(str(previous['sampled_at']))
            elapsed = (now - previous_time).total_seconds()
            if 30 <= elapsed <= 900 and previous_time.date() == now.date():
                hours_divisor = 3_600_000.0
                for previous_key, current_value, source_key, config_key in (
                    ('pv_power_w', readings.get('pv_power'), 'pv_sensor_id', 'pv_power'),
                    ('load_power_w', readings.get('load_power'), 'load_sensor_id', 'load_power'),
                    ('grid_power_w', readings.get('grid_power'), 'grid_sensor_id', 'grid_power'),
                ):
                    old_value = previous.get(previous_key)
                    current_source = str(config.get(config_key) or '')
                    previous_source = str(previous.get(source_key) or '')
                    # Never integrate across a sensor remap; that would blend readings
                    # from different devices into one misleading energy estimate.
                    if not current_source or current_source != previous_source:
                        continue
                    if old_value is None or current_value is None:
                        continue
                    old_value = float(old_value)
                    if previous_key == 'grid_power_w':
                        prior_polarity = str(previous.get('grid_import_polarity') or 'negative')
                        if prior_polarity != grid_import_sign or not bool(previous.get('grid_valid')):
                            continue
                        grid_import_delta, grid_export_delta = _integrate_signed_grid_power(old_value, float(current_value), elapsed, grid_import_sign)
                    else:
                        old_value, current_value = max(0.0, old_value), max(0.0, float(current_value))
                        increment = ((old_value + current_value) / 2.0) * elapsed / hours_divisor
                        if previous_key == 'pv_power_w': pv_delta = increment
                        else: load_delta = increment
        except (TypeError, ValueError, OverflowError):
            pass
    if not any(readings.get(key) is not None for key in ('pv_power', 'load_power', 'grid_power', 'battery_voltage', 'battery_current', 'battery_charging_power', 'battery_discharging_power', 'battery_power')):
        return None
    battery_estimate = _battery_estimator_update(readings, previous, stamp, battery_curve_estimate)
    readings['battery_voltage_soc_estimate'] = battery_curve_estimate
    readings['battery_soc_estimate_pct'] = battery_estimate.get('percentage')
    flow = _energy_battery_flow(readings)
    with connect() as c:
        c.execute('''INSERT OR REPLACE INTO ha_energy_samples
            (sampled_at,pv_power_w,load_power_w,grid_power_w,grid_import_polarity,battery_soc_pct,battery_soc_reference_pct,battery_soc_reference_entity,battery_voltage_v,battery_current_a,
             battery_power_w,battery_signed_current_a,battery_voltage_soc_pct,battery_ah_delta,battery_soc_delta_ah,battery_model_version,battery_config_hash,battery_direction,battery_quality,
             battery_sensor_map_hash,pv_delta_kwh,load_delta_kwh,grid_import_delta_kwh,grid_export_delta_kwh,pv_valid,load_valid,grid_valid,
             pv_sensor_id,load_sensor_id,grid_sensor_id)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''', (
            stamp, readings.get('pv_power'), readings.get('load_power'), readings.get('grid_power'), grid_import_sign,
            readings.get('battery_soc_estimate_pct'),
            readings.get('battery_soc') if readings.get('sensor_meta', {}).get('battery_soc', {}).get('status') == 'fresh' else None,
            str(config.get('battery_soc') or ''), readings.get('battery_voltage'), readings.get('battery_current'),
            flow.get('signed_power_w'), flow.get('signed_current_a'), battery_curve_estimate.get('percentage'),
            battery_estimate.get('delta_ah'), battery_estimate.get('soc_delta_ah'), battery_estimate.get('model_version') or '', battery_estimate.get('battery_config_hash') or '', flow.get('direction'), flow.get('quality'),
            _battery_sensor_map_fingerprint(readings), round(pv_delta, 6), round(load_delta, 6), round(grid_import_delta, 6), round(grid_export_delta, 6),
            int(readings.get('pv_power') is not None), int(readings.get('load_power') is not None),
            int(readings.get('grid_power') is not None),
            str(config.get('pv_power') or ''), str(config.get('load_power') or ''), str(config.get('grid_power') or ''),
        ))
    return one('SELECT * FROM ha_energy_samples WHERE sampled_at=?', (stamp,))


async def _energy_sampler_loop() -> None:
    while True:
        _worker_heartbeat('energy-sampler', phase='sampling')
        success = True
        try:
            if _ha_api_ready():
                await _capture_energy_sample(force=True)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            success = False
            _worker_mark_error('energy-sampler', exc, phase='sample-error')
            _record_system_event('warning', 'energy-monitor', 'Home Assistant energy sample failed.', f'{type(exc).__name__}: {str(exc)[:300]}')
            _LOGGER.warning('Home Assistant energy sample failed: %s', exc)
        await _worker_sleep('energy-sampler', 300, last_cycle_succeeded=success)



def _energy_power_history(hours: int = 12) -> list[dict[str, Any]]:
    """Return recent sampled PV/load/grid power in chronological order."""
    local_now = datetime.now().astimezone()
    history_rows = rows("SELECT sampled_at,pv_power_w,load_power_w,grid_power_w,grid_import_polarity,battery_power_w,battery_soc_pct,battery_voltage_v,battery_direction "
                        "FROM ha_energy_samples ORDER BY sampled_at DESC,id DESC LIMIT 500")
    cutoff = local_now - timedelta(hours=max(1, min(48, int(hours))))
    history: list[dict[str, Any]] = []
    for sample in reversed(history_rows):
        try:
            sample_time = datetime.fromisoformat(str(sample.get('sampled_at') or ''))
            if sample_time.tzinfo is None:
                sample_time = sample_time.astimezone()
            if sample_time < cutoff:
                continue
            history.append({
                'sampled_at': str(sample.get('sampled_at') or ''),
                'pv_power_w': round(float(sample['pv_power_w']), 1) if sample.get('pv_power_w') is not None else None,
                'load_power_w': round(float(sample['load_power_w']), 1) if sample.get('load_power_w') is not None else None,
                # Preserve the raw signed grid reading. Clamping negative values to
                # zero made the history graph falsely report 0 W import when the
                # integration may actually be reporting export or another sign convention.
                'grid_power_w': round(float(sample['grid_power_w']), 1) if sample.get('grid_power_w') is not None else None,
                'grid_import_polarity': str(sample.get('grid_import_polarity') or 'negative'),
                'battery_power_w': round(float(sample['battery_power_w']), 1) if sample.get('battery_power_w') is not None else None,
                'battery_soc_pct': round(float(sample['battery_soc_pct']), 1) if sample.get('battery_soc_pct') is not None else None,
                'battery_voltage_v': round(float(sample['battery_voltage_v']), 2) if sample.get('battery_voltage_v') is not None else None,
                'battery_direction': str(sample.get('battery_direction') or ''),
            })
        except (TypeError, ValueError, OverflowError):
            continue
    return history


def _energy_daily_history(days: int = 14) -> list[dict[str, Any]]:
    today = datetime.now().astimezone().date()
    start = today - timedelta(days=max(1, days - 1))
    values = rows('''SELECT substr(sampled_at,1,10) AS day,
                            ROUND(SUM(pv_delta_kwh),4) AS pv_kwh,
                            ROUND(SUM(load_delta_kwh),4) AS load_kwh,
                            ROUND(SUM(grid_import_delta_kwh),4) AS grid_import_kwh,
                            ROUND(SUM(grid_export_delta_kwh),4) AS grid_export_kwh,
                            COUNT(*) AS samples,
                            SUM(pv_valid) AS pv_samples,
                            SUM(load_valid) AS load_samples,
                            SUM(grid_valid) AS grid_samples
                     FROM ha_energy_samples WHERE sampled_at>=? GROUP BY substr(sampled_at,1,10) ORDER BY day''',
                  (start.isoformat(),))
    by_day = {item['day']: item for item in values}
    result = []
    for offset in range(days - 1, -1, -1):
        day = (today - timedelta(days=offset)).isoformat()
        item = by_day.get(day) or {'day': day, 'pv_kwh': 0.0, 'load_kwh': 0.0, 'grid_import_kwh': 0.0, 'grid_export_kwh': 0.0, 'samples': 0, 'pv_samples': 0, 'load_samples': 0, 'grid_samples': 0}
        result.append({key: item.get(key) for key in ('day','pv_kwh','load_kwh','grid_import_kwh','grid_export_kwh','samples','pv_samples','load_samples','grid_samples')})
    return result


_SOLAR_FORECAST_API = 'https://api.open-meteo.com/v1/forecast'


def _solar_timezone() -> ZoneInfo:
    """Return the configured IANA timezone for weather timestamps and solar days."""
    zone_name = (os.getenv('TZ') or 'Africa/Casablanca').strip() or 'Africa/Casablanca'
    try:
        return ZoneInfo(zone_name)
    except (ZoneInfoNotFoundError, ValueError):
        _LOGGER.warning('Invalid XROB timezone %r; using Africa/Casablanca for solar calculations.', zone_name)
        return ZoneInfo('Africa/Casablanca')


def _solar_now() -> datetime:
    return datetime.now(_solar_timezone())


def _solar_cloud_band(cloud_cover: float | None) -> str:
    if cloud_cover is None:
        return 'mixed'
    if cloud_cover <= 25:
        return 'clear'
    if cloud_cover <= 65:
        return 'mixed'
    return 'cloudy'


def _open_meteo_azimuth(xrob_azimuth_deg: float) -> float:
    """Convert XROB's compass bearing (0=N, 90=E, 180=S) to Open-Meteo's convention.

    Open-Meteo defines 0° as south, -90° as east, +90° as west and ±180° as north.
    XROB retains its established user-facing convention and converts only at the API boundary.
    """
    try:
        value = float(xrob_azimuth_deg)
    except (TypeError, ValueError, OverflowError):
        value = 180.0
    if not math.isfinite(value):
        value = 180.0
    value %= 360.0
    return round((value % 360.0) - 180.0, 3)


def _invalidate_solar_estimator(reason: str = 'solar configuration changed') -> dict[str, Any]:
    """Retire derived forecasts/calibration without deleting measured PV history."""
    reset_at = _solar_now().isoformat(timespec='seconds')
    with connect() as c:
        stale_count = int(c.execute('SELECT COUNT(*) FROM ha_solar_forecasts WHERE model_version=?',
                                    (SOLAR_ESTIMATOR_MODEL_VERSION,)).fetchone()[0])
        band_count = int(c.execute('SELECT COUNT(*) FROM ha_solar_learning').fetchone()[0])
        c.execute("UPDATE ha_solar_forecasts SET model_version=? WHERE model_version=?",
                  ('legacy-' + SOLAR_ESTIMATOR_MODEL_VERSION, SOLAR_ESTIMATOR_MODEL_VERSION))
        c.execute('DELETE FROM ha_solar_learning')
        c.execute('''INSERT INTO ha_solar_estimator_state(id,reset_at,model_version) VALUES(1,?,?)
                     ON CONFLICT(id) DO UPDATE SET reset_at=excluded.reset_at,model_version=excluded.model_version''',
                  (reset_at, SOLAR_ESTIMATOR_MODEL_VERSION))
    _record_system_event('info', 'solar-estimator', 'Solar estimator calibration invalidated.',
                         f'{reason}; retired {stale_count} derived forecasts and {band_count} calibration bands. Raw measurements were preserved.')
    return {'reset_at': reset_at, 'retired_forecasts': stale_count, 'cleared_learning_bands': band_count}


# Do not let a handful of measured hours overfit a weather band. Six
# completed, sufficiently sampled hours are the minimum before a correction
# is trusted and reported as calibrated.
SOLAR_MIN_SAMPLES_PER_CLOUD_BAND = 6


def _solar_learning_factor(cloud_band: str) -> tuple[float, int, float | None]:
    row = one('SELECT correction_factor,sample_count,mae_percent FROM ha_solar_learning WHERE cloud_band=?', (cloud_band,))
    sample_count = int(row['sample_count'] or 0) if row else 0
    if not row or sample_count < SOLAR_MIN_SAMPLES_PER_CLOUD_BAND:
        return 1.0, sample_count, float(row['mae_percent']) if row and row['mae_percent'] is not None else None
    return max(0.65, min(1.35, float(row['correction_factor']))), sample_count, float(row['mae_percent']) if row['mae_percent'] is not None else None


def _solar_estimator_reset_at() -> datetime | None:
    row = one('SELECT reset_at FROM ha_solar_estimator_state WHERE id=1')
    if not row or not row.get('reset_at'):
        return None
    try:
        value = datetime.fromisoformat(str(row['reset_at']))
        return value.replace(tzinfo=_solar_timezone()) if value.tzinfo is None else value.astimezone(_solar_timezone())
    except (TypeError, ValueError, OverflowError):
        return None


def _solar_updated_correction(old_factor: float, old_count: int, observed_ratio: float) -> float:
    """Use a bounded, diminishing learning rate so early outliers cannot dominate."""
    try:
        factor = float(old_factor)
        ratio = float(observed_ratio)
    except (TypeError, ValueError, OverflowError):
        factor, ratio = 1.0, 1.0
    if not math.isfinite(factor):
        factor = 1.0
    if not math.isfinite(ratio):
        ratio = 1.0
    count = max(0, int(old_count or 0))
    factor = max(0.65, min(1.35, factor))
    ratio = max(0.25, min(1.8, ratio))
    learning_rate = max(0.035, min(0.16, 0.16 / math.sqrt(count + 1)))
    return max(0.65, min(1.35, factor + learning_rate * (ratio - factor)))


def _settle_solar_forecast_learning() -> int:
    '''Compare completed forecast hours with sampled PV energy; update gentle per-cloud calibration.'''
    now = _solar_now()
    reset_at = _solar_estimator_reset_at()
    pv_sensor_id = str(_energy_config().get('pv_power') or '')
    if not pv_sensor_id:
        return 0
    pending_sql = '''SELECT target_hour,cloud_cover_pct,predicted_kwh FROM ha_solar_forecasts
                     WHERE learned_at IS NULL AND julianday(target_hour)<julianday(?) AND model_version=?'''
    pending_params: list[Any] = [now.isoformat(timespec='minutes'), SOLAR_ESTIMATOR_MODEL_VERSION]
    if reset_at is not None:
        # Open-Meteo hourly GTI at target_hour describes (target_hour-1h,target_hour].
        # Require the full preceding hour to start after the new-model reset boundary.
        pending_sql += ' AND julianday(target_hour)>=julianday(?) + (1.0/24.0)'
        pending_params.append(reset_at.astimezone(now.tzinfo).isoformat(timespec='seconds'))
    pending_sql += ' ORDER BY julianday(target_hour) LIMIT 96'
    pending = rows(pending_sql, tuple(pending_params))
    settled = 0
    for item in pending:
        try:
            # Open-Meteo timestamps label the END of the preceding-hour mean.
            # A row labelled 10:00 therefore describes the measured interval
            # (09:00,10:00], not (10:00,11:00].
            end = datetime.fromisoformat(str(item['target_hour']))
            start = end - timedelta(hours=1)
            if reset_at is not None and start.astimezone(now.tzinfo) < reset_at.astimezone(now.tzinfo):
                continue
        except (TypeError, ValueError, OverflowError):
            continue
        # Compare instants, not timestamp strings: samples may be UTC while the
        # forecast is in the configured IANA timezone. Each energy delta belongs
        # to the interval ending at sampled_at, so use (hour_start, hour_end].
        sample = one('''SELECT COALESCE(SUM(pv_delta_kwh),0) AS actual,COUNT(*) AS n,
                             MIN(julianday(sampled_at)) AS first_jd,MAX(julianday(sampled_at)) AS last_jd,
                             julianday(?) AS start_jd,julianday(?) AS end_jd
                        FROM ha_energy_samples WHERE julianday(sampled_at)>julianday(?)
                          AND julianday(sampled_at)<=julianday(?) AND pv_valid=1 AND pv_sensor_id=?''',
                     (start.isoformat(timespec='seconds'), end.isoformat(timespec='seconds'),
                      start.isoformat(timespec='seconds'), end.isoformat(timespec='seconds'), pv_sensor_id))
        count = int(sample['n'] or 0) if sample else 0
        if not sample or sample.get('first_jd') is None or sample.get('last_jd') is None:
            continue
        try:
            # Julian-day arithmetic is timezone-offset aware in SQLite. The first
            # stored delta covers the five minutes before its timestamp.
            first_jd = float(sample['first_jd'])
            last_jd = float(sample['last_jd'])
            start_jd = float(sample['start_jd'])
            end_jd = float(sample['end_jd'])
            coverage_seconds = (last_jd - first_jd) * 86400.0 + 300.0
            start_gap_seconds = (first_jd - start_jd) * 86400.0 - 300.0
            end_gap_seconds = (end_jd - last_jd) * 86400.0
        except (TypeError, ValueError, OverflowError, KeyError):
            continue
        # Only calibrate near-complete hours. A short cloud of readings must not
        # be compared with a full-hour forecast as that would train the model low.
        if count < 10 or coverage_seconds < 50 * 60 or start_gap_seconds > 10 * 60 or end_gap_seconds > 5 * 60:
            continue
        actual = max(0.0, float(sample['actual'] or 0)) * (3600.0 / coverage_seconds)
        predicted = max(0.0, float(item['predicted_kwh'] or 0))
        band = _solar_cloud_band(float(item['cloud_cover_pct']) if item['cloud_cover_pct'] is not None else None)
        with connect() as c:
            c.execute('''UPDATE ha_solar_forecasts SET actual_kwh=?,actual_sample_count=?,learned_at=?
                         WHERE target_hour=? AND learned_at IS NULL AND model_version=?''',
                      (round(actual, 5), count, now.isoformat(timespec='seconds'), item['target_hour'], SOLAR_ESTIMATOR_MODEL_VERSION))
            if c.execute('SELECT changes()').fetchone()[0] == 0:
                continue
            if predicted >= 0.08:
                old = c.execute('SELECT correction_factor,sample_count,mae_percent FROM ha_solar_learning WHERE cloud_band=?', (band,)).fetchone()
                old_factor = float(old['correction_factor']) if old else 1.0
                old_count = int(old['sample_count'] or 0) if old else 0
                old_mae = float(old['mae_percent'] or 0) if old else 0.0
                observed_ratio = actual / predicted
                # Adaptive bounded update: early evidence matters, then the model
                # becomes progressively more stable as complete hours accumulate.
                new_factor = _solar_updated_correction(old_factor, old_count, observed_ratio)
                error_pct = min(500.0, abs(actual - predicted) / max(actual, 0.05) * 100.0)
                new_count = old_count + 1
                new_mae = error_pct if old_count == 0 else (old_mae * old_count + error_pct) / new_count
                c.execute('''INSERT INTO ha_solar_learning(cloud_band,correction_factor,sample_count,mae_percent,updated_at)
                             VALUES(?,?,?,?,?) ON CONFLICT(cloud_band) DO UPDATE SET
                             correction_factor=excluded.correction_factor,sample_count=excluded.sample_count,
                             mae_percent=excluded.mae_percent,updated_at=excluded.updated_at''',
                          (band, round(new_factor, 5), new_count, round(new_mae, 2), now.isoformat(timespec='seconds')))
        settled += 1
    return settled


async def _fetch_and_store_solar_forecast() -> dict[str, Any]:
    import httpx
    config = _energy_config()
    solar_tz = _solar_timezone()
    timezone = solar_tz.key
    params = {
        'latitude': config['location_lat'], 'longitude': config['location_lon'],
        'hourly': 'global_tilted_irradiance,shortwave_radiation,cloud_cover,temperature_2m',
        'tilt': config['pv_panel_tilt_deg'], 'azimuth': _open_meteo_azimuth(config['pv_panel_azimuth_deg']),
        'forecast_days': 3, 'timezone': timezone,
    }
    async with httpx.AsyncClient(timeout=18.0, follow_redirects=True) as client:
        response = await client.get(_SOLAR_FORECAST_API, params=params,
                                    headers={'User-Agent': f'XROB-Assistant/{APP_VERSION}'})
        response.raise_for_status()
        payload = response.json()
    hourly = payload.get('hourly') or {}
    times = hourly.get('time') or []
    irradiance_values = hourly.get('global_tilted_irradiance') or hourly.get('shortwave_radiation') or []
    clouds = hourly.get('cloud_cover') or []
    temperatures = hourly.get('temperature_2m') or []
    if not times or not irradiance_values:
        raise RuntimeError('Weather service returned no hourly solar irradiance data.')
    now = _solar_now()
    reset_at = _solar_estimator_reset_at()
    if reset_at is not None:
        reset_at = reset_at.astimezone(solar_tz)
    capacity = float(config['pv_capacity_kw'])
    performance = float(config['pv_performance_ratio'])
    fetched = now.isoformat(timespec='seconds')
    stored = 0
    with connect() as c:
        for index, stamp in enumerate(times):
            try:
                target = datetime.fromisoformat(str(stamp))
                if target.tzinfo is None:
                    target = target.replace(tzinfo=solar_tz)
                else:
                    target = target.astimezone(solar_tz)
                # Open-Meteo hourly GTI at `target` is the mean for the
                # preceding hour. Do not keep a partial hour that overlaps a
                # calibration reset; its interval start must be after reset_at.
                interval_start = target - timedelta(hours=1)
                if reset_at is not None and interval_start < reset_at:
                    continue
                target_key = target.isoformat(timespec='minutes')
                irradiance = float(irradiance_values[index]) if index < len(irradiance_values) and irradiance_values[index] is not None else None
                cloud = float(clouds[index]) if index < len(clouds) and clouds[index] is not None else None
                temp = float(temperatures[index]) if index < len(temperatures) and temperatures[index] is not None else None
            except (TypeError, ValueError, OverflowError):
                continue
            if irradiance is None or not math.isfinite(irradiance):
                continue
            irradiance = max(0.0, min(1400.0, irradiance))
            cloud = max(0.0, min(100.0, cloud)) if cloud is not None and math.isfinite(cloud) else None
            temp = temp if temp is not None and math.isfinite(temp) else None
            temp_factor = max(0.80, min(1.02, 1.0 - (0.004 * ((temp if temp is not None else 25.0) - 25.0))))
            base_kw = min(capacity * 1.05, max(0.0, capacity * (irradiance / 1000.0) * performance * temp_factor))
            base_kwh = base_kw  # hourly mean kW integrated over one hour equals kWh
            band = _solar_cloud_band(cloud)
            factor, _n, _mae = _solar_learning_factor(band)
            predicted = min(capacity * 1.05, max(0.0, base_kwh * factor))
            c.execute('''INSERT INTO ha_solar_forecasts(target_hour,fetched_at,cloud_cover_pct,irradiance_wm2,
                         temperature_c,base_kwh,correction_factor,predicted_kwh,model_version)
                         VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(target_hour) DO UPDATE SET
                         fetched_at=excluded.fetched_at,cloud_cover_pct=excluded.cloud_cover_pct,
                         irradiance_wm2=excluded.irradiance_wm2,temperature_c=excluded.temperature_c,
                         base_kwh=excluded.base_kwh,correction_factor=excluded.correction_factor,
                         predicted_kwh=excluded.predicted_kwh,model_version=excluded.model_version
                         WHERE ha_solar_forecasts.learned_at IS NULL OR ha_solar_forecasts.model_version<>excluded.model_version''',
                      (target_key, fetched, cloud, irradiance, temp, round(base_kwh, 5), round(factor, 5), round(predicted, 5), SOLAR_ESTIMATOR_MODEL_VERSION))
            stored += 1
        c.execute('DELETE FROM ha_solar_forecasts WHERE julianday(target_hour)<julianday(?)', ((now - timedelta(days=90)).isoformat(timespec='minutes'),))
    return {'fetched_at': fetched, 'stored_hours': stored, 'timezone': timezone, 'source': 'Open-Meteo'}


def _solar_forecast_payload(error: str = '') -> dict[str, Any]:
    now = _solar_now()
    tomorrow_date = now.date() + timedelta(days=1)
    tomorrow = tomorrow_date.isoformat()
    tomorrow_start = datetime.combine(tomorrow_date, time.min, tzinfo=now.tzinfo)
    tomorrow_end = tomorrow_start + timedelta(days=1)
    forecast_rows = rows('''SELECT target_hour,cloud_cover_pct,irradiance_wm2,temperature_c,
                           base_kwh,correction_factor,predicted_kwh,actual_kwh,actual_sample_count,learned_at,fetched_at
                           FROM ha_solar_forecasts WHERE julianday(target_hour)>julianday(?)
                             AND julianday(target_hour)<=julianday(?) AND model_version=?
                           ORDER BY julianday(target_hour)''',
                         (tomorrow_start.isoformat(timespec='minutes'), tomorrow_end.isoformat(timespec='minutes'), SOLAR_ESTIMATOR_MODEL_VERSION))
    learning_rows = rows('SELECT cloud_band,sample_count,mae_percent,correction_factor FROM ha_solar_learning ORDER BY cloud_band')
    samples = sum(int(item['sample_count'] or 0) for item in learning_rows)
    calibrated_bands = sum(1 for item in learning_rows if int(item['sample_count'] or 0) >= SOLAR_MIN_SAMPLES_PER_CLOUD_BAND)
    reset_row = one('SELECT reset_at FROM ha_solar_estimator_state WHERE id=1')
    reset_at_text = str(reset_row.get('reset_at') or '') if reset_row else ''
    mae = None  # Calculated from verified daylight hours below, not band-training averages.
    hours = []
    for item in forecast_rows:
        try:
            target = datetime.fromisoformat(item['target_hour'])
            interval_start = target - timedelta(hours=1)
            label = interval_start.strftime('%H:%M')
        except (TypeError, ValueError):
            interval_start = None
            label = str(item['target_hour'])[-5:]
        hours.append({'time': label, 'target_hour': item['target_hour'],
                      'interval_start': interval_start.isoformat(timespec='minutes') if interval_start else None,
                      'interval_end': item['target_hour'],
                      'cloud_cover_pct': item['cloud_cover_pct'], 'irradiance_wm2': item['irradiance_wm2'],
                      'temperature_c': item['temperature_c'], 'base_kwh': item['base_kwh'],
                      'correction_factor': item['correction_factor'], 'predicted_kwh': item['predicted_kwh'],
                      'predicted_kw': item['predicted_kwh'], 'actual_kwh': item['actual_kwh'],
                      'actual_sample_count': item['actual_sample_count'], 'learned': bool(item['learned_at'])})
    total = sum(float(item['predicted_kwh'] or 0) for item in forecast_rows)
    peak = max(hours, key=lambda item: float(item['predicted_kw'] or 0), default=None)
    latest = one('SELECT MAX(fetched_at) AS fetched_at FROM ha_solar_forecasts WHERE model_version=?', (SOLAR_ESTIMATOR_MODEL_VERSION,))
    verified_rows = rows('''SELECT target_hour,predicted_kwh,actual_kwh,actual_sample_count
                            FROM ha_solar_forecasts WHERE learned_at IS NOT NULL AND model_version=?
                            ORDER BY target_hour DESC LIMIT 168''', (SOLAR_ESTIMATOR_MODEL_VERSION,))
    daily_verification: dict[str, dict[str, Any]] = {}
    daylight_errors: list[float] = []
    for item in verified_rows:
        actual_hour = _report_finite_float(item.get('actual_kwh'))
        predicted_hour = _report_finite_float(item.get('predicted_kwh'))
        if actual_hour is None or predicted_hour is None or actual_hour < 0.05 or predicted_hour < 0.05:
            continue
        try:
            # target_hour is the end of Open-Meteo's preceding-hour interval.
            interval_start = datetime.fromisoformat(str(item.get('target_hour'))) - timedelta(hours=1)
            if interval_start.tzinfo is None:
                interval_start = interval_start.replace(tzinfo=_solar_timezone())
            day_key = interval_start.astimezone(_solar_timezone()).date().isoformat()
        except (TypeError, ValueError, OverflowError):
            continue
        daylight_errors.append(abs(actual_hour - predicted_hour) / actual_hour * 100.0)
        bucket = daily_verification.setdefault(day_key, {'date': day_key, 'predicted_kwh': 0.0,
                                                          'actual_kwh': 0.0, 'hours': 0, 'samples': 0})
        bucket['predicted_kwh'] += predicted_hour
        bucket['actual_kwh'] += actual_hour
        bucket['hours'] += 1
        bucket['samples'] += int(item.get('actual_sample_count') or 0)
    mae = sum(daylight_errors) / len(daylight_errors) if daylight_errors else None
    recent_verification = []
    for day_key in sorted(daily_verification)[-7:]:
        bucket = daily_verification[day_key]
        predicted_day = float(bucket['predicted_kwh'])
        actual_day = float(bucket['actual_kwh'])
        bucket['predicted_kwh'] = round(predicted_day, 2)
        bucket['actual_kwh'] = round(actual_day, 2)
        bucket['error_percent'] = round(abs(actual_day - predicted_day) / max(actual_day, 0.1) * 100, 1)
        recent_verification.append(bucket)
    verified_hours = sum(int(item['hours']) for item in recent_verification)
    if calibrated_bands:
        learning_status = f'Personal calibration active · {calibrated_bands} weather band(s) calibrated'
    elif samples:
        learning_status = f'Building baseline · {samples} complete hour(s) verified'
    else:
        learning_status = 'Fresh corrected baseline · collecting complete measured daylight hours'
    return {'available': bool(hours), 'date': tomorrow, 'hours': hours,
            'model_version': SOLAR_ESTIMATOR_MODEL_VERSION,
            'expected_kwh': round(total, 2), 'peak_kw': round(float(peak['predicted_kw']), 2) if peak else None,
            'peak_time': peak['time'] if peak else None, 'learning_samples': samples,
            'calibrated_bands': calibrated_bands, 'estimator_reset_at': reset_at_text,
            'verified_hours': verified_hours, 'recent_verification': recent_verification,
            'mean_absolute_error_pct': round(mae, 1) if mae is not None else None,
            'learning_status': learning_status,
            'updated_at': latest.get('fetched_at') if latest else None,
            'source': 'Open-Meteo · hourly tilted-plane irradiance + cloud cover',
            'error': error[:240] if error else ''}


async def _refresh_solar_forecast() -> dict[str, Any]:
    async with _SOLAR_FORECAST_LOCK:
        _settle_solar_forecast_learning()
        result = await _fetch_and_store_solar_forecast()
        _settle_solar_forecast_learning()
        return result


async def _solar_forecast_loop() -> None:
    while True:
        _worker_heartbeat('solar-forecast', phase='refreshing')
        success = True
        try:
            await _refresh_solar_forecast()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            success = False
            _worker_mark_error('solar-forecast', exc, phase='forecast-error')
            _record_system_event('warning', 'solar-forecast', 'Solar weather forecast refresh failed.', f'{type(exc).__name__}: {str(exc)[:260]}')
            _LOGGER.warning('Solar forecast refresh failed: %s', exc)
        await _worker_sleep('solar-forecast', 3 * 60 * 60, last_cycle_succeeded=success)



@app.get('/api/energy/sensors')
async def home_assistant_energy_sensors():
    if not _ha_api_ready():
        return {'connected': False, 'sensors': [], 'config': _energy_config(), 'suggested_config': {},
                'message': 'Enable Home Assistant API access in the XROB add-on configuration.'}
    try:
        states = await _ha_read_all_states()
        candidates = _energy_sensor_candidates(states)
        saved = _energy_config()
        detected = _detect_energy_sensors(candidates)
        by_id = {str(item.get('entity_id')): item for item in states if item.get('entity_id')}
        effective = _energy_effective_sensor_config(saved, detected, by_id)
        return {'connected': True, 'sensors': candidates, 'config': saved,
                'effective_config': effective, 'suggested_config': detected,
                'message': 'Home Assistant sensors loaded.'}
    except Exception as exc:
        return {'connected': False, 'sensors': [], 'config': _energy_config(), 'suggested_config': {},
                'message': f'{type(exc).__name__}: {str(exc)[:220]}'}


@app.post('/api/energy/config')
async def save_energy_config(payload: Payload):
    data = payload.data or {}
    previous_solar_config = _energy_config()
    allowed_fields = set(ENERGY_SENSOR_FIELDS) | {'battery_usable_kwh','battery_min_soc_pct','battery_nominal_ah','battery_nominal_voltage_v','battery_charge_efficiency_pct','battery_charge_taper_pct','battery_peukert_exponent','battery_capacity_rate_hours','battery_float_voltage_v','grid_import_sign','pv_capacity_kw','pv_panel_tilt_deg','pv_panel_azimuth_deg','pv_performance_ratio','location_lat','location_lon','location_name'}
    unknown = set(data) - allowed_fields
    if unknown:
        raise HTTPException(400, 'Unknown energy setting.')
    sensor_values = {field: str(data.get(field) or '').strip() for field in ENERGY_SENSOR_FIELDS if field in data}
    needs_ha_validation = any(sensor_values.values())
    if needs_ha_validation and not _ha_api_ready():
        raise HTTPException(503, 'Home Assistant API access is not enabled; solar system settings can still be saved without sensor mappings.')
    states = await _ha_read_all_states() if needs_ha_validation else []
    available = {str(item.get('entity_id')): item for item in states if item.get('entity_id')}
    updates = {}
    for field in ENERGY_SENSOR_FIELDS:
        if field not in data:
            continue
        entity_id = str(data.get(field) or '').strip()
        if entity_id:
            if not entity_id.startswith('sensor.') or entity_id not in available:
                raise HTTPException(400, f'{ENERGY_SENSOR_LABELS[field]} must be an available Home Assistant sensor.')
            if field in ('pv_energy_today', 'load_energy_today'):
                daily_error = _energy_daily_mapping_error(available[entity_id])
                if daily_error:
                    raise HTTPException(400, f'{ENERGY_SENSOR_LABELS[field]}: {daily_error}')
            elif field == 'pv_forecast_today':
                forecast_error = _energy_forecast_mapping_error(available[entity_id])
                if forecast_error:
                    raise HTTPException(400, f'{ENERGY_SENSOR_LABELS[field]}: {forecast_error}')
            normalized = _energy_read_value(available, entity_id, field)
            if normalized is None:
                raise HTTPException(400, f'{ENERGY_SENSOR_LABELS[field]} has an unsupported or non-numeric unit.')
        updates[field] = entity_id
    if 'battery_usable_kwh' in data:
        try:
            capacity = float(data['battery_usable_kwh'])
            if not math.isfinite(capacity) or not 0.1 <= capacity <= 100:
                raise ValueError()
        except (TypeError, ValueError, OverflowError):
            raise HTTPException(400, 'Usable battery capacity must be between 0.1 and 100 kWh.')
        updates['battery_usable_kwh'] = str(round(capacity, 2))
    if 'battery_min_soc_pct' in data:
        try:
            minimum_soc = float(data['battery_min_soc_pct'])
            if not math.isfinite(minimum_soc) or not 0 <= minimum_soc <= 95:
                raise ValueError()
        except (TypeError, ValueError, OverflowError):
            raise HTTPException(400, 'Minimum battery reserve must be between 0 and 95 percent.')
        updates['battery_min_soc_pct'] = str(round(minimum_soc, 1))
    if 'battery_nominal_ah' in data:
        try:
            nominal_ah = float(data['battery_nominal_ah'])
            if not math.isfinite(nominal_ah) or not 20 <= nominal_ah <= 2000:
                raise ValueError()
        except (TypeError, ValueError, OverflowError):
            raise HTTPException(400, 'Battery bank capacity must be between 20 and 2,000 Ah.')
        updates['battery_nominal_ah'] = str(round(nominal_ah, 1))
    if 'battery_nominal_voltage_v' in data:
        try:
            nominal_voltage = float(data['battery_nominal_voltage_v'])
            if nominal_voltage not in (12.0, 24.0, 36.0, 48.0):
                raise ValueError()
        except (TypeError, ValueError, OverflowError):
            raise HTTPException(400, 'Choose a supported battery bank voltage: 12, 24, 36 or 48 V.')
        updates['battery_nominal_voltage_v'] = str(nominal_voltage)
    if 'battery_charge_efficiency_pct' in data:
        try:
            efficiency = float(data['battery_charge_efficiency_pct'])
            if not math.isfinite(efficiency) or not 70.0 <= efficiency <= 100.0:
                raise ValueError()
        except (TypeError, ValueError, OverflowError):
            raise HTTPException(400, 'Lead-acid charge efficiency must be between 70 and 100 percent.')
        updates['battery_charge_efficiency_pct'] = str(round(efficiency, 1))
    if 'battery_charge_taper_pct' in data:
        try:
            taper_pct = float(data['battery_charge_taper_pct'])
            if not math.isfinite(taper_pct) or not 0.2 <= taper_pct <= 2.0:
                raise ValueError()
        except (TypeError, ValueError, OverflowError):
            raise HTTPException(400, 'Charge-complete taper threshold must be between 0.2% and 2.0% of rated Ah.')
        updates['battery_charge_taper_pct'] = str(round(taper_pct, 2))
    if 'battery_peukert_exponent' in data:
        try:
            peukert = float(data['battery_peukert_exponent'])
            if not math.isfinite(peukert) or not 1.0 <= peukert <= 1.5:
                raise ValueError()
        except (TypeError, ValueError, OverflowError):
            raise HTTPException(400, 'Peukert exponent must be between 1.00 and 1.50.')
        updates['battery_peukert_exponent'] = str(round(peukert, 3))
    if 'battery_capacity_rate_hours' in data:
        try:
            rate_hours = float(data['battery_capacity_rate_hours'])
            if not math.isfinite(rate_hours) or not 5.0 <= rate_hours <= 100.0:
                raise ValueError()
        except (TypeError, ValueError, OverflowError):
            raise HTTPException(400, 'Battery capacity rating basis must be between C5 and C100 hours.')
        updates['battery_capacity_rate_hours'] = str(round(rate_hours, 1))
    if 'grid_import_sign' in data:
        polarity = str(data.get('grid_import_sign') or '').strip().lower()
        if polarity not in ('negative', 'positive'):
            raise HTTPException(400, 'Grid import sign must be negative or positive.')
        updates['grid_import_sign'] = polarity
    if 'battery_float_voltage_v' in data:
        try:
            float_voltage = float(data['battery_float_voltage_v'])
            nominal_voltage = float(data.get('battery_nominal_voltage_v') or _energy_config().get('battery_nominal_voltage_v') or 24)
            if not math.isfinite(float_voltage) or not nominal_voltage * 1.02 <= float_voltage <= nominal_voltage * 1.23:
                raise ValueError()
        except (TypeError, ValueError, OverflowError):
            raise HTTPException(400, 'Float voltage must be a valid value for the configured battery-bank voltage. Check the inverter and GEL battery manuals.')
        updates['battery_float_voltage_v'] = str(round(float_voltage, 2))
    solar_numeric = {
        'pv_capacity_kw': (0.1, 100.0, 'energy_pv_capacity_kw', 'PV array capacity must be between 0.1 and 100 kWp.'),
        'pv_panel_tilt_deg': (0.0, 90.0, 'energy_pv_panel_tilt_deg', 'Panel tilt must be between 0 and 90 degrees.'),
        'pv_panel_azimuth_deg': (0.0, 360.0, 'energy_pv_panel_azimuth_deg', 'Panel azimuth must be between 0 and 360 degrees (0 north, 90 east, 180 south, 270 west).'),
        'pv_performance_ratio': (0.3, 1.0, 'energy_pv_performance_ratio', 'Performance ratio must be between 0.3 and 1.0.'),
        'location_lat': (-90.0, 90.0, 'energy_location_lat', 'Latitude must be between -90 and 90.'),
        'location_lon': (-180.0, 180.0, 'energy_location_lon', 'Longitude must be between -180 and 180.'),
    }
    for field, (minimum, maximum, setting, message) in solar_numeric.items():
        if field in data:
            try:
                value = float(data[field])
                if not math.isfinite(value) or not minimum <= value <= maximum:
                    raise ValueError()
            except (TypeError, ValueError, OverflowError):
                raise HTTPException(400, message)
            updates[field] = str(round(value, 4))
    if 'location_name' in data:
        name = str(data.get('location_name') or '').strip()[:80]
        if not name:
            raise HTTPException(400, 'Location name cannot be empty.')
        updates['location_name'] = name
    for field, value in updates.items():
        if field in ENERGY_SENSOR_FIELDS:
            setting = f'energy_{field}_sensor'
        elif field in ('battery_usable_kwh','battery_min_soc_pct','battery_nominal_ah','battery_nominal_voltage_v','battery_charge_efficiency_pct','battery_charge_taper_pct','battery_peukert_exponent','battery_capacity_rate_hours','battery_float_voltage_v','grid_import_sign'):
            setting = 'energy_' + field
        else:
            setting = field.replace('pv_', 'energy_pv_').replace('location_', 'energy_location_') if field != 'location_name' else 'energy_location_name'
        _telegram_setting_set(setting, str(value))
    saved_config = _energy_config()
    grid_sign_rebuilt = False
    if str(previous_solar_config.get('grid_import_sign') or 'negative') != str(saved_config.get('grid_import_sign') or 'negative'):
        polarity = str(saved_config.get('grid_import_sign') or 'negative')
        with connect() as c:
            c.execute('UPDATE ha_energy_samples SET grid_import_delta_kwh=0,grid_export_delta_kwh=0,grid_import_polarity=?', (polarity,))
            history = c.execute('SELECT id,sampled_at,grid_power_w,grid_sensor_id,grid_valid FROM ha_energy_samples ORDER BY sampled_at,id').fetchall()
            previous_grid = None
            for current_grid in history:
                row = dict(current_grid)
                if previous_grid is not None:
                    try:
                        t0 = datetime.fromisoformat(str(previous_grid['sampled_at']))
                        t1 = datetime.fromisoformat(str(row['sampled_at']))
                        elapsed = (t1 - t0).total_seconds()
                        same_sensor = bool(row.get('grid_sensor_id')) and str(previous_grid.get('grid_sensor_id') or '') == str(row.get('grid_sensor_id') or '')
                        both_valid = bool(previous_grid.get('grid_valid')) and bool(row.get('grid_valid'))
                        p0 = _battery_number(previous_grid.get('grid_power_w'))
                        p1 = _battery_number(row.get('grid_power_w'))
                        if t0.date() == t1.date() and same_sensor and both_valid and p0 is not None and p1 is not None and 30 <= elapsed <= 900:
                            import_kwh, export_kwh = _integrate_signed_grid_power(p0, p1, elapsed, polarity)
                            c.execute('UPDATE ha_energy_samples SET grid_import_delta_kwh=?,grid_export_delta_kwh=? WHERE id=?', (round(import_kwh, 6), round(export_kwh, 6), row['id']))
                    except (TypeError, ValueError, OverflowError):
                        pass
                previous_grid = row
        grid_sign_rebuilt = True
    solar_model_fields = ('pv_power','pv_capacity_kw','pv_panel_tilt_deg','pv_panel_azimuth_deg',
                          'pv_performance_ratio','location_lat','location_lon')
    changed_model_fields = [field for field in solar_model_fields
                            if str(previous_solar_config.get(field) or '') != str(saved_config.get(field) or '')]
    if changed_model_fields:
        _invalidate_solar_estimator('Solar configuration changed: ' + ', '.join(changed_model_fields))
    return {'saved': True, 'config': saved_config, 'estimator_rebased': bool(changed_model_fields),
            'estimator_rebase_fields': changed_model_fields, 'grid_energy_rebuilt': grid_sign_rebuilt}


@app.get('/api/energy/today-comparison')
def energy_today_comparison():
    # Forecasts are hourly kWh; samples contain measured energy increments.
    now = _solar_now()
    day = now.date().isoformat()
    day_start = datetime.combine(now.date(), time.min, tzinfo=_solar_timezone())
    day_end = day_start + timedelta(days=1)
    forecast = rows('''SELECT target_hour,predicted_kwh FROM ha_solar_forecasts
                      WHERE julianday(target_hour)>julianday(?) AND julianday(target_hour)<=julianday(?)
                        AND model_version=? ORDER BY julianday(target_hour)''',
                    (day_start.isoformat(timespec='seconds'), day_end.isoformat(timespec='seconds'), SOLAR_ESTIMATOR_MODEL_VERSION))
    estimates = {}
    for row in forecast:
        try:
            interval_start = datetime.fromisoformat(row['target_hour']) - timedelta(hours=1)
            interval_start = interval_start.astimezone(_solar_timezone()) if interval_start.tzinfo else interval_start.replace(tzinfo=_solar_timezone())
            estimates[interval_start.hour] = float(row['predicted_kwh'])
        except (TypeError, ValueError, OverflowError):
            continue
    samples = rows("""SELECT sampled_at, pv_delta_kwh FROM ha_energy_samples
                      WHERE julianday(sampled_at)>julianday(?) AND julianday(sampled_at)<=julianday(?)
                        AND pv_valid=1 ORDER BY julianday(sampled_at)""",
                   (day_start.isoformat(timespec='seconds'), day_end.isoformat(timespec='seconds')))
    actual = {}
    for row in samples:
        try:
            stamp = datetime.fromisoformat(row['sampled_at'])
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=_solar_timezone())
            stamp = stamp.astimezone(_solar_timezone())
            # Deltas describe the interval ending at the sample timestamp.
            hour = (stamp - timedelta(microseconds=1)).hour
            actual[hour] = actual.get(hour, 0.0) + float(row['pv_delta_kwh'] or 0)
        except (TypeError, ValueError, OverflowError):
            continue
    return {'date': day, 'hours': [{'hour': h, 'estimated_kwh': estimates.get(h),
            'actual_kwh': round(actual[h], 4) if h in actual else None} for h in range(24)]}


@app.get('/api/energy/forecast')
async def home_assistant_solar_forecast(force: bool = False):
    cached = one('SELECT MAX(fetched_at) AS fetched_at FROM ha_solar_forecasts WHERE model_version=?', (SOLAR_ESTIMATOR_MODEL_VERSION,))
    stale = True
    if cached and cached.get('fetched_at'):
        try:
            cached_at = datetime.fromisoformat(cached['fetched_at'])
            if cached_at.tzinfo is None:
                cached_at = cached_at.replace(tzinfo=_solar_timezone())
            stale = (_solar_now() - cached_at.astimezone(_solar_timezone())).total_seconds() > 3 * 3600
        except (TypeError, ValueError, OverflowError):
            stale = True
    error = ''
    tomorrow_date = _solar_now().date() + timedelta(days=1)
    tomorrow_start = datetime.combine(tomorrow_date, time.min, tzinfo=_solar_timezone())
    tomorrow_end = tomorrow_start + timedelta(days=1)
    if force or stale or not rows('''SELECT target_hour FROM ha_solar_forecasts
                                    WHERE julianday(target_hour)>julianday(?) AND julianday(target_hour)<=julianday(?)
                                      AND model_version=? LIMIT 1''',
                                  (tomorrow_start.isoformat(timespec='seconds'), tomorrow_end.isoformat(timespec='seconds'), SOLAR_ESTIMATOR_MODEL_VERSION)):
        try:
            await _refresh_solar_forecast()
        except Exception as exc:
            error = f'{type(exc).__name__}: {str(exc)[:180]}'
            _LOGGER.warning('Solar forecast API request failed: %s', error)
    return _solar_forecast_payload(error)


def _report_finite_float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


@app.get('/api/energy/estimator/report')
def download_solar_estimator_report():
    '''Download retained estimator learning, forecasts and measured PV evidence.

    The report deliberately excludes Home Assistant credentials, add-on login
    credentials, Telegram tokens, database paths and exact location coordinates.
    It includes the settings and mapped entity IDs needed to interpret the
    estimator's learning without exporting unrelated application records.
    '''
    now = _solar_now()
    sample_cutoff = (now - timedelta(days=60)).isoformat(timespec='seconds')
    forecast_cutoff = (now - timedelta(days=90)).isoformat(timespec='minutes')

    # Read the learning tables from one SQLite snapshot so a sampler/forecast
    # worker cannot produce mismatched counts while the file is being generated.
    with connect() as c:
        c.execute('BEGIN')
        forecast_records = [dict(row) for row in c.execute(
            '''SELECT target_hour,fetched_at,cloud_cover_pct,irradiance_wm2,temperature_c,
                      base_kwh,correction_factor,predicted_kwh,actual_kwh,
                      actual_sample_count,learned_at,model_version
               FROM ha_solar_forecasts WHERE julianday(target_hour)>=julianday(?) ORDER BY julianday(target_hour)''',
            (forecast_cutoff,),
        ).fetchall()]
        learning_bands = [dict(row) for row in c.execute(
            '''SELECT cloud_band,correction_factor,sample_count,mae_percent,updated_at
               FROM ha_solar_learning ORDER BY cloud_band'''
        ).fetchall()]
        measured_samples = [dict(row) for row in c.execute(
            '''SELECT sampled_at,pv_power_w,load_power_w,grid_power_w,grid_import_polarity,
                      battery_soc_pct,battery_voltage_v,battery_current_a,
                      pv_delta_kwh,load_delta_kwh,grid_import_delta_kwh,grid_export_delta_kwh,
                      pv_valid,load_valid,grid_valid,pv_sensor_id,load_sensor_id,grid_sensor_id
               FROM ha_energy_samples WHERE julianday(sampled_at)>=julianday(?) ORDER BY julianday(sampled_at)''',
            (sample_cutoff,),
        ).fetchall()]
        state = c.execute('SELECT reset_at,model_version FROM ha_solar_estimator_state WHERE id=1').fetchone()
        reset_row = dict(state) if state else {}
    config = _energy_config()

    # Never let an unusual SQLite REAL value (NaN/Infinity) make the download
    # invalid JSON; preserve the record and represent that measurement as null.
    for collection in (forecast_records, learning_bands, measured_samples):
        for record in collection:
            for field, value in tuple(record.items()):
                if isinstance(value, float) and not math.isfinite(value):
                    record[field] = None

    for item in forecast_records:
        try:
            interval_end = datetime.fromisoformat(str(item.get('target_hour')))
            if interval_end.tzinfo is None:
                interval_end = interval_end.replace(tzinfo=_solar_timezone())
            interval_start = interval_end - timedelta(hours=1)
            item['interval_start'] = interval_start.isoformat(timespec='minutes')
            item['interval_end'] = interval_end.isoformat(timespec='minutes')
        except (TypeError, ValueError, OverflowError):
            item['interval_start'] = None
            item['interval_end'] = item.get('target_hour')
        predicted = _report_finite_float(item.get('predicted_kwh'))
        actual = _report_finite_float(item.get('actual_kwh'))
        item['cloud_band'] = _solar_cloud_band(_report_finite_float(item.get('cloud_cover_pct')))
        item['learning_completed'] = bool(item.get('learned_at'))
        item['is_legacy_model'] = item.get('model_version') != SOLAR_ESTIMATOR_MODEL_VERSION
        item['absolute_error_percent'] = (round(abs(actual - predicted) / max(actual, 0.05) * 100, 2)
                                          if actual is not None and predicted is not None and item['learning_completed'] and
                                          item.get('model_version') == SOLAR_ESTIMATOR_MODEL_VERSION and actual >= 0.05 and predicted >= 0.05 else None)
        item['observed_actual_to_predicted_ratio'] = (round(actual / predicted, 5)
                                                       if actual is not None and predicted is not None and predicted >= 0.08 and item['learning_completed'] else None)
    learned_records = [item for item in forecast_records if item.get('learned_at') and item.get('model_version') == SOLAR_ESTIMATOR_MODEL_VERSION]
    legacy_learned_records = [item for item in forecast_records if item.get('learned_at') and item.get('model_version') != SOLAR_ESTIMATOR_MODEL_VERSION]
    forecast_values = [
        number for item in forecast_records
        if item.get('model_version') == SOLAR_ESTIMATOR_MODEL_VERSION
        and (number := _report_finite_float(item.get('predicted_kwh'))) is not None
    ]
    def _daylight_errors(records: list[dict[str, Any]]) -> list[float]:
        result: list[float] = []
        for record in records:
            actual = _report_finite_float(record.get('actual_kwh'))
            predicted = _report_finite_float(record.get('predicted_kwh'))
            if actual is not None and predicted is not None and actual >= 0.05 and predicted >= 0.05:
                result.append(abs(actual - predicted) / actual * 100.0)
        return result
    errors = _daylight_errors(learned_records)
    legacy_errors = _daylight_errors(legacy_learned_records)
    quality = {
        'forecast_records': len(forecast_records),
        'learned_forecast_records': len(learned_records),
        'legacy_forecast_records': sum(1 for item in forecast_records if item.get('is_legacy_model')),
        'legacy_learned_forecast_records': len(legacy_learned_records),
        'legacy_daylight_accuracy_sample_hours': len(legacy_errors),
        'legacy_daylight_mape_percent': round(sum(legacy_errors) / len(legacy_errors), 2) if legacy_errors else None,
        'calibration_hours': sum(1 for item in learned_records if (_report_finite_float(item.get('predicted_kwh')) or 0) >= 0.08 and (_report_finite_float(item.get('actual_kwh')) or 0) >= 0.05),
        'accuracy_sample_hours': len(errors),
        'accuracy_metric_definition': 'Mean absolute percentage error over verified daylight intervals only: mean(abs(actual_kWh - predicted_kWh) / actual_kWh) × 100; actual and prediction are measured over (target_hour-1h,target_hour], and intervals with actual or predicted below 0.05 kWh are excluded.',
        'pending_or_unlearned_forecast_records': sum(1 for item in forecast_records if item.get('model_version') == SOLAR_ESTIMATOR_MODEL_VERSION and not item.get('learning_completed')),
        'learning_bands': len(learning_bands),
        'measured_energy_samples': len(measured_samples),
        'pv_valid_samples': sum(1 for item in measured_samples if int(item.get('pv_valid') or 0)),
        'grid_negative_samples': sum(1 for item in measured_samples if (_report_finite_float(item.get('grid_power_w')) or 0.0) < 0),
        'grid_positive_samples': sum(1 for item in measured_samples if (_report_finite_float(item.get('grid_power_w')) or 0.0) > 0),
        'grid_import_energy_kwh': round(sum(_report_finite_float(item.get('grid_import_delta_kwh')) or 0.0 for item in measured_samples), 4),
        'grid_export_energy_kwh': round(sum(_report_finite_float(item.get('grid_export_delta_kwh')) or 0.0 for item in measured_samples), 4),
        'grid_sign_convention': 'For this installation only, negative grid_power_w is treated as utility import and positive as export; confirm against live power-flow direction.',
        'first_forecast_hour': forecast_records[0].get('target_hour') if forecast_records else None,
        'last_forecast_hour': forecast_records[-1].get('target_hour') if forecast_records else None,
        'first_measured_sample': measured_samples[0].get('sampled_at') if measured_samples else None,
        'last_measured_sample': measured_samples[-1].get('sampled_at') if measured_samples else None,
        'mean_absolute_percentage_error_of_exported_learned_hours': round(sum(errors) / len(errors), 2) if errors else None,
        'predicted_kwh_sum_of_exported_forecasts': round(sum(forecast_values), 4),
    }
    report = {
        'report_type': 'xrob_solar_estimator_learning_report',
        'report_schema_version': 4,
        'generated_at': now.isoformat(timespec='seconds'),
        'app_version': APP_VERSION,
        'retention_window': {'forecast_records_days': 90, 'measured_energy_samples_days': 60},
        'privacy': {
            'credentials_included': False,
            'exact_location_coordinates_included': False,
            'unrelated_financial_personal_and_Mikasa_records_included': False,
            'note': 'Home Assistant entity IDs and solar hardware settings are included so the learning data can be interpreted. No access tokens or passwords are exported.'
        },
        'estimator': {
            'name': 'XROB adaptive solar forecast calibration by cloud-cover band',
            'model_version': SOLAR_ESTIMATOR_MODEL_VERSION,
            'weather_source': 'Open-Meteo hourly global tilted irradiance, cloud cover and temperature',
            'grid_power_sign_convention': 'For this configured MUST inverter mapping, negative grid power is import and positive grid power is export. Separate energy deltas are integrated for each direction.',
            'irradiance_semantics': 'Preceding-hour mean in W/m². A record timestamp is the interval END: target_hour-1h to target_hour. Its measured PV comparison uses that same interval.',
            'azimuth_conversion': 'XROB: 0° north, 90° east, 180° south, 270° west. Open-Meteo: 0° south, -90° east, +90° west, ±180° north. Conversion is applied before the API request.',
            'minimum_samples_per_cloud_band_before_calibration_is_applied': SOLAR_MIN_SAMPLES_PER_CLOUD_BAND,
            'correction_factor_bounds': [0.65, 1.35],
            'observed_actual_to_predicted_ratio_bounds': [0.25, 1.8],
            'learning_rate_formula': 'clamp(0.16 / sqrt(previous_band_sample_count + 1), 0.035, 0.16)',
            'minimum_predicted_kwh_for_band_update': 0.08,
            'minimum_valid_samples_per_hour': 10,
            'minimum_hour_coverage_seconds': 3000,
            'maximum_start_gap_seconds': 600,
            'maximum_end_gap_seconds': 300,
            'sample_interval_assumption_seconds': 300,
            'energy_integration': 'trapezoidal mean of consecutive power readings in watts multiplied by elapsed seconds and divided by 3,600,000',
            'cloud_bands': {'clear': 'cloud cover <= 25%', 'mixed': 'cloud cover 26–65% or unavailable', 'cloudy': 'cloud cover > 65%'},
        },
        'configuration': {
            'pv_capacity_kw': config.get('pv_capacity_kw'),
            'pv_panel_tilt_deg': config.get('pv_panel_tilt_deg'),
            'pv_panel_azimuth_deg': config.get('pv_panel_azimuth_deg'),
            'open_meteo_azimuth_deg': _open_meteo_azimuth(config.get('pv_panel_azimuth_deg', 180)),
            'pv_performance_ratio': config.get('pv_performance_ratio'),
            'location_name': config.get('location_name'),
        'grid_import_sign': config.get('grid_import_sign', 'negative'),
            'timezone': _solar_timezone().key,
            'mapped_sensor_entity_ids': {field: str(config.get(field) or '') for field in ENERGY_SENSOR_FIELDS if config.get(field)},
        },
        'estimator_state': {'reset_at': reset_row.get('reset_at'), 'model_version': reset_row.get('model_version')},
        'quality_summary': quality,
        'learned_cloud_bands': learning_bands,
        'forecast_records': forecast_records,
        'measured_energy_samples': measured_samples,
        'interpretation_guide': [
            'forecast_records contains each retained hourly estimate. Records marked is_legacy_model were produced before the south-azimuth conversion and are retained for audit only; they are excluded from current calibration and accuracy summaries.',
            'actual_kwh and learned_at are populated only after sufficient measured PV coverage was available.',
            'learned_cloud_bands contains only the current model correction factor, accumulated daylight calibration-hour count and mean absolute percentage error for each cloud band.',
            'measured_energy_samples contains the retained raw five-minute sensor snapshots and integrated energy deltas used to verify the forecasts.',
            'Hours that fail the minimum coverage rules are not used to update calibration.',
            'Legacy forecasts remain in the report for audit, but legacy error metrics are reported separately and never train the corrected model.',
            'Use quality_summary before comparing periods; an incomplete day or a recent sensor remapping can make a forecast hour unlearnable.'
        ],
    }
    stamp = now.strftime('%Y%m%d-%H%M%S')
    content = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    return Response(
        content=content,
        media_type='application/json; charset=utf-8',
        headers={
            'Content-Disposition': f'attachment; filename="xrob-solar-estimator-report-{stamp}.json"',
            'Cache-Control': 'no-store',
            'X-Content-Type-Options': 'nosniff',
        },
    )


@app.post('/api/energy/estimator/rebuild')
async def rebuild_solar_estimator():
    '''Clear XROB's derived solar forecast/learning data and start a clean baseline.

    Home Assistant entity mappings, panel/battery settings, and raw energy samples
    are intentionally preserved. The reset timestamp prevents old forecast hours
    from being ingested again and retraining the rebuilt estimator.
    '''
    async with _SOLAR_FORECAST_LOCK:
        reset_at = _solar_now().isoformat(timespec='seconds')
        with connect() as c:
            forecast_count = int(c.execute('SELECT COUNT(*) FROM ha_solar_forecasts').fetchone()[0])
            learning_count = int(c.execute('SELECT COUNT(*) FROM ha_solar_learning').fetchone()[0])
            c.execute('DELETE FROM ha_solar_forecasts')
            c.execute('DELETE FROM ha_solar_learning')
            c.execute('''INSERT INTO ha_solar_estimator_state(id,reset_at,model_version) VALUES(1,?,?)
                         ON CONFLICT(id) DO UPDATE SET reset_at=excluded.reset_at,model_version=excluded.model_version''', (reset_at, SOLAR_ESTIMATOR_MODEL_VERSION))
        error = ''
        refreshed = False
        try:
            await _fetch_and_store_solar_forecast()
            _settle_solar_forecast_learning()
            refreshed = True
        except Exception as exc:
            error = f'{type(exc).__name__}: {str(exc)[:180]}'
            _LOGGER.warning('Solar estimator reset completed but immediate forecast rebuild failed: %s', error)
            _record_system_event('warning', 'solar-estimator', 'Solar estimator reset; fresh forecast is pending.', error)
        payload = _solar_forecast_payload(error)
        payload.update({'rebuilt': True, 'forecast_refreshed': refreshed,
                        'cleared_forecast_records': forecast_count,
                        'cleared_learning_bands': learning_count,
                        'estimator_reset_at': reset_at,
                        'preserved_measured_energy_samples': True,
                        'preserved_energy_configuration': True})
        _record_system_event('info', 'solar-estimator', 'Solar estimator rebuilt.',
                             f'Cleared {forecast_count} forecast records and {learning_count} learning bands; raw Home Assistant measurements and energy configuration were preserved.')
        return payload


@app.get('/api/energy/overview')
async def home_assistant_energy_overview():
    # Use the same freshness check as the Energy page. Previously this compact
    # endpoint read cached rows only, so the Overview could show yesterday's
    # forecast until the full Energy page happened to refresh it.
    forecast_payload = await home_assistant_solar_forecast()
    forecast = forecast_payload.get('hours') or []
    daylight = [item for item in forecast if float(item.get('irradiance_wm2') or 0) >= 25]
    clouds = [float(item['cloud_cover_pct']) for item in daylight if item.get('cloud_cover_pct') is not None]
    config = _energy_config()
    return {'tomorrow_kwh': forecast_payload.get('expected_kwh') if forecast_payload.get('available') else None,
            'forecast_hours': len(forecast), 'forecast_daylight_hours': len(daylight),
            'forecast_date': forecast_payload.get('date'),
            'forecast_peak_kw': forecast_payload.get('peak_kw'),
            'forecast_peak_time': forecast_payload.get('peak_time'),
            'forecast_cloud_pct': round(sum(clouds) / len(clouds)) if clouds else None,
            'pv_capacity_kw': round(float(config['pv_capacity_kw']), 2),
            'forecast_hourly': forecast,
            'forecast_learning_status': forecast_payload.get('learning_status'),
            'forecast_learning_samples': forecast_payload.get('learning_samples', 0),
            'forecast_calibrated_bands': forecast_payload.get('calibrated_bands', 0),
            'forecast_mae_pct': forecast_payload.get('mean_absolute_error_pct'),
            'forecast_verified_hours': forecast_payload.get('verified_hours', 0),
            'forecast_recent_verification': forecast_payload.get('recent_verification') or [],
            'forecast_updated_at': forecast_payload.get('updated_at'),
            'forecast_source': forecast_payload.get('source'),
            'forecast_error': forecast_payload.get('error') or ''}


@app.get('/api/energy/dashboard')
async def home_assistant_energy_dashboard():
    if not _ha_api_ready():
        return {'connected': False, 'message': 'Enable Home Assistant API access in the XROB add-on configuration.',
                'config': _energy_config(), 'days': _energy_daily_history(14),
                'battery_estimator': _battery_estimator_snapshot(), 'insights': []}
    try:
        states = await _ha_read_all_states()
        candidates = _energy_sensor_candidates(states)
        detected = _detect_energy_sensors(candidates)
        saved = _energy_config()
        by_id = {str(item.get('entity_id')): item for item in states if item.get('entity_id')}
        config = _energy_effective_sensor_config(saved, detected, by_id)
        readings = {field: _energy_read_value(by_id, str(config.get(field) or ''), field) for field in ENERGY_SENSOR_FIELDS}
        readings['entities'] = config.copy()
        # Add freshness metadata for honest flow rendering. Numeric values and existing
        # response fields remain unchanged; stale samples can be shown but not animated.
        freshness_now = datetime.now().astimezone()
        readings['sensor_meta'] = {
            field: _energy_sensor_freshness(by_id.get(str(config.get(field) or '')),
                                            str(config.get(field) or ''), field, freshness_now)
            for field in ENERGY_SENSOR_FIELDS
        }
        readings['sensor_meta'].update({
            field: _energy_sensor_freshness(by_id.get(str(config.get(field) or '')), str(config.get(field) or ''), field, freshness_now)
            for field in ('battery_voltage', 'battery_current', 'battery_charging_power', 'battery_discharging_power', 'battery_power')
        })
        readings['battery_voltage_soc_estimate'] = _energy_battery_voltage_soc_estimate(readings, freshness_now)
        readings['battery_soc_estimate_pct'] = readings['battery_voltage_soc_estimate'].get('percentage')
        await _capture_energy_sample(states=states, force=False)
        readings['battery_estimator'] = _battery_estimator_snapshot()
        readings['battery_soc_estimate_pct'] = readings['battery_estimator'].get('soc_pct')
        readings['battery_voltage_soc_estimate']['percentage'] = readings['battery_voltage_soc_estimate'].get('percentage')
        days = _energy_daily_history(14)
        today_iso = datetime.now().astimezone().date().isoformat()
        today_row = next((item for item in days if item['day'] == today_iso), None) or {'pv_kwh': 0, 'load_kwh': 0, 'grid_import_kwh': 0, 'samples': 0}
        pv_daily_sensor = readings.get('pv_energy_today')
        load_daily_sensor = readings.get('load_energy_today')
        pv_sensor_entity = str(config.get('pv_energy_today') or '')
        load_sensor_entity = str(config.get('load_energy_today') or '')
        pv_forecast_entity = str(config.get('pv_forecast_today') or '')
        pv_sensor_item = by_id.get(pv_sensor_entity) if pv_sensor_entity else None
        load_sensor_item = by_id.get(load_sensor_entity) if load_sensor_entity else None
        pv_forecast_item = by_id.get(pv_forecast_entity) if pv_forecast_entity else None
        pv_sensor_warning = _energy_daily_mapping_error(pv_sensor_item)
        if not pv_sensor_entity and saved.get('pv_energy_today'):
            legacy_pv_item = by_id.get(str(saved.get('pv_energy_today')))
            pv_sensor_warning = _energy_daily_mapping_error(legacy_pv_item) or 'The previous measured-PV mapping is no longer usable; select a measured daily sensor or leave it empty.'
        load_sensor_warning = _energy_daily_mapping_error(load_sensor_item)
        pv_forecast_warning = _energy_forecast_mapping_error(pv_forecast_item)
        if pv_forecast_entity and pv_forecast_item is None:
            pv_forecast_warning = 'The mapped Home Assistant solar forecast entity is no longer available.'
        elif pv_forecast_entity and readings.get('pv_forecast_today') is None and not pv_forecast_warning:
            pv_forecast_warning = 'The mapped solar forecast has no valid numeric reading right now.'
        if pv_forecast_warning:
            readings['pv_forecast_today'] = None
        if pv_sensor_entity and pv_sensor_item is None:
            pv_sensor_warning = 'The mapped solar daily-energy entity is no longer available in Home Assistant.'
        elif pv_sensor_entity and pv_sensor_item is not None and pv_daily_sensor is None and not pv_sensor_warning:
            pv_sensor_warning = 'The mapped solar daily-energy sensor has no valid numeric reading right now; sampled power is used until it recovers.'
        if load_sensor_entity and load_sensor_item is None:
            load_sensor_warning = 'The mapped house daily-energy entity is no longer available in Home Assistant.'
        elif load_sensor_entity and load_sensor_item is not None and load_daily_sensor is None and not load_sensor_warning:
            load_sensor_warning = 'The mapped house daily-energy sensor has no valid numeric reading right now; sampled power is used until it recovers.'
        if pv_sensor_warning:
            pv_daily_sensor = None
        if load_sensor_warning:
            load_daily_sensor = None
        pv_samples_today = int(today_row.get('pv_samples') or 0)
        load_samples_today = int(today_row.get('load_samples') or 0)
        pv_today = pv_daily_sensor if pv_daily_sensor is not None else (float(today_row.get('pv_kwh') or 0) if pv_samples_today >= 2 else None)
        load_today = load_daily_sensor if load_daily_sensor is not None else (float(today_row.get('load_kwh') or 0) if load_samples_today >= 2 else None)
        pv_days = [item for item in days[-7:] if int(item.get('pv_samples') or 0) >= 2]
        load_days = [item for item in days[-7:] if int(item.get('load_samples') or 0) >= 2]
        previous_days = [item for item in days[-14:-7] if int(item.get('pv_samples') or 0) >= 2]
        avg_pv = sum(float(item.get('pv_kwh') or 0) for item in pv_days) / len(pv_days) if pv_days else None
        avg_load = sum(float(item.get('load_kwh') or 0) for item in load_days) / len(load_days) if load_days else None
        prev_pv = sum(float(item.get('pv_kwh') or 0) for item in previous_days) / len(previous_days) if previous_days else None
        trend_pct = ((avg_pv - prev_pv) / prev_pv * 100) if avg_pv is not None and prev_pv and prev_pv > 0 else None
        battery_runtime = None
        battery_model = _battery_estimator_snapshot()
        minimum_soc = float(saved.get('battery_min_soc_pct') or 0)
        current_soc = battery_model.get('soc_pct')
        load_power = readings.get('load_power')
        remaining_kwh = battery_model.get('remaining_usable_kwh')
        if current_soc is not None and remaining_kwh is not None and load_power is not None and load_power > 50 and remaining_kwh > 0:
            battery_runtime = round(float(remaining_kwh) / (load_power / 1000), 1)
        samples_today = int(today_row.get('samples') or 0)
        last_sample = one('SELECT sampled_at FROM ha_energy_samples ORDER BY sampled_at DESC,id DESC LIMIT 1')
        power_history = _energy_power_history(12)
        insights = []
        if not config.get('pv_power') and not config.get('pv_energy_today'):
            insights.append({'kind': 'setup', 'title': 'Connect your solar sensor', 'text': 'Choose a live PV power sensor for measured production, and keep forecast sensors in the separate estimated forecast field.'})
        elif samples_today < 3 and readings.get('pv_power') is not None:
            insights.append({'kind': 'info', 'title': 'Learning your solar pattern', 'text': 'XROB is collecting readings. Daily kWh estimates become more useful after several days of regular samples.'})
        if current_soc is not None and current_soc <= float(saved.get('battery_min_soc_pct') or 0) + 5:
            curve_name = str((readings.get('battery_voltage_soc_estimate') or {}).get('direction') or 'confirmed').capitalize()
            insights.append({'kind': 'warning', 'title': 'Battery is nearing its reserve', 'text': f"Battery is estimated at {current_soc:.0f}% using the hybrid coulomb-counting model, close to your {float(saved.get('battery_min_soc_pct') or 0):g}% reserve. Consider reducing non-essential loads."})
        if trend_pct is not None and len(pv_days) >= 3 and len(previous_days) >= 3:
            direction = 'up' if trend_pct >= 5 else 'down' if trend_pct <= -5 else 'steady'
            insights.append({'kind': 'trend', 'title': f'Solar production is {direction}', 'text': f"The recent 7-day sampled average is {abs(trend_pct):.1f}% {'higher' if trend_pct >= 0 else 'lower'} than the previous 7 sampled days."})
        if avg_load is not None and avg_load > 0:
            insights.append({'kind': 'info', 'title': 'Your recent load baseline', 'text': f"Average estimated daily consumption on days with data: {avg_load:.2f} kWh."})
        if not insights:
            insights.append({'kind': 'info', 'title': 'Energy tracking is active', 'text': 'As more readings accumulate, this page will compare your solar output and household consumption against your own history.'})
        return {
            'connected': True, 'message': 'Connected to Home Assistant Core.',
            'config': saved, 'effective_config': config, 'suggested_config': detected,
            'sensors': candidates, 'readings': readings, 'power_history': power_history,
            'today': {'date': today_iso, 'pv_kwh': round(float(pv_today), 3) if pv_today is not None else None,
                      'load_kwh': round(float(load_today), 3) if load_today is not None else None,
                      'grid_import_kwh': round(float(today_row.get('grid_import_kwh') or 0), 3) if int(today_row.get('grid_samples') or 0) >= 2 else None,
                      'grid_export_kwh': round(float(today_row.get('grid_export_kwh') or 0), 3) if int(today_row.get('grid_samples') or 0) >= 2 else None,
                      'samples': samples_today,
                      'pv_samples': pv_samples_today, 'load_samples': load_samples_today,
                      'pv_source': 'daily energy sensor' if pv_daily_sensor is not None else 'sampled power estimate' if pv_today is not None else 'waiting for PV samples',
                      'load_source': 'daily energy sensor' if load_daily_sensor is not None else 'sampled power estimate' if load_today is not None else 'waiting for load samples',
                      'pv_sensor_entity': pv_sensor_entity if pv_daily_sensor is not None else '',
                      'pv_sensor_unit': str((pv_sensor_item or {}).get('attributes', {}).get('unit_of_measurement') or ''),
                      'pv_sensor_state_class': str((pv_sensor_item or {}).get('attributes', {}).get('state_class') or ''),
                      'pv_sensor_warning': pv_sensor_warning,
                      'pv_forecast_kwh': round(float(readings['pv_forecast_today']), 3) if readings.get('pv_forecast_today') is not None else None,
                      'pv_forecast_entity': pv_forecast_entity if readings.get('pv_forecast_today') is not None else '',
                      'pv_forecast_source': 'Home Assistant forecast sensor' if readings.get('pv_forecast_today') is not None else 'not configured',
                      'pv_forecast_warning': pv_forecast_warning,
                      'load_sensor_entity': load_sensor_entity if load_daily_sensor is not None else '',
                      'load_sensor_unit': str((load_sensor_item or {}).get('attributes', {}).get('unit_of_measurement') or ''),
                      'load_sensor_state_class': str((load_sensor_item or {}).get('attributes', {}).get('state_class') or ''),
                      'load_sensor_warning': load_sensor_warning,
                      'estimated': pv_daily_sensor is None or load_daily_sensor is None},
            'days': days, 'analysis': {'average_pv_kwh': round(avg_pv, 3) if avg_pv is not None else None,
                                      'average_load_kwh': round(avg_load, 3) if avg_load is not None else None,
                                      'pv_trend_percent': round(trend_pct, 1) if trend_pct is not None else None,
                                      'days_with_data': len(pv_days), 'load_days_with_data': len(load_days)},
            'battery_runtime_hours': battery_runtime,
            'battery_min_soc_pct': minimum_soc,
            'battery_estimator': battery_model,
            'last_sampled_at': last_sample['sampled_at'] if last_sample else None,
            'insights': insights,
        }
    except Exception as exc:
        _LOGGER.warning('Energy dashboard fetch failed: %s', exc)
        return {'connected': False, 'message': f'Home Assistant data could not be read: {type(exc).__name__}: {str(exc)[:220]}',
                'config': _energy_config(), 'days': _energy_daily_history(14),
                'battery_estimator': _battery_estimator_snapshot(), 'insights': []}


def _iphone_nfc_token(create: bool = True) -> str:
    token = _telegram_setting_get('iphone_nfc_token', '')
    if not token and create:
        token = secrets.token_urlsafe(32)
        _telegram_setting_set('iphone_nfc_token', token)
    return token


def _iphone_nfc_signature(routine_id: int, create_token: bool = False) -> str:
    """Return a routine-scoped capability signature without exposing the master token."""
    token = _iphone_nfc_token(create=create_token)
    if not token:
        return ''
    message = f'xrob-iphone-nfc-v1:{int(routine_id)}'.encode('utf-8')
    return hmac.new(token.encode('utf-8'), message, hashlib.sha256).hexdigest()


@app.get('/api/routines/nfc/iphone/link/{routine_id}')
def iphone_nfc_routine_link(routine_id: int, request: Request):
    """Create a one-field iPhone Shortcut URL. This route requires app login."""
    routine = one('SELECT id,name,nfc_tag_id FROM routines WHERE id=?', (routine_id,))
    if not routine:
        raise HTTPException(404, 'Routine not found.')
    if not str(routine.get('nfc_tag_id') or '').strip():
        raise HTTPException(409, 'Add an iPhone NFC label to this routine first.')
    signature = _iphone_nfc_signature(routine_id, create_token=True)
    # url_for preserves an add-on ingress root_path when XROB is opened inside HA.
    # A plain request.base_url would lose that prefix and produce a broken iPhone link.
    scan_url = str(request.url_for('iphone_nfc_scan', routine_id=routine_id, signature=signature))
    return {'url': scan_url, 'method': 'GET', 'routine_name': routine['name'],
            'message': 'Paste this one URL into Get Contents of URL in your iPhone NFC automation.'}


async def _complete_iphone_nfc_routine(routine_id: int) -> dict[str, Any]:
    routine = one('SELECT id,name,nfc_tag_id FROM routines WHERE id=?', (routine_id,))
    if not routine:
        raise HTTPException(404, 'Routine not found.')
    if not str(routine.get('nfc_tag_id') or '').strip():
        raise HTTPException(409, 'This routine has not been enabled for iPhone NFC. Add an iPhone tag label first.')
    stamp = datetime.now().astimezone().isoformat(timespec='seconds')
    try:
        result = await _complete_routine_record(routine_id, 'nfc')
        state = 'already_completed' if result.get('already_completed_today') else 'completed'
    except Exception:
        _LOGGER.exception('iPhone NFC routine completion failed for routine %s', routine_id)
        raise
    with connect() as c:
        c.execute('''INSERT INTO ha_tag_scans(tag_id,tag_name,device_id,scanned_at,routine_id,result)
                     VALUES(?,?,?,?,?,?)''', (str(routine.get('nfc_tag_id') or f'iphone-routine:{routine_id}')[:120], str(routine['name'])[:120], 'iPhone Shortcuts', stamp, routine_id, state))
        c.execute('DELETE FROM ha_tag_scans WHERE id NOT IN (SELECT id FROM ha_tag_scans ORDER BY id DESC LIMIT 100)')
    return {'accepted': True, 'result': state, 'routine_id': routine_id, 'routine_name': routine['name'],
            'message': f"{routine['name']} was {'already completed today' if state == 'already_completed' else 'marked complete'}."}


@app.get('/api/routines/nfc/iphone/scan/{routine_id}/{signature}')
async def iphone_nfc_scan(routine_id: int, signature: str):
    """iPhone Shortcuts GET endpoint: one pasted URL, no headers or request body."""
    expected = _iphone_nfc_signature(routine_id, create_token=False)
    if not expected or not hmac.compare_digest(expected, signature):
        raise HTTPException(401, 'This iPhone NFC link is invalid or has been rotated. Copy a new link from XROB.')
    return await _complete_iphone_nfc_routine(routine_id)


@app.get('/api/routines/nfc/iphone/settings')
def iphone_nfc_settings(request: Request, include_token: bool = False):
    token = _iphone_nfc_token(create=include_token)
    base = str(request.base_url).rstrip('/')
    result = {'endpoint': base + '/api/routines/nfc/iphone/complete',
              'token_configured': bool(token or _iphone_nfc_token(create=False)),
              'status': 'ready', 'message': 'Use the routine-specific setup copied from Routines in an iPhone Shortcuts NFC automation.'}
    if include_token:
        result['token'] = token
    return result


@app.post('/api/routines/nfc/iphone/rotate')
def iphone_nfc_rotate_token():
    token = secrets.token_urlsafe(32)
    _telegram_setting_set('iphone_nfc_token', token)
    return {'status': 'ready', 'message': 'NFC key rotated. Copy fresh scan URLs for each linked routine.'}


@app.get('/api/routines/nfc/iphone/status')
def iphone_nfc_status():
    latest = one("SELECT tag_name,scanned_at,result,routine_id FROM ha_tag_scans WHERE device_id='iPhone Shortcuts' ORDER BY id DESC LIMIT 1")
    return {'status': 'ready' if _iphone_nfc_token(create=False) else 'needs_setup',
            'token_configured': bool(_iphone_nfc_token(create=False)), 'last_scan': latest,
            'message': 'Scan an NFC tag with your iPhone Shortcuts automation. XROB receives the signed request directly.'}


@app.post('/api/routines/nfc/iphone/complete')
async def iphone_nfc_complete(request: Request, payload: Payload):
    expected = _iphone_nfc_token(create=False)
    supplied = request.headers.get('x-xrob-nfc-token', '')
    if not expected or not supplied or not hmac.compare_digest(expected, supplied):
        raise HTTPException(401, 'Invalid iPhone NFC token.')
    data = payload.data or {}
    try:
        routine_id = int(data.get('routine_id'))
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(400, 'A valid routine_id is required.')
    return await _complete_iphone_nfc_routine(routine_id)


@app.get('/api/home-assistant/status')
async def home_assistant_status():
    if not _ha_api_ready():
        return {'available': False, 'connected': False, 'message': 'Enable Home Assistant API access in the XROB add-on configuration.'}
    try:
        await _ha_core_request('GET', 'config')
        return {'available': True, 'connected': True, 'message': 'Connected to Home Assistant Core.'}
    except Exception as exc:
        return {'available': True, 'connected': False, 'message': str(exc)[:240]}


@app.get('/api/home-assistant/entities')
async def home_assistant_entities():
    if not _ha_api_ready():
        return {'connected': False, 'entities': [], 'message': 'Enable homeassistant_api: true in the add-on configuration.'}
    try:
        states = await _ha_core_request('GET', 'states')
        entities = []
        for item in states if isinstance(states, list) else []:
            entity_id = str(item.get('entity_id') or '')
            domain = entity_id.split('.',1)[0] if '.' in entity_id else ''
            if domain not in ('scene','automation','script'):
                continue
            attributes = item.get('attributes') or {}
            entities.append({'entity_id': entity_id, 'domain': domain,
                             'name': str(attributes.get('friendly_name') or entity_id)[:120]})
        entities.sort(key=lambda value: (value['domain'], value['name'].casefold()))
        return {'connected': True, 'entities': entities}
    except Exception as exc:
        return {'connected': False, 'entities': [], 'message': str(exc)[:240]}


async def _deliver_routine_ha_notification(routine_id: int, action_key: str, client=None) -> bool:
    # Send the configured one-line routine notification without added persona wording.
    if not TOKEN or not ALLOWED_CHAT:
        with connect() as c:
            c.execute("UPDATE routine_ha_action_log SET notification_sent=1,notification_message='Telegram is not configured; notification skipped.' WHERE action_key=?", (action_key,))
        return False
    routine = one('SELECT name,ha_notification_message,ha_notify_telegram FROM routines WHERE id=?', (routine_id,))
    if not routine or not int(routine.get('ha_notify_telegram', 1) or 0):
        with connect() as c:
            c.execute('UPDATE routine_ha_action_log SET notification_sent=1 WHERE action_key=?', (action_key,))
        return False
    message = str(routine.get('ha_notification_message') or '').strip()
    if not message:
        message = f'I started {str(routine.get("name") or "your routine").strip()}.'
    try:
        if client is not None:
            await _send_telegram_text(client, message[:500], context='routine_action', add_voice=False)
        else:
            import httpx
            async with httpx.AsyncClient(timeout=15) as notification_client:
                await _send_telegram_text(notification_client, message[:500], context='routine_action', add_voice=False)
        with connect() as c:
            c.execute('UPDATE routine_ha_action_log SET notification_sent=1,notification_message=? WHERE action_key=?',
                      (message[:500], action_key))
        return True
    except Exception as exc:
        with connect() as c:
            c.execute('UPDATE routine_ha_action_log SET notification_message=? WHERE action_key=?',
                      (f'{message[:350]} [delivery pending: {str(exc)[:120]}]', action_key))
        print(f'Routine Telegram notification warning for {routine_id}: {type(exc).__name__}: {str(exc)[:160]}', flush=True)
        return False


def _complete_due_routine_after_ha_success(routine_id: int, scheduled_date: str, completed_on: date) -> bool:
    """Record a successful scheduled HA run and advance that recurring routine once."""
    try:
        scheduled = date.fromisoformat(str(scheduled_date))
    except (TypeError, ValueError):
        return False
    completed_key = completed_on.isoformat()
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        current = c.execute('SELECT * FROM routines WHERE id=?', (routine_id,)).fetchone()
        # The user may have edited/completed/rescheduled the routine while the
        # Home Assistant service call was in flight. Never overwrite that newer state.
        if not current or str(current['next_due'] or '') != scheduled.isoformat():
            return False
        routine_data = dict(current)
        next_due = routine_next_due_after_completion(routine_data, completed_on, scheduled.isoformat())
        c.execute("INSERT OR IGNORE INTO routine_logs(routine_id,completed_at,source) VALUES(?,?,'home_assistant')",
                  (routine_id, completed_key))
        updated = c.execute("""UPDATE routines SET last_done=?,next_due=?
                               WHERE id=? AND next_due=?""",
                            (completed_key, next_due, routine_id, scheduled.isoformat()))
        return updated.rowcount == 1


async def _execute_routine_ha_action(routine_id: int, timing: str, run_date: str | None = None,
                                     manual: bool = False, client=None,
                                     completed_on: date | None = None) -> dict:
    routine = one('SELECT * FROM routines WHERE id=?', (routine_id,))
    if not routine:
        raise HTTPException(404, 'Routine not found.')
    if routine.get('routine_group') != 'mikasa':
        raise HTTPException(409, 'Home Assistant actions are only available for Mikasa routines.')
    action_type, entity_id = _ha_validate_target(routine.get('ha_action_type') or 'none', routine.get('ha_entity_id') or '')
    if action_type == 'none':
        raise HTTPException(409, 'This routine has no Home Assistant action configured.')
    configured_timing = str(routine.get('ha_action_timing') or 'due')
    if not manual and timing not in ('due', 'completed'):
        raise HTTPException(400, 'Invalid routine action timing.')
    if not manual and configured_timing not in (timing, 'both'):
        return {'executed': False, 'skipped': True, 'reason': 'This trigger is not enabled for the routine.'}
    day_key = str(run_date or date.today().isoformat())
    action_key = f"routine:{routine_id}:{'manual:'+datetime.now().strftime('%Y%m%d%H%M%S%f') if manual else timing+':'+day_key}"
    log_day_key = (completed_on or date.today()).isoformat() if not manual and timing == 'due' else day_key
    with connect() as c:
        cursor = c.execute('INSERT OR IGNORE INTO routine_ha_action_log(action_key,routine_id,timing,run_date,entity_id,status) VALUES(?,?,?,?,?,?)',
                           (action_key, routine_id, 'manual' if manual else timing, log_day_key, entity_id, 'pending'))
        if not manual and cursor.rowcount == 0:
            existing = c.execute('SELECT status,response FROM routine_ha_action_log WHERE action_key=?', (action_key,)).fetchone()
            return {'executed': bool(existing and existing['status'] == 'success'), 'already_processed': True,
                    'status': existing['status'] if existing else 'pending',
                    'message': existing['response'] if existing else 'This scheduled action is already being processed.'}
    domain = action_type
    service = 'turn_on' if action_type in ('scene','script') else 'trigger'
    body: dict[str, Any] = {'entity_id': entity_id}
    if action_type == 'automation':
        body['skip_condition'] = False
    try:
        result = await _ha_core_request('POST', f'services/{domain}/{service}', body, client=client)
        message = 'Home Assistant action completed.'
        with connect() as c:
            c.execute("UPDATE routine_ha_action_log SET status='success',response=?,notification_sent=0 WHERE action_key=?", (message, action_key))
        routine_advanced = False
        if not manual and timing == 'due':
            routine_advanced = _complete_due_routine_after_ha_success(
                routine_id, day_key, completed_on or date.today())
        notice_sent = await _deliver_routine_ha_notification(routine_id, action_key, client=client)
        return {'executed': True, 'status': 'success', 'entity_id': entity_id,
                'routine_advanced': routine_advanced,
                'notification_sent': notice_sent, 'result': result}
    except Exception as exc:
        message = str(exc)[:500]
        with connect() as c:
            c.execute("UPDATE routine_ha_action_log SET status='failed',response=? WHERE action_key=?", (message, action_key))
        return {'executed': False, 'status': 'failed', 'entity_id': entity_id, 'message': message}


async def _retry_pending_routine_ha_notifications(client=None) -> None:
    # Retry notification-only failures without ever repeating the HA action.
    if not TOKEN or not ALLOWED_CHAT:
        return
    pending = rows('''SELECT l.action_key,l.routine_id FROM routine_ha_action_log l
        JOIN routines r ON r.id=l.routine_id
        WHERE l.status='success' AND l.notification_sent=0 AND COALESCE(r.ha_notify_telegram,1)=1
        ORDER BY l.created_at,l.action_key LIMIT 10''')
    for item in pending:
        await _deliver_routine_ha_notification(int(item['routine_id']), str(item['action_key']), client=client)


@app.post('/api/routines/{routine_id}/ha-action')
async def run_routine_ha_action(routine_id: int):
    result = await _execute_routine_ha_action(routine_id, 'manual', manual=True)
    if not result.get('executed'):
        raise HTTPException(502, result.get('message') or 'Home Assistant action could not be executed.')
    return result


async def _process_due_routine_ha_actions(now: datetime, client=None) -> None:
    current_day = now.date().isoformat()
    for routine in rows("SELECT id,next_due,routine_time,ha_action_type,ha_action_timing FROM routines WHERE routine_group='mikasa' AND ha_action_type!='none' AND ha_action_type IS NOT NULL"):
        if str(routine.get('ha_action_timing') or 'due') not in ('due','both'):
            continue
        scheduled_day = str(routine.get('next_due') or '')
        if not scheduled_day or scheduled_day > current_day:
            continue
        try:
            date.fromisoformat(scheduled_day)
        except ValueError:
            continue
        try:
            due_time = datetime.strptime(str(routine.get('routine_time') or '10:00'), '%H:%M').time()
        except ValueError:
            due_time = time(10, 0)
        if now.time() < due_time:
            continue
        try:
            await _execute_routine_ha_action(int(routine['id']), 'due', scheduled_day,
                                             client=client, completed_on=now.date())
        except Exception as exc:
            print(f'Routine Home Assistant action warning for {routine["id"]}: {exc}', flush=True)


# End Personal finance and Home Assistant routines


@app.get('/api/ha/state')
def ha_state():
    s=summary()
    return {
        'weight_kg': s['latest_weight']['kg'] if s['latest_weight'] else None,
        'weight_previous_kg': (s['weight_progress']['previous'] or {}).get('kg'),
        'weight_change_kg': s['weight_progress']['change_kg'],
        'weight_trend': s['weight_progress']['direction'],
        'unpaid_bills': s['unpaid_bills'],
        'unpaid_total_mad': s['unpaid_total_mad'],
        'expiring_documents': s['expiring_documents'],
        'open_tasks': s['open_tasks'],
        'events_today': s['events_today'],
        'routines_due_today': s['routines_due_today'],
        'next_routine': s['next_routine']['name'] if s['next_routine'] else None,
        'today_agenda_count': s['today_agenda_count'],
        'today_open_items': s['today_open_items'],
        'today_agenda_date': s['today_agenda']['date'],
        'today_agenda': s['today_agenda']['items'],
    }
def _telegram_response_data(response, action: str) -> dict:
    """Return a confirmed Telegram API payload, not merely an HTTP-success response."""
    try:
        data = response.json()
    except Exception as exc:
        response.raise_for_status()
        raise RuntimeError(f'Telegram {action} returned an unreadable response.') from exc
    if not isinstance(data, dict) or data.get('ok') is not True:
        description = data.get('description', 'Telegram did not confirm the request.') if isinstance(data, dict) else 'Telegram returned an invalid response.'
        status = getattr(response, 'status_code', None)
        status_text = f' (HTTP {status})' if status is not None else ''
        raise RuntimeError(f'Telegram {action} failed{status_text}: {description}')
    response.raise_for_status()
    return data


def build_bill_reminders(now: datetime | None = None) -> list[tuple[str, int, str, str]]:
    """Build strict bill reminders: one 3-day notice, then repeat every four hours from T-1 day until paid."""
    now = now or datetime.now()
    today = now.date()
    reminders: list[tuple[str, int, str, str]] = []
    for bill in active_bill_occurrences():
        try:
            due_day = date.fromisoformat(bill['due_date'])
        except (TypeError, ValueError):
            continue
        days_left = (due_day - today).days
        amount = float(bill.get('amount_mad') or 0)
        due_label = due_day.strftime('%d/%m/%y')
        if 1 < days_left <= 3:
            # Key the first reminder to the bill's due date so a scheduler restart
            # or repeated polling cannot send the same 3-day notice again.
            reminder_key = due_day.isoformat()
            if one("SELECT id FROM notification_log WHERE kind='bill-3day' AND item_id=? AND reminder_date=?",
                   (int(bill['id']), reminder_key)):
                continue
            amount_text = f'{amount:.2f}' if amount > 0 else ''
            message = mikasa_persona.reminder_bill_early(bill['name'], amount_text, days_left, due_label)
            reminders.append(('bill-3day', int(bill['id']), reminder_key, message))
        elif days_left <= 1:
            # Use the persisted send timestamp, not a wall-clock bucket, so the
            # interval remains at least four hours even across app restarts.
            last = one("SELECT reminder_date FROM notification_log WHERE kind='bill-4h' AND item_id=? ORDER BY id DESC LIMIT 1",
                       (int(bill['id']),))
            last_sent = None
            if last and last.get('reminder_date'):
                try:
                    last_sent = datetime.fromisoformat(last['reminder_date'])
                except (TypeError, ValueError):
                    last_sent = None
            if last_sent is not None and now - last_sent < timedelta(hours=4):
                continue
            reminder_key = now.isoformat(timespec='seconds')
            if days_left == 1:
                due_status = 'Due tomorrow'
            elif days_left == 0:
                due_status = 'Due today'
            else:
                due_status = f'Overdue by {abs(days_left)} days'
            amount_text = f'{amount:.2f}' if amount > 0 else ''
            message = mikasa_persona.reminder_bill(bill['name'], amount_text, due_status, due_label)
            reminders.append(('bill-4h', int(bill['id']), reminder_key, message))
    return reminders
















_TELEGRAM_INLINE_MARKUP_RE = re.compile(
    r'\[([^\]\n]+)\]\((https?://[^)\s]+)\)'
    r'|`([^`\n]+)`|\*\*([^*\n]+)\*\*|~~([^~\n]+)~~'
    r'|(?<!\*)\*([^*\n]+)\*(?!\*)'
)
_TELEGRAM_LABEL_RE = re.compile(r'^(\s*[•\-]\s*)([^:\n]{1,55}:)(.*)$')
_TELEGRAM_HEADING_WORDS = re.compile(
    r'\b(TODAY|TOMORROW|OPEN TASKS|UNPAID BILLS|ROUTINES|FITNESS|'
    r'DOCUMENTS|PLANNER|LAST 7 DAYS|SUMMARY|STATUS|UP NEXT|SHOPPING|'
    r'MEALS|WEEKLY REVIEW|DAILY REVIEW)\b'
)


def _telegram_inline_html(value: str) -> str:
    """Convert a deliberately small Markdown subset to safe Telegram HTML.

    All ordinary text is escaped first. Only the tags emitted here can reach
    Telegram's HTML parser; user-entered titles and notes can never inject tags.
    """
    source = str(value or '')
    pieces: list[str] = []
    cursor = 0
    for match in _TELEGRAM_INLINE_MARKUP_RE.finditer(source):
        pieces.append(html.escape(source[cursor:match.start()], quote=False))
        label, href, code, bold, strike, italic = match.groups()
        if label is not None and href is not None:
            parsed = urlparse(href)
            if parsed.scheme in {'http', 'https'} and parsed.netloc:
                pieces.append(
                    f'<a href="{html.escape(href, quote=True)}">'
                    f'{html.escape(label, quote=False)}</a>'
                )
            else:
                pieces.append(html.escape(match.group(0), quote=False))
        elif code is not None:
            pieces.append(f'<code>{html.escape(code, quote=False)}</code>')
        elif bold is not None:
            pieces.append(f'<b>{html.escape(bold, quote=False)}</b>')
        elif strike is not None:
            pieces.append(f'<s>{html.escape(strike, quote=False)}</s>')
        elif italic is not None:
            pieces.append(f'<i>{html.escape(italic, quote=False)}</i>')
        cursor = match.end()
    pieces.append(html.escape(source[cursor:], quote=False))
    return ''.join(pieces)


def _telegram_bold_html(value: str) -> str:
    """Bold a heading/label without nesting an existing Markdown bold span."""
    converted = _telegram_inline_html(value)
    if converted.startswith('<b>') and converted.endswith('</b>'):
        return converted
    return f'<b>{converted}</b>'


def _telegram_format_html(message: str) -> str:
    """Render readable Telegram rich text while preserving the original layout."""
    rendered: list[str] = []
    for raw_line in str(message or '').split('\n'):
        line = raw_line
        heading = re.match(r'^\s{0,3}#{1,3}\s+(.+?)\s*#*\s*$', line)
        if heading:
            rendered.append(_telegram_bold_html(heading.group(1)))
            continue

        label = _TELEGRAM_LABEL_RE.match(line)
        if label:
            bullet, title, detail = label.groups()
            rendered.append(
                html.escape(bullet, quote=False)
                + _telegram_bold_html(title[:-1]) + ':'
                + _telegram_inline_html(detail)
            )
            continue

        stripped = line.strip()
        upper = stripped.upper()
        has_letters = any(char.isalpha() for char in stripped)
        is_short_heading = (
            bool(stripped)
            and len(stripped) <= 90
            and has_letters
            and (stripped == upper or bool(_TELEGRAM_HEADING_WORDS.search(upper)))
        )
        if is_short_heading:
            rendered.append(_telegram_bold_html(line))
        else:
            rendered.append(_telegram_inline_html(line))
    return '\n'.join(rendered)


def _telegram_utf16_units(value: str) -> int:
    """Telegram's message limits are character based; count astral symbols safely."""
    return len(str(value).encode('utf-16-le')) // 2


def _telegram_split_long_line(line: str, max_units: int) -> list[str]:
    """Split one unusually long line without breaking a Unicode code point."""
    remaining = str(line)
    if not remaining:
        return ['']
    parts: list[str] = []
    while remaining:
        if _telegram_utf16_units(_telegram_format_html(remaining)) <= max_units:
            parts.append(remaining)
            break

        low, high, best = 1, len(remaining), 0
        while low <= high:
            middle = (low + high) // 2
            candidate = remaining[:middle]
            if _telegram_utf16_units(_telegram_format_html(candidate)) <= max_units:
                best = middle
                low = middle + 1
            else:
                high = middle - 1
        if best < 1:
            raise ValueError('A Telegram message contains a character sequence that cannot be split safely.')

        cut = best
        # Prefer a word boundary unless doing so would create a tiny fragment.
        boundary = remaining.rfind(' ', 0, best + 1)
        if boundary >= max(1, int(best * 0.70)):
            cut = boundary
        piece = remaining[:cut].rstrip()
        if not piece:
            piece = remaining[:best]
            cut = best
        parts.append(piece)
        remaining = remaining[cut:].lstrip()
    return parts


def _telegram_split_message(message: str, max_units: int = 3900) -> list[str]:
    """Split a reply into safe Telegram-sized messages, preferring line breaks."""
    source = str(message or '').strip()
    if not source:
        return []
    chunks: list[str] = []
    current = ''
    has_current = False
    for line in source.split('\n'):
        pieces = _telegram_split_long_line(line, max_units)
        for piece in pieces:
            candidate = piece if not has_current else current + '\n' + piece
            if has_current and _telegram_utf16_units(_telegram_format_html(candidate)) > max_units:
                chunks.append(current)
                current = piece
                has_current = True
            else:
                current = candidate
                has_current = True
    if has_current:
        chunks.append(current)
    return chunks


async def _send_telegram_text(client, message: str, *, chat_id: str | None = None,
                             reply_markup: dict | None = None, context: str = 'notification',
                             add_voice: bool = True) -> None:
    """Single safe, rich-text Telegram gateway with chunking and parse fallback."""
    localized = await _mikasa_localize_for_delivery(str(message or '').strip())
    language = get_mikasa_brain_settings()['language']
    voiced = mikasa_persona.ensure_voice(localized, context=context) if add_voice else localized
    plain_text = mikasa_persona.to_english_text(voiced)
    chunks = _telegram_split_message(plain_text)
    if not chunks:
        return

    for index, chunk in enumerate(chunks):
        payload = {
            'chat_id': chat_id or ALLOWED_CHAT,
            'text': _telegram_format_html(chunk),
            'parse_mode': 'HTML',
            'disable_web_page_preview': True,
        }
        # Show a keyboard only once, on the final part of a multi-message reply.
        if reply_markup is not None and index == len(chunks) - 1:
            payload['reply_markup'] = reply_markup
        sent = await client.post(
            f'https://api.telegram.org/bot{TOKEN}/sendMessage',
            json=payload,
        )
        try:
            _telegram_response_data(sent, 'sendMessage')
        except RuntimeError as exc:
            error_text = str(exc).casefold()
            if 'parse' not in error_text and 'entity' not in error_text:
                raise
            # If Telegram ever rejects formatting, retry the same chunk as
            # plain text instead of losing the user's answer.
            plain_payload = dict(payload)
            plain_payload.pop('parse_mode', None)
            plain_payload['text'] = chunk
            fallback = await client.post(
                f'https://api.telegram.org/bot{TOKEN}/sendMessage',
                json=plain_payload,
            )
            _telegram_response_data(fallback, 'sendMessage plain-text fallback')

    if context == 'photo_feedback':
        _telegram_setting_set('mikasa_photo_feedback_pending_at', datetime.now().isoformat(timespec='seconds'))
        _telegram_setting_set('mikasa_last_outbound_prompt', 'photo_feedback')
    elif context == 'photo_confirmation':
        _telegram_setting_set('mikasa_last_outbound_prompt', 'photo_confirmation')
    else:
        # A later Telegram message becomes the most recent prompt. This avoids
        # an old photo YES/NO stealing a meal or another app confirmation.
        _telegram_setting_set('mikasa_photo_feedback_pending_at', '')
        _telegram_setting_set('mikasa_photo_replace_confirmation_pending', '')
        _telegram_setting_set('mikasa_last_outbound_prompt', 'other')


async def _send_scheduled_mikasa_messages(client, now: datetime) -> None:
    """Send opt-in daily messages once per local date, after Telegram confirms delivery."""
    preferences = get_telegram_preferences()
    if mikasa_morning_report_due(now, preferences):
        try:
            await _send_telegram_text(client, build_morning_report(now.date()))
            _telegram_setting_set('morning_report_last_sent', now.date().isoformat())
        except Exception as exc:
            print(f'Mikasa morning report warning: {exc}', flush=True)
    if mikasa_evening_recap_due(now, preferences):
        try:
            await _send_telegram_text(client, build_evening_recap(now.date()), context='notification', add_voice=False)
            _telegram_setting_set('evening_recap_last_sent', now.date().isoformat())
        except Exception as exc:
            print(f'Mikasa evening recap warning: {type(exc).__name__}: {str(exc)[:180]}', flush=True)
    if mikasa_playful_message_due(now, preferences):
        try:
            await _send_telegram_text(client, build_mikasa_playful_message(now.date()))
            _telegram_setting_set('playful_messages_last_sent', now.date().isoformat())
        except Exception as exc:
            print(f'Mikasa playful message warning: {exc}', flush=True)
    if mikasa_weekly_productivity_due(now, preferences):
        try:
            await _send_telegram_text(client, build_weekly_productivity_review(now.date()), context='notification', add_voice=False)
            _telegram_setting_set('weekly_productivity_last_sent', now.date().isoformat())
        except Exception as exc:
            print(f'Mikasa weekly productivity review warning: {type(exc).__name__}: {str(exc)[:180]}', flush=True)
    await _send_finance_weekly_report_if_due(client, now)


def _mikasa_photo_interval_days(value: str | None = None) -> int:
    return {'daily': 1, 'every_3_days': 3, 'weekly': 7}.get(
        str(value or _telegram_setting_get('mikasa_photo_rotation_interval', 'weekly')), 7
    )


def _mikasa_available_photos() -> list[Path]:
    try:
        return sorted((item for item in MIKASA_PHOTO_DIR.iterdir()
                       if item.is_file() and not item.is_symlink() and item.suffix.lower() == '.jpg'), key=lambda item: item.name.lower())
    except OSError:
        return []


async def _apply_mikasa_profile_photo(client, photo_path: Path, now: datetime | None = None) -> None:
    """Upload a fresh static JPG through Telegram Bot API and ask for feedback."""
    import httpx
    now = now or datetime.now()
    photo_path = Path(photo_path)
    if photo_path.is_symlink() or not photo_path.is_file() or photo_path.parent.resolve() != MIKASA_PHOTO_DIR.resolve():
        raise FileNotFoundError('The selected Mikasa photo is no longer in the gallery.')
    content = photo_path.read_bytes()
    _mikasa_validate_jpeg(content)
    profile = await client.post(
        f'https://api.telegram.org/bot{TOKEN}/setMyProfilePhoto',
        data={'photo': json.dumps({'type': 'static', 'photo': 'attach://photo_file'})},
        files={'photo_file': (photo_path.name, content, 'image/jpeg')},
    )
    _telegram_response_data(profile, 'setMyProfilePhoto')
    _telegram_setting_set('mikasa_photo_active_file', photo_path.name)
    # The selected website/chat avatar follows every successful Telegram profile change.
    _telegram_setting_set('mikasa_avatar_file', photo_path.name)
    _telegram_setting_set('mikasa_avatar_updated_at', now.isoformat(timespec='seconds'))
    _telegram_setting_set('mikasa_photo_last_changed_at', now.isoformat(timespec='seconds'))
    _telegram_setting_set('mikasa_photo_feedback_pending', photo_path.name)
    _telegram_setting_set('mikasa_photo_feedback_pending_at', '')
    _telegram_setting_set('mikasa_photo_last_attempt_at', now.isoformat(timespec='seconds'))

    caption = mikasa_persona.ensure_voice(mikasa_persona.photo_changed_message(), context='message')
    if ALLOWED_CHAT:
        try:
            preview = await client.post(
                f'https://api.telegram.org/bot{TOKEN}/sendPhoto',
                data={'chat_id': ALLOWED_CHAT, 'caption': caption},
                files={'photo': (photo_path.name, content, 'image/jpeg')},
            )
            _telegram_response_data(preview, 'sendPhoto')
            _telegram_setting_set('mikasa_photo_feedback_pending_at', now.isoformat(timespec='seconds'))
            _telegram_setting_set('mikasa_last_outbound_prompt', 'photo_feedback')
        except Exception as exc:
            # A profile update is already confirmed; a preview failure must not roll it back.
            print(f'Mikasa profile photo changed, but preview delivery failed: {exc}', flush=True)
            try:
                await _send_telegram_text(client, caption, context='photo_feedback')
            except Exception as fallback_exc:
                print(f'Mikasa profile-photo feedback message failed: {fallback_exc}', flush=True)


MIKASA_PHOTO_CONFIRMATION_TTL = timedelta(minutes=15)


def _request_mikasa_photo_replacement() -> str:
    """Ask before changing a profile photo; the affirmative reply is state-scoped."""
    photos = _mikasa_available_photos()
    active = _telegram_setting_get('mikasa_photo_active_file', '')
    alternatives = [item for item in photos if item.name != active]
    if not alternatives:
        _telegram_setting_set('mikasa_photo_feedback_pending', '')
        _telegram_setting_set('mikasa_photo_feedback_pending_at', '')
        return mikasa_persona.photo_unavailable_reply()
    _telegram_setting_set('mikasa_photo_feedback_pending', '')
    _telegram_setting_set('mikasa_photo_feedback_pending_at', '')
    _telegram_setting_set('mikasa_photo_change_requested', '0')
    _telegram_setting_set(
        'mikasa_photo_replace_confirmation_pending',
        datetime.now().isoformat(timespec='seconds'),
    )
    _telegram_setting_set('mikasa_last_outbound_prompt', 'photo_confirmation')
    return mikasa_persona.photo_change_requested_reply()




async def _maybe_rotate_mikasa_photo(client, now: datetime | None = None, *, force: bool = False) -> bool:
    """Apply one different gallery photo when the configured interval is due."""
    now = now or datetime.now()
    requested = _telegram_setting_get('mikasa_photo_change_requested', '0') == '1'
    enabled = _telegram_setting_get('mikasa_photo_rotation_enabled', '0') == '1'
    if not (enabled or force or requested) or not TOKEN or not ALLOWED_CHAT:
        return False

    last_attempt_raw = _telegram_setting_get('mikasa_photo_last_attempt_at', '')
    if not (force or requested) and last_attempt_raw:
        try:
            last_attempt = datetime.fromisoformat(last_attempt_raw)
            if now - last_attempt < timedelta(minutes=30):
                return False
        except ValueError:
            pass

    last_changed_raw = _telegram_setting_get('mikasa_photo_last_changed_at', '')
    if not (force or requested) and last_changed_raw:
        try:
            last_changed = datetime.fromisoformat(last_changed_raw)
            if now - last_changed < timedelta(days=_mikasa_photo_interval_days()):
                return False
        except ValueError:
            pass

    photos = _mikasa_available_photos()
    if not photos:
        return False
    active = _telegram_setting_get('mikasa_photo_active_file', '')
    alternatives = [item for item in photos if item.name != active]
    if not alternatives:
        # A single currently active image is not needlessly re-uploaded. The
        # user can add another image and the next scheduled check will use it.
        if active and photos[0].name == active:
            if requested:
                _telegram_setting_set('mikasa_photo_change_requested', '0')
            return False
        alternatives = photos
    selected = random.choice(alternatives)
    _telegram_setting_set('mikasa_photo_last_attempt_at', now.isoformat(timespec='seconds'))
    try:
        await _apply_mikasa_profile_photo(client, selected, now)
    except Exception as exc:
        # Throttle failures and retain the active photo; never claim a failed update.
        print(f'Mikasa profile-photo update failed; keeping the previous picture: {exc}', flush=True)
        return False
    _telegram_setting_set('mikasa_photo_change_requested', '0')
    return True


async def routine_ha_action_loop():
    """Run configured due-time Home Assistant actions independently of Telegram polling."""
    import httpx
    async with httpx.AsyncClient(timeout=15) as client:
        while True:
            _worker_heartbeat('routine-ha-actions', phase='processing')
            success = True
            try:
                await _process_due_routine_ha_actions(datetime.now(), client)
                await _retry_pending_routine_ha_notifications(client)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                success = False
                _worker_mark_error('routine-ha-actions', exc, phase='action-error')
                _LOGGER.exception('Home Assistant routine action scheduler failed')
            await _worker_sleep('routine-ha-actions', 15, last_cycle_succeeded=success)


async def reminder_loop():
    """Send Telegram reminders, including staged bill notices and four-hour urgent bill follow-ups."""
    import httpx
    async with httpx.AsyncClient(timeout=15) as client:
        while True:
            _worker_heartbeat('reminders', phase='checking-reminders')
            success = True
            try:
                now = datetime.now()
                today = now.date()
                await _send_scheduled_mikasa_messages(client, now)
                try:
                    await _maybe_rotate_mikasa_photo(client, now)
                except Exception as photo_exc:
                    print(f'Mikasa profile-photo rotation warning: {photo_exc}', flush=True)
                normalize_overdue_routine_dates(today)
                await _process_due_routine_ha_actions(now, client)
                reminders = []
                reminders.extend(build_bill_reminders(now))
                for t in rows("SELECT * FROM tasks WHERE status!='done' AND due_date IS NOT NULL"):
                    try:
                        due_day = date.fromisoformat(t['due_date'])
                        if t.get('due_time'):
                            due_at = datetime.combine(due_day, datetime.strptime(t['due_time'], '%H:%M').time())
                            if due_at <= now:
                                reminder_key = due_at.strftime('%Y-%m-%dT%H:%M')
                                reminders.append(('task-time', t['id'], reminder_key, mikasa_persona.reminder_task(t['title'], at_time='now')))
                        elif due_day <= today:
                            reminders.append(('task', t['id'], today.isoformat(), mikasa_persona.reminder_task(t['title'], due_day.strftime('%d/%m'))))
                    except Exception:
                        continue
                # When a home-meal batch runs out, notify the user on the due
                # date with a direct shortcut for entering the newly cooked stock.
                for cook in rows("""SELECT mcr.id,mcr.due_date,r.name
                                  FROM meal_cook_reminders mcr
                                  JOIN recipes r ON r.id=mcr.recipe_id
                                  WHERE mcr.status='open' AND mcr.due_date<=? AND r.meal_source='home' AND r.remind_when_empty=1 AND COALESCE(r.plates_ready,0)=0
                                  ORDER BY mcr.due_date,mcr.id""", (today.isoformat(),)):
                    already_sent = one('SELECT id FROM notification_log WHERE kind=? AND item_id=? AND reminder_date=?',
                                       ('meal-cook', int(cook['id']), cook['due_date']))
                    if already_sent:
                        continue
                    await _send_telegram_text(
                        client, mikasa_persona.reminder_cook(cook['name']),
                        reply_markup=_meal_cook_reminder_keyboard(int(cook['id'])), context='notification'
                    )
                    with connect() as c:
                        c.execute('INSERT OR IGNORE INTO notification_log(kind,item_id,reminder_date) VALUES(?,?,?)',
                                  ('meal-cook', int(cook['id']), cook['due_date']))
                # Meal messages follow the user's local Home Assistant timezone (TZ in run.sh).
                # 14:00 announces the plate; 22:00 asks whether it was eaten.
                today_meal = one("SELECT dm.id,dm.plan_date,dm.status,dm.suggestion_notified_date,dm.checkin_notified_date, r.name AS recipe_name,r.calories_kcal FROM daily_meals dm JOIN recipes r ON r.id=dm.recipe_id WHERE dm.plan_date=? LIMIT 1", (today.isoformat(),))
                meal_checkin_message = None
                if today_meal and today_meal['status'] == 'pending':
                    kcal = f"\n{float(today_meal['calories_kcal']):g} kcal per plate" if today_meal.get('calories_kcal') is not None else ''
                    # Do not send a stale 14:00 announcement after 22:00 if the app was offline all afternoon.
                    if time(14, 0) <= now.time() < time(22, 0) and today_meal.get('suggestion_notified_date') != today.isoformat():
                        message = (mikasa_persona.meal_suggestion(today_meal['recipe_name'], kcal))
                        await _send_telegram_text(client, message, context='notification')
                        with connect() as c:
                            c.execute("UPDATE daily_meals SET suggestion_notified_date=? WHERE id=? AND status='pending'", (today.isoformat(), int(today_meal['id'])))
                    if now.time() >= time(22, 0) and today_meal.get('checkin_notified_date') != today.isoformat():
                        meal_checkin_message = mikasa_persona.meal_checkin(today_meal['recipe_name'], kcal)
                if meal_checkin_message:
                    await _send_telegram_text(client, meal_checkin_message, context='notification')
                    if today_meal:
                        with connect() as c:
                            c.execute("UPDATE daily_meals SET checkin_notified_date=? WHERE id=? AND status='pending'", (today.isoformat(), int(today_meal['id'])))
                reminders.extend(build_routine_reminders(now))
                for kind, item_id, reminder_date, message in reminders:
                    already_sent = one('SELECT id FROM notification_log WHERE kind=? AND item_id=? AND reminder_date=?', (kind, item_id, reminder_date))
                    if already_sent:
                        if kind == 'routine-late':
                            roll_forward_late_routine(int(item_id), date.fromisoformat(reminder_date))
                        continue
                    await _send_telegram_text(client, message, context='notification')
                    with connect() as c:
                        c.execute('INSERT OR IGNORE INTO notification_log(kind,item_id,reminder_date) VALUES(?,?,?)', (kind, item_id, reminder_date))
                    if kind in ('routine-time', 'routine-late'):
                        _telegram_record_routine_offer(int(item_id))
                    if kind == 'routine-late':
                        roll_forward_late_routine(int(item_id), date.fromisoformat(reminder_date))
            except Exception as e:
                success = False
                _worker_mark_error('reminders', e, phase='reminder-error')
                _LOGGER.exception('Reminder scheduler failed')
            await _worker_sleep('reminders', 15, last_cycle_succeeded=success)

def _finance_quick_entry_category(transaction_type: str, label: str) -> str:
    '''Choose a sensible category from a short label; keep unrecognized labels as Other.'''
    kind = 'income' if transaction_type == 'income' else 'expense'
    text_value = re.sub(r'[^a-z0-9]+', ' ', str(label or '').casefold()).strip()
    if kind == 'expense' and any(term in text_value for term in ('grocery', 'groceries', 'supermarket', 'food shop', 'food shopping')):
        return 'Groceries'
    categories = FINANCE_CATEGORIES[kind]
    for category in categories:
        key = re.sub(r'[^a-z0-9]+', ' ', category.casefold()).strip()
        if key and (key in text_value or text_value == key):
            return category
    aliases = {
        'income': {
            'salary': ('salary', 'payroll', 'wage'),
            'Business': ('business', 'sales'),
            'Freelance': ('freelance', 'client', 'project'),
            'Gift': ('gift', 'present'),
            'Refund': ('refund', 'returned'),
        },
        'expense': {
            'Cafés / Restaurants': ('cafe', 'cafes', 'coffee', 'coffees', 'restaurant', 'restaurants', 'takeaway', 'food out'),
            'Clothes': ('clothes', 'clothing', 'shoes', 'shirt', 'trousers', 'jacket'),
            'Housing': ('rent', 'housing', 'apartment', 'house'),
            'Personal care': ('personal care', 'haircut', 'barber', 'shampoo', 'grooming', 'cosmetics'),
            'Bills': ('bill', 'bills', 'invoice', 'electricity', 'water', 'internet', 'wifi', 'phone', 'mobile', 'utility'),
            'Motorcycle and car': ('motorcycle', 'motorbike', 'bike', 'scooter', 'car', 'vehicle', 'fuel', 'petrol', 'gasoline', 'maintenance'),
            'Groceries': ('grocery', 'groceries', 'supermarket', 'food shop', 'food shopping', 'market food'),
            'Shopping': ('shopping', 'shop', 'retail', 'purchase', 'clothing store'),
            'Other': ('other', 'miscellaneous'),
        },
    }
    for category, keywords in aliases[kind].items():
        if any(keyword in text_value for keyword in keywords):
            return category
    return 'Other income' if kind == 'income' else 'Other'











def _telegram_main_keyboard() -> dict:
    """Persistent, grouped shortcuts for the everyday XROB areas.

    Meal YES/NO confirmations are intentionally not permanent keyboard buttons;
    they are only shown in the relevant guided meal flow to avoid accidental taps.
    """
    return {
        'keyboard': [
            [{'text': '📅 Today'}, {'text': '📆 Tomorrow'}],
            [{'text': '🔁 Routines'}, {'text': '🍽 Meals'}],
            [{'text': '⚖️ Add weight'}, {'text': '🏃 Add treadmill'}],
            [{'text': '☀️ Solar'}, {'text': '💳 Bills'}],
            [{'text': '➕ Add income'}, {'text': '➖ Add expense'}],
            [{'text': '📈 Fitness week'}, {'text': '💰 Financials'}],
        ],
        'resize_keyboard': True,
        'is_persistent': True,
        'input_field_placeholder': 'Ask Mikasa or choose a shortcut',
    }


_TELEGRAM_CALLBACK_COMMANDS = {
    'xrob:today': '/today',
    'xrob:tomorrow': '/tomorrow',
    'xrob:week': '/agenda',
    'xrob:tasks': '/tasks',
    'xrob:routines': '/routines',
    'xrob:meals': '/meals',
    'xrob:shopping': '/shopping',
    'xrob:fitness': '/fitnessweek',
    'xrob:bills': '/bills',
    'xrob:weight': '/weight',
    'xrob:treadmill': '/treadmill',
    'xrob:status': '/status',
    'xrob:income': '/income',
    'xrob:expense': '/expense',
    'xrob:finance': '/finance',
    # Keep old inline-message callbacks working after the new Menu-button rollout.
    'xrob:energy': '/energy',
}


def _telegram_inline_menu_keyboard() -> dict:
    """Compact inline navigation for /start and /help; every action is allowlisted."""
    rows = (
        (('📅 Today', 'xrob:today'), ('📆 Tomorrow', 'xrob:tomorrow')),
        (('🔁 Routines', 'xrob:routines'), ('🍽 Meals', 'xrob:meals')),
        (('⚖️ Add weight', 'xrob:weight'), ('🏃 Add treadmill', 'xrob:treadmill')),
        (('💳 Bills', 'xrob:bills'),),
        (('➕ Add income', 'xrob:income'), ('➖ Add expense', 'xrob:expense')),
        (('📈 Fitness week', 'xrob:fitness'), ('💰 Financials', 'xrob:finance')),
        (('📊 XROB status', 'xrob:status'),),
    )
    buttons = [[{'text': label, 'callback_data': data} for label, data in row] for row in rows]
    return {'inline_keyboard': buttons}


def _telegram_callback_command(callback_data: Any) -> str | None:
    """Return a fixed supported command; never execute arbitrary callback input."""
    return _TELEGRAM_CALLBACK_COMMANDS.get(str(callback_data or '').strip())


def _meal_cook_reminder_keyboard(reminder_id: int) -> dict:
    """Offer precise controls for a due meal-preparation reminder."""
    reminder_id = int(reminder_id)
    return {'inline_keyboard': [[
        {'text': '⏸ Snooze', 'callback_data': f'meal-cook:snooze:{reminder_id}'},
        {'text': '📅 Tomorrow', 'callback_data': f'meal-cook:tomorrow:{reminder_id}'},
    ]]}


def _apply_meal_cook_reminder_action(reminder_id: int, action: str) -> str:
    """Apply a meal reminder action without changing the meal plan or stock."""
    if action not in ('snooze', 'tomorrow'):
        raise ValueError('This meal reminder action is not supported.')
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        reminder = c.execute('''SELECT mcr.id,mcr.recipe_id,mcr.due_date,mcr.status,
                r.name,r.meal_source,r.remind_when_empty,r.plates_ready,r.is_active
            FROM meal_cook_reminders mcr JOIN recipes r ON r.id=mcr.recipe_id
            WHERE mcr.id=?''', (int(reminder_id),)).fetchone()
        if not reminder:
            return 'This meal reminder is no longer available.'
        if reminder['status'] != 'open':
            return 'This reminder has already been handled.'
        if (reminder['meal_source'] != 'home' or not int(reminder['remind_when_empty'] or 0)
                or not int(reminder['is_active'] or 0)):
            c.execute("UPDATE meal_cook_reminders SET status='cancelled' WHERE id=?", (int(reminder_id),))
            return 'This meal no longer needs a preparation reminder.'
        if int(reminder['plates_ready'] or 0) > 0:
            c.execute("UPDATE meal_cook_reminders SET status='done' WHERE id=?", (int(reminder_id),))
            return f"{reminder['name']} has already been replenished. I’ll remind you again only after its stock runs out."
        if action == 'snooze':
            c.execute("UPDATE meal_cook_reminders SET status='snoozed' WHERE id=? AND status='open'", (int(reminder_id),))
            return f"I’ve snoozed {reminder['name']}. I’ll stay quiet until you replenish it; a new reminder can appear after that stock runs out again."

        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        existing = c.execute('''SELECT id,status FROM meal_cook_reminders
            WHERE recipe_id=? AND due_date=? AND id!=?''',
            (int(reminder['recipe_id']), tomorrow, int(reminder_id))).fetchone()
        if existing:
            # Reuse tomorrow's row even when it was snoozed previously: an
            # explicit Tomorrow tap must always produce one active reminder.
            if existing['status'] in ('cancelled', 'done', 'snoozed'):
                c.execute("UPDATE meal_cook_reminders SET status='open' WHERE id=?", (int(existing['id']),))
            c.execute("UPDATE meal_cook_reminders SET status='cancelled' WHERE id=?", (int(reminder_id),))
        else:
            c.execute("UPDATE meal_cook_reminders SET due_date=? WHERE id=? AND status='open'", (tomorrow, int(reminder_id)))
        return f"I’ve moved the {reminder['name']} preparation reminder to tomorrow. Your meal stock and plan are unchanged."


@app.post('/api/meal-cook-reminders/{reminder_id}/action')
def meal_cook_reminder_action(reminder_id: int, payload: Payload):
    action = str((payload.data or {}).get('action') or '').strip().lower()
    if action not in ('snooze', 'tomorrow'):
        raise HTTPException(400, 'Choose snooze or tomorrow.')
    message = _apply_meal_cook_reminder_action(reminder_id, action)
    return {'success': True, 'action': action, 'reminder_id': reminder_id, 'message': message}


def _telegram_commit_offset(update_id: int) -> int:
    next_offset = int(update_id) + 1
    with connect() as c:
        c.execute(
            "INSERT INTO telegram_state(key,value) VALUES('update_offset',?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(next_offset),),
        )
    return next_offset


async def _telegram_answer_callback(client, callback_id: str, text: str = '') -> None:
    if not callback_id:
        return
    payload: dict[str, Any] = {'callback_query_id': callback_id}
    if text:
        payload['text'] = str(text)[:180]
    response = await client.post(
        f'https://api.telegram.org/bot{TOKEN}/answerCallbackQuery', json=payload
    )
    _telegram_response_data(response, 'answerCallbackQuery')


async def _telegram_process_callback(client, update: dict[str, Any], keyboard: dict) -> int:
    """Run one allowlisted inline-menu action using the same durable reply queue."""
    update_id = int(update.get('update_id') or 0)
    callback = update.get('callback_query') or {}
    callback_id = str(callback.get('id') or '')
    message = callback.get('message') or {}
    chat = str((message.get('chat') or {}).get('id', ''))
    callback_data = str(callback.get('data') or '').strip()
    command = _telegram_callback_command(callback_data)
    cook_match = re.fullmatch(r'meal-cook:(snooze|tomorrow):([1-9][0-9]{0,8})', callback_data)

    if chat != ALLOWED_CHAT or (command is None and cook_match is None):
        try:
            await _telegram_answer_callback(client, callback_id, 'This action is not available here.')
        except Exception as exc:
            print(f'Telegram rejected callback acknowledgement warning: {exc}', flush=True)
        return _telegram_commit_offset(update_id)

    if cook_match is not None:
        action, reminder_id = cook_match.group(1), int(cook_match.group(2))
        try:
            result = _apply_meal_cook_reminder_action(reminder_id, action)
        except Exception as exc:
            print(f'Telegram meal reminder callback failed for update {update_id}: {exc}', flush=True)
            result = 'I could not update that meal reminder. Please open Meals and try again.'
        try:
            await _telegram_answer_callback(client, callback_id, result)
        except Exception as exc:
            print(f'Telegram meal callback acknowledgement warning: {exc}', flush=True)
        message_id = message.get('message_id')
        if message_id:
            try:
                response = await client.post(
                    f'https://api.telegram.org/bot{TOKEN}/editMessageReplyMarkup',
                    json={'chat_id': chat, 'message_id': int(message_id), 'reply_markup': {'inline_keyboard': []}},
                )
                _telegram_response_data(response, 'editMessageReplyMarkup')
            except Exception as exc:
                print(f'Telegram meal callback keyboard cleanup warning: {exc}', flush=True)
        return _telegram_commit_offset(update_id)

    try:
        await _telegram_answer_callback(client, callback_id)
    except Exception as exc:
        # Answering a callback is a UI convenience; a transient failure there
        # must not stop the actual, authorized command from being processed.
        print(f'Telegram callback acknowledgement warning: {exc}', flush=True)

    queued = one('SELECT reply,sent_at FROM telegram_inbox WHERE update_id=?', (update_id,))
    if queued and queued.get('sent_at'):
        return _telegram_commit_offset(update_id)
    if queued:
        reply = str(queued.get('reply') or '')
    else:
        try:
            reply = await telegram_command(command)
        except Exception as exc:
            print(f'Telegram callback command failed for update {update_id}: {exc}', flush=True)
            reply = mikasa_persona.processing_error()
        if not reply.strip():
            reply = mikasa_persona.processing_error()
        with connect() as c:
            c.execute(
                'INSERT OR IGNORE INTO telegram_inbox(update_id,chat_id,reply) VALUES(?,?,?)',
                (update_id, chat, reply),
            )

    await _send_telegram_text(
        client, reply, chat_id=chat,
        reply_markup=_telegram_context_keyboard(keyboard), context='message'
    )
    with connect() as c:
        c.execute('UPDATE telegram_inbox SET sent_at=CURRENT_TIMESTAMP WHERE update_id=?', (update_id,))
    return _telegram_commit_offset(update_id)


async def _telegram_enable_commands_menu(client: Any) -> bool:
    """Make Telegram's actual Menu button open the registered command list."""
    response = await client.post(
        f'https://api.telegram.org/bot{TOKEN}/setChatMenuButton',
        json={'menu_button': {'type': 'commands'}},
    )
    _telegram_response_data(response, 'setChatMenuButton')
    return True


def _telegram_bot_commands() -> list[dict[str, str]]:
    """Expose a short Telegram command list; advanced commands remain available by typing them."""
    return [
        {'command': 'start', 'description': 'Open the quick menu'},
        {'command': 'menu', 'description': 'Show quick actions'},
        {'command': 'help', 'description': 'Show everyday actions'},
        {'command': 'today', 'description': "Show today's agenda"},
        {'command': 'tomorrow', 'description': "Show tomorrow's agenda"},
        {'command': 'tasks', 'description': 'Show open tasks'},
        {'command': 'routines', 'description': 'Show due routines'},
        {'command': 'meals', 'description': 'Open meals and meal planning'},
        {'command': 'bills', 'description': 'Show unpaid bills'},
        {'command': 'income', 'description': 'Quickly add income'},
        {'command': 'expense', 'description': 'Quickly add an expense'},
        {'command': 'finance', 'description': 'Show this week’s finances'},
        {'command': 'energy', 'description': 'Live home energy'},
        {'command': 'devices', 'description': 'List recognized login devices'},
        {'command': 'name_device', 'description': 'Name the newest unlabelled device'},
        {'command': 'documents', 'description': 'Show document expiry dates'},
        {'command': 'status', 'description': 'Show XROB status'},
        {'command': 'analyse', 'description': 'Analyse your last 7 days of XROB data'},
        {'command': 'fitness', 'description': 'Show current fitness summary'},
        {'command': 'fitnessweek', 'description': 'Show the last 7 days of fitness'},
        {'command': 'weight', 'description': 'Log your weight'},
        {'command': 'treadmill', 'description': 'Log treadmill minutes'},
        {'command': 'shopping', 'description': 'Show your shopping list'},
        {'command': 'cancel', 'description': 'Cancel a guided entry'},
    ]


def _telegram_incoming_message(message: dict[str, Any]) -> tuple[str, str | None]:
    """Return the user's text/caption or a media type that needs an acknowledgement."""
    text = str(message.get('text') or message.get('caption') or '').strip()
    if text:
        return text, None
    media_fields = (
        ('photo', 'photo'), ('voice', 'voice'), ('audio', 'audio'),
        ('video_note', 'video_note'), ('video', 'video'), ('animation', 'animation'),
        ('document', 'document'), ('sticker', 'sticker'), ('location', 'location'),
        ('venue', 'venue'), ('contact', 'contact'), ('poll', 'poll'), ('dice', 'dice'),
        ('game', 'game'), ('web_app_data', 'message'),
    )
    for field, kind in media_fields:
        if message.get(field):
            return '', kind
    return '', None


async def telegram_poll():
    """Poll Telegram with a guided menu and a durable reply queue.

    Incoming actions are executed once. Their reply is stored before sending;
    if Telegram is temporarily unavailable, the stored reply is retried without
    executing the user's command a second time.
    """
    import httpx
    keyboard = _telegram_main_keyboard()
    commands = _telegram_bot_commands()
    saved_offset = one("SELECT value FROM telegram_state WHERE key='update_offset'")
    try:
        offset = int(saved_offset['value']) if saved_offset else 0
    except (TypeError, ValueError):
        offset = 0

    async with httpx.AsyncClient(timeout=40) as client:
        retry_delay = 2
        menu_setup_retry_at = 0.0

        # Keep the Telegram bot profile aligned with Mikasa's local persona identity.
        # A profile update failure must never prevent polling or reminders.
        profile_updates = (
            ('setMyName', {'name': 'Mikasa'}),
            ('setMyDescription', {'description': mikasa_persona.TELEGRAM_PROFILE_DESCRIPTION}),
            ('setMyShortDescription', {'short_description': mikasa_persona.TELEGRAM_PROFILE_SHORT_DESCRIPTION}),
        )
        for method, payload in profile_updates:
            try:
                profile = await client.post(f'https://api.telegram.org/bot{TOKEN}/{method}', json=payload)
                _telegram_response_data(profile, method)
            except Exception as exc:
                print(f'Telegram {method} profile warning: {exc}', flush=True)

        while True:
            _worker_heartbeat('telegram-poll', phase='polling')
            if clock.monotonic() >= menu_setup_retry_at:
                try:
                    setup = await client.post(
                        f'https://api.telegram.org/bot{TOKEN}/setMyCommands',
                        json={'commands': commands},
                    )
                    _telegram_response_data(setup, 'setMyCommands')
                    await _telegram_enable_commands_menu(client)
                    menu_setup_retry_at = clock.monotonic() + 6 * 60 * 60
                except Exception as exc:
                    # Telegram may not be reachable when HA starts. Retry the real
                    # Menu-button setup later without blocking message polling.
                    print(f'Telegram command-menu setup warning: {exc}', flush=True)
                    menu_setup_retry_at = clock.monotonic() + 300
            try:
                response = await client.get(
                    f'https://api.telegram.org/bot{TOKEN}/getUpdates',
                    params={'timeout': 30, 'offset': offset,
                            'allowed_updates': json.dumps(['message', 'callback_query'])}
                )
                data = _telegram_response_data(response, 'getUpdates')

                for update in data.get('result', []):
                    update_id = int(update['update_id'])
                    if update.get('callback_query'):
                        offset = await _telegram_process_callback(client, update, keyboard)
                        continue

                    message = update.get('message') or {}
                    chat = str((message.get('chat') or {}).get('id', ''))
                    message_text, media_kind = _telegram_incoming_message(message)

                    # Ignore unsupported update envelopes and unauthorized chats safely.
                    # User messages with text, captions or known media types are all acknowledged.
                    if chat != ALLOWED_CHAT or (not message_text and not media_kind):
                        offset = update_id + 1
                        with connect() as c:
                            c.execute("INSERT INTO telegram_state(key,value) VALUES('update_offset',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(offset),))
                        continue

                    queued = one('SELECT reply,sent_at FROM telegram_inbox WHERE update_id=?', (update_id,))
                    if queued and queued.get('sent_at'):
                        offset = update_id + 1
                        with connect() as c:
                            c.execute("INSERT INTO telegram_state(key,value) VALUES('update_offset',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(offset),))
                        continue

                    if queued:
                        reply = queued['reply']
                    else:
                        try:
                            reply = (await telegram_command(message_text)) if message_text else mikasa_persona.unsupported_message(media_kind or 'message')
                        except Exception as exc:
                            print(f'Telegram command failed for update {update_id}: {exc}', flush=True)
                            if message_text:
                                _record_mikasa_unhandled_message(message_text)
                            reply = mikasa_persona.processing_error()
                        if not str(reply or '').strip():
                            reply = mikasa_persona.processing_error()
                        with connect() as c:
                            c.execute('INSERT OR IGNORE INTO telegram_inbox(update_id,chat_id,reply) VALUES(?,?,?)', (update_id, chat, reply))
                            c.execute('DELETE FROM telegram_inbox WHERE update_id < (SELECT COALESCE(MAX(update_id),0)-2000 FROM telegram_inbox) AND sent_at IS NOT NULL')

                    normalized_message = mikasa_persona.normalize_english_command(message_text)
                    normalized_message = re.sub(r'@[a-z0-9_]+$', '', normalized_message)
                    menu_requested = normalized_message in {
                        '/start', 'start', '/menu', 'menu', '/help', 'help',
                        '❔ help', '/capabilities', 'capabilities', 'what can you do',
                    }
                    reply_keyboard = (
                        _telegram_inline_menu_keyboard()
                        if menu_requested and not _telegram_get_flow()
                        else _telegram_context_keyboard(keyboard)
                    )
                    outbound_context = (
                        'photo_confirmation'
                        if _telegram_setting_get('mikasa_photo_replace_confirmation_pending', '')
                        else 'message'
                    )
                    await _send_telegram_text(
                        client, reply, chat_id=chat, reply_markup=reply_keyboard, context=outbound_context
                    )

                    # Persist the reply as delivered and advance the offset only
                    # after Telegram confirms delivery. A failed send reuses the
                    # queued reply instead of repeating the command's side effect.
                    offset = update_id + 1
                    with connect() as c:
                        c.execute('UPDATE telegram_inbox SET sent_at=CURRENT_TIMESTAMP WHERE update_id=?', (update_id,))
                        c.execute("INSERT INTO telegram_state(key,value) VALUES('update_offset',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(offset),))
                retry_delay = 2
            except Exception as exc:
                print(f'Telegram polling error: {exc}', flush=True)
                await asyncio.sleep(retry_delay)
                retry_delay = min(30, retry_delay * 2)

def _telegram_parse_date(value: str | None) -> date | None:
    if not value:
        return None
    raw = value.strip().lower()
    today = date.today()
    if raw in ('today', 'today\'s'):
        return today
    if raw == 'yesterday':
        return today - timedelta(days=1)
    if raw == 'tomorrow':
        return today + timedelta(days=1)
    if raw in ('day after tomorrow', 'the day after tomorrow'):
        return today + timedelta(days=2)
    for fmt in ('%d/%m/%Y', '%d/%m/%y', '%d-%m-%Y', '%d-%m-%y', '%Y-%m-%d'):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            pass
    raise ValueError('Date not understood. Use tomorrow or DD/MM/YY.')

def _telegram_task_payload(text: str) -> tuple[str, str | None, str | None]:
    body = text.strip()
    body = re.sub(r'^(?:/task(?:@[a-z0-9_]+)?|task|add task|new task|remind me to|please remind me to|remind me|i want to|schedule)\s*', '', body, flags=re.I)
    body = body.replace('|', ' ')
    if re.search(r'\b(?:AM|PM)\b', body, flags=re.I):
        raise ValueError('Use 24-hour time, for example 18:00.')
    time_match = re.search(r'(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?!\d)', body)
    due_time = f'{int(time_match.group(1)):02d}:{time_match.group(2)}' if time_match else None
    if time_match:
        body = body[:time_match.start()] + ' ' + body[time_match.end():]
    date_match = re.search(r'(?i)\b(day after tomorrow|tomorrow|today|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2})\b', body)
    due_date = None
    if date_match:
        due_date = _telegram_parse_date(date_match.group(1)).isoformat()
        body = body[:date_match.start()] + ' ' + body[date_match.end():]
    elif due_time:
        parsed_time = datetime.strptime(due_time, '%H:%M').time()
        due_day = date.today()
        if parsed_time <= datetime.now().time():
            due_day += timedelta(days=1)
        due_date = due_day.isoformat()
    # Remove only scheduling connectors, not words inside the task title (e.g. "go to gym").
    body = re.sub(r'(?i)^\s*(?:on|at|for|please)\b', ' ', body)
    body = re.sub(r'(?i)\b(?:on|at|for)\s*$', ' ', body)
    title = re.sub(r'\s+', ' ', body).strip(' .,:;-')
    if not title:
        raise ValueError('Add a task name. Example: task Workout tomorrow at 18:00.')
    return title, due_date, due_time

def _telegram_name_key(value: str) -> str:
    return re.sub(r'\s+', ' ', re.sub(r'[^a-z0-9]+', ' ', str(value or '').lower())).strip()


def _telegram_date_label(value: str | None, include_weekday: bool = False) -> str:
    if not value:
        return 'No date'
    parsed = date.fromisoformat(value)
    return parsed.strftime('%a %d/%m/%y' if include_weekday else '%d/%m/%y')


def _telegram_match_named_item(query: str, items: list[dict], field: str = 'name') -> tuple[dict | None, list[dict]]:
    wanted = _telegram_name_key(query)
    exact = [item for item in items if _telegram_name_key(item.get(field, '')) == wanted]
    matches = exact or [item for item in items if wanted and wanted in _telegram_name_key(item.get(field, ''))]
    return (matches[0] if len(matches) == 1 else None), matches


def _telegram_completion_forms(value: str) -> set[str]:
    '''Return conservative base/past/gerund forms for saved routine matching.'''
    text = _telegram_name_key(value)
    text = re.sub(r'^(?:the|a|an|my)\s+', '', text)
    text = re.sub(r'^(?:took|take|had|have|ate|drank)\s+(?:the|a|an|my)\s+', '', text)
    words = text.split()
    if not words:
        return set()
    forms = {text}
    # Natural reports can inflect the verb at the start of a multiword routine
    # (for example, 'I brushed my teeth' should match 'Brush teeth').
    # Try each word so both single-word and multiword routine names work.
    for index, word in enumerate(words):
        candidates: set[str] = set()
        if word.endswith('ied') and len(word) > 3:
            candidates.add(word[:-3] + 'y')
        elif word.endswith('ed') and len(word) > 2:
            stem = word[:-2]
            candidates.update((stem, stem + 'e'))
        elif word.endswith('d') and len(word) > 1:
            candidates.add(word[:-1])
        elif word.endswith('ing') and len(word) > 4:
            stem = word[:-3]
            candidates.update((stem, stem + 'e'))
        for candidate in candidates:
            forms.add(' '.join(words[:index] + [candidate] + words[index+1:]))
    return {form for form in forms if form}



def _telegram_routine_completion_query(raw: str) -> str | None:
    """Extract a routine name from 'done Shower', 'shower done', or natural variants."""
    low = _normalize_telegram_command_text(raw)
    low = re.sub(r'[.!?,]+$', '', low).strip()
    patterns = (
        r'^(?:i\s+am\s+)?done\s+with\s+(.+)$',
        r'^(?:/done(?:@[a-z0-9_]+)?|done|complete|completed|finish|finished|i did|i have done|i\s+did|i have completed|i completed|i finished)\s+(.+)$',
        r'^(?:mark|check off)\s+(.+?)\s+(?:as\s+)?done$',
        r'^(.+?)\s+(?:is\s+)?(?:done|completed|finished)$',
    )
    for pattern in patterns:
        match = re.fullmatch(pattern, low)
        if match:
            return re.sub(r'^(?:the|a|an|my)\s+', '', match.group(1).strip())

    # Natural completion reports are accepted only when they start with a
    # recognisable action phrase. The previous implementation returned every
    # unrecognised sentence here, so unrelated questions were misreported as
    # failed routine completions (for example, "has my weight increased?").
    natural_match = re.match(r"^(?:i have |i've |i am |i'm |i )(.+)$", low)
    if not natural_match:
        return None
    natural = natural_match.group(1).strip()
    natural = re.sub(r'^just\s+', '', natural)
    first_word = natural.split(' ', 1)[0] if natural else ''
    action_verbs = {
        'took', 'take', 'had', 'have', 'ate', 'drank', 'showered', 'shave', 'shaved',
        'brushed', 'washed', 'cleaned', 'exercised', 'worked', 'walked', 'ran',
        'stretched', 'meditated', 'read', 'studied', 'practised', 'practiced',
        'got', 'went', 'finished', 'completed', 'done', 'tidied', 'folded',
        'cycled', 'lifted', 'trained', 'cooked', 'vacuumed', 'organised', 'organized',
    }
    if first_word not in action_verbs:
        return None
    natural = re.sub(r'^(?:took|take|had|have|ate|drank|got|went)\s+(?:to\s+)?(?:the|a|an|my)\s+', '', natural)
    natural = re.sub(r'\b(?:the|a|an|my)\b', ' ', natural)
    natural = re.sub(r'\s+', ' ', natural).strip()
    natural = re.sub(r'\s+(?:today|already|just)$', '', natural)
    return natural or None


def _telegram_match_routine_completion(raw: str, routines: list[dict]) -> tuple[dict | None, list[dict], str | None]:
    query = _telegram_routine_completion_query(raw)
    if not query:
        return None, [], None
    query_forms = _telegram_completion_forms(query)
    matches = [routine for routine in routines
               if query_forms & _telegram_completion_forms(str(routine.get('name') or ''))]
    if not matches:
        matched, matches = _telegram_match_named_item(query, routines)
        return matched, matches, query
    return (matches[0] if len(matches) == 1 else None), matches, query



TELEGRAM_MANAGE_RESOURCE_ALIASES = {
    'task': 'tasks', 'tasks': 'tasks',
    'event': 'events', 'events': 'events', 'appointment': 'events', 'appointments': 'events',
    'routine': 'routines', 'routines': 'routines', 'habit': 'routines', 'habits': 'routines',
    'bill': 'bills', 'bills': 'bills',
    'document': 'documents', 'documents': 'documents', 'doc': 'documents', 'docs': 'documents',
    'meal': 'recipes', 'meals': 'recipes', 'recipe': 'recipes', 'recipes': 'recipes',
    'shopping': 'shopping_items', 'grocery': 'shopping_items', 'groceries': 'shopping_items',
    'workout': 'workouts', 'workouts': 'workouts',
    'workout plan': 'workout_plan',
    'weight': 'weights', 'weights': 'weights',
    'treadmill': 'treadmill',
}

TELEGRAM_EDIT_FIELD_ALIASES = {
    'tasks': {'name': 'title', 'date': 'due_date', 'due': 'due_date', 'time': 'due_time'},
    'events': {'name': 'title', 'date': 'start_at', 'when': 'start_at', 'time': 'start_at'},
    'bills': {'amount': 'amount_mad', 'due': 'due_date', 'date': 'due_date'},
    'routines': {'interval': 'interval_days', 'every': 'interval_days', 'time': 'routine_time', 'due': 'next_due', 'date': 'next_due', 'keep_schedule': 'keep_schedule_on_late', 'keep_weekday': 'keep_schedule_on_late'},
    'documents': {'date': 'expiry_date', 'expiry': 'expiry_date', 'expires': 'expiry_date'},
    'recipes': {'stock': 'plates_ready', 'plates': 'plates_ready', 'calories': 'calories_kcal', 'kcal': 'calories_kcal', 'interval': 'eating_interval_days'},
    'shopping_items': {'done': 'checked', 'purchased': 'checked', 'status': 'checked'},
    'workouts': {'title': 'name'},
    'workout_plan': {'title': 'name', 'day': 'weekday'},
    'weights': {'weight': 'kg'},
    'treadmill': {'minutes': 'duration_min', 'duration': 'duration_min'},
}


def _telegram_resource_items(resource: str) -> list[dict[str, Any]]:
    """Read selectable rows for Mikasa management, preserving bill-series semantics."""
    if resource == 'bills':
        return active_bill_occurrences()
    if resource == 'recipes':
        return rows('SELECT * FROM recipes WHERE is_active=1 ORDER BY name COLLATE NOCASE')
    if resource not in TABLES:
        return []
    table, _ = TABLES[resource]
    return rows(f'SELECT * FROM {table} ORDER BY id DESC LIMIT 500')


def _telegram_resource_name_field(resource: str) -> str:
    return 'title' if resource in ('tasks', 'events') else 'name'


def _telegram_find_resource_item(resource: str, query: str) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    items = _telegram_resource_items(resource)
    if resource in {'weights', 'treadmill'}:
        # Fitness logs are naturally identified by their saved calendar date.
        try:
            day = _telegram_parse_date(query).isoformat()
            matches = [item for item in items if str(item.get('date') or '') == day]
        except ValueError:
            matches = []
        if not matches and resource == 'weights':
            wanted = _telegram_name_key(query)
            matches = [item for item in items if wanted and _telegram_name_key(str(item.get('kg') or '')) == wanted]
        return (matches[0] if len(matches) == 1 else None), matches
    field = _telegram_resource_name_field(resource)
    matched, matches = _telegram_match_named_item(query, items, field)
    if resource == 'workout_plan' and not matched:
        day_match, day_matches = _telegram_match_named_item(query, items, 'weekday')
        if day_match or day_matches:
            return day_match, day_matches
    return matched, matches


def _telegram_parse_datetime(value: str) -> str:
    text_value = re.sub(r'(?i)\bat\b', ' ', str(value or '').strip())
    time_match = re.search(r'(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?!\d)', text_value)
    if not time_match:
        raise ValueError('Please include a time in 24-hour HH:MM format, for example 25/11/26 10:00.')
    time_value = f'{int(time_match.group(1)):02d}:{time_match.group(2)}'
    date_text = (text_value[:time_match.start()] + ' ' + text_value[time_match.end():]).strip(' ,')
    parsed_day = _telegram_parse_date(date_text or 'today')
    if parsed_day is None:
        raise ValueError('I could not understand that date.')
    return f'{parsed_day.isoformat()}T{time_value}'


def _telegram_parse_management_fields(resource: str, specification: str) -> dict[str, Any]:
    """Parse a small, explicit key=value patch; API validators remain authoritative."""
    _, allowed = TABLES[resource]
    fields: dict[str, Any] = {}
    segments = re.split(r',\s*(?=[a-zA-Z_][a-zA-Z0-9_ ]*\s*(?:=|:))', specification.strip())
    for segment in segments:
        match = re.match(r'^\s*([a-zA-Z_][a-zA-Z0-9_ ]*)\s*(?:=|:)\s*(.*?)\s*$', segment)
        if not match:
            raise ValueError('Use field=value pairs separated by commas, for example due_date=tomorrow,due_time=18:00.')
        key = re.sub(r'\s+', '_', match.group(1).strip().lower())
        value = match.group(2).strip()
        key = TELEGRAM_EDIT_FIELD_ALIASES.get(resource, {}).get(key, key)
        if key not in allowed:
            valid = ', '.join(allowed)
            raise ValueError(f"I can't change '{key}' for this item. Available fields: {valid}.")

        if key in {'due_date', 'next_due', 'last_done', 'expiry_date', 'date'}:
            fields[key] = None if value.lower() in {'none', 'clear', 'no date'} else _telegram_parse_date(value).isoformat()
        elif key in {'start_at', 'end_at'}:
            fields[key] = None if value.lower() in {'none', 'clear'} else _telegram_parse_datetime(value)
        elif key in {'due_time', 'routine_time', 'routine_late_time'}:
            if value.lower() in {'none', 'clear', 'no time'}:
                fields[key] = None
            else:
                parsed = datetime.strptime(value, '%H:%M')
                fields[key] = parsed.strftime('%H:%M')
        elif key in {'amount_mad', 'kg', 'duration_min', 'distance_km', 'speed_kmh', 'incline', 'calories_kcal', 'weight_kg', 'servings'}:
            fields[key] = None if value.lower() in {'none', 'clear'} and key == 'calories_kcal' else float(value.replace(',', '.'))
        elif key in {'interval_days', 'reminder_days', 'routine_rollover_after_late', 'keep_schedule_on_late', 'plates_ready', 'eating_interval_days', 'batch_plates', 'sets', 'checked'}:
            if key == 'checked':
                if value.lower() in {'yes', 'true', '1', 'done', 'purchased', 'checked'}:
                    fields[key] = 1
                elif value.lower() in {'no', 'false', '0', 'open', 'pending', 'unchecked'}:
                    fields[key] = 0
                else:
                    raise ValueError('For checked, use yes or no.')
            else:
                number = float(value)
                if not number.is_integer():
                    raise ValueError(f'{key.replace("_", " ").title()} must be a whole number.')
                fields[key] = int(number)
        elif key in {'ingredients_json', 'excluded_weekdays_json'}:
            items = [part.strip() for part in re.split(r'[;|]', value) if part.strip()]
            fields[key] = json.dumps(items, ensure_ascii=False)
        else:
            fields[key] = value
    if not fields:
        raise ValueError('Tell me which field you want to change.')
    return fields


def _telegram_format_management_error(exc: Exception) -> str:
    if isinstance(exc, HTTPException):
        detail = str(exc.detail)
        return detail[:700]
    if isinstance(exc, (ValueError, TypeError, OverflowError)):
        return str(exc)[:700]
    return 'I could not complete that change. Nothing has been confirmed as successful; please check the record and try again.'


def _telegram_manage_request(raw: str) -> str | None:
    """Handle explicit add/edit/delete requests for XROB records from Telegram."""
    text_value = str(raw or '').strip()
    if not text_value:
        return None

    # Routine shortcuts: inspect a saved routine by name, or move it to
    # tomorrow without marking it completed or creating a duplicate.
    routine_text = _normalize_telegram_command_text(text_value)
    routine_text = re.sub(r'\btomorow\b', 'tomorrow', routine_text)
    lookup_match = re.fullmatch(r'(?:routine|habit)\s+(.+)', routine_text)
    short_lookup = None
    explicit_move = re.fullmatch(r'(?:move|postpone|reschedule)\s+(?:my\s+)?(.+?)\s+(?:to\s+)?tomorrow', routine_text)
    short_move = re.fullmatch(r'(.+?)\s+tomorrow', routine_text)
    if lookup_match:
        short_lookup = lookup_match.group(1).strip()
    elif not explicit_move and not short_move:
        # A bare saved routine name is a useful status shortcut. It never changes it.
        routine_match, _routine_matches = _telegram_find_resource_item('routines', routine_text)
        if routine_match:
            short_lookup = routine_text
    if short_lookup:
        matched, matches = _telegram_find_resource_item('routines', short_lookup)
        if not matched:
            if len(matches) > 1:
                names = ', '.join(str(item.get('name') or 'Untitled') for item in matches[:6])
                return f'I found several routines matching that name: {names}. Which one did you mean?'
            return f"I couldn't find a saved routine called '{short_lookup}'. Use /routines to review your list, or add routine {short_lookup} every 1 day at 10:00 to create it."
        due = str(matched.get('next_due') or 'not scheduled')
        due_label = _telegram_date_label(due) if due != 'not scheduled' else due
        at = f" at {matched.get('routine_time')}" if matched.get('routine_time') else ''
        return f"🔁 {matched.get('name')} · next due {due_label}{at}.\nI can complete it with 'done {matched.get('name')}' or move it with '{matched.get('name')} tomorrow'."
    move_match = explicit_move or short_move
    if move_match:
        target = (move_match.group(1) or '').strip()
        matched, matches = _telegram_find_resource_item('routines', target)
        if not matched:
            if len(matches) > 1:
                names = ', '.join(str(item.get('name') or 'Untitled') for item in matches[:6])
                return f'I found several routines matching that name: {names}. Which one should I move?'
            if explicit_move:
                return f"I couldn't find a saved routine called '{target}'. Send /routines to review your saved routines."
        else:
            try:
                result = move_routine_to_tomorrow(int(matched['id']))
                when = _telegram_date_label(result['next_due'])
                return f"✅ Moved {result['name']} to tomorrow · {when}. It is still incomplete, not marked done."
            except Exception as exc:
                return f"I couldn't reschedule that routine: {_telegram_format_management_error(exc)}"

    # Generic editing uses an explicit, auditable field list after a pipe.
    aliases = sorted(TELEGRAM_MANAGE_RESOURCE_ALIASES, key=len, reverse=True)
    alias_pattern = '|'.join(re.escape(alias) for alias in aliases)
    edit_match = re.match(
        rf'(?is)^(?:/edit|edit|update|change|set)\s+(?P<kind>{alias_pattern})\s+(?P<target>.+?)\s*\|\s*(?P<fields>.+)$',
        text_value,
    )
    if edit_match:
        _telegram_set_state(None)
        resource = TELEGRAM_MANAGE_RESOURCE_ALIASES[edit_match.group('kind').lower()]
        target = edit_match.group('target').strip()
        try:
            matched, matches = _telegram_find_resource_item(resource, target)
            if not matched:
                if len(matches) > 1:
                    field = _telegram_resource_name_field(resource)
                    options = ', '.join(str(item.get(field) or 'Untitled') for item in matches[:6])
                    return f'I found more than one match. Which one did you mean: {options}?'
                return f"I couldn't find a saved {edit_match.group('kind')} called '{target}'."
            changes = _telegram_parse_management_fields(resource, edit_match.group('fields'))
            result = update_resource(resource, int(matched['id']), Payload(data=changes))
            field = _telegram_resource_name_field(resource)
            name = str((result or matched).get(field) or target)
            summary_fields = ', '.join(f'{key.replace("_", " ")}={value}' for key, value in changes.items())
            return f'✅ Updated {edit_match.group("kind")} · {name}\nSaved: {summary_fields}.'
        except Exception as exc:
            return f"I couldn't update that record: {_telegram_format_management_error(exc)}"

    # Deletion always enters a confirmation state before touching the database.
    delete_match = re.match(rf'(?is)^(?:/delete|delete|remove)\s+(?P<kind>{alias_pattern})\s+(?P<target>.+?)\s*$', text_value)
    if delete_match:
        _telegram_set_state(None)
        resource = TELEGRAM_MANAGE_RESOURCE_ALIASES[delete_match.group('kind').lower()]
        target = delete_match.group('target').strip()
        try:
            matched, matches = _telegram_find_resource_item(resource, target)
            if not matched:
                if len(matches) > 1:
                    field = _telegram_resource_name_field(resource)
                    options = ', '.join(str(item.get(field) or 'Untitled') for item in matches[:6])
                    return f'I found several matches. Please use the exact name: {options}.'
                return f"I couldn't find a saved {delete_match.group('kind')} called '{target}'."
            field = _telegram_resource_name_field(resource)
            name = str(matched.get(field) or target)
            _telegram_set_flow('delete_resource', 'confirm', {
                'resource': resource, 'id': int(matched['id']), 'name': name,
                'kind': delete_match.group('kind').lower(),
                'series_id': matched.get('series_id'),
            })
            extra = ' This removes only the selected bill occurrence, not its other history.' if resource == 'bills' else ''
            if resource == 'recipes':
                extra = ' Confirmed eaten-meal history is preserved.'
            return f"Should I remove {delete_match.group('kind')} '{name}'?{extra}\nReply YES to confirm or NO to keep it."
        except Exception as exc:
            return f"I couldn't prepare that removal: {_telegram_format_management_error(exc)}"

    # New record helpers for the remaining app areas; tasks, meals, shopping and
    # events also retain their existing dedicated/guided handlers below.
    add_match = re.match(r'(?is)^(?:/add|add|create|new|log)\s+(?P<kind>workout\s+plan|shopping\s+item|routine|bill|document|doc|workout|event|appointment)\s+(?P<body>.+)$', text_value)
    if add_match:
        _telegram_set_state(None)
        kind = add_match.group('kind').lower()
        body = add_match.group('body').strip()
        try:
            if kind == 'shopping item':
                return _telegram_save_shopping_item(body)
            elif kind == 'workout plan':
                parts = [part.strip() for part in body.split('|', 2)]
                if len(parts) < 2 or not parts[1]:
                    raise ValueError('Use: add workout plan Monday|Upper body|optional notes.')
                weekdays = {name.casefold(): name for name in ('Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday')}
                weekday = weekdays.get(parts[0].casefold())
                if not weekday:
                    raise ValueError('Choose a weekday: Monday through Sunday.')
                result = create_resource('workout_plan', Payload(data={
                    'weekday': weekday, 'name': parts[1], 'notes': parts[2] if len(parts) > 2 else '',
                }))
            elif kind in {'event', 'appointment'}:
                parts = [part.strip() for part in body.split('|', 1)]
                if len(parts) != 2 or not parts[0]:
                    raise ValueError('Use: add event Dentist|25/11/26 10:00.')
                data = {'title': parts[0], 'start_at': _telegram_parse_datetime(parts[1]), 'category': 'personal'}
                result = create_resource('events', Payload(data=data))
            elif kind == 'routine':
                parts = [part.strip() for part in body.split('|')]
                if len(parts) >= 2:
                    name = parts[0]
                    interval = int(parts[1])
                    routine_time = parts[2] if len(parts) >= 3 else '10:00'
                else:
                    pattern = re.match(r'(?is)^(.+?)(?:\s+every\s+(\d+)\s+days?)?(?:\s+at\s+(\d{1,2}:\d{2}))?$', body)
                    name = pattern.group(1).strip() if pattern else ''
                    interval = int(pattern.group(2) or 1) if pattern else 1
                    routine_time = pattern.group(3) if pattern and pattern.group(3) else '10:00'
                if not name:
                    raise ValueError('Give the routine a name, for example: add routine Stretching every 2 days at 08:00.')
                result = create_resource('routines', Payload(data={
                    'name': name, 'interval_days': interval, 'routine_time': routine_time,
                    'next_due': date.today().isoformat(), 'category': 'personal',
                }))
            elif kind == 'bill':
                parts = [part.strip() for part in body.split('|')]
                if len(parts) < 2 or not parts[0]:
                    raise ValueError('Use: add bill Internet|30/11/26 (amount optional), or Internet|299|30/11/26|monthly.')
                bill_data = {'name': parts[0], 'status': 'unpaid', 'reminder_days': 3, 'recurrence': 'none'}
                try:
                    due_date = _telegram_parse_date(parts[1])
                    if len(parts) >= 3 and parts[2]:
                        bill_data['recurrence'] = parts[2].lower()
                except (TypeError, ValueError):
                    if len(parts) < 3:
                        raise ValueError('Add a due date. Example: add bill Internet|30/11/26. Amount is optional.')
                    try:
                        amount = float(parts[1].replace(',', '.'))
                        if not math.isfinite(amount) or amount < 0:
                            raise ValueError()
                    except (TypeError, ValueError, OverflowError):
                        raise ValueError('Use: add bill Internet|30/11/26 or Internet|299|30/11/26|monthly.')
                    bill_data['amount_mad'] = amount
                    due_date = _telegram_parse_date(parts[2])
                    if len(parts) >= 4 and parts[3]:
                        bill_data['recurrence'] = parts[3].lower()
                bill_data['due_date'] = due_date.isoformat()
                result = create_resource('bills', Payload(data=bill_data))
            elif kind in {'document', 'doc'}:
                parts = [part.strip() for part in body.split('|', 1)]
                if len(parts) != 2:
                    raise ValueError('Use: add document Passport|31/12/27.')
                result = create_resource('documents', Payload(data={
                    'name': parts[0], 'expiry_date': _telegram_parse_date(parts[1]).isoformat(),
                    'reminder_days': 30,
                }))
            else:  # workout / log workout
                name = body.split('|', 1)[0].strip()
                if not name:
                    raise ValueError('Give the workout a name, for example: log workout Upper body.')
                result = create_resource('workouts', Payload(data={
                    'name': name, 'date': date.today().isoformat(), 'notes': '',
                }))
            label_field = _telegram_resource_name_field({'event': 'events', 'appointment': 'events', 'doc': 'documents', 'workout plan': 'workout_plan'}.get(kind, kind + 's'))
            name = str((result or {}).get(label_field) or body.split('|', 1)[0])
            confirmation = f'✅ Added {kind} · {name}. It is saved in XROB, love.'
            if kind == 'workout' and result and result.get('id'):
                progress = one('SELECT id FROM mikasa_progress_events WHERE event_key=?', (f'workout:{int(result["id"])}:created',))
                if progress:
                    reaction = _mikasa_react_to_progress_event(int(progress['id']))
                    if reaction:
                        confirmation += '\n\n' + reaction
            return confirmation
        except Exception as exc:
            return f"I couldn't add that {kind}: {_telegram_format_management_error(exc)}"

    return None




def _telegram_get_state() -> str | None:
    state = one("SELECT value FROM telegram_state WHERE key='conversation_state'")
    return state['value'] if state else None


def _telegram_set_state(value: str | None) -> None:
    with connect() as c:
        if value is None:
            c.execute("DELETE FROM telegram_state WHERE key='conversation_state'")
        else:
            c.execute("INSERT INTO telegram_state(key,value) VALUES('conversation_state',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (value,))


def _telegram_get_flow() -> dict | None:
    raw = _telegram_get_state()
    if not raw or not raw.startswith('{'):
        return None
    try:
        value = json.loads(raw)
        return value if isinstance(value, dict) and value.get('flow') else None
    except ValueError:
        return None


def _telegram_set_flow(flow: str, step: str, data: dict | None = None) -> None:
    _telegram_set_state(json.dumps({'flow': flow, 'step': step, 'data': data or {}}, ensure_ascii=False))


def _telegram_pending_routine_offers(now: datetime | None = None) -> list[dict[str, Any]]:
    """Return recent routine reminders that the user may accept or defer."""
    now = now or datetime.now()
    row = one("SELECT value FROM telegram_state WHERE key='mikasa_pending_routine_offers'")
    try:
        offers = json.loads(row['value']) if row and row.get('value') else []
    except (TypeError, ValueError, json.JSONDecodeError):
        offers = []
    if not isinstance(offers, list):
        offers = []
    fresh = []
    for offer in offers:
        if not isinstance(offer, dict):
            continue
        try:
            sent_at = datetime.fromisoformat(str(offer.get('sent_at') or ''))
            if timedelta(0) <= now - sent_at <= timedelta(hours=36):
                fresh.append(offer)
        except (TypeError, ValueError):
            continue
    if fresh != offers:
        _telegram_save_pending_routine_offers(fresh)
    return fresh


def _telegram_save_pending_routine_offers(offers: list[dict[str, Any]]) -> None:
    with connect() as c:
        if offers:
            c.execute(
                "INSERT INTO telegram_state(key,value) VALUES('mikasa_pending_routine_offers',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (json.dumps(offers[-20:], ensure_ascii=False),),
            )
        else:
            c.execute("DELETE FROM telegram_state WHERE key='mikasa_pending_routine_offers'")


def _telegram_record_routine_offer(routine_id: int, now: datetime | None = None) -> bool:
    """Remember a delivered routine reminder so a natural refusal has a safe target."""
    now = now or datetime.now()
    routine = one('SELECT id,name,next_due FROM routines WHERE id=?', (int(routine_id),))
    if not routine:
        return False
    offers = [offer for offer in _telegram_pending_routine_offers(now)
              if int(offer.get('routine_id') or 0) != int(routine_id)]
    offers.append({
        'routine_id': int(routine['id']),
        'name': str(routine['name']),
        'reminder_day': now.date().isoformat(),
        'sent_at': now.isoformat(timespec='seconds'),
    })
    _telegram_save_pending_routine_offers(offers)
    return True


def _is_routine_decline_message(text: str) -> bool:
    low = _normalize_telegram_command_text(text)
    patterns = (
        r"^(?:no[, ]*)?(?:i\s+)?(?:do not|don't|dont)\s+want\s+to(?:\s+do\s+.+)?$",
        r"^(?:no[, ]*)?(?:i\s+)?(?:don't|dont|do not)\s+feel\s+like\s+(?:it|doing\s+it|that)$",
        r"^(?:not now|not today|maybe tomorrow|tomorrow instead|move it to tomorrow|do it tomorrow|skip (?:this|that|the routine|it))$",
        r"^(?:no[, ]*)?(?:i\s+)?can't\s+(?:do\s+)?(?:it|that|this)(?:\s+today)?$",
    )
    return any(re.fullmatch(pattern, low) for pattern in patterns)


def _telegram_decline_pending_routine(text: str) -> str:
    """Move the referenced/currently offered due routine to tomorrow, never a random future item."""
    today = date.today()
    tomorrow = today + timedelta(days=1)
    offers = _telegram_pending_routine_offers()
    due = rows('SELECT id,name,next_due FROM routines WHERE next_due IS NOT NULL AND next_due<=? ORDER BY next_due,name',
               (today.isoformat(),))
    if not due:
        for offer in reversed(offers):
            already = one('SELECT id,name,next_due FROM routines WHERE id=?', (int(offer.get('routine_id') or 0),))
            if already and already.get('next_due') == tomorrow.isoformat():
                remaining = [item for item in offers if int(item.get('routine_id') or 0) != int(already['id'])]
                _telegram_save_pending_routine_offers(remaining)
                return mikasa_persona.routine_already_tomorrow(str(already['name']), _telegram_date_label(tomorrow.isoformat(), True))
        return "Nothing due is waiting to be postponed, love. I haven't changed any routine. 🤍"

    low = _normalize_telegram_command_text(text)
    named_query = low
    for pattern in (
        r"^(?:no[, ]*)?(?:i\s+)?(?:do not|don't|dont)\s+want\s+to(?:\s+do\s+)?",
        r"^(?:no[, ]*)?(?:i\s+)?(?:don't|dont|do not)\s+feel\s+like\s+",
        r"^(?:not now|not today|maybe tomorrow|tomorrow instead|move it to tomorrow|do it tomorrow|skip)\s*",
        r"^(?:no[, ]*)?(?:i\s+)?can't\s+(?:do\s+)?",
    ):
        named_query = re.sub(pattern, '', named_query).strip()
    named_query = re.sub(r"^(?:the|this|that|it|my)\s+", '', named_query).strip()
    named_query = re.sub(r"\s+(?:today|tomorrow|please)$", '', named_query).strip()

    selected = None
    if named_query and named_query not in {'it', 'that', 'this', 'routine'}:
        selected, matches = _telegram_match_named_item(named_query, due, 'name')
        if not selected and len(matches) > 1:
            return 'Which routine did you mean? ' + ', '.join(item['name'] for item in matches[:6])

    if selected is None and offers:
        for offer in reversed(offers):
            candidate = next((item for item in due if int(item['id']) == int(offer.get('routine_id') or 0)), None)
            if candidate:
                selected = candidate
                break

    if selected is None and not offers:
        if len(due) == 1:
            selected = due[0]
        elif len(due) > 1:
            return 'Which routine should I move to tomorrow? ' + ', '.join(item['name'] for item in due[:6])

    if selected is None:
        return "I couldn't match that to a routine that is currently due. Nothing has been changed. 🤍"

    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        current = c.execute('SELECT name,next_due FROM routines WHERE id=?', (int(selected['id']),)).fetchone()
        if not current or not current['next_due'] or current['next_due'] > today.isoformat():
            return "That routine has already been handled or rescheduled. I left it unchanged. 💗"
        changed = c.execute('UPDATE routines SET next_due=? WHERE id=? AND next_due=?',
                            (tomorrow.isoformat(), int(selected['id']), current['next_due']))
        if changed.rowcount != 1:
            return "That routine changed while I was checking. I left the newer schedule untouched, love. 🤍"
    remaining = [offer for offer in offers if int(offer.get('routine_id') or 0) != int(selected['id'])]
    _telegram_save_pending_routine_offers(remaining)
    return mikasa_persona.routine_moved_to_tomorrow(str(current['name']), _telegram_date_label(tomorrow.isoformat(), True))









































class _DuckDuckGoResultParser(HTMLParser):
    """Extract only title, link and snippet fields from DuckDuckGo's HTML results."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.results: list[dict[str, str]] = []
        self.snippets: list[str] = []
        self._title_tag: str | None = None
        self._title_href = ""
        self._title_parts: list[str] = []
        self._snippet_tag: str | None = None
        self._snippet_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs):
        values = dict(attrs)
        classes = set(str(values.get('class') or '').split())
        if tag == 'a' and 'result__a' in classes:
            self._title_tag = tag
            self._title_href = str(values.get('href') or '')
            self._title_parts = []
        if 'result__snippet' in classes:
            self._snippet_tag = tag
            self._snippet_parts = []

    def handle_data(self, data: str):
        if self._title_tag:
            self._title_parts.append(data)
        if self._snippet_tag:
            self._snippet_parts.append(data)

    def handle_endtag(self, tag: str):
        if self._title_tag == tag:
            title = re.sub(r'\s+', ' ', ''.join(self._title_parts)).strip()
            if title and self._title_href:
                self.results.append({'title': title, 'href': self._title_href})
            self._title_tag = None
            self._title_href = ''
            self._title_parts = []
        if self._snippet_tag == tag:
            snippet = re.sub(r'\s+', ' ', ''.join(self._snippet_parts)).strip()
            self.snippets.append(snippet)
            self._snippet_tag = None
            self._snippet_parts = []
















































def _mikasa_action_flow_context(raw: str) -> tuple[str, list[str]] | None:
    low = _normalize_telegram_command_text(str(raw or ''))
    flow = _telegram_get_flow()
    if not flow or not isinstance(flow, dict):
        return None
    flow_name = str(flow.get('flow') or '')
    step = str(flow.get('step') or '')
    yes_values = {'yes', 'y', 'yeah', 'yea', 'yep', 'yup', 'confirm', 'save', 'delete', '/yes', '/confirm'}
    if flow_name == 'delete_resource' and step == 'confirm' and low in yes_values:
        resource = str((flow.get('data') or {}).get('resource') or '')
        table = TABLES.get(resource, (None,))[0]
        return (f'{resource}.delete', [table]) if table else None
    if flow_name == 'delete_recipe' and step == 'delete_confirm' and low in yes_values:
        return 'meal.delete', ['recipes', 'meal_plans', 'daily_meals', 'meal_ingredients']
    if flow_name == 'choose_today_meal_confirm' and step == 'confirm' and low in yes_values:
        return 'meal.select', ['recipes', 'daily_meals', 'meal_plans', 'meal_ingredients']
    if flow_name == 'recipe' and step == 'confirm' and low in yes_values:
        return 'meal.create', ['recipes', 'meal_ingredients']
    if flow_name == 'finance_quick_entry' and step == 'amount':
        return 'finance.create', ['finance_transactions', 'finance_accounts']
    if flow_name == 'stock' and step == 'plates':
        return 'meal.update_stock', ['recipes', 'meal_ingredients']
    if flow_name == 'shopping' and step == 'item':
        return 'shopping.create', ['shopping_items']
    return None


def _mikasa_action_tables_for(raw: str) -> list[str]:
    """Map a recognised mutation intent or active guided action to business tables."""
    flow_context = _mikasa_action_flow_context(raw)
    if flow_context:
        return flow_context[1]
    event_type, operation = mikasa_persona._mikasa_activity_operation(raw, 'app_command')
    if event_type != 'action':
        return []
    domain = str(operation or '').split('.', 1)[0]
    domain_tables = {
        'task': ['tasks'],
        'routine': ['routines'],
        'bill': ['bills', 'finance_transactions', 'finance_accounts'],
        'event': ['events'],
        'meal': ['recipes', 'meal_plans', 'daily_meals', 'meal_cook_reminders', 'shopping_items', 'meal_ingredients'],
        'shopping': ['shopping_items', 'meal_ingredients'],
        'document': ['documents'],
        'weight': ['weights'],
        'fitness': ['weights', 'workouts', 'workout_plan', 'treadmill'],
        'finance': ['finance_accounts', 'finance_transactions', 'finance_recurring_transactions', 'bills'],
    }
    if domain in domain_tables:
        return domain_tables[domain]
    # Do not fingerprint every application table for an external/unknown action:
    # a concurrent background job could otherwise make an unrelated HA action
    # look like a verified database write. Such commands retain their execution
    # result, but receive no local-data verification receipt.
    return []


def _mikasa_business_data_fingerprint(table_names: list[str]) -> dict[str, str]:
    """Hash the selected saved records (excluding telemetry and large image blobs)."""
    result: dict[str, str] = {}
    if not table_names:
        return result
    with connect() as c:
        existing = {str(row['name']) for row in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        for table in sorted(set(table_names)):
            if table not in existing or not re.fullmatch(r'[a-z][a-z0-9_]*', table):
                continue
            columns = [str(row['name']) for row in c.execute(f'PRAGMA table_info("{table}")').fetchall()]
            selected = [name for name in columns if not any(token in name.casefold() for token in ('photo_data', 'image_data', 'avatar_data'))]
            if not selected:
                continue
            projection = ','.join('"' + name.replace('"', '""') + '"' for name in selected)
            digest = hashlib.sha256()
            digest.update(table.encode('utf-8'))
            for row in c.execute(f'SELECT {projection} FROM "{table}" ORDER BY rowid'):
                values = []
                for value in tuple(row):
                    if isinstance(value, bytes):
                        values.append({'bytes_sha256': hashlib.sha256(value).hexdigest(), 'length': len(value)})
                    else:
                        values.append(value)
                digest.update(json.dumps(values, ensure_ascii=False, sort_keys=True, default=str, separators=(',', ':')).encode('utf-8'))
                digest.update(b'\n')
            result[table] = digest.hexdigest()
    return result


def _mikasa_action_reply_state(reply: str) -> str:
    low = str(reply or '').casefold()
    if any(marker in low for marker in ('reply yes to confirm', 'reply yes to delete', 'should i remove', 'please reply yes', 'confirm this deletion')):
        return 'confirmation_required'
    if re.search(r"\b(?:couldn't|could not|cannot|can't|failed|not found|wasn't able|was not able|haven't changed|has not been changed|nothing has been changed|nothing was saved|no longer due)\b", low):
        return 'not_completed'
    if re.search(r'\b(?:which one|which task|which routine|which bill|which item|please include|please use|tell me the|choose a|give the|enter a valid)\b', low):
        return 'needs_input'
    if re.search(r'\b(?:already completed|already done|already paid|already on the list|already scheduled|already marked)\b', low):
        return 'already_satisfied'
    return 'claims_success' if re.search(r'(?:✅|\b(?:added|updated|saved|completed|marked|moved|rescheduled|paid|deleted|removed|created|recorded|logged|all set)\b)', low) else 'needs_input'


def _update_mikasa_action_records(source: str, raw: str, reply: str, operation: str, outcome: str) -> None:
    """Keep chat history and the activity ledger aligned with the verified receipt."""
    try:
        with connect() as c:
            conversation = c.execute(
                'SELECT id FROM mikasa_conversation_log WHERE source=? AND user_text=? ORDER BY id DESC LIMIT 1',
                (source, raw[:1200]),
            ).fetchone()
            if conversation:
                c.execute('UPDATE mikasa_conversation_log SET reply_text=? WHERE id=?', (reply[:8000], int(conversation['id'])))
            activity = c.execute(
                'SELECT id FROM mikasa_activity_log WHERE source=? AND user_text=? ORDER BY id DESC LIMIT 1',
                (source[:20], raw[:1200]),
            ).fetchone()
            if activity:
                c.execute(
                    "UPDATE mikasa_activity_log SET event_type='action',intent='verified_action',operation=?,outcome=?,response_text=?,error_type=? WHERE id=?",
                    (operation[:80], outcome[:32], reply[:4000], 'Unverified write' if outcome == 'not_verified' else '', int(activity['id'])),
                )
    except Exception as exc:
        _LOGGER.warning('Mikasa action receipt could not be saved (%s).', type(exc).__name__)


def _verify_mikasa_action(source: str, raw: str, reply: str, before: dict[str, str] | None,
                          after: dict[str, str] | None, operation_override: str | None = None) -> tuple[str, str, dict[str, Any]]:
    flow_context = _mikasa_action_flow_context(raw)
    if operation_override:
        operation = operation_override
        event_type = 'action'
    elif flow_context:
        operation = flow_context[0]
        event_type = 'action'
    else:
        event_type, operation = mikasa_persona._mikasa_activity_operation(raw, 'app_command')
    if event_type != 'action':
        return reply, operation, {'status': 'not_applicable'}
    state = _mikasa_action_reply_state(reply)
    changed = sorted(table for table, digest in (after or {}).items() if (before or {}).get(table) != digest) if before is not None and after is not None else []
    verification_available = before is not None and after is not None
    if state == 'confirmation_required':
        outcome = 'confirmation_required'
    elif state == 'not_completed':
        outcome = 'not_completed'
    elif state == 'needs_input':
        outcome = 'needs_input'
    elif state == 'already_satisfied':
        outcome = 'already_satisfied'
    elif not verification_available:
        outcome = 'verification_unavailable'
        if state == 'claims_success':
            reply = "I couldn't verify a saved change in XROB, so I won't tell you it was completed. Please check the relevant item in the app before relying on it."
    elif changed:
        outcome = 'verified'
    else:
        outcome = 'not_verified'
        reply = "I couldn't verify a saved change in XROB, so I won't tell you it was completed. Please check the relevant item in the app before relying on it."
    resource_names = {
        'tasks': 'Tasks', 'routines': 'Routines', 'bills': 'Bills', 'finance_transactions': 'Financial transactions',
        'finance_accounts': 'Financial accounts', 'events': 'Planner events', 'recipes': 'Meals',
        'meal_plans': 'Meal plans', 'daily_meals': 'Meal records', 'meal_cook_reminders': 'Meal reminders',
        'shopping_items': 'Shopping list', 'meal_ingredients': 'Kitchen inventory', 'documents': 'Documents',
        'weights': 'Weight records', 'workouts': 'Workouts', 'workout_plan': 'Workout plans', 'treadmill': 'Treadmill records',
        'finance_recurring_transactions': 'Recurring finances',
    }
    labels = [resource_names.get(table, table.replace('_', ' ').title()) for table in changed]
    receipt = {'status': outcome, 'operation': operation, 'verified_resources': labels,
               'verified_at': datetime.now().astimezone().isoformat(timespec='seconds')}
    _update_mikasa_action_records(source, raw, reply, operation, outcome)
    return reply, operation, receipt


async def _telegram_command_locked(text: str, source: str = 'telegram') -> str:
    # Device naming is a deterministic local security command handled before the persona router.
    raw = str(text or '').strip()
    name_match = re.fullmatch(r'/name_device(?:@[A-Za-z0-9_]+)?\s+(?:(\d{1,8})\s+)?(.+)', raw, flags=re.I)
    if name_match:
        if name_match.group(1):
            device_id = int(name_match.group(1))
            name = _rename_auth_device(device_id, name_match.group(2))
            return f'All set 💗 I’ll remember device #{device_id} as “{name}”. You can find it in Settings → Recognized devices.'
        return _name_latest_unnamed_auth_device(name_match.group(2))
    if re.fullmatch(r'/devices(?:@[A-Za-z0-9_]+)?', raw, flags=re.I):
        devices = rows('SELECT id,name,browser_label,mac_address,last_ip,last_seen_at FROM auth_devices ORDER BY last_seen_at DESC,id DESC LIMIT 20')
        if not devices:
            return 'No login devices have been recorded yet.'
        lines = ['Recognized XROB devices:']
        for device in devices:
            label = str(device.get('name') or '').strip() or str(device.get('browser_label') or 'Unknown device')
            mac = f' · {device["mac_address"]}' if device.get('mac_address') else ' · MAC unavailable'
            lines.append(f'#{device["id"]} · {label}{mac} · last seen {device.get("last_seen_at") or "unknown"}')
        lines.append('Rename devices in XROB → Settings → Recognized devices.')
        return '\n'.join(lines)
    rename_match = re.fullmatch(r'/rename_device(?:@[A-Za-z0-9_]+)?\s+([1-9][0-9]{0,7})\s+(.+)', raw, flags=re.I)
    if rename_match:
        name = _rename_auth_device(int(rename_match.group(1)), rename_match.group(2))
        return f'All set 💗 Device #{int(rename_match.group(1))} is now called “{name}”.'
    try:
        return await _telegram_command_impl(text, source=source)
    except Exception as exc:
        event_type, operation = _mikasa_activity_operation(raw, 'error')
        _record_mikasa_activity(
            source, 'error', 'error', operation, 'error', raw,
            'Mikasa could not complete this request. See the XROB add-on log for the technical traceback.',
            type(exc).__name__,
        )
        raise


async def telegram_command(text: str, source: str = 'telegram') -> str:
    async with _MIKASA_COMMAND_LOCK:
        _MIKASA_ACTION_VERIFICATION.set(None)
        raw = str(text or '').strip()
        flow_context = _mikasa_action_flow_context(raw)
        try:
            tables = flow_context[1] if flow_context else _mikasa_action_tables_for(raw)
            before = _mikasa_business_data_fingerprint(tables) if tables else None
        except Exception as exc:
            tables = flow_context[1] if flow_context else _mikasa_action_tables_for(raw)
            before = None
            _LOGGER.warning('Mikasa pre-action verification snapshot unavailable (%s).', type(exc).__name__)
        reply = await _telegram_command_locked(text, source=source)
        if tables:
            try:
                after = _mikasa_business_data_fingerprint(tables)
            except Exception as exc:
                after = None
                _LOGGER.warning('Mikasa post-action verification snapshot unavailable (%s).', type(exc).__name__)
            reply, operation, receipt = _verify_mikasa_action(source, raw, reply, before, after, operation_override=flow_context[0] if flow_context else None)
            _MIKASA_ACTION_VERIFICATION.set(receipt)
        return reply


@app.get('/api/productivity/weekly')
def productivity_weekly_preview(end_date: str | None = None):
    try:
        report_day = date.fromisoformat(end_date) if end_date else date.today()
    except (TypeError, ValueError):
        raise HTTPException(400, 'Choose a valid end date.')
    start_day = report_day - timedelta(days=6)
    routine = _routine_weekly_completion_summary(start_day, report_day)
    metrics = _mikasa_period_metrics(start_day, report_day)
    return {'start': start_day.isoformat(), 'end': report_day.isoformat(), 'metrics': metrics,
            'routine_consistency': routine, 'message': build_weekly_productivity_review(report_day)}


@app.get('/api/productivity/evening')
def productivity_evening_preview(day: str | None = None):
    try:
        recap_day = date.fromisoformat(day) if day else date.today()
    except (TypeError, ValueError):
        raise HTTPException(400, 'Choose a valid date.')
    return {'day': recap_day.isoformat(), 'message': build_evening_recap(recap_day)}



def _bind_mikasa_persona_engine(module=None) -> None:
    """Bind XROB services into the one-file Mikasa persona and expose its handlers."""
    global mikasa_persona
    module = module or mikasa_persona
    mikasa_persona = module
    module.configure(globals())
    for export_name in tuple(module.MIKASA_ENGINE_EXPORTS):
        globals()[export_name] = getattr(module, export_name)
    mikasa_persona = module


_bind_mikasa_persona_engine()


if __name__ == '__main__':
    import uvicorn
    uvicorn.run(app, host='0.0.0.0', port=8090)
