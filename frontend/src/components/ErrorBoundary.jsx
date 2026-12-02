// Catches any error while a page renders and shows it, instead of a blank screen.
// The header stays usable, and the boundary resets when the user opens another page.
import { Component } from 'react'

export default class ErrorBoundary extends Component {
  constructor(props) {
    super(props)
    this.state = { error: null }
  }

  static getDerivedStateFromError(error) {
    return { error }
  }

  componentDidUpdate(prev) {
    if (prev.resetKey !== this.props.resetKey && this.state.error) this.setState({ error: null })
  }

  componentDidCatch(error, info) {
    console.error('Page crashed:', error, info?.componentStack)
  }

  render() {
    if (!this.state.error) return this.props.children
    return (
      <div className="page">
        <div className="state error" dir="ltr">
          <strong>This page hit an error</strong>
          <pre className="crash">{String(this.state.error?.stack || this.state.error).slice(0, 1200)}</pre>
        </div>
      </div>
    )
  }
}
