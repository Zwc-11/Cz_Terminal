/* eslint-disable react-refresh/only-export-components */
import { createContext, useCallback, useContext, useMemo, useState } from 'react'

const RunContext = createContext(null)

const initialState = {
  active: false,
  id: '---',
  progress: 0,
  eventsPerSec: 0,
  stage: 'idle'
}

export function RunProvider({ children }) {
  const [runState, setRunState] = useState(initialState)

  const updateRunState = useCallback((next) => {
    setRunState((prev) => ({ ...prev, ...next }))
  }, [])

  const resetRunState = useCallback(() => {
    setRunState(initialState)
  }, [])

  const value = useMemo(
    () => ({ runState, setRunState: updateRunState, resetRunState }),
    [runState, resetRunState, updateRunState]
  )

  return <RunContext.Provider value={value}>{children}</RunContext.Provider>
}

export function useRunContext() {
  const ctx = useContext(RunContext)
  if (!ctx) {
    throw new Error('useRunContext must be used within RunProvider')
  }
  return ctx
}
