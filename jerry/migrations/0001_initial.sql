CREATE TABLE records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_type TEXT NOT NULL CHECK (source_type IN ('email', 'upload', 'text', 'chat')),
    merchant TEXT,
    category TEXT,
    occurred_date TEXT,
    submitted_at TEXT NOT NULL,
    currency TEXT,
    subtotal REAL,
    tax REAL,
    total REAL,
    order_number TEXT,
    receipt_number TEXT,
    payment_last4 TEXT CHECK (
        payment_last4 IS NULL
        OR (length(payment_last4) = 4 AND payment_last4 NOT GLOB '*[^0-9]*')
    ),
    payment_network TEXT,
    return_deadline TEXT,
    delivery_status TEXT,
    delivery_eta TEXT,
    tracking_number TEXT,
    extra_json TEXT NOT NULL DEFAULT '{}',
    confidence REAL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);
CREATE INDEX idx_records_updated_at ON records (updated_at);
CREATE INDEX idx_records_occurred_date ON records (occurred_date);
CREATE INDEX idx_records_merchant ON records (merchant COLLATE NOCASE);

CREATE TABLE items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id INTEGER NOT NULL REFERENCES records (id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    brand TEXT,
    model TEXT,
    sku TEXT,
    quantity REAL NOT NULL DEFAULT 1,
    unit_price REAL,
    serial_number TEXT,
    notes TEXT,
    updated_at TEXT NOT NULL
);
CREATE INDEX idx_items_record_id ON items (record_id);

CREATE TABLE warranties (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL REFERENCES items (id) ON DELETE CASCADE,
    duration_months INTEGER CHECK (duration_months IS NULL OR duration_months > 0),
    start_date TEXT,
    end_date TEXT,
    coverage_type TEXT NOT NULL DEFAULT 'manufacturer'
        CHECK (coverage_type IN ('manufacturer', 'extended', 'store')),
    source TEXT NOT NULL CHECK (source IN ('receipt', 'web_lookup', 'user')),
    source_url TEXT,
    verified INTEGER NOT NULL DEFAULT 0 CHECK (verified IN (0, 1)),
    updated_at TEXT NOT NULL
);
CREATE INDEX idx_warranties_item_id ON warranties (item_id);
CREATE INDEX idx_warranties_end_date ON warranties (end_date);

CREATE TABLE events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id INTEGER NOT NULL REFERENCES records (id) ON DELETE CASCADE,
    item_id INTEGER REFERENCES items (id) ON DELETE CASCADE,
    event_type TEXT NOT NULL
        CHECK (event_type IN ('delivery', 'warranty_expiry', 'return_deadline', 'service')),
    title TEXT NOT NULL,
    start_at TEXT NOT NULL,
    end_at TEXT,
    all_day INTEGER NOT NULL DEFAULT 1 CHECK (all_day IN (0, 1)),
    calendar_event_id TEXT,
    sync_state TEXT NOT NULL DEFAULT 'pending_write'
        CHECK (sync_state IN ('pending_write', 'synced', 'declined')),
    updated_at TEXT NOT NULL
);
CREATE INDEX idx_events_record_id ON events (record_id);
CREATE INDEX idx_events_sync_state ON events (sync_state);

CREATE TABLE inbox_questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id INTEGER NOT NULL REFERENCES records (id) ON DELETE CASCADE,
    item_id INTEGER REFERENCES items (id) ON DELETE CASCADE,
    field_path TEXT NOT NULL,
    prompt TEXT NOT NULL,
    suggested_value TEXT,
    answer TEXT,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'answered', 'dismissed')),
    created_at TEXT NOT NULL,
    answered_at TEXT
);
CREATE INDEX idx_inbox_status ON inbox_questions (status, created_at);
CREATE UNIQUE INDEX idx_inbox_one_open_per_field
    ON inbox_questions (record_id, COALESCE(item_id, 0), field_path)
    WHERE status = 'open';

CREATE TABLE ingested_dedup (
    message_hash TEXT PRIMARY KEY,
    ingested_at TEXT NOT NULL
);

CREATE TABLE egress_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    logged_at TEXT NOT NULL,
    query TEXT NOT NULL,
    outcome TEXT NOT NULL
);

CREATE TABLE meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE VIRTUAL TABLE record_fts USING fts5(
    merchant,
    category,
    items,
    order_number,
    notes,
    occurred_date,
    record_id UNINDEXED,
    tokenize = 'porter unicode61 remove_diacritics 2'
);
