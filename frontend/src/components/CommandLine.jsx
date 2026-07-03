import { useState } from 'react'
import './CommandLine.css'
import { PANEL_ACTIONS } from '../state/panelConfig'
import { useAppActions } from '../state/appActions'
import { useSettings } from '../state/settingsContext'

const actionByCommand = PANEL_ACTIONS.reduce((acc, item) => {
  acc[item.command] = item.id
  return acc
}, {})

const timeframes = new Set(['1m', '5m', '15m', '1h', '4h'])

export default function CommandLine() {
  const [value, setValue] = useState('')
  const { perform } = useAppActions()
  const { updateSettings } = useSettings()

  const submit = () => {
    const raw = value.trim()
    if (!raw) {
      return
    }
    const upper = raw.toUpperCase()
    if (actionByCommand[upper]) {
      perform(actionByCommand[upper])
    } else if (timeframes.has(raw.toLowerCase())) {
      updateSettings({ timeframe: raw.toLowerCase() })
    } else {
      updateSettings({ symbol: upper })
    }
    setValue('')
  }

  return (
    <div className="command-line monospace">
      <span className="command-prompt">&gt;</span>
      <input
        type="text"
        value={value}
        onChange={(event) => setValue(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Enter') {
            submit()
          }
        }}
        placeholder="Type command..."
      />
    </div>
  )
}
