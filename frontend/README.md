# Terminal Frontend

Bloomberg-style terminal shell UI built with React + Vite.

## Pages
- `/` Info dashboard
- `/backtest` Backtesting terminal

## Keybindings
- F1 HELP (Ctrl+Alt+1)
- F2 WATCH (Ctrl+Alt+2)
- F3 BTST (Ctrl+Alt+3)
- F4 STRAT (Ctrl+Alt+4)
- F5 RUNS (Ctrl+Alt+5)
- F6 OB (Ctrl+Alt+6)
- F7 TS (Ctrl+Alt+7)
- F8 EQ (Ctrl+Alt+8)
- F9 LOG (Ctrl+Alt+9)
- F10 SETTINGS (Ctrl+Alt+0)
- Ctrl+K Command Palette

## Backend Wiring
The backtest page calls:
- `POST /api/strategy/params`
- `GET /market/bars`
- `POST /runs`
- `GET /runs/{id}/metrics`
- `GET /runs/{id}/equity`
- `GET /runs/{id}/blotter`
- `GET /runs/{id}/trades`
- `GET /runs/{id}/positions`
- `GET /runs/{id}/signals`
- `POST /api/optimize/grid`
- `POST /api/optimize/grid/stream`
- `WS /ws/runs/{id}`

Set the backend URL in the Settings panel (F10).

## Execution Timing
Execution timing is configured in Settings:
- `next_open` (signals on close, execution at next bar open)
- `same_close` (signals and execution on same bar close)

## Settings
Settings persist to localStorage (backend URL, websocket URL, theme, replay mode, execution timing).

## Dev
```bash
npm install
npm run dev
```
