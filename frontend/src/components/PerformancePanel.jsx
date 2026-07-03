import { useState, useEffect } from 'react'
import './PerformancePanel.css'

export default function PerformancePanel() {
    const [activeAlgo, setActiveAlgo] = useState('grid')
    const [performance, setPerformance] = useState({
        totalTrades: 0,
        wins: 0,
        losses: 0,
        winRate: 0,
        netPnl: 0,
        recentTrades: []
    })

    useEffect(() => {
        const fetchPerformance = async () => {
            try {
                const files = {
                    'grid': '/grid_performance.json',
                    'quantum': '/quantum_performance.json',
                    'quantum_v1': '/quantum_v1_performance.json',
                    'quantum_v2': '/quantum_v2_performance.json',
                    'quantum_v3': '/quantum_v3_performance.json',
                    'quantum_v4': '/quantum_v4_performance.json',
                    'quantum_v5': '/quantum_v5_performance.json',
                    'single_ladle': '/algo_performance.json'
                }

                const response = await fetch(files[activeAlgo])
                const data = await response.json()
                setPerformance(data)
            } catch {
                console.log('Waiting for algo...')
            }
        }

        fetchPerformance()
        const interval = setInterval(fetchPerformance, 1000)

        return () => clearInterval(interval)
    }, [activeAlgo])

    return (
        <div className="card performance-panel-compact">
            <div className="card-header">
                <span>ALGO PERFORMANCE</span>
                <div className="algo-selector-buttons">
                    <button className={`algo-btn ${activeAlgo === 'grid' ? 'active' : ''}`} onClick={() => setActiveAlgo('grid')}>
                        🔲 GRID
                    </button>
                    <button className={`algo-btn ${activeAlgo === 'quantum' ? 'active' : ''}`} onClick={() => setActiveAlgo('quantum')}>
                        ⚛️ Q-OG
                    </button>
                    <button className={`algo-btn ${activeAlgo === 'quantum_v1' ? 'active' : ''}`} onClick={() => setActiveAlgo('quantum_v1')}>
                        ⚛️ Q-V1
                    </button>
                    <button className={`algo-btn ${activeAlgo === 'quantum_v2' ? 'active' : ''}`} onClick={() => setActiveAlgo('quantum_v2')}>
                        ⚛️ Q-V2
                    </button>
                    <button className={`algo-btn ${activeAlgo === 'quantum_v3' ? 'active' : ''}`} onClick={() => setActiveAlgo('quantum_v3')}>
                        ⚛️ Q-V3
                    </button>
                    <button className={`algo-btn ${activeAlgo === 'quantum_v4' ? 'active' : ''}`} onClick={() => setActiveAlgo('quantum_v4')}>
                        ⚛️ Q-V4
                    </button>
                    <button className={`algo-btn ${activeAlgo === 'quantum_v5' ? 'active' : ''}`} onClick={() => setActiveAlgo('quantum_v5')}>
                        🏆 Q-V5
                    </button>
                    <button className={`algo-btn ${activeAlgo === 'single_ladle' ? 'active' : ''}`} onClick={() => setActiveAlgo('single_ladle')}>
                        🥄 LADLE
                    </button>
                </div>
                <span className={performance.totalTrades > 0 ? 'status-dot active' : 'status-dot'}></span>
            </div>

            <div className="compact-stats">
                <div className="algo-name-display">
                    {activeAlgo === 'grid' ? '🔲 Grid Trader (0.03% grid)' :
                        activeAlgo === 'quantum' ? '⚛️ Quantum (Original)' :
                            activeAlgo === 'quantum_v1' ? '⚛️ Q-V1 (Trailing Stops)' :
                                activeAlgo === 'quantum_v2' ? '⚛️ Q-V2 (Regime Detection)' :
                                    activeAlgo === 'quantum_v3' ? '⚛️ Q-V3 (Micro Exit)' :
                                        activeAlgo === 'quantum_v4' ? '⚛️ Q-V4 FLUX (Genius Math)' :
                                            activeAlgo === 'quantum_v5' ? '🏆 Q-V5 MARKET CRUSHER (Beat Buy & Hold)' :
                                                '🥄 Single Ladle (FPT Probability)'}
                </div>

                <div className="stat-row">
                    <span className="stat-label">Win Rate</span>
                    <span className={`stat-value ${performance.winRate > 0.6 ? 'positive' : ''}`}>
                        {(performance.winRate * 100).toFixed(1)}%
                    </span>
                </div>

                <div className="stat-row">
                    <span className="stat-label">Total Trades</span>
                    <span className="stat-value">{performance.totalTrades}</span>
                </div>

                <div className="stat-row">
                    <span className="stat-label">Net P&L</span>
                    <span className={`stat-value ${performance.netPnl >= 0 ? 'positive' : 'negative'}`}>
                        ${performance.netPnl.toFixed(2)}
                    </span>
                </div>

                <div className="stat-row">
                    <span className="stat-label">Win/Loss</span>
                    <span className="stat-value secondary">
                        {performance.wins}W / {performance.losses}L
                    </span>
                </div>

                {performance.recentTrades && performance.recentTrades.length > 0 && (
                    <div className="recent-trades-table">
                        <div className="recent-trades-header">RECENT TRADES</div>
                        <div className="table-scroll-container">
                            <table className="trades-table">
                                <thead>
                                    <tr>
                                        <th>Entry Time</th>
                                        <th>Entry Price</th>
                                        <th>Exit Time</th>
                                        <th>Exit Price</th>
                                        <th>Duration</th>
                                        <th>P&L</th>
                                        <th>Reason</th>
                                    </tr>
                                </thead>
                                <tbody>
                                    {performance.recentTrades.slice().reverse().slice(0, 50).map((t, i) => {
                                        const entryPrice = t.entry_price || t.entry;
                                        const exitPrice = t.exit_price || t.exit;
                                        const entryTime = t.entry_time || '-';
                                        const exitTime = t.exit_time || '-';
                                        const duration = t.duration_seconds
                                            ? (t.duration_seconds < 60
                                                ? `${Math.floor(t.duration_seconds)}s`
                                                : `${Math.floor(t.duration_seconds / 60)}m ${Math.floor(t.duration_seconds % 60)}s`)
                                            : '-';
                                        const pnl = t.net_pnl || t.pnl;

                                        return (
                                            <tr key={i}>
                                                <td>{entryTime}</td>
                                                <td>${entryPrice.toFixed(2)}</td>
                                                <td>{exitTime}</td>
                                                <td>${exitPrice.toFixed(2)}</td>
                                                <td>{duration}</td>
                                                <td className={pnl >= 0 ? 'positive' : 'negative'}>
                                                    {pnl >= 0 ? '+' : ''}${pnl.toFixed(2)}
                                                </td>
                                                <td className="reason-tag">{t.reason}</td>
                                            </tr>
                                        );
                                    })}
                                </tbody>
                            </table>
                        </div>
                    </div>
                )}
            </div>
        </div>
    )
}
