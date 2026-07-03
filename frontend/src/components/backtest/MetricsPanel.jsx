import './MetricsPanel.css'
import { formatLogEntry } from '../../utils/logging'

export default function MetricsPanel({ metrics, logs = [] }) {
    const hasMetrics = metrics && Object.keys(metrics).length > 0

    return (
        <div className="metrics-panel">
            <div className="metrics-panel__header">
                <h3 className="metrics-panel__title">Backtest Results</h3>
            </div>

            {hasMetrics ? (
                <div className="metrics-panel__content">
                    <div className="metrics-panel__grid">
                        <div className="metrics-panel__item">
                            <span className="metrics-panel__label">Trades</span>
                            <span className="metrics-panel__value">{metrics.num_trades || 0}</span>
                        </div>
                        <div className="metrics-panel__item">
                            <span className="metrics-panel__label">Win Rate</span>
                            <span className={`metrics-panel__value ${metrics.win_rate > 50 ? 'positive' : 'negative'}`}>
                                {metrics.win_rate?.toFixed(1) || 0}%
                            </span>
                        </div>
                        <div className="metrics-panel__item">
                            <span className="metrics-panel__label">Sharpe</span>
                            <span className={`metrics-panel__value ${metrics.sharpe > 0 ? 'positive' : 'negative'}`}>
                                {metrics.sharpe?.toFixed(2) || 0}
                            </span>
                        </div>
                        <div className="metrics-panel__item">
                            <span className="metrics-panel__label">Max Drawdown</span>
                            <span className="metrics-panel__value negative">
                                {metrics.max_drawdown?.toFixed(2) || 0}%
                            </span>
                        </div>
                        <div className="metrics-panel__item">
                            <span className="metrics-panel__label">Total Return</span>
                            <span className={`metrics-panel__value ${metrics.total_return > 0 ? 'positive' : 'negative'}`}>
                                {metrics.total_return?.toFixed(2) || 0}%
                            </span>
                        </div>
                        <div className="metrics-panel__item">
                            <span className="metrics-panel__label">Fees Paid</span>
                            <span className="metrics-panel__value">
                                ${metrics.fees_paid?.toFixed(2) || 0}
                            </span>
                        </div>
                        <div className="metrics-panel__item">
                            <span className="metrics-panel__label">Avg Trade PnL</span>
                            <span className={`metrics-panel__value ${metrics.avg_trade_pnl > 0 ? 'positive' : 'negative'}`}>
                                ${metrics.avg_trade_pnl?.toFixed(2) || 0}
                            </span>
                        </div>
                        <div className="metrics-panel__item">
                            <span className="metrics-panel__label">Profit Factor</span>
                            <span className={`metrics-panel__value ${metrics.profit_factor > 1 ? 'positive' : 'negative'}`}>
                                {metrics.profit_factor?.toFixed(2) || 0}
                            </span>
                        </div>
                    </div>
                </div>
            ) : (
                <div className="metrics-panel__empty">
                    No backtest results yet. Click "Run Backtest" to execute the MA crossover strategy.
                </div>
            )}

            {/* Run Log */}
            {logs && logs.length > 0 && (
                <div className="metrics-panel__logs">
                    <div className="metrics-panel__logs-header">Run Log</div>
                    <div className="metrics-panel__logs-content">
                        {logs.map((entry, idx) => (
                            <div key={entry?.id || idx} className="metrics-panel__log-entry">
                                {formatLogEntry(entry)}
                            </div>
                        ))}
                    </div>
                </div>
            )}
        </div>
    )
}
