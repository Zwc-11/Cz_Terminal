import './Toast.css'
import { useToast } from '../state/toastContext'

export default function Toast() {
  const { message } = useToast()
  if (!message) {
    return null
  }
  return <div className="toast monospace">{message}</div>
}
