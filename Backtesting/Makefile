.PHONY: backend-install backend-help backend-test frontend-install frontend-dev reset-data

backend-install:
	python -m pip install -e backend/py[dev]

backend-help:
	bmxbt --help

backend-test:
	python -m pytest backend/py/tests

frontend-install:
	cd ../frontend && npm install

frontend-dev:
	cd ../frontend && npm run dev

reset-data:
	bmxbt reset --yes

###
###bmxbt reset --yes
###bmxbt doctor --symbol BTCUSDT --year 2025
###bmxbt ingest --symbol BTCUSDT --year 2025 --datasets aggTrades,trades,bookDepth
###bmxbt build-bars --symbol BTCUSDT --year 2025 --base-tf 1s --tfs 1m,5m,15m,1h,4h
###bmxbt plot-bars --symbol BTCUSDT --start "2025-11-24" --end "2025-12-24" --tfs 1m,5m,15m,1h,4h

