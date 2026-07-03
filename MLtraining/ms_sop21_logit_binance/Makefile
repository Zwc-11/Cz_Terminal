.PHONY: test paper-ws paper-rest paper-forever analyze typecheck

test:
	python -m pytest -q

paper-ws:
	python -m ms_sop21.main --symbol btcusdt --paper --transport ws --runtime_seconds 300

paper-rest:
	python -m ms_sop21.main --symbol btcusdt --paper --transport rest --runtime_seconds 300 --rest_depth_poll_ms 5000 --rest_trades_poll_ms 1000 --rest_mark_poll_ms 2000

paper-forever:
	python run_forever.py --symbol btcusdt --transport ws --notional 2500 --panel_leverage 25

analyze:
	python analyze_run.py --run_dir latest

typecheck:
	python -m py_compile ms_sop21/main.py ms_sop21/config.py
	python -m py_compile ms_sop21/strategy/decision.py ms_sop21/strategy/paper_heads.py ms_sop21/strategy/paper_weighting.py
	python -m py_compile analyze_run.py run_forever.py
