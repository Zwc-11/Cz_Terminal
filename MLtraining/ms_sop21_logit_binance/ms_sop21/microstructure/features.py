from __future__ import annotations

import dataclasses
import math
from collections import deque
from typing import Any

import numpy as np

from ms_sop21.market.rolling import autocorr_lag1, max_run_length
from ms_sop21.microstructure.hawkes import DiscreteHawkesPair
from ms_sop21.microstructure.impact import RollingImpactEstimator


EPS = 1e-12


@dataclasses.dataclass
class SecondState:
    ts_ms: int
    mid: float
    mark: float
    micropressure: float
    spread_frac: float
    obi5: float
    obi20: float
    slope_ratio: float
    depth_near: float
    cancel_bid: float
    cancel_ask: float
    replenish_bid: float
    replenish_ask: float
    churn: float
    vacuum_flag: int
    buy_qty: float
    sell_qty: float
    signed_volume: float
    total_qty: float
    trade_count: int
    buy_count: int
    sell_count: int
    basis: float
    log_ret: float
    hawkes_buy: float
    hawkes_sell: float


class EmaZNormalizer:
    def __init__(self, gamma: float = 0.02) -> None:
        self.gamma = gamma
        self.mu: dict[str, float] = {}
        self.var: dict[str, float] = {}

    def transform(
        self,
        features: dict[str, float],
        update: bool = True,
        skip_keys: set[str] | None = None,
    ) -> dict[str, float]:
        skip = skip_keys or set()
        out: dict[str, float] = {}
        for k, v in features.items():
            x = float(v)
            if k in skip:
                out[k] = x
                continue

            if k not in self.mu:
                self.mu[k] = x
                self.var[k] = 1.0
            elif update:
                mu_prev = self.mu[k]
                var_prev = self.var[k]
                mu_new = (1.0 - self.gamma) * mu_prev + self.gamma * x
                diff = x - mu_prev
                var_new = (1.0 - self.gamma) * var_prev + self.gamma * diff * diff
                self.mu[k] = mu_new
                self.var[k] = max(var_new, 1e-9)

            out[k] = (x - self.mu[k]) / math.sqrt(self.var[k] + 1e-9)
        return out


class FeatureVectorizer:
    def __init__(self) -> None:
        self.names: list[str] = []

    def fit_if_needed(self, features: dict[str, float]) -> None:
        if self.names:
            return
        self.names = sorted(features.keys())

    def to_array(self, features: dict[str, float]) -> np.ndarray:
        if not self.names:
            self.fit_if_needed(features)
        return np.array([float(features.get(name, 0.0)) for name in self.names], dtype=np.float64)


class _SecondAccumulator:
    __slots__ = (
        "book_samples",
        "buy_qty",
        "sell_qty",
        "signed_volume",
        "total_qty",
        "trade_count",
        "buy_count",
        "sell_count",
        "mark",
    )

    def __init__(self) -> None:
        self.book_samples: list[dict[str, float]] = []
        self.buy_qty = 0.0
        self.sell_qty = 0.0
        self.signed_volume = 0.0
        self.total_qty = 0.0
        self.trade_count = 0
        self.buy_count = 0
        self.sell_count = 0
        self.mark = 0.0


class MicrostructureFeatureEngine:
    def __init__(
        self,
        windows_s: tuple[int, int] = (60, 300),
        normalizer_gamma: float = 0.02,
        sign_memory_trades: int = 200,
        hawkes_mu: float = 0.1,
        hawkes_alpha: float = 0.35,
        hawkes_beta: float = 1.2,
    ) -> None:
        self.windows_s = tuple(sorted(windows_s))
        self.max_window = max(self.windows_s)
        self.sign_memory_trades = sign_memory_trades

        self._acc: dict[int, _SecondAccumulator] = {}
        self.records: deque[SecondState] = deque(maxlen=10_000)
        self.trade_signs: deque[int] = deque(maxlen=5_000)

        self.last_mid = 0.0
        self.last_mark = 0.0
        self.last_book = {
            "mid": 0.0,
            "micropressure": 0.0,
            "spread_frac": 0.0,
            "obi5": 0.0,
            "obi20": 0.0,
            "slope_ratio": 1.0,
            "depth_near": 0.0,
            "cancel_bid": 0.0,
            "cancel_ask": 0.0,
            "replenish_bid": 0.0,
            "replenish_ask": 0.0,
            "churn": 0.0,
            "vacuum_flag": 0,
        }

        self.hawkes = DiscreteHawkesPair(mu=hawkes_mu, alpha=hawkes_alpha, beta=hawkes_beta)
        self.impact = {w: RollingImpactEstimator(window_s=w) for w in self.windows_s}
        self.normalizer = EmaZNormalizer(gamma=normalizer_gamma)

    def _bucket(self, ts_ms: int) -> _SecondAccumulator:
        sec = ts_ms // 1000
        if sec not in self._acc:
            self._acc[sec] = _SecondAccumulator()
        return self._acc[sec]

    def ingest_book(self, metrics: dict[str, float], ts_ms: int) -> None:
        b = self._bucket(ts_ms)
        b.book_samples.append(metrics)

    def ingest_trade(self, sign: int, qty: float, ts_ms: int) -> None:
        b = self._bucket(ts_ms)
        s = 1 if sign > 0 else -1
        b.trade_count += 1
        b.total_qty += qty
        b.signed_volume += s * qty
        if s > 0:
            b.buy_count += 1
            b.buy_qty += qty
        else:
            b.sell_count += 1
            b.sell_qty += qty
        self.trade_signs.append(s)

    def ingest_mark(self, mark: float, ts_ms: int) -> None:
        b = self._bucket(ts_ms)
        b.mark = mark

    def finalize_second(
        self,
        sec_ts_ms: int,
        book_stable: bool,
        latency_ok: bool,
        spread_max_frac: float,
    ) -> dict[str, Any] | None:
        sec = sec_ts_ms // 1000
        acc = self._acc.pop(sec, None)
        if acc is None:
            acc = _SecondAccumulator()

        samples = acc.book_samples
        if samples:
            def _med(key: str) -> float:
                arr = [float(x.get(key, 0.0)) for x in samples]
                return float(np.median(np.array(arr, dtype=np.float64)))

            mid = float(samples[-1].get("mid", self.last_mid))
            micropressure = _med("micropressure")
            spread_frac = _med("spread_frac")
            obi5 = _med("obi5")
            obi20 = _med("obi20")
            slope_ratio = _med("slope_ratio")
            depth_near = _med("depth_near")
            cancel_bid = sum(float(x.get("cancel_bid", 0.0)) for x in samples)
            cancel_ask = sum(float(x.get("cancel_ask", 0.0)) for x in samples)
            replenish_bid = sum(float(x.get("replenish_bid", 0.0)) for x in samples)
            replenish_ask = sum(float(x.get("replenish_ask", 0.0)) for x in samples)
            churn = float(np.mean(np.array([x.get("churn", 0.0) for x in samples], dtype=np.float64)))
            vacuum_flag = 1 if any(int(x.get("vacuum_flag", 0)) == 1 for x in samples) else 0

            self.last_book = {
                "mid": mid,
                "micropressure": micropressure,
                "spread_frac": spread_frac,
                "obi5": obi5,
                "obi20": obi20,
                "slope_ratio": slope_ratio,
                "depth_near": depth_near,
                "cancel_bid": cancel_bid,
                "cancel_ask": cancel_ask,
                "replenish_bid": replenish_bid,
                "replenish_ask": replenish_ask,
                "churn": churn,
                "vacuum_flag": vacuum_flag,
            }
        else:
            mid = self.last_book["mid"]
            micropressure = self.last_book["micropressure"]
            spread_frac = self.last_book["spread_frac"]
            obi5 = self.last_book["obi5"]
            obi20 = self.last_book["obi20"]
            slope_ratio = self.last_book["slope_ratio"]
            depth_near = self.last_book["depth_near"]
            cancel_bid = 0.0
            cancel_ask = 0.0
            replenish_bid = 0.0
            replenish_ask = 0.0
            churn = 0.0
            vacuum_flag = 0

        mark = acc.mark if acc.mark > 0 else self.last_mark
        if mark <= 0:
            mark = mid

        log_ret = 0.0
        if mid > 0 and self.last_mid > 0:
            log_ret = math.log(mid / self.last_mid)

        self.last_mid = mid if mid > 0 else self.last_mid
        self.last_mark = mark if mark > 0 else self.last_mark

        h_buy, h_sell = self.hawkes.update(acc.buy_count, acc.sell_count, dt_s=1.0)

        dm = 0.0
        if len(self.records) > 0:
            dm = mid - self.records[-1].mid

        for est in self.impact.values():
            est.update(ts_ms=sec_ts_ms, delta_mid=dm, signed_volume=acc.signed_volume)

        basis = 0.0
        if mid > 0 and mark > 0:
            basis = (mark - mid) / mid

        state = SecondState(
            ts_ms=sec_ts_ms,
            mid=mid,
            mark=mark,
            micropressure=micropressure,
            spread_frac=spread_frac,
            obi5=obi5,
            obi20=obi20,
            slope_ratio=slope_ratio,
            depth_near=depth_near,
            cancel_bid=cancel_bid,
            cancel_ask=cancel_ask,
            replenish_bid=replenish_bid,
            replenish_ask=replenish_ask,
            churn=churn,
            vacuum_flag=vacuum_flag,
            buy_qty=acc.buy_qty,
            sell_qty=acc.sell_qty,
            signed_volume=acc.signed_volume,
            total_qty=acc.total_qty,
            trade_count=acc.trade_count,
            buy_count=acc.buy_count,
            sell_count=acc.sell_count,
            basis=basis,
            log_ret=log_ret,
            hawkes_buy=h_buy,
            hawkes_sell=h_sell,
        )
        self.records.append(state)

        # Clean stale accumulators from old seconds.
        stale_sec = sec - 5
        for key in list(self._acc.keys()):
            if key < stale_sec:
                self._acc.pop(key, None)

        return self.compute_feature_bundle(
            book_stable=book_stable,
            latency_ok=latency_ok,
            spread_max_frac=spread_max_frac,
        )

    def compute_feature_bundle(
        self,
        book_stable: bool,
        latency_ok: bool,
        spread_max_frac: float,
    ) -> dict[str, Any] | None:
        min_window = min(self.windows_s)
        if len(self.records) < min_window + 1:
            return None

        recs = list(self.records)
        latest = recs[-1]

        features: dict[str, float] = {}

        signs_tail = list(self.trade_signs)[-self.sign_memory_trades:]
        pers = autocorr_lag1(signs_tail)
        run_max = float(max_run_length(signs_tail))

        for w in self.windows_s:
            eff_w = min(w, len(recs) - 1)
            if eff_w < 2:
                continue
            win = recs[-eff_w:]
            arr_spread = np.array([x.spread_frac for x in win], dtype=np.float64)
            arr_obi5 = np.array([x.obi5 for x in win], dtype=np.float64)
            arr_obi20 = np.array([x.obi20 for x in win], dtype=np.float64)
            arr_mp = np.array([x.micropressure for x in win], dtype=np.float64)
            arr_slope = np.array([x.slope_ratio for x in win], dtype=np.float64)
            arr_depth = np.array([x.depth_near for x in win], dtype=np.float64)
            arr_churn = np.array([x.churn for x in win], dtype=np.float64)
            arr_hb = np.array([x.hawkes_buy for x in win], dtype=np.float64)
            arr_hs = np.array([x.hawkes_sell for x in win], dtype=np.float64)

            cancel_bid = sum(x.cancel_bid for x in win)
            cancel_ask = sum(x.cancel_ask for x in win)
            repl_bid = sum(x.replenish_bid for x in win)
            repl_ask = sum(x.replenish_ask for x in win)

            buy_qty = sum(x.buy_qty for x in win)
            sell_qty = sum(x.sell_qty for x in win)
            cvd = sum(x.signed_volume for x in win)
            trade_count = sum(x.trade_count for x in win)
            total_qty = sum(x.total_qty for x in win)

            basis_w = np.median(np.array([x.basis for x in win], dtype=np.float64))

            mid_now = latest.mid
            mid_old = recs[-eff_w - 1].mid
            move = 0.0
            if mid_now > 0 and mid_old > 0:
                move = abs(math.log(mid_now / mid_old))

            absorption = abs(cvd) / (move + EPS)
            hawkes_buy_w = float(np.mean(arr_hb))
            hawkes_sell_w = float(np.mean(arr_hs))
            hawkes_imb_w = (hawkes_buy_w - hawkes_sell_w) / (hawkes_buy_w + hawkes_sell_w + EPS)

            features[f"spread_{w}"] = float(np.median(arr_spread))
            features[f"obi5_{w}"] = float(np.median(arr_obi5))
            features[f"obi20_{w}"] = float(np.median(arr_obi20))
            features[f"micropressure_{w}"] = float(np.median(arr_mp))
            features[f"slope_ratio_{w}"] = float(np.median(arr_slope))
            features[f"depth_near_{w}"] = float(np.median(arr_depth))
            features[f"cancel_rate_bid_{w}"] = cancel_bid / eff_w
            features[f"cancel_rate_ask_{w}"] = cancel_ask / eff_w
            features[f"replenish_rate_bid_{w}"] = repl_bid / eff_w
            features[f"replenish_rate_ask_{w}"] = repl_ask / eff_w
            features[f"vacuum_{w}"] = float(1 if any(x.vacuum_flag for x in win) else 0)
            features[f"churn_{w}"] = float(np.mean(arr_churn))
            features[f"cvd_{w}"] = cvd
            features[f"ofi_{w}"] = (buy_qty - sell_qty) / (buy_qty + sell_qty + EPS)
            features[f"lambda_{w}"] = trade_count / eff_w
            features[f"vrate_{w}"] = total_qty / eff_w
            features[f"pers_{w}"] = pers
            features[f"runmax_{w}"] = run_max
            features[f"impact_kappa_{w}"] = self.impact[w].kappa
            features[f"absorption_{w}"] = absorption
            features[f"hawkes_buy_{w}"] = hawkes_buy_w
            features[f"hawkes_sell_{w}"] = hawkes_sell_w
            features[f"hawkes_imb_{w}"] = hawkes_imb_w
            features[f"basis_{w}"] = float(basis_w)

        rv_n = min(300, len(recs))
        rv300 = math.sqrt(sum(x.log_ret * x.log_ret for x in recs[-rv_n:]))
        features["rv_300"] = rv300

        features["book_stable"] = 1.0 if book_stable else 0.0
        features["latency_ok"] = 1.0 if latency_ok else 0.0
        features["spread_ok"] = 1.0 if latest.spread_frac <= spread_max_frac else 0.0

        z = self.normalizer.transform(
            features=features,
            update=True,
            skip_keys={"book_stable", "latency_ok", "spread_ok"},
        )

        return {
            "raw": features,
            "z": z,
            "rv_300": rv300,
            "ts_ms": latest.ts_ms,
        }
