/* eslint-disable react-refresh/only-export-components */
import { createContext, useCallback, useContext, useMemo } from 'react'
import { useNavigate } from 'react-router-dom'
import { usePanelRouter } from './panelContext'
import { useToast } from './toastContext'

const AppActionsContext = createContext(null)

const focusStrategyEditor = () => {
  const target = document.getElementById('strategy-editor')
  if (!target) {
    return false
  }
  target.scrollIntoView({ behavior: 'smooth', block: 'start' })
  const focusable = target.querySelector('textarea, input, [contenteditable="true"]')
  if (focusable && focusable.focus) {
    focusable.focus()
    return true
  }
  return true
}

export function AppActionsProvider({ children }) {
  const navigate = useNavigate()
  const { openPanel, togglePalette } = usePanelRouter()
  const { notify } = useToast()

  const perform = useCallback(
    (actionId) => {
      switch (actionId) {
        case 'palette':
          togglePalette()
          return
        case 'help':
        case 'runs':
        case 'orderbook':
        case 'timesales':
        case 'equity':
        case 'logs':
        case 'settings':
          openPanel(actionId)
          return
        case 'watch':
          navigate('/journal')
          return
        case 'backtest':
          navigate('/backtest')
          return
        case 'strategy':
          navigate('/backtest')
          setTimeout(() => {
            const ok = focusStrategyEditor()
            if (!ok) {
              notify('Strategy editor not available yet')
            }
          }, 50)
          return
        default:
          return
      }
    },
    [navigate, notify, openPanel, togglePalette]
  )

  const value = useMemo(() => ({ perform }), [perform])

  return <AppActionsContext.Provider value={value}>{children}</AppActionsContext.Provider>
}

export function useAppActions() {
  const ctx = useContext(AppActionsContext)
  if (!ctx) {
    throw new Error('useAppActions must be used within AppActionsProvider')
  }
  return ctx
}
