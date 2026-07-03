import { buildHotkeyHandler } from '../hooks/useKeyBindings'

export default function runUiSanityChecks() {
  if (typeof window === 'undefined') {
    return
  }
  if (window.__bmxbtUiCheckRan) {
    return
  }
  window.__bmxbtUiCheckRan = true

  let called = null
  const perform = (actionId) => {
    called = actionId
  }

  const handler = buildHotkeyHandler(perform)

  const f3Event = {
    key: 'F3',
    ctrlKey: false,
    altKey: false,
    cancelable: true,
    preventDefault: () => {},
    target: document.body
  }
  handler(f3Event)
  if (called !== 'backtest') {
    console.warn('[bmxbt] Sanity check failed: F3 did not map to backtest')
  }

  called = null
  const editor = document.createElement('div')
  editor.className = 'monaco-editor'
  const editorEvent = {
    key: 'F3',
    ctrlKey: false,
    altKey: false,
    cancelable: true,
    preventDefault: () => {},
    target: editor
  }
  handler(editorEvent)
  if (called) {
    console.warn('[bmxbt] Sanity check failed: Hotkeys should not fire in Monaco without Ctrl+Alt')
  }

  const rootStyles = window.getComputedStyle(document.documentElement)
  const requiredTokens = ['--top-bar-height', '--bottom-bar-height', '--bg-card', '--border-color']
  const missingTokens = requiredTokens.filter((token) => !rootStyles.getPropertyValue(token).trim())
  if (missingTokens.length > 0) {
    console.warn(`[bmxbt] Sanity check failed: missing CSS tokens ${missingTokens.join(', ')}`)
  }

  window.requestAnimationFrame(() => {
    const topBar = document.querySelector('.function-key-bar')
    const container = document.querySelector('.terminal-container')
    if (!topBar || !container) {
      return
    }
    const topBarRect = topBar.getBoundingClientRect()
    const containerRect = container.getBoundingClientRect()
    const containerPaddingTop = parseFloat(window.getComputedStyle(container).paddingTop || '0')
    const contentStartTop = containerRect.top + containerPaddingTop
    if (contentStartTop < topBarRect.bottom - 1) {
      console.warn('[bmxbt] Sanity check failed: shell content overlaps the top function bar')
    }
  })
}
