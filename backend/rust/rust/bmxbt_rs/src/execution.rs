pub fn fill_market_order(
    bid_px: &[f64],
    bid_qty: &[f64],
    ask_px: &[f64],
    ask_qty: &[f64],
    side: i32,
    qty: f64,
) -> (f64, f64, usize) {
    if qty <= 0.0 {
        return (0.0, 0.0, 0);
    }
    let (prices, sizes) = if side >= 0 {
        (ask_px, ask_qty)
    } else {
        (bid_px, bid_qty)
    };
    let mut remaining = qty;
    let mut notional = 0.0;
    let mut filled = 0.0;
    let mut levels_used = 0;
    for i in 0..prices.len().min(sizes.len()) {
        if remaining <= 0.0 {
            break;
        }
        let price = prices[i];
        let size = sizes[i];
        if !price.is_finite() || !size.is_finite() || size <= 0.0 {
            continue;
        }
        let take = remaining.min(size);
        notional += take * price;
        remaining -= take;
        filled += take;
        levels_used += 1;
    }
    if filled <= 0.0 {
        return (0.0, 0.0, 0);
    }
    (notional / filled, filled, levels_used)
}
