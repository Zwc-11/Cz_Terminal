# SQL

This folder owns local-first relational schema files for Cz Terminal stateful modules.

Current files:
- `trading_memory_schema.sql`
  - core SQLite tables for raw exchange events, trade lifecycles, journal entries, reviews, and sync cursors
- `trading_memory_views.sql`
  - stable analytical views used by the trading-memory service layer

These files are applied by `backend/py/src/bmxbt/trading_memory/storage.py` during DB initialization.
