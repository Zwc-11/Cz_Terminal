/* eslint-disable react-refresh/only-export-components */
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import { setApiBaseUrl } from '../api/client'

const SettingsContext = createContext(null)

const DEFAULTS = {
  backendUrl: 'http://127.0.0.1:8000',
  wsUrl: '',
  theme: 'dark',
  symbol: 'BTCUSDT',
  timeframe: '5m',
  replayMode: 'LIVE',
  executionTiming: 'next_open'
}

const STORAGE_KEYS = {
  backendUrl: 'bmxbt.backendUrl',
  wsUrl: 'bmxbt.wsUrl',
  theme: 'bmxbt.theme',
  symbol: 'bmxbt.symbol',
  timeframe: 'bmxbt.timeframe',
  replayMode: 'bmxbt.replayMode',
  executionTiming: 'bmxbt.executionTiming'
}

function loadSetting(key, fallback) {
  if (typeof window === 'undefined') {
    return fallback
  }
  const stored = window.localStorage.getItem(key)
  if (stored === null || stored === '') {
    return fallback
  }
  return stored
}

export function SettingsProvider({ children }) {
  const [settings, setSettings] = useState(() => ({
    backendUrl: loadSetting(STORAGE_KEYS.backendUrl, DEFAULTS.backendUrl),
    wsUrl: loadSetting(STORAGE_KEYS.wsUrl, DEFAULTS.wsUrl),
    theme: loadSetting(STORAGE_KEYS.theme, DEFAULTS.theme),
    symbol: loadSetting(STORAGE_KEYS.symbol, DEFAULTS.symbol),
    timeframe: loadSetting(STORAGE_KEYS.timeframe, DEFAULTS.timeframe),
    replayMode: loadSetting(STORAGE_KEYS.replayMode, DEFAULTS.replayMode),
    executionTiming: loadSetting(STORAGE_KEYS.executionTiming, DEFAULTS.executionTiming)
  }))

  useEffect(() => {
    if (typeof window === 'undefined') {
      return
    }
    window.localStorage.setItem(STORAGE_KEYS.backendUrl, settings.backendUrl)
    window.localStorage.setItem(STORAGE_KEYS.wsUrl, settings.wsUrl)
    window.localStorage.setItem(STORAGE_KEYS.theme, settings.theme)
    window.localStorage.setItem(STORAGE_KEYS.symbol, settings.symbol)
    window.localStorage.setItem(STORAGE_KEYS.timeframe, settings.timeframe)
    window.localStorage.setItem(STORAGE_KEYS.replayMode, settings.replayMode)
    window.localStorage.setItem(STORAGE_KEYS.executionTiming, settings.executionTiming)
  }, [settings])

  useEffect(() => {
    if (typeof document === 'undefined') {
      return
    }
    document.documentElement.setAttribute('data-theme', settings.theme)
  }, [settings.theme])

  useEffect(() => {
    setApiBaseUrl(settings.backendUrl)
  }, [settings.backendUrl])

  const updateSettings = useCallback((next) => {
    setSettings((prev) => ({ ...prev, ...next }))
  }, [])

  const value = useMemo(() => ({ settings, updateSettings, storageKeys: STORAGE_KEYS }), [settings, updateSettings])

  return <SettingsContext.Provider value={value}>{children}</SettingsContext.Provider>
}

export function useSettings() {
  const ctx = useContext(SettingsContext)
  if (!ctx) {
    throw new Error('useSettings must be used within SettingsProvider')
  }
  return ctx
}
