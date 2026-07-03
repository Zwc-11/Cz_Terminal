import './RunControls.css'
import { useRunContext } from '../../state/runContext'
import { useSettings } from '../../state/settingsContext'

export default function RunControls({ value, onChange, onRun, onStop, running }) {
  const { runState } = useRunContext()
  const { updateSettings } = useSettings()

  const update = (next) => {
    onChange({ ...value, ...next })
  }

  const submit = () => {
    const symbol = value.symbol.toUpperCase()
    updateSettings({ symbol, timeframe: value.tf })
    onRun({ ...value, symbol })
  }

  return (
    <div className="run-controls card monospace">
      <div className="run-controls__row">
        <label>
          Symbol
          <input
            value={value.symbol}
            onChange={(event) => update({ symbol: event.target.value })}
          />
        </label>
        <label>
          Start
          <input
            type="date"
            value={value.start}
            onChange={(event) => update({ start: event.target.value })}
          />
        </label>
        <label>
          End
          <input
            type="date"
            value={value.end}
            onChange={(event) => update({ end: event.target.value })}
          />
        </label>
        <label>
          Timeframe
          <select value={value.tf} onChange={(event) => update({ tf: event.target.value })}>
            <option value="1m">1m</option>
            <option value="5m">5m</option>
            <option value="15m">15m</option>
            <option value="1h">1h</option>
            <option value="4h">4h</option>
          </select>
        </label>
        <label>
          Decision Interval
          <select
            value={value.decisionInterval || value.tf}
            onChange={(event) => update({ decisionInterval: event.target.value })}
          >
            <option value="1s">1s</option>
            <option value="5s">5s</option>
            <option value="15s">15s</option>
            <option value="1m">1m</option>
            <option value="5m">5m</option>
            <option value="15m">15m</option>
            <option value="1h">1h</option>
            <option value="4h">4h</option>
          </select>
        </label>
      </div>
      <div className="run-controls__row">
        <label>
          Fees (bps)
          <input
            type="number"
            value={value.feesBps}
            onChange={(event) => update({ feesBps: event.target.value })}
          />
        </label>
        <label>
          Slippage
          <select
            value={value.slippageModel}
            onChange={(event) => update({ slippageModel: event.target.value })}
          >
            <option value="none">Top (no slippage)</option>
            <option value="mid">Mid</option>
            <option value="top">Top</option>
            <option value="depth">Depth</option>
            <option value="bps">BPS</option>
          </select>
        </label>
        {value.slippageModel === 'bps' && (
          <label>
            Slippage BPS
            <input
              type="number"
              value={value.slippageBps}
              onChange={(event) => update({ slippageBps: event.target.value })}
            />
          </label>
        )}
        <label>
          Engine
          <select
            value={value.engineMode}
            onChange={(event) => update({ engineMode: event.target.value })}
          >
            <option value="full">Full</option>
            <option value="fast">Fast</option>
          </select>
        </label>
        <label>
          Max Leverage
          <input
            type="number"
            value={value.maxLeverage}
            onChange={(event) => update({ maxLeverage: event.target.value })}
          />
        </label>
        <label>
          Position Mode
          <select
            value={value.positionMode}
            onChange={(event) => update({ positionMode: event.target.value })}
          >
            <option value="net">Long/Short</option>
            <option value="hedge">Hedge</option>
          </select>
        </label>
      </div>
      <div className="run-controls__row run-controls__row--actions">
        <div className="run-controls__actions">
          <button type="button" onClick={submit} disabled={running}>
            Run Backtest
          </button>
          <button type="button" onClick={onStop} disabled={!running} className="ghost">
            Stop
          </button>
        </div>
        <div className="run-controls__status">
          <span>Run: {runState.id} {runState.stage ? `(${runState.stage})` : ''}</span>
          <span>{runState.progress}%</span>
          <span>{runState.eventsPerSec} ev/s</span>
        </div>
      </div>
    </div>
  )
}

