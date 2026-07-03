#!/usr/bin/env python3
"""
Deepcoin perpetual funding-rate tracker (API + web UI).

Features:
- Pulls all perpetual current funding rates for USDT-margined and coin-margined contracts.
- Merges with settlement interval / next settlement time.
- Serves JSON API and live dashboard UI from one process.
- Auto-refresh background polling with manual refresh support.

Usage:
    python tools/deepcoin_funding_dashboard.py --host 127.0.0.1 --port 8787
Then open:
    http://127.0.0.1:8787
"""

from __future__ import annotations

import argparse
import json
import os
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen


INST_TYPES = ("SwapU", "Swap")

CURRENT_FUNDING_PATH = "/deepcoin/trade/fund-rate/current-funding-rate"
FUNDING_CYCLE_PATH = "/deepcoin/trade/funding-rate"

# Deepcoin docs show relative paths, so we probe common hosts.
CANDIDATE_BASE_URLS = (
    "https://api.deepcoin.com",
    "https://www.deepcoin.com",
    "https://api.deepcoin.pro",
)


def _utc_iso(ts: Optional[float] = None) -> str:
    if ts is None:
        ts = time.time()
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _norm_symbol(row: Dict[str, Any]) -> str:
    sym = row.get("instrumentID")
    if sym is None:
        sym = row.get("instrumentId")
    return str(sym or "").strip().upper()


class DeepcoinFundingClient:
    def __init__(self, base_url: Optional[str], timeout_sec: float = 12.0) -> None:
        self._base_url = base_url.rstrip("/") if base_url else None
        self._timeout_sec = timeout_sec
        self._user_agent = "DeepcoinFundingTracker/1.0"
        self._lock = threading.Lock()

    @property
    def base_url(self) -> str:
        with self._lock:
            if self._base_url:
                return self._base_url
        detected = self._detect_base_url()
        with self._lock:
            self._base_url = detected
        return detected

    def _request_json(self, path: str, params: Dict[str, Any]) -> Dict[str, Any]:
        query = urlencode({k: v for k, v in params.items() if v is not None})
        url = f"{self.base_url}{path}"
        if query:
            url = f"{url}?{query}"
        req = Request(
            url=url,
            headers={
                "User-Agent": self._user_agent,
                "Accept": "application/json,text/plain,*/*",
            },
            method="GET",
        )
        try:
            with urlopen(req, timeout=self._timeout_sec) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except HTTPError as exc:
            raise RuntimeError(f"HTTP {exc.code} from {url}") from exc
        except URLError as exc:
            raise RuntimeError(f"Network error calling {url}: {exc}") from exc
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Invalid JSON from {url}") from exc
        if not isinstance(payload, dict):
            raise RuntimeError(f"Unexpected response type from {url}")
        return payload

    def _detect_base_url(self) -> str:
        env_base = os.getenv("DEEPCOIN_BASE_URL", "").strip()
        candidates = [env_base] if env_base else []
        candidates.extend(CANDIDATE_BASE_URLS)
        errors: List[str] = []
        for base in candidates:
            if not base:
                continue
            base = base.rstrip("/")
            url = f"{base}{CURRENT_FUNDING_PATH}?{urlencode({'instType': 'SwapU'})}"
            req = Request(
                url=url,
                headers={"User-Agent": self._user_agent, "Accept": "application/json,text/plain,*/*"},
                method="GET",
            )
            try:
                with urlopen(req, timeout=self._timeout_sec) as resp:
                    raw = resp.read().decode("utf-8", errors="replace")
                payload = json.loads(raw)
                if isinstance(payload, dict) and str(payload.get("code")) in {"0", "200"}:
                    return base
                errors.append(f"{base}: unexpected code {payload.get('code') if isinstance(payload, dict) else 'n/a'}")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{base}: {exc}")
        joined = " | ".join(errors) if errors else "no candidates"
        raise RuntimeError(f"Could not detect Deepcoin API base URL ({joined})")

    def _fetch_current(self, inst_type: str) -> List[Dict[str, Any]]:
        payload = self._request_json(CURRENT_FUNDING_PATH, {"instType": inst_type})
        if str(payload.get("code")) not in {"0", "200"}:
            raise RuntimeError(f"Deepcoin current funding error: code={payload.get('code')} msg={payload.get('msg')}")
        data = payload.get("data", {})
        rows = data.get("current_fund_rates", []) if isinstance(data, dict) else []
        if not isinstance(rows, list):
            return []
        out: List[Dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            symbol = _norm_symbol(row)
            if not symbol:
                continue
            out.append(
                {
                    "symbol": symbol,
                    "inst_type": inst_type,
                    "funding_rate": _as_float(row.get("fundingRate")),
                }
            )
        return out

    def _fetch_cycle(self, inst_type: str) -> Dict[str, Dict[str, Any]]:
        payload = self._request_json(FUNDING_CYCLE_PATH, {"instType": inst_type})
        if str(payload.get("code")) not in {"0", "200"}:
            raise RuntimeError(f"Deepcoin funding cycle error: code={payload.get('code')} msg={payload.get('msg')}")
        rows = payload.get("data", [])
        if not isinstance(rows, list):
            return {}
        out: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            symbol = _norm_symbol(row)
            if not symbol:
                continue
            out[symbol] = {
                "settle_interval_sec": _as_int(row.get("settleInterval")),
                "next_settle_time": _as_int(row.get("nextSettleTime")),
            }
        return out

    def fetch_all(self) -> Dict[str, Any]:
        merged: Dict[str, Dict[str, Any]] = {}
        for inst_type in INST_TYPES:
            current_rows = self._fetch_current(inst_type)
            cycle_rows = self._fetch_cycle(inst_type)
            for row in current_rows:
                sym = row["symbol"]
                cycle = cycle_rows.get(sym, {})
                merged[sym] = {
                    "symbol": sym,
                    "inst_type": inst_type,
                    "funding_rate": row["funding_rate"],
                    "abs_funding_rate": abs(row["funding_rate"]),
                    "settle_interval_sec": _as_int(cycle.get("settle_interval_sec")),
                    "next_settle_time": _as_int(cycle.get("next_settle_time")),
                }
            # Respect docs rate limit 1 request/second.
            time.sleep(1.05)
        markets = sorted(merged.values(), key=lambda x: x["abs_funding_rate"], reverse=True)
        now = time.time()
        return {
            "source": "deepcoin",
            "base_url": self.base_url,
            "updated_at": _utc_iso(now),
            "updated_at_epoch": now,
            "market_count": len(markets),
            "markets": markets,
        }


@dataclass
class FundingState:
    data: Dict[str, Any] = field(default_factory=dict)
    last_error: str = ""
    refreshed_at: float = 0.0
    lock: threading.Lock = field(default_factory=threading.Lock)

    def snapshot(self) -> Dict[str, Any]:
        with self.lock:
            return {
                "data": dict(self.data),
                "last_error": self.last_error,
                "refreshed_at": self.refreshed_at,
            }

    def update(self, payload: Dict[str, Any]) -> None:
        with self.lock:
            self.data = payload
            self.last_error = ""
            self.refreshed_at = time.time()

    def fail(self, message: str) -> None:
        with self.lock:
            self.last_error = message
            self.refreshed_at = time.time()


DASHBOARD_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1"/>
  <title>Deepcoin Funding Tracker</title>
  <style>
    :root{
      --bg:#0e1116;
      --panel:#171b22;
      --muted:#8fa0b3;
      --text:#e7edf5;
      --pos:#0ecb81;
      --neg:#f6465d;
      --accent:#2f81f7;
      --line:#263040;
    }
    *{box-sizing:border-box}
    body{
      margin:0; padding:18px;
      background: radial-gradient(1200px 800px at 90% -10%, #20283a 0%, var(--bg) 60%);
      color:var(--text); font:14px/1.45 "Segoe UI",Tahoma,Arial,sans-serif;
    }
    .wrap{max-width:1200px; margin:0 auto}
    h1{margin:0 0 6px; font-size:22px; letter-spacing:.2px}
    .sub{color:var(--muted); margin-bottom:14px}
    .grid{
      display:grid; gap:10px;
      grid-template-columns:repeat(4,minmax(160px,1fr));
      margin-bottom:12px;
    }
    .card{
      background:linear-gradient(180deg,#1b2230 0%,var(--panel) 100%);
      border:1px solid var(--line); border-radius:12px; padding:10px 12px;
    }
    .card .k{color:var(--muted); font-size:12px}
    .card .v{font-size:20px; font-weight:700; margin-top:3px}
    .toolbar{
      display:flex; gap:8px; flex-wrap:wrap; align-items:center;
      margin-bottom:10px;
    }
    input,select,button{
      border:1px solid var(--line); color:var(--text); background:#111722;
      border-radius:9px; padding:8px 10px;
    }
    input{min-width:200px}
    button{cursor:pointer; background:linear-gradient(180deg,#2f81f7 0%, #1f5ec4 100%); border:none}
    table{
      width:100%; border-collapse:collapse; overflow:hidden;
      background:var(--panel); border:1px solid var(--line); border-radius:12px;
    }
    th,td{padding:9px 10px; border-bottom:1px solid #202938; text-align:left}
    th{font-size:12px; color:#b5c2d2; cursor:pointer; user-select:none}
    tr:hover td{background:#1a2432}
    .pos{color:var(--pos); font-weight:700}
    .neg{color:var(--neg); font-weight:700}
    .right{text-align:right}
    .mono{font-family:Consolas,"Courier New",monospace}
    .footer{color:var(--muted); margin-top:10px; font-size:12px}
    .err{color:var(--neg)}
    @media (max-width: 880px){ .grid{grid-template-columns:repeat(2,minmax(140px,1fr));} }
  </style>
</head>
<body>
  <div class="wrap">
    <h1>Deepcoin Perpetual Funding Tracker</h1>
    <div class="sub">Live monitor for all Deepcoin perpetual markets (USDT + coin margined).</div>

    <div class="grid">
      <div class="card"><div class="k">Markets</div><div class="v" id="kMarkets">-</div></div>
      <div class="card"><div class="k">Positive Rates</div><div class="v" id="kPos">-</div></div>
      <div class="card"><div class="k">Negative Rates</div><div class="v" id="kNeg">-</div></div>
      <div class="card"><div class="k">Max |Funding|</div><div class="v" id="kMax">-</div></div>
    </div>

    <div class="toolbar">
      <input id="q" placeholder="Filter symbol (e.g., BTC, SOL, ETH)"/>
      <select id="instType">
        <option value="">All Types</option>
        <option value="SwapU">SwapU (USDT)</option>
        <option value="Swap">Swap (Coin)</option>
      </select>
      <select id="sortBy">
        <option value="abs_funding_rate">Sort: |Funding|</option>
        <option value="funding_rate">Sort: Funding</option>
        <option value="symbol">Sort: Symbol</option>
        <option value="next_settle_time">Sort: Next Settle</option>
      </select>
      <select id="sortDir">
        <option value="desc">Desc</option>
        <option value="asc">Asc</option>
      </select>
      <button id="refreshBtn">Refresh Now</button>
    </div>

    <table>
      <thead>
        <tr>
          <th data-k="symbol">Symbol</th>
          <th data-k="inst_type">Type</th>
          <th class="right" data-k="funding_rate">Funding Rate</th>
          <th class="right" data-k="abs_funding_rate">|Funding| (bps)</th>
          <th class="right" data-k="settle_interval_sec">Interval (h)</th>
          <th data-k="next_settle_time">Next Settle (UTC)</th>
          <th class="right">Time Left</th>
        </tr>
      </thead>
      <tbody id="tb"></tbody>
    </table>

    <div class="footer" id="status">Loading...</div>
  </div>

  <script>
    const state = {
      rows: [],
      updatedAt: null,
      timer: null,
      autoSec: 12
    };

    function fmtRate(v){
      const pct = (v * 100).toFixed(5) + "%";
      return pct;
    }
    function fmtBps(v){
      return (Math.abs(v) * 10000).toFixed(3);
    }
    function fmtUtc(sec){
      if(!sec) return "-";
      return new Date(sec * 1000).toISOString().replace("T"," ").replace(".000Z","Z");
    }
    function fmtLeft(sec){
      if(!sec) return "-";
      const now = Math.floor(Date.now()/1000);
      let d = sec - now;
      if(d <= 0) return "due";
      const h = Math.floor(d/3600); d -= h*3600;
      const m = Math.floor(d/60); d -= m*60;
      return `${h}h ${m}m ${d}s`;
    }

    function applyFilters(rows){
      const q = document.getElementById("q").value.trim().toUpperCase();
      const t = document.getElementById("instType").value;
      const k = document.getElementById("sortBy").value;
      const dir = document.getElementById("sortDir").value;

      let out = rows.filter(r => (!q || r.symbol.includes(q)) && (!t || r.inst_type === t));

      out.sort((a,b)=>{
        let av = a[k], bv = b[k];
        if(k === "symbol" || k === "inst_type"){
          av = String(av || ""); bv = String(bv || "");
          const c = av.localeCompare(bv);
          return dir === "asc" ? c : -c;
        }
        av = Number(av || 0); bv = Number(bv || 0);
        return dir === "asc" ? av - bv : bv - av;
      });
      return out;
    }

    function render(rows){
      const tb = document.getElementById("tb");
      tb.innerHTML = "";
      for(const r of rows){
        const tr = document.createElement("tr");
        const cls = r.funding_rate >= 0 ? "pos" : "neg";
        tr.innerHTML = `
          <td class="mono">${r.symbol}</td>
          <td>${r.inst_type}</td>
          <td class="right ${cls} mono">${fmtRate(r.funding_rate)}</td>
          <td class="right mono">${fmtBps(r.funding_rate)}</td>
          <td class="right mono">${(Number(r.settle_interval_sec||0)/3600).toFixed(2)}</td>
          <td class="mono">${fmtUtc(r.next_settle_time)}</td>
          <td class="right mono">${fmtLeft(r.next_settle_time)}</td>
        `;
        tb.appendChild(tr);
      }
    }

    function updateKpis(rows){
      const pos = rows.filter(x=>Number(x.funding_rate) > 0).length;
      const neg = rows.filter(x=>Number(x.funding_rate) < 0).length;
      const maxAbs = rows.length ? Math.max(...rows.map(x=>Math.abs(Number(x.funding_rate)||0))) : 0;
      document.getElementById("kMarkets").textContent = String(rows.length);
      document.getElementById("kPos").textContent = String(pos);
      document.getElementById("kNeg").textContent = String(neg);
      document.getElementById("kMax").textContent = (maxAbs * 100).toFixed(5) + "%";
    }

    function status(msg, isErr=false){
      const el = document.getElementById("status");
      el.textContent = msg;
      el.className = "footer" + (isErr ? " err" : "");
    }

    async function load(force=false){
      try{
        const url = force ? "/api/funding-rates?refresh=1" : "/api/funding-rates";
        const res = await fetch(url, {cache: "no-store"});
        const data = await res.json();
        if(!res.ok || data.status !== "ok"){
          throw new Error(data.error || ("HTTP " + res.status));
        }
        state.rows = data.markets || [];
        state.updatedAt = data.updated_at || null;
        const view = applyFilters(state.rows);
        updateKpis(state.rows);
        render(view);
        status(`Updated ${state.updatedAt || "-"} | source: ${data.source} | base: ${data.base_url} | auto-refresh ${state.autoSec}s`);
      }catch(err){
        status("Error: " + err.message, true);
      }
    }

    function wire(){
      ["q","instType","sortBy","sortDir"].forEach(id=>{
        document.getElementById(id).addEventListener("input", ()=>{
          const view = applyFilters(state.rows);
          render(view);
        });
        document.getElementById(id).addEventListener("change", ()=>{
          const view = applyFilters(state.rows);
          render(view);
        });
      });
      document.getElementById("refreshBtn").addEventListener("click", ()=>load(true));
      document.querySelectorAll("th[data-k]").forEach(th=>{
        th.addEventListener("click", ()=>{
          const sortBy = document.getElementById("sortBy");
          const sortDir = document.getElementById("sortDir");
          if(sortBy.value === th.dataset.k){
            sortDir.value = sortDir.value === "asc" ? "desc" : "asc";
          }else{
            sortBy.value = th.dataset.k;
          }
          const view = applyFilters(state.rows);
          render(view);
        });
      });
    }

    wire();
    load(true);
    state.timer = setInterval(()=>load(false), state.autoSec * 1000);
  </script>
</body>
</html>
"""


class AppContext:
    def __init__(self, client: DeepcoinFundingClient, poll_interval_sec: float) -> None:
        self.client = client
        self.state = FundingState()
        self.poll_interval_sec = max(poll_interval_sec, 5.0)
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._poll_loop, name="funding-poller", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def _poll_loop(self) -> None:
        # Do an immediate first refresh.
        self.refresh(force=True)
        while not self.stop_event.wait(self.poll_interval_sec):
            self.refresh(force=False)

    def refresh(self, force: bool) -> None:
        snap = self.state.snapshot()
        if not force and snap["refreshed_at"] and (time.time() - snap["refreshed_at"] < 1.0):
            return
        try:
            payload = self.client.fetch_all()
            self.state.update(payload)
        except Exception as exc:  # noqa: BLE001
            self.state.fail(str(exc))

    def stop(self) -> None:
        self.stop_event.set()
        if self.thread.is_alive():
            self.thread.join(timeout=2.0)


def _make_handler(ctx: AppContext):
    class Handler(BaseHTTPRequestHandler):
        server_version = "DeepcoinFundingHTTP/1.0"

        def _json(self, status: int, payload: Dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=True).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _html(self, status: int, html: str) -> None:
            raw = html.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            if path == "/":
                self._html(HTTPStatus.OK, DASHBOARD_HTML)
                return

            if path == "/health":
                snap = ctx.state.snapshot()
                ok = bool(snap["data"])
                self._json(
                    HTTPStatus.OK if ok else HTTPStatus.SERVICE_UNAVAILABLE,
                    {
                        "status": "ok" if ok else "degraded",
                        "last_error": snap["last_error"],
                        "updated_at": _utc_iso(snap["refreshed_at"]) if snap["refreshed_at"] else "",
                    },
                )
                return

            if path == "/api/funding-rates":
                refresh_flag = qs.get("refresh", ["0"])[0] in {"1", "true", "yes"}
                if refresh_flag:
                    ctx.refresh(force=True)
                snap = ctx.state.snapshot()
                data = snap["data"] if isinstance(snap["data"], dict) else {}
                if data:
                    self._json(
                        HTTPStatus.OK,
                        {
                            "status": "ok",
                            "source": data.get("source", "deepcoin"),
                            "base_url": data.get("base_url", ""),
                            "updated_at": data.get("updated_at", ""),
                            "market_count": data.get("market_count", 0),
                            "markets": data.get("markets", []),
                            "last_error": snap["last_error"],
                        },
                    )
                else:
                    self._json(
                        HTTPStatus.SERVICE_UNAVAILABLE,
                        {
                            "status": "error",
                            "error": snap["last_error"] or "No data yet",
                            "markets": [],
                        },
                    )
                return

            self._json(HTTPStatus.NOT_FOUND, {"status": "error", "error": "Not found"})

        def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
            # Keep console concise.
            print(f"[{self.log_date_time_string()}] {self.client_address[0]} {fmt % args}")

    return Handler


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Deepcoin perpetual funding tracker (API + UI)")
    p.add_argument("--host", default="127.0.0.1", help="Bind host")
    p.add_argument("--port", type=int, default=8787, help="Bind port")
    p.add_argument(
        "--base-url",
        default="",
        help="Deepcoin API base URL override (optional). If empty, auto-detect is used.",
    )
    p.add_argument("--poll-interval", type=float, default=12.0, help="Background refresh interval seconds")
    return p.parse_args()


def main() -> None:
    args = parse_args()
    base_url = args.base_url.strip() or None
    client = DeepcoinFundingClient(base_url=base_url, timeout_sec=12.0)
    ctx = AppContext(client=client, poll_interval_sec=float(args.poll_interval))
    ctx.start()

    handler = _make_handler(ctx)
    server = ThreadingHTTPServer((args.host, args.port), handler)
    print(f"Deepcoin funding tracker running at http://{args.host}:{args.port}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        ctx.stop()
        server.server_close()


if __name__ == "__main__":
    main()

