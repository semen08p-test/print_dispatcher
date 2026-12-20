CREATE TABLE assignments (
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

CREATE TABLE case_revisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL REFERENCES cases(case_id),
    version INTEGER NOT NULL,
    status TEXT NOT NULL,
    author_profile TEXT,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(case_id, version)
);

CREATE TABLE cases (
    case_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    author_profile TEXT,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE commands (
    command_id TEXT PRIMARY KEY,
    case_id TEXT,
    actor TEXT,
    action TEXT NOT NULL,
    body_json TEXT NOT NULL,
    response_json TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
, body_hash TEXT);

CREATE TABLE downtimes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    printer_code TEXT NOT NULL REFERENCES printers(code),
    shift_code TEXT NOT NULL REFERENCES shifts(code),
    from_min INTEGER NOT NULL CHECK(from_min >= 0),
    to_min INTEGER NOT NULL CHECK(to_min >= from_min),
    reason TEXT NOT NULL DEFAULT ''
);

CREATE TABLE events (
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

CREATE TABLE import_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    filename TEXT NOT NULL,
    actor TEXT NOT NULL,
    accepted INTEGER NOT NULL,
    rejected INTEGER NOT NULL,
    reason TEXT
);

CREATE TABLE meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE orders (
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

CREATE TABLE printers (
    code TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    available_from_min INTEGER NOT NULL DEFAULT 0 CHECK(available_from_min >= 0),
    is_active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE quality_checks (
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

CREATE TABLE releases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_code TEXT NOT NULL REFERENCES orders(code),
    actual_start_min INTEGER,
    actual_end_min INTEGER,
    outcome TEXT NOT NULL CHECK(outcome IN ('done','rework','scrap')),
    fact_minutes INTEGER,
    created_at TEXT NOT NULL
);

CREATE TABLE saved_filters (
    code TEXT PRIMARY KEY,
    client TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
, snapshot_json TEXT, snapshot_version INTEGER DEFAULT 1);

CREATE TABLE shifts (
    code TEXT PRIMARY KEY,
    shift_date TEXT NOT NULL,
    duration_min INTEGER NOT NULL CHECK(duration_min > 0)
);

CREATE TABLE sqlite_sequence(name,seq);