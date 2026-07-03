/* eslint-disable react-refresh/only-export-components */
import { createContext, useCallback, useContext, useMemo, useState } from 'react'

const StrategyContext = createContext(null)

const initialState = {
  schema: null,
  source: '',
  language: 'python',
  status: 'idle',
  error: '',
  warnings: []
}

export function StrategyProvider({ children }) {
  const [state, setState] = useState(initialState)

  const setSchema = useCallback((schema, source, language) => {
    setState((prev) => ({
      ...prev,
      schema,
      source: source ?? prev.source,
      language: language ?? prev.language,
      status: 'ready',
      error: '',
      warnings: schema?.warnings || []
    }))
  }, [])

  const setStatus = useCallback((status, error = '') => {
    setState((prev) => ({
      ...prev,
      status,
      error
    }))
  }, [])

  const value = useMemo(
    () => ({
      schema: state.schema,
      source: state.source,
      language: state.language,
      status: state.status,
      error: state.error,
      warnings: state.warnings,
      setSchema,
      setStatus
    }),
    [state, setSchema, setStatus]
  )

  return <StrategyContext.Provider value={value}>{children}</StrategyContext.Provider>
}

export function useStrategyContext() {
  const ctx = useContext(StrategyContext)
  if (!ctx) {
    throw new Error('useStrategyContext must be used within StrategyProvider')
  }
  return ctx
}

