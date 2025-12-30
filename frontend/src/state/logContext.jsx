import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import { LOG_STORAGE_KEY, MAX_LOG_ENTRIES } from '../utils/logging'

export const LogContext = createContext(null)

const normalizeLogData = (data) => {
  if (data === undefined) {
    return undefined
  }
  if (data instanceof Error) {
    return {
      message: data.message,
      stack: data.stack
    }
  }
  if (typeof data === 'object' && data !== null) {
    return data
  }
  return { value: data }
}

const loadStoredLogs = () => {
  if (typeof window === 'undefined') {
    return []
  }
  try {
    const raw = window.localStorage.getItem(LOG_STORAGE_KEY)
    if (!raw) {
      return []
    }
    const parsed = JSON.parse(raw)
    return Array.isArray(parsed) ? parsed : []
  } catch {
    return []
  }
}

export function LogProvider({ children }) {
  const [logs, setLogs] = useState(() => loadStoredLogs())

  const addLog = useCallback((level, message, data) => {
    const entry = {
      id: `${Date.now()}-${Math.random().toString(16).slice(2)}`,
      ts: Date.now(),
      level: typeof level === 'string' ? level : 'info',
      message: String(message || ''),
      data: normalizeLogData(data)
    }
    setLogs((prev) => {
      const next = [...prev, entry]
      if (next.length > MAX_LOG_ENTRIES) {
        return next.slice(-MAX_LOG_ENTRIES)
      }
      return next
    })
  }, [])

  const logInfo = useCallback((message, data) => addLog('info', message, data), [addLog])
  const logWarn = useCallback((message, data) => addLog('warn', message, data), [addLog])
  const logError = useCallback((message, data) => addLog('error', message, data), [addLog])
  const logDebug = useCallback((message, data) => addLog('debug', message, data), [addLog])
  const clearLogs = useCallback(() => setLogs([]), [])

  useEffect(() => {
    if (typeof window === 'undefined') {
      return
    }
    try {
      window.localStorage.setItem(LOG_STORAGE_KEY, JSON.stringify(logs))
    } catch {
      // Ignore storage failures.
    }
  }, [logs])

  useEffect(() => {
    if (typeof window === 'undefined') {
      return undefined
    }
    window.__bmxbtLog = addLog
    return () => {
      if (window.__bmxbtLog === addLog) {
        delete window.__bmxbtLog
      }
    }
  }, [addLog])

  useEffect(() => {
    if (typeof window === 'undefined') {
      return undefined
    }
    const handleError = (event) => {
      addLog('error', event?.message || 'Unhandled error', {
        filename: event?.filename,
        lineno: event?.lineno,
        colno: event?.colno
      })
    }
    const handleRejection = (event) => {
      const reason = event?.reason
      addLog('error', reason?.message || 'Unhandled promise rejection', {
        reason: typeof reason === 'string' ? reason : undefined,
        stack: reason?.stack
      })
    }
    window.addEventListener('error', handleError)
    window.addEventListener('unhandledrejection', handleRejection)
    return () => {
      window.removeEventListener('error', handleError)
      window.removeEventListener('unhandledrejection', handleRejection)
    }
  }, [addLog])

  useEffect(() => {
    if (typeof window === 'undefined') {
      return
    }
    logInfo('App started', { path: window.location.pathname })
  }, [logInfo])

  const value = useMemo(() => ({
    logs,
    addLog,
    logInfo,
    logWarn,
    logError,
    logDebug,
    clearLogs
  }), [addLog, clearLogs, logDebug, logError, logInfo, logWarn, logs])

  return <LogContext.Provider value={value}>{children}</LogContext.Provider>
}

export function useLogs() {
  const ctx = useContext(LogContext)
  if (!ctx) {
    throw new Error('useLogs must be used within LogProvider')
  }
  return ctx
}
