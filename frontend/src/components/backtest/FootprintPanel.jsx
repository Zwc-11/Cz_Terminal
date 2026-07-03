import { useEffect, useState, useCallback, useRef } from 'react'
import { fetchFootprint } from '../../api/client'

/**
 * FootprintPanel - Shows price-binned volume data for a candle
 * 
 * Displays buy/sell volume at each price bin, delta, and imbalance highlighting.
 * Can be hovered (temporary) or pinned (persistent) on candle click.
 */

export default function FootprintPanel({
    symbol,
    ts,
    tf = '5m',
    binSize = 25,
    onClose,
    isPinned = false
}) {
    const [data, setData] = useState(null)
    const [loading, setLoading] = useState(false)
    const [error, setError] = useState(null)
    const fetchRef = useRef(null)

    const loadFootprint = useCallback(async () => {
        if (!symbol || !ts) return

        // Cancel previous request
        if (fetchRef.current) {
            fetchRef.current = null
        }

        setLoading(true)
        setError(null)

        const requestId = Date.now()
        fetchRef.current = requestId

        try {
            const result = await fetchFootprint({ symbol, ts, tf, binSize })
            // Only update if this is still the current request
            if (fetchRef.current === requestId) {
                setData(result)
                setLoading(false)
            }
        } catch (err) {
            if (fetchRef.current === requestId) {
                setError(err.message)
                setLoading(false)
            }
        }
    }, [symbol, ts, tf, binSize])

    useEffect(() => {
        loadFootprint()
        return () => {
            fetchRef.current = null
        }
    }, [loadFootprint])

    if (!data && !loading && !error) {
        return null
    }

    const { bins = [], summary = {} } = data || {}
    const message = data?.message

    const formatPrice = (price) => {
        if (price >= 10000) return price.toFixed(0)
        if (price >= 1000) return price.toFixed(1)
        return price.toFixed(2)
    }

    const formatVolume = (vol) => {
        if (vol >= 1000) return `${(vol / 1000).toFixed(1)}K`
        if (vol >= 1) return vol.toFixed(2)
        return vol.toFixed(4)
    }

    return (
        <div className={`footprint-panel ${isPinned ? 'footprint-panel--pinned' : ''}`}>
            <div className="footprint-panel__header">
                <span className="footprint-panel__title">
                    Footprint {isPinned && '(Pinned)'}
                </span>
                <button
                    type="button"
                    className="footprint-panel__close"
                    onClick={onClose}
                    aria-label="Close"
                >
                    X
                </button>
            </div>

            {/* Summary Section */}
            {summary && Object.keys(summary).length > 0 && (
                <div className="footprint-panel__summary">
                    <div className="footprint-panel__summary-item">
                        <span className="footprint-panel__summary-label">O</span>
                        <span className="footprint-panel__summary-value">{formatPrice(summary.open || 0)}</span>
                    </div>
                    <div className="footprint-panel__summary-item">
                        <span className="footprint-panel__summary-label">H</span>
                        <span className="footprint-panel__summary-value">{formatPrice(summary.high || 0)}</span>
                    </div>
                    <div className="footprint-panel__summary-item">
                        <span className="footprint-panel__summary-label">L</span>
                        <span className="footprint-panel__summary-value">{formatPrice(summary.low || 0)}</span>
                    </div>
                    <div className="footprint-panel__summary-item">
                        <span className="footprint-panel__summary-label">C</span>
                        <span className="footprint-panel__summary-value">{formatPrice(summary.close || 0)}</span>
                    </div>
                </div>
            )}

            {/* Delta Summary */}
            <div className="footprint-panel__delta-summary">
                <span className={`footprint-panel__delta ${summary.delta >= 0 ? 'footprint-panel__delta--positive' : 'footprint-panel__delta--negative'}`}>
                    Delta {summary.delta >= 0 ? '+' : ''}{formatVolume(summary.delta || 0)}
                </span>
                <span className="footprint-panel__volume">
                    Vol: {formatVolume(summary.volume || 0)}
                </span>
            </div>

            {/* Loading/Error States */}
            {loading && (
                <div className="footprint-panel__loading">Loading...</div>
            )}

            {error && (
                <div className="footprint-panel__error">{error}</div>
            )}

            {/* Price Bins */}
            {!loading && !error && bins.length > 0 && (
                <div className="footprint-panel__bins">
                    <div className="footprint-bin footprint-bin--header">
                        <span className="footprint-bin__price">Price</span>
                        <span className="footprint-bin__buy">Buy</span>
                        <span className="footprint-bin__sell">Sell</span>
                        <span className="footprint-bin__delta">Delta</span>
                    </div>
                    {bins.map((bin, idx) => (
                        <div
                            key={bin.price || idx}
                            className={`footprint-bin ${bin.imbalance === 'buy' ? 'footprint-bin--imbalance-buy' :
                                    bin.imbalance === 'sell' ? 'footprint-bin--imbalance-sell' : ''
                                }`}
                        >
                            <span className="footprint-bin__price">{formatPrice(bin.price)}</span>
                            <span className="footprint-bin__buy">{formatVolume(bin.buy_vol)}</span>
                            <span className="footprint-bin__sell">{formatVolume(bin.sell_vol)}</span>
                            <span className={`footprint-bin__delta ${bin.delta >= 0 ? 'footprint-bin__delta--positive' : 'footprint-bin__delta--negative'
                                }`}>
                                {bin.delta >= 0 ? '+' : ''}{formatVolume(bin.delta)}
                            </span>
                        </div>
                    ))}
                </div>
            )}

            {!loading && !error && bins.length === 0 && (
                <div className="footprint-panel__empty">
                    {message || 'No trades available for this candle'}
                </div>
            )}

            {/* Bin Size Control */}
            <div className="footprint-panel__footer">
                <span className="footprint-panel__bin-size">Bin: ${binSize}</span>
            </div>
        </div>
    )
}
