import { useEffect } from 'react'
import { CTRL_ALT_MAP, FUNCTION_KEY_MAP } from '../state/panelConfig'
import { useAppActions } from '../state/appActions'
import { useToast } from '../state/toastContext'

const isTypingTarget = (target) => {
  if (!target) {
    return false
  }
  const tag = target.tagName
  if (tag === 'INPUT' || tag === 'TEXTAREA' || target.isContentEditable) {
    return true
  }
  return Boolean(
    (target.closest && target.closest('.monaco-editor')) ||
    (target.closest && target.closest('[data-hotkey-scope="editor"]'))
  )
}

export const buildHotkeyHandler = (perform, notify = null) => (event) => {
  const key = event.key
  const lowerKey = key.toLowerCase()
  const typing = isTypingTarget(event.target)
  const allowWithCtrlAlt = event.ctrlKey && event.altKey

  if (event.ctrlKey && lowerKey === 'k') {
    event.preventDefault()
    perform('palette')
    return
  }

  if (typing && !allowWithCtrlAlt) {
    return
  }

  if (key.startsWith('F')) {
    const actionId = FUNCTION_KEY_MAP[key]
    if (actionId) {
      if (event.cancelable) {
        event.preventDefault()
      } else if (key === 'F1' && notify) {
        notify('Use Ctrl+Alt+1 for HELP')
      }
      perform(actionId)
    }
    return
  }

  if (allowWithCtrlAlt) {
    const mapped = CTRL_ALT_MAP[key]
    if (mapped) {
      event.preventDefault()
      perform(mapped)
    }
  }
}

export default function useKeyBindings() {
  const { perform } = useAppActions()
  const { notify } = useToast()

  useEffect(() => {
    const handler = buildHotkeyHandler((actionId) => {
      if (actionId === 'palette') {
        perform('palette')
        return
      }
      perform(actionId)
    }, notify)

    window.addEventListener('keydown', handler)
    return () => window.removeEventListener('keydown', handler)
  }, [notify, perform])
}
