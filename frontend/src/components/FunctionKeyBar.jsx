import './FunctionKeyBar.css'
import { useLocation } from 'react-router-dom'
import { PANEL_ACTIONS } from '../state/panelConfig'
import { useAppActions } from '../state/appActions'
import { usePanelRouter } from '../state/panelContext'

export default function FunctionKeyBar() {
  const { perform } = useAppActions()
  const location = useLocation()
  const { activePanel } = usePanelRouter()

  const isActive = (actionId) => {
    if (activePanel === actionId) {
      return true
    }
    if (actionId === 'watch' && location.pathname.startsWith('/journal')) {
      return true
    }
    if (actionId === 'backtest' && location.pathname.startsWith('/backtest')) {
      return true
    }
    return false
  }

  return (
    <div className="function-key-bar monospace">
      {PANEL_ACTIONS.map((action) => (
        <button
          key={action.id}
          type="button"
          className={`function-key ${isActive(action.id) ? 'active' : ''}`}
          onClick={() => perform(action.id)}
        >
          <span className="function-key__key">{action.key}</span>
          <span className="function-key__label">{action.label}</span>
        </button>
      ))}
    </div>
  )
}
