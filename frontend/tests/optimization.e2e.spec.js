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

const schemaA = {
  params: [
    { name: 'fast_period', type: 'int', default: 20, sweep: [5, 10, 15] },
    { name: 'slow_period', type: 'int', default: 50, sweep: [30] },
    { name: 'use_ema', type: 'bool', default: false, sweep: [false, true] }
  ]
}

const schemaB = {
  params: [
    { name: 'lookback', type: 'int', default: 14, sweep: [10, 20, 30] },
    { name: 'z_entry', type: 'float', default: 1.5, sweep: [1.0, 1.5, 2.0] },
    { name: 'z_exit', type: 'float', default: 0.5, sweep: [0.5, 1.0, 1.5] }
  ]
}

const optimizeRuns = [
  { combo_id: 'COMBO-1', params: { fast_period: 5, slow_period: 30, use_ema: false }, fast_period: 5, slow_period: 30, use_ema: false, sharpe: 0.4, total_return: 1.2, max_drawdown: 0.5, profit_factor: 1.1, win_rate: 52 },
  { combo_id: 'COMBO-2', params: { fast_period: 10, slow_period: 30, use_ema: false }, fast_period: 10, slow_period: 30, use_ema: false, sharpe: 0.8, total_return: 1.6, max_drawdown: 0.4, profit_factor: 1.2, win_rate: 55 },
  { combo_id: 'COMBO-3', params: { fast_period: 15, slow_period: 30, use_ema: false }, fast_period: 15, slow_period: 30, use_ema: false, sharpe: 0.6, total_return: 1.3, max_drawdown: 0.6, profit_factor: 1.0, win_rate: 51 }
]

const optimizeStream = [
  JSON.stringify({ version: 'v1', type: 'meta', total: optimizeRuns.length }),
  JSON.stringify({
    version: 'v1',
    type: 'batch',
    runs: optimizeRuns,
    completed: optimizeRuns.length,
    total: optimizeRuns.length,
    progress: 100,
    best: optimizeRuns[1]
  }),
  JSON.stringify({ version: 'v1', type: 'complete', best: optimizeRuns[1], completed: optimizeRuns.length, total: optimizeRuns.length })
].join('\n') + '\n'

test('sweep panel follows strategy schema and renders heatmap', async ({ page }) => {
  await page.route('**/api/strategy/params', async (route) => {
    const body = route.request().postDataJSON()
    const response = body.code.includes('STRATEGY_B') ? schemaB : schemaA
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(apiEnvelope(response))
    })
  })

  await page.route('**/sweep/run', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/x-ndjson',
      body: optimizeStream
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

  await page.goto('/backtest')

  const fastInput = page.locator('.sweep-panel__param', { hasText: 'fast_period' }).locator('input')
  await expect(fastInput).toHaveValue('5,10,15')

  const emaInput = page.locator('.sweep-panel__param', { hasText: 'use_ema' }).locator('input')
  await expect(emaInput).toHaveValue('false,true')

  await page.getByRole('button', { name: 'Run Sweep' }).click()
  await expect(page.locator('.sweep-panel__table')).toContainText('0.80')
  await expect(page.locator('.sweep-panel__plot .js-plotly-plot')).toBeVisible()

  const strategyBSource = '# STRATEGY_B\n# @param lookback int default=14 sweep=10,20,30\n# @param z_entry float default=1.5 sweep=1.0,1.5,2.0\n# @param z_exit float default=0.5 sweep=0.5,1.0,1.5'
  await page.evaluate((source) => {
    window.localStorage.setItem('bmxbt.strategy.python', source)
  }, strategyBSource)
  const schemaBParsed = page.waitForResponse((response) => {
    const request = response.request()
    return response.url().includes('/api/strategy/params') &&
      response.status() === 200 &&
      (request.postData() || '').includes('STRATEGY_B')
  })
  await page.reload()
  await schemaBParsed
  await expect(page.locator('.sweep-panel__param', { hasText: 'lookback' })).toBeVisible()
  await expect(page.locator('.sweep-panel__param', { hasText: 'z_entry' })).toBeVisible()
  await expect(page.locator('.sweep-panel__param', { hasText: 'z_exit' })).toBeVisible()
})


