/* eslint-disable react-refresh/only-export-components */
import { createContext, useCallback, useContext, useMemo, useState } from 'react'

const PanelContext = createContext(null)

export function PanelProvider({ children }) {
  const [activePanel, setActivePanel] = useState(null)
  const [paletteOpen, setPaletteOpen] = useState(false)

  const openPanel = useCallback((panelId) => {
    setActivePanel(panelId)
    setPaletteOpen(false)
  }, [])

  const closePanel = useCallback(() => {
    setActivePanel(null)
  }, [])

  const togglePalette = useCallback(() => {
    setPaletteOpen((prev) => !prev)
  }, [])

  const value = useMemo(
    () => ({
      activePanel,
      openPanel,
      closePanel,
      paletteOpen,
      setPaletteOpen,
      togglePalette
    }),
    [activePanel, closePanel, openPanel, paletteOpen, togglePalette]
  )

  return <PanelContext.Provider value={value}>{children}</PanelContext.Provider>
}

export function usePanelRouter() {
  const ctx = useContext(PanelContext)
  if (!ctx) {
    throw new Error('usePanelRouter must be used within PanelProvider')
  }
  return ctx
}
