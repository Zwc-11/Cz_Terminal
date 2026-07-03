DROP VIEW IF EXISTS trade_memory_view;

CREATE VIEW trade_memory_view AS
SELECT
    t.trade_id,
    t.exchange,
    t.account_label,
    t.symbol,
    t.side,
    t.status,
    t.opened_at,
    t.closed_at,
    t.entry_price,
    t.exit_price,
    t.qty,
    t.realized_pnl,
    t.fees,
    t.scale_in_count,
    t.scale_out_count,
    t.holding_seconds,
    t.source_event_count,
    t.last_event_id,
    t.created_at,
    t.updated_at,
    j.setup_tag,
    j.thesis,
    j.invalidation,
    j.stop_price,
    j.target_price,
    j.confidence,
    j.emotion,
    j.followed_plan,
    j.session_tag,
    j.mistake_tags_json,
    j.notes,
    j.screenshot_path,
    j.created_at AS journal_created_at,
    j.updated_at AS journal_updated_at,
    (
        SELECT COUNT(*)
        FROM review_snapshots AS r
        WHERE r.trade_id = t.trade_id
    ) AS review_count
FROM trade_lifecycles AS t
LEFT JOIN journal_entries AS j
    ON j.trade_id = t.trade_id;

DROP VIEW IF EXISTS setup_performance_view;

CREATE VIEW setup_performance_view AS
SELECT
    COALESCE(j.setup_tag, 'unlabeled') AS setup_tag,
    COUNT(*) AS trade_count,
    COALESCE(SUM(t.realized_pnl), 0) AS net_realized_pnl,
    COALESCE(AVG(t.realized_pnl), 0) AS avg_realized_pnl
FROM trade_lifecycles AS t
LEFT JOIN journal_entries AS j
    ON j.trade_id = t.trade_id
WHERE t.status = 'closed'
GROUP BY COALESCE(j.setup_tag, 'unlabeled');

DROP VIEW IF EXISTS daily_trade_rollup_view;

CREATE VIEW daily_trade_rollup_view AS
SELECT
    COALESCE(SUBSTR(t.closed_at, 1, 10), SUBSTR(t.opened_at, 1, 10)) AS session_date,
    COUNT(*) AS trade_count,
    SUM(CASE WHEN t.status = 'closed' THEN 1 ELSE 0 END) AS closed_trade_count,
    SUM(CASE WHEN t.status = 'open' THEN 1 ELSE 0 END) AS open_trade_count,
    COALESCE(SUM(t.realized_pnl), 0) AS net_realized_pnl,
    COALESCE(SUM(t.fees), 0) AS gross_fees,
    COALESCE(AVG(CASE WHEN t.status = 'closed' THEN t.realized_pnl END), 0) AS avg_realized_pnl,
    COALESCE(
        AVG(
            CASE
                WHEN t.status = 'closed' THEN CASE WHEN t.realized_pnl > 0 THEN 1.0 ELSE 0.0 END
                ELSE NULL
            END
        ),
        0
    ) AS win_rate,
    COALESCE(SUM(t.qty), 0) AS total_volume
FROM trade_lifecycles AS t
GROUP BY COALESCE(SUBSTR(t.closed_at, 1, 10), SUBSTR(t.opened_at, 1, 10));
