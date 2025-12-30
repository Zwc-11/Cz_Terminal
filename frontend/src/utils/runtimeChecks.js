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
}
