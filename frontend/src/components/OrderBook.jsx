import { useMemo } from 'react'
import './OrderBook.css'

const pseudo = (seed) => {
    const x = Math.sin(seed) * 10000
    return x - Math.floor(x)
}

const buildBook = (basePrice) => {
    const asks = []
    const bids = []

    for (let i = 10; i > 0; i--) {
        const price = basePrice + i * 10
        const qty = (pseudo(basePrice + i) * 15 + 5).toFixed(2)
        const total = (price * parseFloat(qty)).toFixed(0)
        asks.push({ price, qty, total })
    }

    for (let i = 1; i <= 10; i++) {
        const price = basePrice - i * 10
        const qty = (pseudo(basePrice - i) * 15 + 5).toFixed(2)
        const total = (price * parseFloat(qty)).toFixed(0)
        bids.push({ price, qty, total })
    }

    return { asks, bids }
}

export default function OrderBook({ basePrice }) {
    // Simulated order book (will connect to real backend later)
    const { asks, bids } = useMemo(() => buildBook(basePrice || 0), [basePrice])
    const maxQty = Math.max(...asks.map(a => parseFloat(a.qty)), ...bids.map(b => parseFloat(b.qty)))

    return (
        <div className="card">
            <div className="card-header">
                <span>ORDER BOOK DEPTH</span>
                <span className="status-dot"></span>
            </div>
            <div className="orderbook-container">
                {/* Asks */}
                {asks.map((ask, i) => {
                    const width = (parseFloat(ask.qty) / maxQty) * 100
                    return (
                        <div key={`ask-${i}`} className="orderbook-row ask-row" style={{ '--bar-width': `${width}%` }}>
                            <span className="ob-price text-red">${ask.price.toLocaleString()}</span>
                            <span className="ob-qty">{ask.qty}</span>
                            <span className="ob-total">${ask.total}</span>
                        </div>
                    )
                })}

                {/* Mid Price */}
                <div className="mid-price">
                    MID: ${basePrice.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                </div>

                {/* Bids */}
                {bids.map((bid, i) => {
                    const width = (parseFloat(bid.qty) / maxQty) * 100
                    return (
                        <div key={`bid-${i}`} className="orderbook-row bid-row" style={{ '--bar-width': `${width}%` }}>
                            <span className="ob-price text-green">${bid.price.toLocaleString()}</span>
                            <span className="ob-qty">{bid.qty}</span>
                            <span className="ob-total">${bid.total}</span>
                        </div>
                    )
                })}
            </div>
        </div>
    )
}
