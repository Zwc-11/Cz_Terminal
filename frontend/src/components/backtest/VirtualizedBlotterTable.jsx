import { useMemo, useRef, useEffect, useCallback } from 'react'
import { List } from 'react-window'

export default function VirtualizedBlotterTable({ rows = [], formatTime, renderValue, height = 240 }) {
  const listRef = useRef(null)
  const safeRows = Array.isArray(rows) ? rows : []

  useEffect(() => {
    if (listRef.current && safeRows.length > 0 && typeof listRef.current.scrollToRow === 'function') {
      listRef.current.scrollToRow({ index: 0, align: 'start' })
    }
  }, [safeRows.length])

  const columns = useMemo(() => ([
    { key: 'time', label: 'Time', width: 160 },
    { key: 'side', label: 'Side', width: 60 },
    { key: 'qty', label: 'Qty', width: 60 },
    { key: 'entry', label: 'Entry', width: 80 },
    { key: 'exit', label: 'Exit', width: 80 },
    { key: 'fee', label: 'Fees', width: 60 },
    { key: 'pnl', label: 'PnL', width: 60 },
    { key: 'position', label: 'Pos', width: 60 }
  ]), [])

  const Row = useCallback(({ index, style, ariaAttributes, rows: dataRows, columns: dataColumns }) => {
    const row = dataRows[index]
    if (!row) return null
    const side = row.side || '--'
    const pnl = row.pnl
    return (
      <div className="blotter-virt__row" style={style} {...ariaAttributes}>
        <div className="blotter-virt__cell" style={{ width: dataColumns[0].width }}>
          {formatTime(row.time || row.ts)}
        </div>
        <div
          className={`blotter-virt__cell ${side === 'BUY' ? 'side-buy' : side === 'SELL' ? 'side-sell' : ''}`}
          style={{ width: dataColumns[1].width }}
        >
          {side}
        </div>
        <div className="blotter-virt__cell" style={{ width: dataColumns[2].width }}>
          {renderValue(row.qty)}
        </div>
        <div className="blotter-virt__cell" style={{ width: dataColumns[3].width }}>
          {renderValue(row.entry_price)}
        </div>
        <div className="blotter-virt__cell" style={{ width: dataColumns[4].width }}>
          {renderValue(row.exit_price)}
        </div>
        <div className="blotter-virt__cell" style={{ width: dataColumns[5].width }}>
          {renderValue(row.fee)}
        </div>
        <div
          className={`blotter-virt__cell ${pnl > 0 ? 'pnl-pos' : pnl < 0 ? 'pnl-neg' : ''}`}
          style={{ width: dataColumns[6].width }}
        >
          {renderValue(pnl)}
        </div>
        <div className="blotter-virt__cell" style={{ width: dataColumns[7].width }}>
          {renderValue(row.position)}
        </div>
      </div>
    )
  }, [formatTime, renderValue])

  return (
    <div className="blotter-virt">
      <div className="blotter-virt__header">
        {columns.map((col) => (
          <div
            key={col.key}
            className="blotter-virt__header-cell"
            style={{ width: col.width }}
          >
            {col.label}
          </div>
        ))}
      </div>
      <List
        listRef={listRef}
        rowComponent={Row}
        rowCount={safeRows.length}
        rowHeight={28}
        rowProps={{ rows: safeRows, columns }}
        style={{ height, width: '100%' }}
        className="blotter-virt__body"
      />
    </div>
  )
}
