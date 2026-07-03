import './PanelDrawer.css'
import { PANEL_TITLES } from '../state/panelConfig'
import HelpPanel from './HelpPanel'
import SettingsPanel from './SettingsPanel'
import OrderBook from './OrderBook'
import TradeFeed from './TradeFeed'
import MetricsGrid from './MetricsGrid'
import PerformancePanel from './PerformancePanel'
import LogsPanel from './LogsPanel'

const PlaceholderPanel = ({ title, lines }) => (
  <div className="panel-placeholder">
    <div className="panel-placeholder__title">{title}</div>
    <ul>
      {lines.map((line) => (
        <li key={line}>{line}</li>
      ))}
    </ul>
  </div>
)

export default function PanelDrawer({ activePanel, onClose, panelData = { basePrice: 0, trades: [], metrics: {} } }) {
  if (!activePanel) {
    return null
  }

  const title = PANEL_TITLES[activePanel] || 'Panel'
  let content = null

  switch (activePanel) {
    case 'help':
      content = <HelpPanel />
      break
    case 'settings':
      content = <SettingsPanel />
      break
    case 'watch':
      content = (
        <PlaceholderPanel
          title="Watchlist"
          lines={["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT"]}
        />
      )
      break
    case 'backtest':
      content = (
        <div className="panel-section">
          <PerformancePanel trades={panelData.trades} />
        </div>
      )
      break
    case 'strategy':
      content = (
        <PlaceholderPanel
          title="Strategy Editor"
          lines={["Create / edit strategies", "Save drafts", "Deploy to backtest"]}
        />
      )
      break
    case 'runs':
      content = (
        <PlaceholderPanel
          title="Run History"
          lines={["RUN-001 75%", "RUN-000 100%", "RUN-998 100%"]}
        />
      )
      break
    case 'orderbook':
      content = <OrderBook basePrice={panelData.basePrice} />
      break
    case 'timesales':
      content = <TradeFeed trades={panelData.trades} />
      break
    case 'equity':
      content = <MetricsGrid metrics={panelData.metrics} />
      break
    case 'logs':
      content = <LogsPanel />
      break
    default:
      content = null
  }

  return (
    <div className="panel-drawer" role="dialog" aria-modal="true">
      <div className="panel-drawer__backdrop" onClick={onClose} />
      <div className="panel-drawer__content monospace">
        <div className="panel-drawer__header">
          <div className="panel-drawer__title">{title}</div>
          <button type="button" onClick={onClose}>Close</button>
        </div>
        <div className="panel-drawer__body">{content}</div>
      </div>
    </div>
  )
}
