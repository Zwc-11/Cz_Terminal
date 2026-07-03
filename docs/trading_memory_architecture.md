# Trading Memory Architecture

## Goal
Build Cz Terminal into an execution-linked trading memory system, not just a backtest dashboard.

The system should preserve:
- immutable exchange facts
- reconstructed trade lifecycles
- editable human journal context
- evidence-based review outputs

## Core Layers
1. Capture Layer
   - REST backfill for historical reliability
   - private WebSocket/event stream for live updates
   - raw storage of exchange order, fill, position, and fee events

2. Reconstruction Layer
   - normalize exchange-specific payloads into stable internal events
   - rebuild a trade lifecycle from many partial exchange events
   - reconcile live updates against periodic backfill

3. Reflection Layer
   - attach setup tags, thesis, invalidation, confidence, emotion, and mistake tags
   - store notes separately from immutable execution facts

4. Intelligence Layer
   - compute setup expectancy, streak behavior, rule-follow metrics, and behavior drift
   - attach review snapshots without mutating the original trade facts

## Runtime Ownership
- `engine_cpp/`
  - event normalization
  - trade builder
  - rules engine
  - live terminal hot path
- `backend/py/src/bmxbt/trading_memory/`
  - SQLite state management
  - service layer and API integration
  - summary queries and review persistence
- `MLtraining/` or future analytics workers
  - feature engineering
  - model training and batch review generation

## Data Separation
### Immutable Facts
- raw exchange event
- fill / fee / position delta
- exchange timestamps and identifiers
- symbol, side, size, price, leverage

### Derived Facts
- realized PnL
- average entry and exit
- holding time
- scale-in and scale-out counts
- lifecycle status

### Editable Interpretations
- setup tag
- thesis
- confidence
- emotion
- followed-plan flag
- mistake tags
- freeform notes

## Storage Model
- SQLite is the system-of-record for local-first state
- analytical views sit in `sql/`
- future DuckDB queries can read from SQLite exports or mirrored tables

## Initial V1 Scope
- local DB bootstrap
- reconstructed trade lifecycle API
- journal metadata API
- summary analytics for setup and mistake tags
- C++ library boundaries for live capture and rule enforcement
