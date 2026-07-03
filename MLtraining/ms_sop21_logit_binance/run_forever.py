from __future__ import annotations

import argparse
import datetime as dt
import json
import signal
import subprocess
import sys
import time
from pathlib import Path


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Supervisor for ms_sop21 paper engine")
    p.add_argument("--symbol", default="btcusdt", help="Binance USD-M symbol")
    p.add_argument("--transport", choices=("ws", "rest"), default="ws", help="Market-data transport")
    p.add_argument("--notional", type=float, default=2500.0, help="Per-trade notional")
    p.add_argument("--panel_leverage", type=float, default=25.0, help="Panel leverage context")
    p.add_argument("--include_klines", action="store_true", help="Include kline streams")
    p.add_argument("--rest_depth_poll_ms", type=int, default=1500, help="REST depth poll interval")
    p.add_argument("--rest_trades_poll_ms", type=int, default=300, help="REST aggTrades poll interval")
    p.add_argument("--rest_mark_poll_ms", type=int, default=1000, help="REST mark poll interval")
    p.add_argument("--runtime_seconds", type=int, default=None, help="Optional per-process runtime cap")
    p.add_argument("--no_auto_weights", action="store_true", help="Disable auto paper weighting")
    p.add_argument("--backtest_summary_json", type=str, default="", help="Override backtest summary path")
    p.add_argument("--restart_min_s", type=float, default=2.0, help="Min restart delay")
    p.add_argument("--restart_max_s", type=float, default=90.0, help="Max restart delay")
    p.add_argument("--restart_factor", type=float, default=1.8, help="Restart backoff multiplier")
    p.add_argument("--reset_backoff_after_s", type=float, default=300.0, help="Reset backoff if child uptime exceeds this")
    p.add_argument("--stop_on_clean_exit", action="store_true", help="Stop supervisor if child exits with code 0")
    p.add_argument("--once", action="store_true", help="Run child once without restart loop")
    p.add_argument("--log_root", default="runs_supervisor", help="Supervisor run directory root")
    return p.parse_args()


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def build_child_cmd(args: argparse.Namespace) -> list[str]:
    cmd = [
        sys.executable,
        "-m",
        "ms_sop21.main",
        "--symbol",
        str(args.symbol),
        "--paper",
        "--transport",
        str(args.transport),
        "--notional",
        f"{float(args.notional):.8f}",
        "--panel_leverage",
        f"{float(args.panel_leverage):.8f}",
        "--rest_depth_poll_ms",
        str(int(args.rest_depth_poll_ms)),
        "--rest_trades_poll_ms",
        str(int(args.rest_trades_poll_ms)),
        "--rest_mark_poll_ms",
        str(int(args.rest_mark_poll_ms)),
    ]
    if bool(args.include_klines):
        cmd.append("--include_klines")
    if args.runtime_seconds is not None:
        cmd.extend(["--runtime_seconds", str(int(args.runtime_seconds))])
    if bool(args.no_auto_weights):
        cmd.append("--no_auto_weights")
    if str(args.backtest_summary_json or ""):
        cmd.extend(["--backtest_summary_json", str(args.backtest_summary_json)])
    return cmd


def write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def main() -> None:
    args = parse_args()
    project_root = Path(__file__).resolve().parent
    started_utc = utc_now()
    run_id = f"{str(args.symbol).lower()}_{started_utc.strftime('%Y%m%d_%H%M%S')}"
    supervisor_dir = (project_root / str(args.log_root) / run_id).resolve()
    supervisor_dir.mkdir(parents=True, exist_ok=True)

    state_path = supervisor_dir / "supervisor_state.json"
    log_path = supervisor_dir / "supervisor.log"

    stop_requested = False

    def _signal_stop() -> None:
        nonlocal stop_requested
        stop_requested = True

    def _on_signal(_signum: int, _frame: object) -> None:
        _signal_stop()

    signal.signal(signal.SIGINT, _on_signal)
    try:
        signal.signal(signal.SIGTERM, _on_signal)
    except (AttributeError, ValueError):
        pass

    restart_delay_s = max(0.5, float(args.restart_min_s))
    attempts = 0
    restart_count = 0
    last_exit_code = 0
    last_uptime_s = 0.0

    with log_path.open("a", encoding="utf-8") as slog:
        slog.write(f"[supervisor] start_utc={started_utc.isoformat()} dir={supervisor_dir}\n")
        slog.flush()

        while not stop_requested:
            attempts += 1
            child_cmd = build_child_cmd(args)
            launch_ts = time.time()
            launch_utc = utc_now().isoformat()

            slog.write(
                f"[supervisor] launch attempt={attempts} utc={launch_utc} cmd={' '.join(child_cmd)}\n"
            )
            slog.flush()
            print(f"[supervisor] launching attempt={attempts} cmd={' '.join(child_cmd)}", flush=True)

            proc = subprocess.Popen(
                child_cmd,
                cwd=str(project_root),
                stdout=slog,
                stderr=subprocess.STDOUT,
            )
            write_json(
                state_path,
                {
                    "supervisor_dir": str(supervisor_dir),
                    "started_at_utc": started_utc.isoformat(),
                    "updated_at_utc": utc_now().isoformat(),
                    "symbol": str(args.symbol).upper(),
                    "attempts": attempts,
                    "restart_count": restart_count,
                    "child_pid": int(proc.pid),
                    "child_running": True,
                    "stop_requested": stop_requested,
                    "child_command": child_cmd,
                },
            )
            last_state_flush_s = time.time()

            while proc.poll() is None and not stop_requested:
                if time.time() - last_state_flush_s >= 10.0:
                    write_json(
                        state_path,
                        {
                            "supervisor_dir": str(supervisor_dir),
                            "started_at_utc": started_utc.isoformat(),
                            "updated_at_utc": utc_now().isoformat(),
                            "symbol": str(args.symbol).upper(),
                            "attempts": attempts,
                            "restart_count": restart_count,
                            "child_pid": int(proc.pid),
                            "child_running": True,
                            "child_uptime_s": max(0.0, time.time() - launch_ts),
                            "stop_requested": stop_requested,
                            "child_command": child_cmd,
                        },
                    )
                    last_state_flush_s = time.time()
                time.sleep(1.0)

            if stop_requested and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=15.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=10.0)

            last_exit_code = int(proc.wait())
            last_uptime_s = max(0.0, time.time() - launch_ts)
            clean_exit = last_exit_code == 0

            state = {
                "supervisor_dir": str(supervisor_dir),
                "started_at_utc": started_utc.isoformat(),
                "updated_at_utc": utc_now().isoformat(),
                "symbol": str(args.symbol).upper(),
                "attempts": attempts,
                "restart_count": restart_count,
                "last_exit_code": last_exit_code,
                "last_uptime_s": last_uptime_s,
                "child_running": False,
                "stop_requested": stop_requested,
                "child_command": child_cmd,
            }
            write_json(state_path, state)

            slog.write(
                f"[supervisor] child_exit code={last_exit_code} uptime_s={last_uptime_s:.1f} clean={clean_exit}\n"
            )
            slog.flush()
            print(
                f"[supervisor] child_exit code={last_exit_code} uptime_s={last_uptime_s:.1f} clean={clean_exit}",
                flush=True,
            )

            if stop_requested or bool(args.once):
                break
            if clean_exit and bool(args.stop_on_clean_exit):
                break

            restart_count += 1
            if last_uptime_s >= float(args.reset_backoff_after_s):
                restart_delay_s = max(0.5, float(args.restart_min_s))
            else:
                restart_delay_s = min(float(args.restart_max_s), max(0.5, restart_delay_s * float(args.restart_factor)))

            sleep_until = time.time() + restart_delay_s
            slog.write(f"[supervisor] restart_in_s={restart_delay_s:.1f}\n")
            slog.flush()
            print(f"[supervisor] restart_in_s={restart_delay_s:.1f}", flush=True)

            while time.time() < sleep_until and not stop_requested:
                time.sleep(0.2)

        final_state = {
            "supervisor_dir": str(supervisor_dir),
            "started_at_utc": started_utc.isoformat(),
            "stopped_at_utc": utc_now().isoformat(),
            "symbol": str(args.symbol).upper(),
            "attempts": attempts,
            "restart_count": restart_count,
            "last_exit_code": last_exit_code,
            "last_uptime_s": last_uptime_s,
            "stopped": True,
            "stop_requested": stop_requested,
        }
        write_json(state_path, final_state)
        slog.write("[supervisor] stopped\n")
        slog.flush()


if __name__ == "__main__":
    main()
