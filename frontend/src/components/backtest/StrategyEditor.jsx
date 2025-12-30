import { useCallback, useEffect, useRef, useState } from 'react'
import Editor from '@monaco-editor/react'
import './StrategyEditor.css'
import { useSettings } from '../../state/settingsContext'
import { postStrategyParams } from '../../api/client'
import { useStrategyContext } from '../../state/strategyContext'
import useDebouncedValue from '../../hooks/useDebouncedValue'

const templates = {
  python: {
    'V1 Mom+MR': `# Momentum + mean reversion starter\n# Define on_bar(bars) and return signal\n# @param fast_period int default=20 sweep=10,20,30,40\n# @param slow_period int default=50 sweep=30,50,80,120\n# @param use_ema bool default=false sweep=true,false\n# @param allow_short bool default=false sweep=true,false\n\nimport numpy as np\n\n\ndef on_bar(bars):\n    closes = np.array([b['close'] for b in bars])\n    if len(closes) < 20:\n        return None\n    mom = closes[-1] - closes[-5]\n    mean = closes[-20:].mean()\n    if mom > 0 and closes[-1] > mean:\n        return {'side': 'buy', 'qty': 1}\n    if mom < 0 and closes[-1] < mean:\n        return {'side': 'sell', 'qty': 1}\n    return None\n`,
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


