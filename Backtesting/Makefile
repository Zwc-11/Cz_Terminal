.PHONY: paper paper-full paper-quality paper-quality-wf plot-full-graphs fmt-check smoke

paper:
	python runners/run_paper_strategies.py

paper-full:
	python runners/run_paper_strategies_full_dataset.py

paper-quality:
	E:\Cz_Terminal\.venv\Scripts\python.exe runners/run_quality_trade_full_dataset.py

paper-quality-wf:
	E:\Cz_Terminal\.venv\Scripts\python.exe runners/run_quality_trade_full_dataset.py --validation-mode walkforward --lookback-days 21 --min-train-days 10

plot-full-graphs:
	E:\Cz_Terminal\.venv\Scripts\python.exe analysis/plot_full_dataset_trade_graphs.py --summary results/latest_full_dataset_summary.json --output-dir results/plots

fmt-check:
	python -m py_compile runners/run_paper_strategies.py runners/run_paper_strategies_full_dataset.py runners/run_quality_trade_full_dataset.py
	python -m py_compile common/replay_runner.py common/replay_signal_strategy.py analysis/plot_full_dataset_trade_graphs.py

smoke:
	python -m py_compile strategies/explainable_microstructure/build_signals.py
	python -m py_compile strategies/nn_trading/build_signals.py
	python -m py_compile strategies/lasso_factor/build_signals.py
