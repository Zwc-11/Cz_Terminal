import { BrowserRouter, Route, Routes } from 'react-router-dom'
import { useEffect } from 'react'
import './App.css'
import FunctionKeyBar from './components/FunctionKeyBar'
import ErrorBoundary from './components/ErrorBoundary'
import StatusBar from './components/StatusBar'
import CommandPalette from './components/CommandPalette'
import PanelDrawer from './components/PanelDrawer'
import Toast from './components/Toast'
import InfoDashboard from './pages/InfoDashboard'
import JournalWorkspace from './pages/JournalWorkspace'
import TerminalWorkspace from './pages/TerminalWorkspace'
import BacktestTerminal from './pages/BacktestTerminal'
import PolymarketResearch from './pages/PolymarketResearch'
import RunsExplorer from './pages/RunsExplorer'
import useBackendStatus from './hooks/useBackendStatus'
import useClock from './hooks/useClock'
import useKeyBindings from './hooks/useKeyBindings'
import { PanelProvider, usePanelRouter } from './state/panelContext'
import { SettingsProvider, useSettings } from './state/settingsContext'
import { AppActionsProvider } from './state/appActions'
import { RunProvider, useRunContext } from './state/runContext'
import { StrategyProvider } from './state/strategyContext'
import { ToastProvider } from './state/toastContext'
import { LogProvider } from './state/logContext'
import runUiSanityChecks from './utils/runtimeChecks'

function AppShell() {
  const { settings } = useSettings()
  const { runState } = useRunContext()
  const { activePanel, closePanel } = usePanelRouter()
  const backendStatus = useBackendStatus(settings.backendUrl)
  const clock = useClock()

  useKeyBindings()

  useEffect(() => {
    runUiSanityChecks()
  }, [])

  return (
    <div className="terminal-shell">
      <FunctionKeyBar />
      <div className="terminal-container">
        <Routes>
          <Route path="/" element={<TerminalWorkspace />} />
          <Route path="/journal" element={<JournalWorkspace />} />
          <Route path="/info" element={<InfoDashboard />} />
          <Route path="/backtest" element={<BacktestTerminal />} />
          <Route path="/runs" element={<RunsExplorer />} />
          <Route path="/research/polymarket15m" element={<PolymarketResearch />} />
        </Routes>
      </div>
      <StatusBar
        backendStatus={backendStatus}
        backendUrl={settings.backendUrl}
        symbol={settings.symbol}
        timeframe={settings.timeframe}
        replayMode={settings.replayMode}
        runStatus={runState}
        clock={clock}
      />
      <CommandPalette />
      <PanelDrawer activePanel={activePanel} onClose={closePanel} />
      <Toast />
    </div>
  )
}

function App() {
  return (
    <BrowserRouter>
      <ToastProvider>
        <SettingsProvider>
          <PanelProvider>
            <RunProvider>
              <StrategyProvider>
                <LogProvider>
                  <AppActionsProvider>
                    <ErrorBoundary>
                      <AppShell />
                    </ErrorBoundary>
                  </AppActionsProvider>
                </LogProvider>
              </StrategyProvider>
            </RunProvider>
          </PanelProvider>
        </SettingsProvider>
      </ToastProvider>
    </BrowserRouter>
  )
}

export default App
