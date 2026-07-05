use numpy::{PyArray1, PyReadonlyArray1};
use pyo3::prelude::*;

mod execution;
mod footprint;
mod schedule;


#[pyfunction]
fn build_footprint(
    py: Python<'_>,
    ts: PyReadonlyArray1<i64>,
    price: PyReadonlyArray1<f64>,
    qty: PyReadonlyArray1<f64>,
    side: PyReadonlyArray1<i8>,
    tf_ms: i64,
    tick_size: f64,
) -> PyResult<(
    Py<PyArray1<i64>>,
    Py<PyArray1<f64>>,
    Py<PyArray1<f64>>,
    Py<PyArray1<f64>>,
    Py<PyArray1<i64>>,
    Py<PyArray1<i64>>,
)> {
    let ts = ts.as_slice()?;
    let price = price.as_slice()?;
    let qty = qty.as_slice()?;
    let side = side.as_slice()?;
    if ts.len() != price.len() || ts.len() != qty.len() || ts.len() != side.len() {
        return Err(pyo3::exceptions::PyValueError::new_err(
            "Input arrays must have the same length",
        ));
    }
    let (bar_ts, price_level, bid_vol, ask_vol, bid_count, ask_count) =
        footprint::build_footprint(ts, price, qty, side, tf_ms, tick_size);
    Ok((
        PyArray1::from_vec(py, bar_ts).to_owned(),
        PyArray1::from_vec(py, price_level).to_owned(),
        PyArray1::from_vec(py, bid_vol).to_owned(),
        PyArray1::from_vec(py, ask_vol).to_owned(),
        PyArray1::from_vec(py, bid_count).to_owned(),
        PyArray1::from_vec(py, ask_count).to_owned(),
    ))
}


#[pyfunction]
fn fill_market_order(
    bid_px: PyReadonlyArray1<f64>,
    bid_qty: PyReadonlyArray1<f64>,
    ask_px: PyReadonlyArray1<f64>,
    ask_qty: PyReadonlyArray1<f64>,
    side: i32,
    qty: f64,
) -> PyResult<(f64, f64, usize)> {
    let bid_px = bid_px.as_slice()?;
    let bid_qty = bid_qty.as_slice()?;
    let ask_px = ask_px.as_slice()?;
    let ask_qty = ask_qty.as_slice()?;
    Ok(execution::fill_market_order(
        bid_px, bid_qty, ask_px, ask_qty, side, qty,
    ))
}


#[pyfunction]
fn replay_schedule(
    py: Python<'_>,
    trade_ts: PyReadonlyArray1<i64>,
    trade_price: PyReadonlyArray1<f64>,
    schedule_ts: PyReadonlyArray1<i64>,
    schedule_target: PyReadonlyArray1<f64>,
    fees_bps: f64,
    initial_cash: f64,
) -> PyResult<(
    Py<PyArray1<f64>>,
    Py<PyArray1<f64>>,
    Py<PyArray1<i64>>,
    Py<PyArray1<f64>>,
    Py<PyArray1<f64>>,
    Py<PyArray1<f64>>,
    f64,
    f64,
)> {
    let trade_ts = trade_ts.as_slice()?;
    let trade_price = trade_price.as_slice()?;
    let schedule_ts = schedule_ts.as_slice()?;
    let schedule_target = schedule_target.as_slice()?;
    if schedule_ts.len() != schedule_target.len() {
        return Err(pyo3::exceptions::PyValueError::new_err(
            "schedule_ts and schedule_target must have the same length",
        ));
    }
    if trade_ts.len() != trade_price.len() {
        return Err(pyo3::exceptions::PyValueError::new_err(
            "trade_ts and trade_price must have the same length",
        ));
    }
    let (equity, position, f_ts, f_qty, f_px, f_fee, total_return, fees_paid) =
        schedule::replay_schedule(
            trade_ts,
            trade_price,
            schedule_ts,
            schedule_target,
            fees_bps,
            initial_cash,
        );
    Ok((
        PyArray1::from_vec(py, equity).to_owned(),
        PyArray1::from_vec(py, position).to_owned(),
        PyArray1::from_vec(py, f_ts).to_owned(),
        PyArray1::from_vec(py, f_qty).to_owned(),
        PyArray1::from_vec(py, f_px).to_owned(),
        PyArray1::from_vec(py, f_fee).to_owned(),
        total_return,
        fees_paid,
    ))
}


#[pymodule]
fn bmxbt_rs(py: Python<'_>, m: &PyModule) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(build_footprint, m)?)?;
    m.add_function(wrap_pyfunction!(fill_market_order, m)?)?;
    m.add_function(wrap_pyfunction!(replay_schedule, m)?)?;
    Ok(())
}
