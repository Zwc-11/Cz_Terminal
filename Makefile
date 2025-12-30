.PHONY: backend-install backend-help backend-test frontend-install frontend-dev reset-data check ingest-klines serve

backend-install:
	python -m pip install -e backend/py[dev]

backend-help:
	python -c "from bmxbt.cli import main; main()" --help

backend-test:
	python -m pytest backend/py/tests -v

frontend-install:
	cd frontend && npm install

frontend-dev:
	cd frontend && npm run dev

serve:
	python -m uvicorn bmxbt.api:app --host 127.0.0.1 --port 8000

ingest-klines:
	python -c "from bmxbt.cli import main; main()" ingest --symbol BTCUSDT --year 2025 --datasets klines

reset-data:
	python -c "from bmxbt.cli import main; main()" reset --yes

# Done gate - run all checks
check: backend-test
	@echo "Backend tests passed"
	@echo "Run 'make frontend-dev' and 'make serve' to test UI manually"
