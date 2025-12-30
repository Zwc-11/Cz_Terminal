import { Component } from 'react'
import { LogContext } from '../state/logContext'
import './ErrorBoundary.css'

export default class ErrorBoundary extends Component {
  static contextType = LogContext

  constructor(props) {
    super(props)
    this.state = { error: null, componentStack: '' }
  }

  static getDerivedStateFromError(error) {
    return { error }
  }

  componentDidCatch(error, info) {
    const ctx = this.context
    if (ctx?.logError) {
      ctx.logError('UI crash', {
        message: error?.message || 'Unknown error',
        stack: error?.stack || '',
        componentStack: info?.componentStack || ''
      })
    }
    console.error('[ui] Crash', error, info)
    this.setState({ componentStack: info?.componentStack || '' })
    if (typeof window !== 'undefined') {
      window.__bmxbtUiCrash = {
        message: error?.message || 'Unknown error',
        stack: error?.stack || '',
        componentStack: info?.componentStack || ''
      }
    }
  }

  handleReload = () => {
    if (typeof window !== 'undefined') {
      window.location.reload()
    }
  }

  render() {
    const { error } = this.state
    if (!error) {
      return this.props.children
    }
    return (
      <div className="error-boundary">
        <div className="error-boundary__card">
          <div className="error-boundary__title">UI Crash</div>
          <div className="error-boundary__message">
            {error.message || 'Something went wrong.'}
          </div>
          <button type="button" className="error-boundary__button" onClick={this.handleReload}>
            Reload
          </button>
          {(error.stack || this.state.componentStack) && (
            <pre className="error-boundary__stack">
              {error.stack || ''}
              {this.state.componentStack ? `\n${this.state.componentStack}` : ''}
            </pre>
          )}
          <div className="error-boundary__hint">
            Open DevTools Console for details.
          </div>
        </div>
      </div>
    )
  }
}
