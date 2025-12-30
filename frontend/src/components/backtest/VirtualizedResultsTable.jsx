import { useCallback, useEffect, useRef } from 'react'
import { List } from 'react-window'

/**
 * Virtualized Results Table
 *
 * Renders only visible rows using react-window for massive performance gains
 * with large datasets (1000+ rows).
 *
 * @param {Object} props
 * @param {Array} props.results - Array of result rows
 * @param {Array} props.columns - Column definitions { key, label, width? }
 * @param {Object} props.bestRow - Best result row (for highlighting)
 * @param {Function} props.onSelectRun - Callback when row is clicked
 * @param {string} props.sortKey - Current sort column
 * @param {string} props.sortDir - Sort direction 'asc' | 'desc'
 * @param {Function} props.onSort - Sort handler
 * @param {number} props.height - Container height
 */
export default function VirtualizedResultsTable({
  results = [],
  columns = [],
  bestRow,
  onSelectRun,
  sortKey,
  sortDir,
  onSort,
  height = 400,
  rowHeight = 28
}) {
  const listRef = useRef(null)
  const safeResults = Array.isArray(results) ? results : []
  const safeColumns = Array.isArray(columns) ? columns : []

  useEffect(() => {
    if (listRef.current && safeResults.length > 0 && typeof listRef.current.scrollToRow === 'function') {
      listRef.current.scrollToRow({ index: 0, align: 'start' })
    }
  }, [safeResults.length])

  const formatValue = useCallback((value) => {
    if (value === null || value === undefined || Number.isNaN(value)) return '--'
    if (typeof value === 'number') return value.toFixed(2)
    return String(value)
  }, [])

  const Row = useCallback(({ index, style, ariaAttributes, results: dataResults, columns: dataColumns, bestRow: dataBestRow, onSelectRun: dataOnSelectRun }) => {
    const row = dataResults[index]
    if (!row) return null

    const isBest = dataBestRow && row.combo_id === dataBestRow.combo_id
    const rowClass = isBest ? 'virt-table__row virt-table__row--best' : 'virt-table__row'

    return (
      <div
        className={rowClass}
        style={style}
        onClick={() => dataOnSelectRun && dataOnSelectRun(row)}
        {...ariaAttributes}
      >
        {dataColumns.map((col) => (
          <div
            key={col.key}
            className="virt-table__cell"
            style={{ width: col.width || 'auto', flex: col.width ? 'none' : 1 }}
          >
            {formatValue(row[col.key])}
          </div>
        ))}
      </div>
    )
  }, [formatValue])

  return (
    <div className="virt-table">
      <div className="virt-table__header">
        {safeColumns.map((col) => (
          <div
            key={col.key}
            className={`virt-table__header-cell ${sortKey === col.key ? 'sorted' : ''}`}
            style={{ width: col.width || 'auto', flex: col.width ? 'none' : 1 }}
            onClick={() => onSort && onSort(col.key)}
          >
            {col.label}
            {sortKey === col.key && (
              <span className="sort-icon">{sortDir === 'desc' ? 'v' : '^'}</span>
            )}
          </div>
        ))}
      </div>

      {safeResults.length > 0 ? (
        <List
          listRef={listRef}
          rowComponent={Row}
          rowCount={safeResults.length}
          rowHeight={rowHeight}
          rowProps={{
            results: safeResults,
            columns: safeColumns,
            bestRow,
            onSelectRun
          }}
          style={{ height: height - 32, width: '100%' }}
          className="virt-table__body"
        />
      ) : (
        <div className="virt-table__empty">No results</div>
      )}
    </div>
  )
}
