import { useMemo, useState } from 'react'
import { useLogs } from '../state/logContext'
import { formatLogEntry } from '../utils/logging'
import './LogsPanel.css'

export default function LogsPanel() {
  const { logs, clearLogs } = useLogs()
  const [level, setLevel] = useState('all')
  const [query, setQuery] = useState('')

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase()
    return (logs || []).filter((entry) => {
      if (!entry) {
        return false
      }
      if (level !== 'all' && entry.level !== level) {
        return false
      }
      if (!needle) {
        return true
      }
      const line = formatLogEntry(entry).toLowerCase()
      return line.includes(needle)
    })
  }, [level, logs, query])

  return (
    <div className="logs-panel">
      <div className="logs-panel__controls">
        <select value={level} onChange={(event) => setLevel(event.target.value)}>
          <option value="all">All</option>
          <option value="debug">Debug</option>
          <option value="info">Info</option>
          <option value="warn">Warn</option>
          <option value="error">Error</option>
        </select>
        <input
          type="text"
          placeholder="Filter"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
        />
        <button type="button" onClick={clearLogs}>Clear</button>
      </div>
      <div className="logs-panel__list">
        {filtered.length > 0 ? (
          filtered.slice(-500).map((entry, idx) => (
            <div
              key={entry?.id || `${idx}-${entry?.message || 'log'}`}
              className={`logs-panel__line logs-panel__line--${entry?.level || 'info'}`}
            >
              {formatLogEntry(entry)}
            </div>
          ))
        ) : (
          <div className="logs-panel__empty">No logs yet.</div>
        )}
      </div>
    </div>
  )
}
