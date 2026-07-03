import { useCallback, useEffect, useRef, useState } from 'react'
import Editor from '@monaco-editor/react'
import './StrategyEditor.css'
import { useSettings } from '../../state/settingsContext'
import { postStrategyParams } from '../../api/client'
import { useStrategyContext } from '../../state/strategyContext'
import useDebouncedValue from '../../hooks/useDebouncedValue'

const templates = {
  python: {
    'V1 Mom+MR': `# Momentum + mean reversion starter\n# Define on_bar(bars) and return signal\n# @param fast_period int default=20 sweep=10,20,30,40\n# @param slow_period int default=50 sweep=30,50,80,120\n# @param allow_short bool default=false sweep=true,false\n\nimport numpy as np\n\nstate = {\n    'pos': 0,\n}\n\n\ndef on_bar(bars):\n    closes = np.array([b['close'] for b in bars])\n    fast = max(int(fast_period), 1)\n    slow = max(int(slow_period), 2)\n    if len(closes) < max(fast, slow) + 1:\n        return None\n    mom = closes[-1] - closes[-fast]\n    mean = closes[-slow:].mean()\n    signal = 0\n    if mom > 0 and closes[-1] > mean:\n        signal = 1\n    elif mom < 0 and closes[-1] < mean:\n        signal = -1\n\n    if signal > 0 and state['pos'] <= 0:\n        state['pos'] = 1\n        return {'side': 'buy', 'qty': 1}\n\n    if signal < 0:\n        if state['pos'] > 0:\n            state['pos'] = 0\n            return {'side': 'sell', 'qty': 1}\n        if allow_short and state['pos'] >= 0:\n            state['pos'] = -1\n            return {'side': 'sell', 'qty': 1}\n\n    return None\n`,
    'Trade Pulse (event-driven)': `# Event-driven demo strategy (trades on individual ticks)\n# @param trade_every_ms int default=1000 sweep=250,500,1000\n# @param hold_ms int default=2000 sweep=500,1000,2000\n# @param qty float default=1 sweep=1,2,5\n# @param allow_short bool default=true sweep=true,false\n# @param use_microprice bool default=true sweep=true,false\n\nstate = {\n    'last_action_ts': None,\n    'entry_ts': 0,\n}\n\n\ndef on_trade(event, market, portfolio, orders):\n    ts = event.ts\n    if state['last_action_ts'] is None:\n        state['last_action_ts'] = ts\n        return\n\n    # Exit after a fixed hold time to force frequent round trips.\n    if portfolio.position.qty != 0:\n        if ts - state['entry_ts'] >= hold_ms:\n            if portfolio.position.qty > 0:\n                orders.sell_market(qty)\n            else:\n                orders.buy_market(qty)\n            state['last_action_ts'] = ts\n        return\n\n    # Enter at a fixed cadence to show event-level trading.\n    if ts - state['last_action_ts'] < trade_every_ms:\n        return\n\n    if use_microprice and market.microprice is not None and market.last_price > 0:\n        bias = 1 if market.microprice >= market.last_price else -1\n    else:\n        bias = 1 if event.side > 0 else -1\n\n    if bias < 0 and not allow_short:\n        return\n\n    if bias > 0:\n        orders.buy_market(qty)\n    else:\n        orders.sell_market(qty)\n\n    state['entry_ts'] = ts\n    state['last_action_ts'] = ts\n`,
    'SecondPulse (event entry, minute hold)': `# Event-driven entry (seconds), multi-minute hold\n# @param signal_window_ms int default=1000 sweep=250,500,1000,2000\n# @param trigger_move_bps float default=4 sweep=2,4,8\n# @param min_hold_ms int default=120000 sweep=60000,120000,300000\n# @param max_hold_ms int default=600000 sweep=300000,600000,900000\n# @param cooldown_ms int default=15000 sweep=5000,15000,30000\n# @param min_imbalance float default=0.10 sweep=0.05,0.10,0.20\n# @param qty float default=1 sweep=1,2\n# @param allow_short bool default=false sweep=true,false\n\nstate = {\n    'last_ts': None,\n    'last_price': None,\n    'entry_ts': 0,\n    'entry_side': 0,\n    'cooldown_until': 0,\n}\n\n\ndef on_trade(event, market, portfolio, orders):\n    ts = event.ts\n    price = event.price\n\n    if portfolio.position.qty != 0:\n        held_ms = ts - state['entry_ts']\n        if held_ms >= min_hold_ms or held_ms >= max_hold_ms:\n            if portfolio.position.qty > 0:\n                orders.sell_market(qty)\n            else:\n                orders.buy_market(qty)\n            state['entry_side'] = 0\n            state['cooldown_until'] = ts + cooldown_ms\n        return\n\n    if ts < state['cooldown_until']:\n        state['last_ts'] = ts\n        state['last_price'] = price\n        return\n\n    if state['last_ts'] is None or state['last_price'] is None:\n        state['last_ts'] = ts\n        state['last_price'] = price\n        return\n\n    if ts - state['last_ts'] > signal_window_ms:\n        state['last_ts'] = ts\n        state['last_price'] = price\n        return\n\n    move = (price - state['last_price']) / max(state['last_price'], 1e-9)\n    move_bps = abs(move) * 10000.0\n    if move_bps < trigger_move_bps:\n        state['last_ts'] = ts\n        state['last_price'] = price\n        return\n\n    imbalance = market.imbalance\n    if imbalance is not None and abs(imbalance) < min_imbalance:\n        state['last_ts'] = ts\n        state['last_price'] = price\n        return\n\n    side = 1 if move > 0 else -1\n    if side < 0 and not allow_short:\n        state['last_ts'] = ts\n        state['last_price'] = price\n        return\n\n    if side > 0:\n        orders.buy_market(qty)\n    else:\n        orders.sell_market(qty)\n\n    state['entry_ts'] = ts\n    state['entry_side'] = side\n    state['last_ts'] = ts\n    state['last_price'] = price\n`,
    'SecondPulse (bar, minute hold)': `# Bar-driven entry (seconds) with multi-minute holds\n# Set Decision Interval to 1s or 5s for second-level entries\n# @param lookback int default=5 sweep=3,5,8\n# @param trigger_move_bps float default=4 sweep=2,4,8\n# @param hold_bars int default=120 sweep=60,120,300\n# @param cooldown_bars int default=15 sweep=5,15,30\n# @param qty float default=1 sweep=1,2\n# @param allow_short bool default=false sweep=true,false\n\nstate = {\n    'cooldown': 0,\n    'hold': 0,\n    'pos': 0,\n}\n\n\ndef on_bar(bars):\n    if len(bars) < lookback + 1:\n        return None\n\n    if state['hold'] > 0:\n        state['hold'] -= 1\n        if state['hold'] == 0 and state['pos'] != 0:\n            exit_side = 'sell' if state['pos'] > 0 else 'buy'\n            state['pos'] = 0\n            return {'side': exit_side, 'qty': qty}\n        return None\n\n    if state['cooldown'] > 0:\n        state['cooldown'] -= 1\n        return None\n\n    latest = bars[-1]['close']\n    past = bars[-(lookback + 1)]['close']\n    move_bps = abs((latest - past) / max(past, 1e-9)) * 10000.0\n    if move_bps < trigger_move_bps:\n        return None\n\n    side = 1 if latest > past else -1\n    if side < 0 and not allow_short:\n        return None\n\n    state['pos'] = side\n    state['hold'] = hold_bars\n    state['cooldown'] = cooldown_bars\n    return {'side': 'buy' if side > 0 else 'sell', 'qty': qty}\n`,
    Empty: `# Write your strategy here\n# @param lookback int default=20 sweep=10,20,30,40\n\n\ndef on_bar(bars):\n    return None\n`
  },
  rust: {
    'V1 Mom+MR': `// Momentum + mean reversion starter\n// Implement on_bar() and return a signal\n// @param fast_period int default=20 sweep=10,20,30,40\n// @param slow_period int default=50 sweep=30,50,80,120\n\nfn on_bar(bars: &[Bar]) -> Option<Signal> {\n    None\n}\n`,
    Empty: `// Write your strategy here\n// @param lookback int default=20 sweep=10,20,30,40\n\nfn on_bar(bars: &[Bar]) -> Option<Signal> {\n    None\n}\n`
  },
  cpp: {
    'V1 Mom+MR': `// Momentum + mean reversion starter\n// Implement onBar() and return a signal\n// @param fast_period int default=20 sweep=10,20,30,40\n// @param slow_period int default=50 sweep=30,50,80,120\n\nSignal onBar(const std::vector<Bar>& bars) {\n    return Signal::None();\n}\n`,
    Empty: `// Write your strategy here\n// @param lookback int default=20 sweep=10,20,30,40\n\nSignal onBar(const std::vector<Bar>& bars) {\n    return Signal::None();\n}\n`
  }
}

const languages = [
  { id: 'python', label: 'Python', monaco: 'python' },
  { id: 'rust', label: 'Rust', monaco: 'rust' },
  { id: 'cpp', label: 'C++', monaco: 'cpp' }
]

export default function StrategyEditor({ onRun, onSave }) {
  const { settings } = useSettings()
  const { schema, status: parseStatus, error: parseError, setSchema, setStatus, warnings } = useStrategyContext()
  const [language, setLanguage] = useState('python')
  const [template, setTemplate] = useState('V1 Mom+MR')
  const [codeByLang, setCodeByLang] = useState(() => {
    return languages.reduce((acc, item) => {
      const key = `bmxbt.strategy.${item.id}`
      acc[item.id] = window.localStorage.getItem(key) || templates[item.id][template]
      return acc
    }, {})
  })
  const [saveStatus, setSaveStatus] = useState('')
  const parseAbortRef = useRef(null)

  const currentCode = codeByLang[language] || templates[language][template]
  const debouncedCode = useDebouncedValue(currentCode, 500)

  const parseStrategy = useCallback(async (code, lang, silent = false) => {
    if (!silent) {
      setStatus('parsing')
    }
    if (parseAbortRef.current) {
      parseAbortRef.current.abort()
    }
    const controller = new AbortController()
    parseAbortRef.current = controller
    try {
      const response = await postStrategyParams(
        { language: lang, code },
        { signal: controller.signal }
      )
      const payload = response
        ? { ...response.data, warnings: response.warnings }
        : null
      setSchema(payload, code, lang)
      return payload
    } catch (err) {
      if (err?.name === 'AbortError') {
        return null
      }
      const message = err?.message || 'Failed to parse strategy'
      const lowered = String(message).toLowerCase()
      const friendly = lowered.includes('not found') || lowered.includes('404')
        ? 'Strategy params endpoint not found. Restart backend and check Backend URL.'
        : message
      setStatus('error', friendly)
      return null
    } finally {
      if (parseAbortRef.current === controller) {
        parseAbortRef.current = null
      }
    }
  }, [setSchema, setStatus])

  useEffect(() => {
    if (!debouncedCode) {
      return
    }
    parseStrategy(debouncedCode, language, true)
  }, [debouncedCode, language, parseStrategy])

  const handleChange = (value) => {
    setCodeByLang((prev) => ({ ...prev, [language]: value || '' }))
  }

  const handleSave = () => {
    const code = codeByLang[language] || ''
    window.localStorage.setItem(`bmxbt.strategy.${language}`, code)
    setSaveStatus('Saved')
    if (onSave) {
      onSave({ code, language })
    }
    setTimeout(() => setSaveStatus(''), 1500)
  }

  const handleTemplate = (name) => {
    setTemplate(name)
    setCodeByLang((prev) => ({
      ...prev,
      [language]: templates[language][name]
    }))
  }

  const handleRun = async () => {
    const code = codeByLang[language] || ''
    const parsed = await parseStrategy(code, language)
    onRun({ code, language, params: parsed?.params || schema?.params || [] })
  }

  const theme = settings.theme === 'light' ? 'vs' : 'vs-dark'
  const parseLabel = parseStatus === 'error'
    ? parseError || 'Parse error'
    : (parseStatus === 'ready'
      ? (warnings?.length ? `Warnings (${warnings.length})` : 'Parsed')
      : (parseStatus === 'parsing' ? 'Parsing...' : ''))

  return (
    <div className="strategy-editor card" id="strategy-editor" data-hotkey-scope="editor">
      <div className="strategy-editor__header">
        <div className="strategy-editor__tabs">
          {languages.map((lang) => (
            <button
              key={lang.id}
              type="button"
              className={language === lang.id ? 'active' : ''}
              onClick={() => setLanguage(lang.id)}
            >
              {lang.label}
            </button>
          ))}
        </div>
        <div className="strategy-editor__templates">
          {Object.keys(templates[language]).map((name) => (
            <button
              key={name}
              type="button"
              className={template === name ? 'active' : ''}
              onClick={() => handleTemplate(name)}
            >
              {name}
            </button>
          ))}
        </div>
        <div className="strategy-editor__actions">
          <button type="button" onClick={handleSave}>Save</button>
          <button type="button" onClick={handleRun}>Run Backtest</button>
          <button type="button" className="ghost">Lint/Format</button>
          <span className="status-text">{saveStatus || ''}</span>
          <span className={`status-text ${parseStatus === 'error' ? 'status-text--error' : ''}`}>
            {parseLabel}
          </span>
        </div>
      </div>
      <div className="strategy-editor__body">
        <Editor
          height="340px"
          language={languages.find((lang) => lang.id === language)?.monaco}
          theme={theme}
          value={currentCode}
          onChange={handleChange}
          options={{
            minimap: { enabled: false },
            fontSize: 12,
            fontFamily: 'JetBrains Mono, Fira Code, monospace',
            scrollBeyondLastLine: false
          }}
        />
      </div>
    </div>
  )
}


