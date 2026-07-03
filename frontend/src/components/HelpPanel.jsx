import './HelpPanel.css'

const commands = [
  'BTCUSDT <enter> open instrument dashboard',
  'BTST <enter> backtest',
  'STRAT <enter> strategy editor',
  'RUNS <enter> run history',
  'OB / TS / EQ / LOG'
]

export default function HelpPanel() {
  return (
    <div className="help-panel">
      <div className="help-title">Command Examples</div>
      <ul className="help-list">
        {commands.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
      <div className="help-note">
        Use <span className="help-key">Ctrl+K</span> to open the command palette.
      </div>
    </div>
  )
}
