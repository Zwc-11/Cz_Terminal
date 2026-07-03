PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS raw_exchange_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    exchange TEXT NOT NULL,
    account_label TEXT NOT NULL DEFAULT 'default',
    symbol TEXT NOT NULL,
    event_type TEXT NOT NULL,
    side TEXT,
    order_id TEXT,
    position_id TEXT,
    client_order_id TEXT,
    status TEXT,
    price REAL,
    qty REAL NOT NULL DEFAULT 0,
    fee REAL NOT NULL DEFAULT 0,
    realized_pnl REAL NOT NULL DEFAULT 0,
    leverage REAL,
    event_ts TEXT NOT NULL,
    received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    payload_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_raw_exchange_events_symbol_ts
    ON raw_exchange_events (symbol, event_ts);

CREATE INDEX IF NOT EXISTS idx_raw_exchange_events_exchange_account_ts
    ON raw_exchange_events (exchange, account_label, event_ts);

CREATE TABLE IF NOT EXISTS trade_lifecycles (
    trade_id TEXT PRIMARY KEY,
    exchange TEXT NOT NULL,
    account_label TEXT NOT NULL DEFAULT 'default',
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    status TEXT NOT NULL,
    opened_at TEXT NOT NULL,
    closed_at TEXT,
    entry_price REAL,
    exit_price REAL,
    qty REAL NOT NULL DEFAULT 0,
    realized_pnl REAL NOT NULL DEFAULT 0,
    fees REAL NOT NULL DEFAULT 0,
    scale_in_count INTEGER NOT NULL DEFAULT 0,
    scale_out_count INTEGER NOT NULL DEFAULT 0,
    holding_seconds REAL,
    source_event_count INTEGER NOT NULL DEFAULT 0,
    last_event_id TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_trade_lifecycles_symbol_opened_at
    ON trade_lifecycles (symbol, opened_at DESC);

CREATE INDEX IF NOT EXISTS idx_trade_lifecycles_status_opened_at
    ON trade_lifecycles (status, opened_at DESC);

CREATE TABLE IF NOT EXISTS journal_entries (
    trade_id TEXT PRIMARY KEY,
    setup_tag TEXT,
    thesis TEXT,
    invalidation TEXT,
    stop_price REAL,
    target_price REAL,
    confidence INTEGER,
    emotion TEXT,
    followed_plan INTEGER,
    session_tag TEXT,
    mistake_tags_json TEXT NOT NULL DEFAULT '[]',
    notes TEXT,
    screenshot_path TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (trade_id) REFERENCES trade_lifecycles (trade_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS review_snapshots (
    review_id TEXT PRIMARY KEY,
    trade_id TEXT NOT NULL,
    model_name TEXT NOT NULL,
    summary TEXT NOT NULL,
    evidence_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    FOREIGN KEY (trade_id) REFERENCES trade_lifecycles (trade_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_review_snapshots_trade_created_at
    ON review_snapshots (trade_id, created_at DESC);

CREATE TABLE IF NOT EXISTS trade_attachments (
    attachment_id TEXT PRIMARY KEY,
    trade_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    label TEXT,
    timeframe TEXT,
    uri TEXT,
    note TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (trade_id) REFERENCES trade_lifecycles (trade_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_trade_attachments_trade_created_at
    ON trade_attachments (trade_id, created_at DESC);

CREATE TABLE IF NOT EXISTS daily_session_notes (
    session_date TEXT PRIMARY KEY,
    market_regime TEXT,
    session_tags_json TEXT NOT NULL DEFAULT '[]',
    pre_market_plan TEXT,
    post_market_reflection TEXT,
    lessons_learned TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS sync_cursors (
    connector_name TEXT PRIMARY KEY,
    cursor_value TEXT,
    synced_at TEXT NOT NULL
);
