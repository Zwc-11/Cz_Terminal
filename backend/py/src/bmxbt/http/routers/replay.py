from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from queue import Queue
from typing import Any, Dict, Iterable, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from bmxbt.config import load_settings

from ..contracts import (
    ApiResponse,
    BlotterRow,
    EquityPoint,
    HealthStatus,
    PositionRow,
    ReplayAbortRequest,
    ReplayResultsData,
    ReplayRunData,
    ReplayRunRequest,
    ReplaySweepRequest,
    TradeRow,
)
from ..replay_sweep import replay_sweep_impl
from ..replay_workers import bar_replay_worker, cpp_worker, replay_worker
from ..runtime import (
    API_VERSION,
    REPLAY_RUNS,
    atomic_write_json,
    load_result_from_dir,
    logger,
    should_use_cpp,
    strategy_needs_event_callbacks,
)


router = APIRouter()


@router.post("/replay/run", response_model=ApiResponse[ReplayRunData])
def replay_run(request: ReplayRunRequest) -> ApiResponse[ReplayRunData]:
    if request.language and request.language != "python":
        raise HTTPException(status_code=400, detail="Replay engine only supports python strategies")
    run_id = f"REPLAY-{os.urandom(4).hex().upper()}"
    settings = load_settings()
    run_dir = settings.data_root / "runs" / run_id
    REPLAY_RUNS[run_id] = {
        "status": "running",
        "queue": Queue(maxsize=2000),
        "engine": None,
        "result": None,
        "run_dir": run_dir,
        "progress_path": run_dir / "progress.json",
    }
    repo_root = Path(__file__).resolve().parents[4]
    use_cpp = should_use_cpp(repo_root)
    strategy_needs_events = False
    if request.strategy_source and request.language == "python":
        strategy_needs_events = strategy_needs_event_callbacks(request.strategy_source)
        if strategy_needs_events:
            use_cpp = False
            logger.info("replay_force_python_event_callbacks run_id=%s", run_id)

    mode = (request.mode or "replay").lower()
    if mode in {"bar", "auto"} and request.strategy_source:
        if mode == "bar" or (mode == "auto" and not strategy_needs_events):
            use_cpp = False
            thread = threading.Thread(target=bar_replay_worker, args=(run_id, request), daemon=True)
            REPLAY_RUNS[run_id]["thread"] = thread
            thread.start()
            return ApiResponse(data=ReplayRunData(run_id=run_id))

    if use_cpp:
        thread = threading.Thread(target=cpp_worker, args=(run_id, request), daemon=True)
        REPLAY_RUNS[run_id]["thread"] = thread
        thread.start()
    else:
        use_subprocess = os.getenv("BMXBT_REPLAY_SUBPROCESS", "").lower() in {"1", "true", "yes"}
        if use_subprocess:
            run_dir.mkdir(parents=True, exist_ok=True)
            request_payload = request.model_dump()
            request_payload["run_id"] = run_id
            request_path = run_dir / "request.json"
            atomic_write_json(request_path, request_payload)
            env = os.environ.copy()
            env["PYTHONPATH"] = os.pathsep.join(
                [str(repo_root / "backend" / "py" / "src"), env.get("PYTHONPATH", "")]
            ).strip(os.pathsep)
            log_path = run_dir / "engine.log"
            log_handle = log_path.open("a", encoding="utf-8")
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "bmxbt.engine.replay.cli",
                    "--config",
                    str(request_path),
                    "--run-id",
                    run_id,
                ],
                cwd=repo_root,
                env=env,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
            )
            REPLAY_RUNS[run_id]["process"] = proc
            REPLAY_RUNS[run_id]["log_path"] = log_path

            def watch_process() -> None:
                proc.wait()
                run_state = REPLAY_RUNS.get(run_id)
                if not run_state:
                    return
                if proc.returncode == 0:
                    run_state["status"] = "completed"
                else:
                    run_state["status"] = "error"
                    run_state["error"] = f"replay subprocess exit={proc.returncode}"
                result_path = run_dir / "result.json"
                if result_path.exists():
                    try:
                        run_state["result"] = json.loads(result_path.read_text(encoding="utf-8"))
                    except Exception:
                        pass

            watcher = threading.Thread(target=watch_process, daemon=True)
            REPLAY_RUNS[run_id]["thread"] = watcher
            watcher.start()
        else:
            thread = threading.Thread(target=replay_worker, args=(run_id, request), daemon=True)
            REPLAY_RUNS[run_id]["thread"] = thread
            thread.start()

    return ApiResponse(data=ReplayRunData(run_id=run_id))


@router.post("/replay/abort", response_model=ApiResponse[HealthStatus])
def replay_abort(request: ReplayAbortRequest) -> ApiResponse[HealthStatus]:
    run_state = REPLAY_RUNS.get(request.run_id)
    if not run_state:
        raise HTTPException(status_code=404, detail="Run not found")
    engine = run_state.get("engine")
    if engine:
        engine.cancel()
    proc = run_state.get("process")
    if proc and proc.poll() is None:
        try:
            proc.terminate()
        except Exception:
            pass
    run_state["status"] = "aborted"
    progress_path = run_state.get("progress_path")
    if progress_path:
        atomic_write_json(
            Path(progress_path),
            {
                "run_id": request.run_id,
                "stage": "aborted",
                "processed_events": run_state.get("events_processed", 0),
                "total_events_est": run_state.get("total_events_est", 0),
                "pct": 0.0,
                "ev_per_s": 0.0,
                "ts": int(time.time() * 1000),
            },
        )
    return ApiResponse(data=HealthStatus(status="aborted"))


@router.get("/replay/stream")
def replay_stream(run_id: str) -> StreamingResponse:
    run_state = REPLAY_RUNS.get(run_id)
    if not run_state:
        raise HTTPException(status_code=404, detail="Run not found")
    progress_path = run_state.get("progress_path")

    def event_stream() -> Iterable[str]:
        sent_terminal = False
        last_progress: Optional[Dict[str, Any]] = None
        while True:
            if progress_path and Path(progress_path).exists():
                try:
                    payload = json.loads(Path(progress_path).read_text(encoding="utf-8"))
                except Exception:
                    payload = None
                if payload and payload != last_progress:
                    last_progress = payload
                    yield f"event: progress\ndata: {json.dumps(payload)}\n\n"

            status = run_state.get("status")
            if status in {"completed", "aborted", "error"} and not sent_terminal:
                payload = {"run_id": run_id}
                if status == "completed":
                    result = run_state.get("result")
                    payload.update(
                        {
                            "type": "complete",
                            "metrics": getattr(result, "metrics", {}),
                            "events_processed": getattr(result, "events_processed", 0),
                            "result_url": f"/replay/results?run_id={run_id}",
                        }
                    )
                elif status == "aborted":
                    payload["type"] = "aborted"
                else:
                    payload.update({"type": "error", "message": run_state.get("error", "Replay failed")})
                yield f"event: {payload['type']}\ndata: {json.dumps(payload)}\n\n"
                sent_terminal = True
                break

            time.sleep(0.2)

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.get("/replay/results", response_model=ApiResponse[ReplayResultsData], response_model_exclude_none=True)
def replay_results(run_id: str) -> ApiResponse[ReplayResultsData]:
    run_state = REPLAY_RUNS.get(run_id)
    result = run_state.get("result") if run_state else None
    if result is None and run_state:
        result_path = run_state.get("run_dir")
        if result_path:
            result = load_result_from_dir(Path(result_path), timeout_s=5.0)
    if result is None and run_state is None:
        settings = load_settings()
        result = load_result_from_dir(settings.data_root / "runs" / run_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Replay results not found")

    metrics = result.metrics if hasattr(result, "metrics") else result.get("metrics", {})
    equity = result.equity if hasattr(result, "equity") else result.get("equity", [])
    blotter = result.blotter if hasattr(result, "blotter") else result.get("blotter", [])
    trades = result.trades if hasattr(result, "trades") else result.get("trades", [])
    positions = result.positions if hasattr(result, "positions") else result.get("positions", [])
    risk_events = result.risk_events if hasattr(result, "risk_events") else result.get("risk_events", [])

    payload = ReplayResultsData(
        metrics=metrics,
        equity=[EquityPoint(**row) for row in equity],
        blotter=[BlotterRow(**row) for row in blotter],
        trades=[TradeRow(**row) for row in trades],
        positions=[PositionRow(**row) for row in positions],
        risk_events=risk_events,
    )
    return ApiResponse(data=payload)


@router.api_route("/sweep/run", methods=["POST", "GET"])
async def replay_sweep(request: Request) -> StreamingResponse:
    data: Optional[Dict[str, Any]] = None
    if request.method == "POST":
        try:
            data = await request.json()
        except Exception:
            data = None
    if data is None:
        raw = request.query_params.get("request")
        if raw:
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                raise HTTPException(status_code=400, detail="Invalid replay sweep payload")
    if data is None:
        raise HTTPException(status_code=400, detail="Replay sweep request missing")
    try:
        parsed = ReplaySweepRequest.model_validate(data)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return replay_sweep_impl(parsed)
