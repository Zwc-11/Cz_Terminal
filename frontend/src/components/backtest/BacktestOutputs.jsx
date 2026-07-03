import { useMemo, useState } from 'react'
import VirtualizedBlotterTable from './VirtualizedBlotterTable'
import { formatLogEntry } from '../../utils/logging'
import './BacktestOutputs.css'

const renderValue = (value) => {
  if (value === null || value === undefined) {
    return '--'
  }
  if (typeof value === 'number') {
    return Number.isNaN(value) ? '--' : value.toFixed(2)
  }
  return String(value)
}

const PERCENT_KEYS = new Set([
  'total_return',
  'max_drawdown',
  'win_rate',
  'cagr',
  'exposure_time'
])

const renderMetricValue = (key, value) => {
  if (value === null || value === undefined) {
    return '--'
  }
  if (typeof value === 'number') {
    if (Number.isNaN(value)) return '--'
    if (PERCENT_KEYS.has(key)) {
      return `${(value * 100).toFixed(2)}%`
    }
    return value.toFixed(2)
  }
  return String(value)
}

const normalizeTs = (value) => {
  if (value === null || value === undefined) {
    return null
  }
  const ts = Number(value)
  if (Number.isNaN(ts)) {
    return null
  }
  return ts < 1e12 ? ts * 1000 : ts
}

const formatTime = (value) => {
  const ts = normalizeTs(value)
  if (!ts) {
    return '--'
  }
  const date = new Date(ts)
  const base = date.toLocaleString(undefined, {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false
  })
  const ms = Math.floor(ts % 1000)
  return ms > 0 ? `${base}.${String(ms).padStart(3, '0')}` : base
}

const parseDateBound = (value, isEnd = false) => {
  if (!value) {
    return null
  }
  const ts = new Date(value).getTime()
  if (Number.isNaN(ts)) {
    return null
  }
  return isEnd ? ts + 86400000 - 1 : ts
}

export default function BacktestOutputs({ blotter, metrics, logs }) {
  const [searchTerm, setSearchTerm] = useState('')
  const [sideFilter, setSideFilter] = useState('all')
  const [startDate, setStartDate] = useState('')
  const [endDate, setEndDate] = useState('')
  const [minPnl, setMinPnl] = useState('')

  const filteredBlotter = useMemo(() => {
    const rows = blotter || []
    const term = searchTerm.trim().toLowerCase()
    const startMs = parseDateBound(startDate)
    const endMs = parseDateBound(endDate, true)
    const minPnlValue = minPnl !== '' ? Number(minPnl) : null

    return rows.reduce((acc, row) => {
      const sideValue = String(row.side || '').toUpperCase()
      const entryPrice = row.entry_price ?? row.entry ?? (sideValue === 'BUY' ? row.price : undefined)
      const exitPrice = row.exit_price ?? row.exit ?? (sideValue === 'SELL' ? row.price : undefined)
      const normalizedRow = {
        ...row,
        entry_price: entryPrice,
        exit_price: exitPrice,
        side: sideValue || row.side
      }

      if (sideFilter !== 'all') {
        if (sideValue !== sideFilter) {
          return acc
        }
      }
      const ts = normalizeTs(normalizedRow.time || normalizedRow.ts)
      if (startMs && ts !== null && ts < startMs) {
        return acc
      }
      if (endMs && ts !== null && ts > endMs) {
        return acc
      }
      if (minPnlValue !== null && !Number.isNaN(minPnlValue)) {
        const pnl = Number(normalizedRow.pnl)
        if (!Number.isNaN(pnl) && pnl < minPnlValue) {
          return acc
        }
      }
      if (term) {
        const haystack = [
          normalizedRow.side,
          normalizedRow.qty,
          normalizedRow.price,
          normalizedRow.entry_price,
          normalizedRow.exit_price,
          normalizedRow.fee,
          normalizedRow.pnl,
          normalizedRow.position
        ].map((val) => String(val ?? '')).join(' ').toLowerCase()
        if (!haystack.includes(term)) {
          return acc
        }
      }
      acc.push(normalizedRow)
      return acc
    }, [])
  }, [blotter, endDate, minPnl, searchTerm, sideFilter, startDate])

  const useVirtual = filteredBlotter.length > 500

  return (
    <div className="backtest-outputs">
      <div className="backtest-output card">
        <div className="backtest-output__title">
          BLOTTER
          {filteredBlotter.length > 0 && (
            <span className="backtest-output__count">{filteredBlotter.length.toLocaleString()} trades</span>
          )}
        </div>
        <div className="backtest-output__filters">
          <input
            type="text"
            placeholder="Search"
            value={searchTerm}
            onChange={(event) => setSearchTerm(event.target.value)}
          />
          <select value={sideFilter} onChange={(event) => setSideFilter(event.target.value)}>
            <option value="all">All</option>
            <option value="BUY">Buy</option>
            <option value="SELL">Sell</option>
          </select>
          <input
            type="date"
            value={startDate}
            onChange={(event) => setStartDate(event.target.value)}
          />
          <input
            type="date"
            value={endDate}
            onChange={(event) => setEndDate(event.target.value)}
          />
          <input
            type="number"
            step="0.01"
            placeholder="Min PnL"
            value={minPnl}
            onChange={(event) => setMinPnl(event.target.value)}
          />
        </div>
        <div className="backtest-output__table-wrapper">
          {useVirtual ? (
            <VirtualizedBlotterTable
              rows={filteredBlotter}
              formatTime={formatTime}
              renderValue={renderValue}
              height={240}
            />
          ) : (
            <table className="backtest-output__table">
              <thead>
                <tr>
                  <th>Time</th>
                  <th>Side</th>
                  <th>Qty</th>
                  <th>Entry</th>
                  <th>Exit</th>
                  <th>Fees</th>
                  <th>PnL</th>
                  <th>Pos</th>
                </tr>
              </thead>
              <tbody>
                {filteredBlotter.map((row, idx) => (
                  <tr key={idx}>
                    <td>{formatTime(row.time || row.ts)}</td>
                    <td className={row.side === 'BUY' ? 'side-buy' : row.side === 'SELL' ? 'side-sell' : ''}>
                      {row.side || '--'}
                    </td>
                    <td>{renderValue(row.qty)}</td>
                    <td>{renderValue(row.entry_price)}</td>
                    <td>{renderValue(row.exit_price)}</td>
                    <td>{renderValue(row.fee)}</td>
                    <td className={row.pnl > 0 ? 'pnl-pos' : row.pnl < 0 ? 'pnl-neg' : ''}>
                      {renderValue(row.pnl)}
                    </td>
                    <td>{renderValue(row.position)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>

      <div className="backtest-output card">
        <div className="backtest-output__title">Metrics</div>
        <div className="backtest-output__metrics">
          {metrics && Object.keys(metrics).length > 0 ? (
            Object.entries(metrics).map(([key, value]) => (
              <div key={key} className="metric-row">
                <span>{key}</span>
                <span>{renderMetricValue(key, value)}</span>
              </div>
            ))
          ) : (
            <div className="metric-empty">No metrics yet.</div>
          )}
        </div>
      </div>

      <div className="backtest-output card">
        <div className="backtest-output__title">Logs</div>
        <div className="backtest-output__logs">
          {(logs || []).slice(-12).map((entry, idx) => (
            <div key={entry?.id || idx}>{formatLogEntry(entry)}</div>
          ))}
        </div>
      </div>
    </div>
  )
}


