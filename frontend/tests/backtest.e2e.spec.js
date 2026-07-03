import { test, expect } from '@playwright/test'

const baseTs = 1730419200000
const bars = [
  { ts: baseTs, open: 35000, high: 35200, low: 34800, close: 35100, volume: 1200 },
  { ts: baseTs + 300000, open: 35100, high: 35350, low: 34950, close: 35250, volume: 980 },
  { ts: baseTs + 600000, open: 35250, high: 35400, low: 35100, close: 35300, volume: 1100 }
]

const apiEnvelope = (data, warnings = []) => ({
  version: 'v1',
  data,
  warnings
})

const runPayload = {
  run_id: 'STRAT-TEST',
  signals: [{ ts: baseTs + 300000, type: 'BUY', price: 35250, reason: 'test' }],
  trades: [
    {
      entry_ts: baseTs + 300000,
      exit_ts: baseTs + 600000,
      side: 'long',
      entry: 35250,
      exit: 35300,
      qty: 1,
      pnl: 50,
      fees: 2
    }
  ],
  equity: [
    { ts: baseTs, equity: 100000, drawdown_pct: 0 },
    { ts: baseTs + 300000, equity: 100020, drawdown_pct: 0 },
    { ts: baseTs + 600000, equity: 100050, drawdown_pct: 0 }
  ],
  metrics: {
    sharpe: 1.2,
    total_return: 2.5,
    max_drawdown: 1.1,
    profit_factor: 1.4,
    win_rate: 55
  },
  debug: { bars_loaded: 3, runtime_ms: 12, strategy: 'ma_crossover', params: { fast_period: 20, slow_period: 50 } }
}

const blotter = [
  { ts: baseTs + 300000, side: 'BUY', qty: 1, price: 35250, fee: 1, pnl: null, position: 1 },
  { ts: baseTs + 600000, side: 'SELL', qty: 1, price: 35300, fee: 1, pnl: 50, position: 0 }
]

const positions = [
  { ts: baseTs, position_qty: 0, avg_price: 0, unrealized_pnl: 0 },
  { ts: baseTs + 300000, position_qty: 1, avg_price: 35250, unrealized_pnl: 0 },
  { ts: baseTs + 600000, position_qty: 0, avg_price: 0, unrealized_pnl: 0 }
]

const parseParams = [
  { name: 'fast_period', type: 'int', default: 20, sweep: [5, 10, 15] },
  { name: 'slow_period', type: 'int', default: 50, sweep: [30, 50, 80] },
  { name: 'use_ema', type: 'bool', default: false, sweep: [false, true] }
]

test('backtest terminal loads and runs a sample strategy', async ({ page }) => {
  await page.route('**/api/strategy/params', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(apiEnvelope({ params: parseParams }))
    })
  })

  await page.route('**/market/bars*', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(
        apiEnvelope({
          rows: bars,
          count: bars.length,
          source: 'cache',
          start: '2025-11-01',
          end: '2025-11-02'
        })
      )
    })
  })

  await page.route('**/replay/run', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(apiEnvelope({ run_id: runPayload.run_id }))
    })
  })

  await page.route('**/replay/stream*', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'text/event-stream',
      body: `event: complete\ndata: ${JSON.stringify({ version: 'v1', type: 'complete', run_id: runPayload.run_id })}\n\n`
    })
  })

  await page.route('**/replay/results*', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(
        apiEnvelope({
          metrics: runPayload.metrics,
          equity: runPayload.equity,
          blotter,
          trades: runPayload.trades,
          positions
        })
      )
    })
  })

  await page.route('**/runs/STRAT-TEST/*', async (route) => {
    const url = route.request().url()
    let body = {}
    if (url.endsWith('/equity')) body = { rows: runPayload.equity }
    if (url.endsWith('/metrics')) body = runPayload.metrics
    if (url.endsWith('/blotter')) body = { rows: blotter }
    if (url.endsWith('/trades')) body = { rows: runPayload.trades }
    if (url.endsWith('/positions')) body = { rows: positions }
    if (url.endsWith('/signals')) body = { signals: runPayload.signals }
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(apiEnvelope(body))
    })
  })

  await page.goto('/backtest')
  await expect(page.getByText('MARKET + STRATEGY')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Footprint' })).toBeVisible()

  await page.locator('.run-controls').getByRole('button', { name: 'Run Backtest' }).click()

  const blotterTable = page.locator('.backtest-output__table')
  await expect(blotterTable).toContainText('BUY')
  await expect(blotterTable).toContainText('SELL')
})


