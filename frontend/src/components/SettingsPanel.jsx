import { useEffect, useState } from 'react'
import './SettingsPanel.css'
import { useSettings } from '../state/settingsContext'

export default function SettingsPanel() {
  const { settings, updateSettings, storageKeys } = useSettings()
  const [form, setForm] = useState(settings)
  const [status, setStatus] = useState('')

  useEffect(() => {
    setForm(settings)
  }, [settings])

  const handleSave = () => {
    updateSettings({
      backendUrl: form.backendUrl.trim(),
      wsUrl: form.wsUrl.trim(),
      theme: form.theme,
      replayMode: form.replayMode,
      executionTiming: form.executionTiming
    })

    const stored = window.localStorage.getItem(storageKeys.backendUrl)
    if (stored && stored === form.backendUrl.trim()) {
      setStatus('Saved')
    } else {
      setStatus('Save failed')
    }
    setTimeout(() => setStatus(''), 1500)
  }

  return (
    <div className="settings-panel">
      <div className="settings-note">
        Deepcoin API credentials belong on the backend only. This panel should point the UI at your local backend, not store exchange secrets in the browser.
      </div>
      <label className="settings-field">
        <span>Backend URL</span>
        <input
          type="text"
          value={form.backendUrl}
          onChange={(event) => setForm({ ...form, backendUrl: event.target.value })}
        />
      </label>
      <label className="settings-field">
        <span>Legacy WebSocket URL</span>
        <input
          type="text"
          value={form.wsUrl}
          onChange={(event) => setForm({ ...form, wsUrl: event.target.value })}
          placeholder="Optional legacy stream for the Info screen"
        />
      </label>
      <label className="settings-field">
        <span>Theme</span>
        <select
          value={form.theme}
          onChange={(event) => setForm({ ...form, theme: event.target.value })}
        >
          <option value="dark">Dark</option>
          <option value="light">Light</option>
        </select>
      </label>
      <label className="settings-field">
        <span>Replay Mode</span>
        <select
          value={form.replayMode}
          onChange={(event) => setForm({ ...form, replayMode: event.target.value })}
        >
          <option value="LIVE">LIVE</option>
          <option value="REPLAY">REPLAY</option>
        </select>
      </label>
      <label className="settings-field">
        <span>Execution Timing</span>
        <select
          value={form.executionTiming}
          onChange={(event) => setForm({ ...form, executionTiming: event.target.value })}
        >
          <option value="next_open">Next open</option>
          <option value="same_close">Same close</option>
        </select>
      </label>
      <div className="settings-actions">
        <button type="button" onClick={handleSave}>Save</button>
        <span className="settings-status">{status}</span>
      </div>
    </div>
  )
}
