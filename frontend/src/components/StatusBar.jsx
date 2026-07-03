import './StatusBar.css'

const formatLatency = (latencyMs) => {
  if (latencyMs === null || Number.isNaN(latencyMs)) {
    return '--'
  }
  return `${latencyMs}ms`
}

const formatPercent = (value) => {
  if (Number.isNaN(value)) {
    return '0%'
  }
  return `${Math.round(value)}%`
}

export default function StatusBar({
  backendStatus,
  backendUrl,
  symbol,
  timeframe,
  replayMode,
  runStatus,
  clock
}) {
  const ok = backendStatus.ok
  const latency = backendStatus.latencyMs
  const indicatorClass = ok
    ? latency !== null && latency > 500
      ? 'status-indicator status-indicator--warn'
      : 'status-indicator status-indicator--ok'
    : 'status-indicator status-indicator--down'

  return (
    <div className="status-bar monospace">
      <div className="status-segment status-left">
        <span className={indicatorClass} />
        <span className="status-text">
          {ok ? 'BACKEND OK' : 'DISCONNECTED'}
        </span>
        <span className="status-dim">{backendUrl || 'no backend'}</span>
        <span className="status-dim">{formatLatency(latency)}</span>
      </div>
      <div className="status-segment status-center">
        <span className="status-text">{symbol}</span>
        <span className="status-dim">{timeframe}</span>
        <span className="status-dim">{replayMode}</span>
      </div>
      <div className="status-segment status-right">
        <span className="status-dim">
          RUN {runStatus.active ? runStatus.id : '---'}
        </span>
        <span className="status-dim">
          {runStatus.active ? formatPercent(runStatus.progress) : '0%'}
        </span>
        <span className="status-dim">
          {runStatus.active ? `${Math.round(runStatus.eventsPerSec)} ev/s` : '0 ev/s'}
        </span>
        <span className="status-text">
          {clock.toLocaleTimeString()}
        </span>
      </div>
    </div>
  )
}
