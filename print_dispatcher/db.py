import sqlite3
from pathlib import Path
from datetime import datetime, timezone

DB_PATH = Path(__file__).resolve().parent / "dispatch.db"

SCHEMA_SQL = r"""
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS shifts (
    code TEXT PRIMARY KEY,
    shift_date TEXT NOT NULL,
    duration_min INTEGER NOT NULL CHECK(duration_min > 0)
);

CREATE TABLE IF NOT EXISTS printers (
    code TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    available_from_min INTEGER NOT NULL DEFAULT 0 CHECK(available_from_min >= 0),
    is_active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS orders (
    code TEXT PRIMARY KEY,
    model TEXT NOT NULL,
    minutes INTEGER NOT NULL CHECK(minutes > 0),
    queue_order INTEGER NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('queued','assigned','printing','done','cancelled','rework','blocked')),
    shift_code TEXT NOT NULL REFERENCES shifts(code),
    -- V2 / workflow fields
    source_case_id TEXT,
    copy_no INTEGER,
    attempt_no INTEGER DEFAULT 1,
    promised_minute INTEGER,
    author_profile TEXT,
    note TEXT,
    is_blocked INTEGER NOT NULL DEFAULT 0,
    block_reason TEXT
);

CREATE TABLE IF NOT EXISTS assignments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shift_code TEXT NOT NULL REFERENCES shifts(code),
    printer_code TEXT NOT NULL REFERENCES printers(code),
    order_code TEXT NOT NULL REFERENCES orders(code),
    start_min INTEGER NOT NULL CHECK(start_min >= 0),
    end_min INTEGER NOT NULL CHECK(end_min >= start_min),
    is_active INTEGER NOT NULL DEFAULT 1,
    plan_version INTEGER NOT NULL DEFAULT 1,
    UNIQUE(order_code)
);

CREATE TABLE IF NOT EXISTS downtimes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    printer_code TEXT NOT NULL REFERENCES printers(code),
    shift_code TEXT NOT NULL REFERENCES shifts(code),
    from_min INTEGER NOT NULL CHECK(from_min >= 0),
    to_min INTEGER NOT NULL CHECK(to_min >= from_min),
    reason TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS releases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_code TEXT NOT NULL REFERENCES orders(code),
    actual_start_min INTEGER,
    actual_end_min INTEGER,
    outcome TEXT NOT NULL CHECK(outcome IN ('done','rework','scrap')),
    fact_minutes INTEGER,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS quality_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_code TEXT NOT NULL REFERENCES orders(code),
    attempt_no INTEGER NOT NULL,
    measured_value REAL,
    unit TEXT DEFAULT 'mm',
    lower_bound REAL,
    upper_bound REAL,
    deviation REAL,
    is_pass INTEGER NOT NULL,
    inspector TEXT NOT NULL,
    base_version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    note TEXT
);

CREATE TABLE IF NOT EXISTS cases (
    case_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    author_profile TEXT,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS case_revisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL REFERENCES cases(case_id),
    version INTEGER NOT NULL,
    status TEXT NOT NULL,
    author_profile TEXT,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(case_id, version)
);

CREATE TABLE IF NOT EXISTS commands (
    command_id TEXT PRIMARY KEY,
    case_id TEXT,
    actor TEXT,
    action TEXT NOT NULL,
    body_json TEXT NOT NULL,
    response_json TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_no INTEGER NOT NULL UNIQUE,
    ts TEXT NOT NULL,
    actor_profile TEXT NOT NULL,
    object_type TEXT NOT NULL,
    object_id TEXT NOT NULL,
    action TEXT NOT NULL,
    old_state TEXT,
    new_state TEXT,
    result TEXT NOT NULL,
    reason TEXT
);

CREATE TABLE IF NOT EXISTS import_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    filename TEXT NOT NULL,
    actor TEXT NOT NULL,
    accepted INTEGER NOT NULL,
    rejected INTEGER NOT NULL,
    reason TEXT
);

CREATE TABLE IF NOT EXISTS saved_filters (
    code TEXT PRIMARY KEY,
    client TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_orders_shift ON orders(shift_code, queue_order);
CREATE INDEX IF NOT EXISTS idx_assign_shift ON assignments(shift_code, printer_code, start_min);
CREATE INDEX IF NOT EXISTS idx_events_object ON events(object_type, object_id, event_no);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    path = Path(db_path) if db_path else DB_PATH
    conn = sqlite3.connect(str(path), timeout=10, isolation_level=None)  # autocommit; we manage tx manually
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def init_db(db_path: Path | None = None) -> None:
    conn = connect(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        # schema version / migrations
        row = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        if not row:
            conn.execute("INSERT INTO meta(key,value) VALUES('schema_version','1')")
        # event counter
        row = conn.execute("SELECT value FROM meta WHERE key='last_event_no'").fetchone()
        if not row:
            conn.execute("INSERT INTO meta(key,value) VALUES('last_event_no','0')")
        conn.commit()
        migrate_db(conn)
    finally:
        conn.close()


def _has_column(conn, table: str, column: str) -> bool:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return any(r["name"] == column for r in rows)


def migrate_db(conn: sqlite3.Connection) -> None:
    """Idempotent migration V1->V2+. Safe to run repeatedly."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        ver = int(row["value"]) if row else 1

        # V2 columns for orders
        for col, ddl in [
            ("source_case_id", "ALTER TABLE orders ADD COLUMN source_case_id TEXT"),
            ("copy_no", "ALTER TABLE orders ADD COLUMN copy_no INTEGER"),
            ("attempt_no", "ALTER TABLE orders ADD COLUMN attempt_no INTEGER DEFAULT 1"),
            ("promised_minute", "ALTER TABLE orders ADD COLUMN promised_minute INTEGER"),
            ("author_profile", "ALTER TABLE orders ADD COLUMN author_profile TEXT"),
            ("note", "ALTER TABLE orders ADD COLUMN note TEXT"),
            ("is_blocked", "ALTER TABLE orders ADD COLUMN is_blocked INTEGER NOT NULL DEFAULT 0"),
            ("block_reason", "ALTER TABLE orders ADD COLUMN block_reason TEXT"),
        ]:
            if not _has_column(conn, "orders", col):
                conn.execute(ddl)

        # normalize old rows
        conn.execute("UPDATE orders SET attempt_no=1 WHERE attempt_no IS NULL")
        conn.execute("UPDATE orders SET is_blocked=0 WHERE is_blocked IS NULL")

        # V2: command body hash for P-09 conflict detection
        if not _has_column(conn, "commands", "body_hash"):
            conn.execute("ALTER TABLE commands ADD COLUMN body_hash TEXT")
        # saved filter snapshot versioning
        if not _has_column(conn, "saved_filters", "snapshot_json"):
            conn.execute("ALTER TABLE saved_filters ADD COLUMN snapshot_json TEXT")
        if not _has_column(conn, "saved_filters", "snapshot_version"):
            conn.execute("ALTER TABLE saved_filters ADD COLUMN snapshot_version INTEGER DEFAULT 1")

        if ver < 2:
            conn.execute("UPDATE meta SET value='2' WHERE key='schema_version'")
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def next_event_no(conn: sqlite3.Connection) -> int:
    # must be called inside a transaction
    row = conn.execute("SELECT value FROM meta WHERE key='last_event_no'").fetchone()
    n = int(row["value"]) + 1
    conn.execute("UPDATE meta SET value=? WHERE key='last_event_no'", (str(n),))
    return n


def log_event(conn: sqlite3.Connection, *, actor_profile: str, object_type: str, object_id: str,
              action: str, old_state: str | None, new_state: str | None, result: str, reason: str | None = None) -> int:
    no = next_event_no(conn)
    conn.execute(
        """INSERT INTO events(event_no, ts, actor_profile, object_type, object_id, action, old_state, new_state, result, reason)
           VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (no, utc_now(), actor_profile, object_type, object_id, action, old_state, new_state, result, reason),
    )
    return no


def get_schema_version(db_path: Path | None = None) -> str:
    conn = connect(db_path)
    try:
        row = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        return row["value"] if row else "unknown"
    finally:
        conn.close()
