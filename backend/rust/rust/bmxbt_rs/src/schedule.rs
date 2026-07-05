// Target-position schedule replay (AUDIT.md Phase 7 Rust kernel).
// Mirrors the Python reference loop exactly so blotter/equity match to 1e-9.

pub fn replay_schedule(
    trade_ts: &[i64],
    trade_price: &[f64],
    schedule_ts: &[i64],
    schedule_target: &[f64],
    fees_bps: f64,
    initial_cash: f64,
) -> (
    Vec<f64>, // equity
    Vec<f64>, // position
    Vec<i64>, // fills_ts
    Vec<f64>, // fills_qty
    Vec<f64>, // fills_price
    Vec<f64>, // fills_fee
    f64,      // total_return (percent)
    f64,      // fees_paid
) {
    let n = trade_price.len();
    let mut equity = vec![0.0_f64; n];
    let mut position = vec![0.0_f64; n];
    let mut fills_ts: Vec<i64> = Vec::new();
    let mut fills_qty: Vec<f64> = Vec::new();
    let mut fills_price: Vec<f64> = Vec::new();
    let mut fills_fee: Vec<f64> = Vec::new();
    if n == 0 {
        return (equity, position, fills_ts, fills_qty, fills_price, fills_fee, 0.0, 0.0);
    }

    let fee_rate = fees_bps / 10_000.0;
    let m = schedule_ts.len() as isize;
    let mut cash = initial_cash;
    let mut pos = 0.0_f64;
    let mut sched_idx: isize = -1;
    let mut fees_paid = 0.0_f64;

    for i in 0..n {
        let ts = trade_ts[i];
        let price = trade_price[i];
        while sched_idx + 1 < m && schedule_ts[(sched_idx + 1) as usize] <= ts {
            sched_idx += 1;
        }
        let target = if sched_idx >= 0 {
            schedule_target[sched_idx as usize]
        } else {
            0.0
        };
        if target != pos {
            let delta = target - pos;
            let fee = delta.abs() * price * fee_rate;
            cash -= delta * price + fee;
            fees_paid += fee;
            pos = target;
            fills_ts.push(ts);
            fills_qty.push(delta);
            fills_price.push(price);
            fills_fee.push(fee);
        }
        position[i] = pos;
        equity[i] = cash + pos * price;
    }

    let total_return = if initial_cash != 0.0 {
        (equity[n - 1] - initial_cash) / initial_cash * 100.0
    } else {
        0.0
    };
    (equity, position, fills_ts, fills_qty, fills_price, fills_fee, total_return, fees_paid)
}
