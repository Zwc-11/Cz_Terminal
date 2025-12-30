use std::collections::HashMap;

pub fn build_footprint(
    ts: &[i64],
    price: &[f64],
    qty: &[f64],
    side: &[i8],
    tf_ms: i64,
    tick_size: f64,
) -> (Vec<i64>, Vec<f64>, Vec<f64>, Vec<f64>, Vec<i64>, Vec<i64>) {
    let mut map: HashMap<(i64, i64), (f64, f64, i64, i64)> = HashMap::new();
    for i in 0..ts.len() {
        let bar_ts = (ts[i] / tf_ms) * tf_ms;
        let level_idx = (price[i] / tick_size).round() as i64;
        let entry = map
            .entry((bar_ts, level_idx))
            .or_insert((0.0, 0.0, 0, 0));
        if side[i] < 0 {
            entry.0 += qty[i];
            entry.2 += 1;
        } else {
            entry.1 += qty[i];
            entry.3 += 1;
        }
    }
    let mut rows: Vec<(i64, i64, f64, f64, i64, i64)> = map
        .into_iter()
        .map(|((bar_ts, level_idx), (bid_vol, ask_vol, bid_count, ask_count))| {
            (bar_ts, level_idx, bid_vol, ask_vol, bid_count, ask_count)
        })
        .collect();
    rows.sort_by(|a, b| a.0.cmp(&b.0).then(a.1.cmp(&b.1)));
    let mut bar_ts = Vec::with_capacity(rows.len());
    let mut price_level = Vec::with_capacity(rows.len());
    let mut bid_vol = Vec::with_capacity(rows.len());
    let mut ask_vol = Vec::with_capacity(rows.len());
    let mut bid_count = Vec::with_capacity(rows.len());
    let mut ask_count = Vec::with_capacity(rows.len());
    for (bt, level_idx, bid, ask, bid_ct, ask_ct) in rows {
        bar_ts.push(bt);
        price_level.push(level_idx as f64 * tick_size);
        bid_vol.push(bid);
        ask_vol.push(ask);
        bid_count.push(bid_ct);
        ask_count.push(ask_ct);
    }
    (bar_ts, price_level, bid_vol, ask_vol, bid_count, ask_count)
}
