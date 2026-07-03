import { useEffect, useMemo, useRef, useState } from 'react'
import './CommandPalette.css'
import { PANEL_ACTIONS } from '../state/panelConfig'
import { usePanelRouter } from '../state/panelContext'
import { useAppActions } from '../state/appActions'

export default function CommandPalette() {
  const { paletteOpen, setPaletteOpen } = usePanelRouter()
  const { perform } = useAppActions()
  const [query, setQuery] = useState('')
  const inputRef = useRef(null)

  useEffect(() => {
    if (paletteOpen && inputRef.current) {
      inputRef.current.focus()
      inputRef.current.select()
    }
  }, [paletteOpen])

  const filtered = useMemo(() => {
    const term = query.trim().toLowerCase()
    if (!term) {
      return PANEL_ACTIONS
    }
    return PANEL_ACTIONS.filter((item) => {
      const haystack = [item.command, item.label, item.description, ...(item.keywords || [])]
        .join(' ')
        .toLowerCase()
      return haystack.includes(term)
    })
  }, [query])

  if (!paletteOpen) {
    return null
  }

  const handleSelect = (panelId) => {
    perform(panelId)
    setQuery('')
    setPaletteOpen(false)
  }

  return (
    <div className="command-palette monospace" role="dialog" aria-modal="true">
      <div className="palette-panel">
        <div className="palette-header">
          Command Palette
          <button
            type="button"
            className="palette-close"
            onClick={() => { setQuery(''); setPaletteOpen(false) }}
          >
            Esc
          </button>
        </div>
        <input
          ref={inputRef}
          className="palette-input"
          placeholder="Type a command or panel..."
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Escape') {
              setQuery('')
              setPaletteOpen(false)
            }
            if (event.key === 'Enter' && filtered.length > 0) {
              handleSelect(filtered[0].id)
            }
          }}
        />
        <div className="palette-list">
          {filtered.map((item) => (
            <button
              key={item.id}
              type="button"
              className="palette-item"
              onClick={() => handleSelect(item.id)}
            >
              <span className="palette-command">{item.command}</span>
              <span className="palette-description">{item.description}</span>
              <span className="palette-shortcut">{item.key}</span>
            </button>
          ))}
        </div>
      </div>
    </div>
  )
}
