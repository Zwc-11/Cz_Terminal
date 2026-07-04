import { z } from 'zod'

export const API_VERSION = 'v1'

export const apiEnvelope = <T extends z.ZodTypeAny>(dataSchema: T) =>
  z.object({
    version: z.literal(API_VERSION),
    data: dataSchema,
    warnings: z.array(z.string()).optional().default([])
  })

export const healthSchema = apiEnvelope(
  z.object({
    status: z.string()
  })
)

export const marketBarSchema = z.object({
  ts: z.number(),
  open: z.number(),
  high: z.number(),
  low: z.number(),
  close: z.number(),
  volume: z.number()
})

export const marketBarsSchema = apiEnvelope(
  z.object({
    rows: z.array(marketBarSchema),
    count: z.number(),
    source: z.string().nullable().optional(),
    start: z.string().nullable().optional(),
    end: z.string().nullable().optional()
  })
)

export const footprintBinSchema = z
  .object({
    price: z.number(),
    buy_vol: z.number(),
    sell_vol: z.number(),
    total: z.number(),
    delta: z.number(),
    imbalance: z.string()
  })
  .passthrough()

export const footprintSummarySchema = z
  .object({
    open: z.number().optional(),
    high: z.number().optional(),
    low: z.number().optional(),
    close: z.number().optional(),
    volume: z.number().optional(),
    delta: z.number().optional(),
    buy_vol: z.number().optional(),
    sell_vol: z.number().optional(),
    trade_count: z.number().optional()
  })
  .passthrough()

export const footprintSchema = apiEnvelope(
  z.object({
    bins: z.array(footprintBinSchema),
    summary: footprintSummarySchema,
    candle_ts: z.number(),
    bin_size: z.number(),
    source: z.string(),
    message: z.string().optional().nullable()
  })
)

export const strategyParamSchema = z.object({
  name: z.string(),
  type: z.enum(['int', 'float', 'bool', 'str']),
  default: z.any().nullable().optional(),
  sweep: z.array(z.any()).optional().default([])
})

export const strategyParamsSchema = apiEnvelope(
  z.object({
    params: z.array(strategyParamSchema)
  })
)

export const strategyParseSchema = apiEnvelope(
  z.object({
    strategy_id: z.string(),
    params: z.array(strategyParamSchema)
  })
)

export const optimizationRunSchema = z
  .object({
    combo_id: z.union([z.string(), z.number()]),
    params: z.record(z.string(), z.any()).optional(),
    sharpe: z.number().optional(),
    total_return: z.number().optional(),
    max_drawdown: z.number().optional(),
    profit_factor: z.number().optional(),
    win_rate: z.number().optional()
  })
  .passthrough()

export const optimizationSurfaceSchema = z.object({
  kind: z.string(),
  x: z.array(z.any()),
  y: z.array(z.any()),
  z: z.array(z.array(z.number().nullable())),
  metric: z.string(),
  axis: z.object({
    x: z.string(),
    y: z.string()
  })
})

export const optimizationSchema = apiEnvelope(
  z.object({
    runs: z.array(optimizationRunSchema),
    best: optimizationRunSchema.nullable().optional(),
    surface: optimizationSurfaceSchema.nullable().optional()
  })
)

export const optimizeRunSchema = apiEnvelope(
  z.object({
    run_id: z.string().nullable().optional(),
    metrics: z.record(z.string(), z.any()).default({})
  })
)

export const runIdSchema = apiEnvelope(
  z.object({
    run_id: z.string()
  })
)

export const equityPointSchema = z
  .object({
    ts: z.number(),
    equity: z.number(),
    drawdown: z.number().nullable().optional(),
    drawdown_pct: z.number().nullable().optional()
  })
  .passthrough()

export const equitySchema = apiEnvelope(
  z.object({
    rows: z.array(equityPointSchema)
  })
)

export const blotterRowSchema = z
  .object({
    ts: z.number(),
    side: z.string(),
    qty: z.number(),
    price: z.number(),
    fee: z.number(),
    pnl: z.number().nullable().optional(),
    position: z.number().nullable().optional()
  })
  .passthrough()

export const blotterSchema = apiEnvelope(
  z.object({
    rows: z.array(blotterRowSchema)
  })
)

export const tradeRowSchema = z
  .object({
    entry_ts: z.number().nullable().optional(),
    exit_ts: z.number().nullable().optional(),
    ts_entry: z.number().nullable().optional(),
    ts_exit: z.number().nullable().optional(),
    side: z.string().nullable().optional(),
    entry: z.number().nullable().optional(),
    exit: z.number().nullable().optional(),
    entry_price: z.number().nullable().optional(),
    exit_price: z.number().nullable().optional(),
    qty: z.number().nullable().optional(),
    pnl: z.number().nullable().optional(),
    fees: z.number().nullable().optional(),
    reason: z.string().nullable().optional()
  })
  .passthrough()

export const tradesSchema = apiEnvelope(
  z.object({
    rows: z.array(tradeRowSchema)
  })
)

export const positionRowSchema = z
  .object({
    ts: z.number(),
    position_qty: z.number(),
    avg_price: z.number(),
    unrealized_pnl: z.number()
  })
  .passthrough()

export const positionsSchema = apiEnvelope(
  z.object({
    rows: z.array(positionRowSchema)
  })
)

export const signalRowSchema = z
  .object({
    ts: z.number(),
    type: z.string(),
    price: z.number(),
    reason: z.string().optional()
  })
  .passthrough()

export const signalsSchema = apiEnvelope(
  z.object({
    signals: z.array(signalRowSchema)
  })
)

export const strategyRunSchema = apiEnvelope(
  z.object({
    run_id: z.string(),
    signals: z.array(signalRowSchema).default([]),
    trades: z.array(tradeRowSchema).default([]),
    equity: z.array(equityPointSchema).default([]),
    metrics: z.record(z.string(), z.any()).default({}),
    debug: z.record(z.string(), z.any()).optional()
  })
)

export const replayResultsSchema = apiEnvelope(
  z.object({
    metrics: z.record(z.string(), z.any()).default({}),
    equity: z.array(equityPointSchema).default([]),
    blotter: z.array(blotterRowSchema).default([]),
    trades: z.array(tradeRowSchema).default([]),
    positions: z.array(positionRowSchema).default([]),
    risk_events: z.array(z.record(z.string(), z.any())).default([])
  })
)

export const metricsSchema = apiEnvelope(z.record(z.string(), z.any()))

export const streamingRunSchema = apiEnvelope(
  z.object({
    run_id: z.string(),
    mode: z.string(),
    events_processed: z.number(),
    trades_processed: z.number(),
    metrics: z.record(z.string(), z.any())
  })
)

export const polymarketRunSchema = apiEnvelope(
  z.object({
    config: z.record(z.string(), z.any()),
    meta: z.record(z.string(), z.any()).optional().default({}),
    segments: z.record(z.string(), z.record(z.string(), z.any())).optional().default({}),
    timing: z.record(z.string(), z.any()).optional().default({})
  })
)

export const polymarketOptimizeSchema = apiEnvelope(
  z.object({
    config: z.record(z.string(), z.any()),
    meta: z.record(z.string(), z.any()).optional().default({}),
    ranked: z.array(z.any()).optional().default([]),
    best: z.any().nullable().optional(),
    timing: z.record(z.string(), z.any()).optional().default({})
  })
)

export const runStatusSchema = apiEnvelope(
  z.object({
    active: z.boolean(),
    id: z.string().nullable().optional(),
    progress: z.number(),
    eventsPerSec: z.number()
  })
)

export const walletProviderSchema = z.object({
  id: z.string(),
  name: z.string(),
  kind: z.string(),
  auth_env: z.string().nullable().optional(),
  rest: z.boolean(),
  websocket: z.boolean(),
  status: z.string(),
  docs_url: z.string(),
  notes: z.string()
})

export const walletProvidersSchema = apiEnvelope(
  z.object({
    as_of_utc: z.string(),
    providers: z.array(walletProviderSchema)
  })
)

export const walletWatchRowSchema = z.object({
  id: z.string(),
  name: z.string(),
  address: z.string(),
  provider: z.string(),
  chain: z.string(),
  tags: z.array(z.string()).default([]),
  added_at_utc: z.string()
})

export const walletWatchlistSchema = apiEnvelope(
  z.object({
    as_of_utc: z.string(),
    count: z.number(),
    rows: z.array(walletWatchRowSchema)
  })
)

export const walletWatchMutationSchema = apiEnvelope(
  z.object({
    count: z.number(),
    wallet: walletWatchRowSchema.optional(),
    removed: z.string().optional()
  })
)

export const walletDiscoveryRowSchema = z.object({
  address: z.string(),
  provider: z.string(),
  chain: z.string(),
  name: z.string(),
  trade_count: z.number(),
  notional_usd: z.number(),
  symbols: z.array(z.string()).default([]),
  score: z.number(),
  source: z.string()
})

export const walletDiscoverySchema = apiEnvelope(
  z.object({
    provider: z.string(),
    token_symbol: z.string(),
    count: z.number(),
    rows: z.array(walletDiscoveryRowSchema),
    as_of_utc: z.string()
  })
)

export const walletMetricRowSchema = z.object({
  wallet_id: z.string(),
  wallet_name: z.string(),
  address: z.string(),
  provider: z.string(),
  chain: z.string(),
  tags: z.array(z.string()).default([]),
  score: z.number(),
  realized_pnl_usd: z.number(),
  win_rate: z.number(),
  trade_count: z.number(),
  closed_trade_count: z.number(),
  traded_value_usd: z.number(),
  last_activity_ts: z.number(),
  last_activity_utc: z.string().nullable().optional()
})

export const walletMetricsSchema = apiEnvelope(
  z.object({
    as_of_utc: z.string(),
    hours: z.number(),
    count: z.number(),
    rows: z.array(walletMetricRowSchema)
  })
)

export const walletFeedRowSchema = z.object({
  wallet_id: z.string(),
  wallet_name: z.string(),
  address: z.string(),
  provider: z.string(),
  source: z.string(),
  ts: z.number(),
  symbol: z.string(),
  side: z.string(),
  action: z.string(),
  price: z.number(),
  size: z.number(),
  value_usd: z.number(),
  pnl_usd: z.number(),
  tx_hash: z.string()
})

export const walletFeedSchema = apiEnvelope(
  z.object({
    as_of_utc: z.string(),
    count: z.number(),
    hours: z.number(),
    rows: z.array(walletFeedRowSchema)
  })
)

export const walletSignalRowSchema = z.object({
  symbol: z.string(),
  direction: z.string(),
  confidence: z.number(),
  net_score: z.number(),
  buy_score: z.number(),
  sell_score: z.number(),
  buy_wallet_count: z.number(),
  sell_wallet_count: z.number(),
  last_activity_ts: z.number()
})

export const walletSignalsSchema = apiEnvelope(
  z.object({
    as_of_utc: z.string(),
    hours: z.number(),
    count: z.number(),
    rows: z.array(walletSignalRowSchema)
  })
)

export const terminalOverviewRowSchema = z.object({
  symbol: z.string(),
  last_price: z.number(),
  change_pct_24h: z.number(),
  high_price_24h: z.number(),
  low_price_24h: z.number(),
  volume_quote_24h: z.number(),
  funding_rate: z.number(),
  mark_price: z.number(),
  bid_price: z.number(),
  ask_price: z.number(),
  spread_bps: z.number(),
  liquidity_score: z.number()
})

export const terminalOverviewSchema = apiEnvelope(
  z.object({
    as_of_utc: z.string(),
    rows: z.array(terminalOverviewRowSchema),
    breadth: z.object({
      advancers: z.number(),
      decliners: z.number(),
      unchanged: z.number(),
      mean_change_24h: z.number(),
      median_change_24h: z.number(),
      top_gainers: z.array(terminalOverviewRowSchema).default([]),
      top_losers: z.array(terminalOverviewRowSchema).default([])
    }),
    source: z.string()
  })
)

export const terminalDepthLevelSchema = z.object({
  price: z.number(),
  qty: z.number(),
  notional: z.number()
})

export const terminalTradeSchema = z.object({
  ts: z.number(),
  price: z.number(),
  qty: z.number(),
  notional: z.number(),
  side: z.enum(['buy', 'sell'])
})

export const terminalDepthSchema = apiEnvelope(
  z.object({
    symbol: z.string(),
    as_of_utc: z.string(),
    mid_price: z.number(),
    spread_bps: z.number(),
    imbalance_l10: z.number(),
    bids: z.array(terminalDepthLevelSchema),
    asks: z.array(terminalDepthLevelSchema),
    trades: z.array(terminalTradeSchema),
    source: z.string()
  })
)

export const terminalHistoryBarSchema = z.object({
  ts: z.number(),
  open: z.number(),
  high: z.number(),
  low: z.number(),
  close: z.number(),
  volume: z.number()
})

export const terminalHistorySchema = apiEnvelope(
  z.object({
    symbol: z.string(),
    interval: z.string(),
    as_of_utc: z.string(),
    bars: z.array(terminalHistoryBarSchema),
    indicators: z.object({
      ema20: z.array(z.number()),
      ema50: z.array(z.number()),
      rv30: z.array(z.number()),
      vwap: z.array(z.number())
    }),
    analytics: z.object({
      trend_score: z.number(),
      volatility_regime: z.string(),
      momentum_5: z.number(),
      momentum_30: z.number(),
      vwap_distance: z.number(),
      last_price: z.number()
    }),
    source: z.string()
  })
)

export const terminalSymbolsSchema = apiEnvelope(
  z.object({
    rows: z.array(
      z.object({
        symbol: z.string(),
        base_asset: z.string(),
        quote_asset: z.string()
      })
    ),
    count: z.number(),
    source: z.string()
  })
)

export const deepcoinBalanceSchema = z.object({
  currency: z.string(),
  equity: z.number(),
  available: z.number(),
  frozen: z.number(),
  unrealized_pnl: z.number()
})

export const deepcoinPositionSchema = z.object({
  instrument_id: z.string(),
  side: z.string(),
  size: z.number(),
  entry_price: z.number(),
  mark_price: z.number(),
  liquidation_price: z.number(),
  leverage: z.number(),
  unrealized_pnl: z.number(),
  margin_mode: z.string(),
  updated_at_ms: z.number().nullable().optional()
})

export const deepcoinOrderSchema = z.object({
  order_id: z.string(),
  client_order_id: z.string(),
  instrument_id: z.string(),
  side: z.string(),
  status: z.string(),
  order_type: z.string(),
  price: z.number(),
  average_fill_price: z.number(),
  size: z.number(),
  filled_size: z.number(),
  created_at_ms: z.number().nullable().optional(),
  updated_at_ms: z.number().nullable().optional()
})

export const deepcoinFillSchema = z.object({
  trade_id: z.string(),
  order_id: z.string(),
  instrument_id: z.string(),
  side: z.string(),
  price: z.number(),
  size: z.number(),
  fee: z.number(),
  fee_currency: z.string(),
  ts_ms: z.number().nullable().optional()
})

export const deepcoinAccountOverviewSchema = apiEnvelope(
  z.object({
    as_of_utc: z.string(),
    provider: z.string(),
    uid: z.string().nullable().optional(),
    account_label: z.string(),
    inst_type: z.string(),
    rest_base: z.string(),
    private_ws_url: z.string(),
    configured: z.boolean(),
    connected: z.boolean(),
    status: z.string(),
    selected_instrument_id: z.string().nullable().optional(),
    primary_currency: z.string(),
    primary_equity: z.number(),
    primary_available: z.number(),
    primary_frozen: z.number(),
    primary_unrealized_pnl: z.number(),
    balances: z.array(deepcoinBalanceSchema).default([]),
    positions: z.array(deepcoinPositionSchema).default([]),
    recent_orders: z.array(deepcoinOrderSchema).default([]),
    recent_fills: z.array(deepcoinFillSchema).default([]),
    error: z.string().nullable().optional()
  })
)

export const tradingMemoryTagMetricSchema = z.object({
  tag: z.string(),
  trade_count: z.number(),
  net_realized_pnl: z.number()
})

export const tradingMemorySummarySchema = apiEnvelope(
  z.object({
    generated_at: z.string(),
    trade_count: z.number(),
    closed_trade_count: z.number(),
    open_trade_count: z.number(),
    net_realized_pnl: z.number(),
    gross_fees: z.number(),
    win_rate: z.number(),
    avg_realized_pnl: z.number(),
    followed_plan_rate: z.number().nullable().optional(),
    top_setup_tags: z.array(tradingMemoryTagMetricSchema).default([]),
    top_mistake_tags: z.array(tradingMemoryTagMetricSchema).default([])
  })
)

export const tradingMemoryJournalSchema = z.object({
  trade_id: z.string(),
  setup_tag: z.string().nullable().optional(),
  thesis: z.string().nullable().optional(),
  invalidation: z.string().nullable().optional(),
  stop_price: z.number().nullable().optional(),
  target_price: z.number().nullable().optional(),
  confidence: z.number().nullable().optional(),
  emotion: z.string().nullable().optional(),
  followed_plan: z.boolean().nullable().optional(),
  session_tag: z.string().nullable().optional(),
  mistake_tags: z.array(z.string()).default([]),
  notes: z.string().nullable().optional(),
  screenshot_path: z.string().nullable().optional(),
  created_at: z.string(),
  updated_at: z.string()
})

export const tradingMemoryTradeSchema = z.object({
  trade_id: z.string(),
  exchange: z.string(),
  account_label: z.string(),
  symbol: z.string(),
  side: z.string(),
  status: z.string(),
  opened_at: z.string(),
  closed_at: z.string().nullable().optional(),
  entry_price: z.number().nullable().optional(),
  exit_price: z.number().nullable().optional(),
  qty: z.number(),
  realized_pnl: z.number(),
  fees: z.number(),
  scale_in_count: z.number(),
  scale_out_count: z.number(),
  holding_seconds: z.number().nullable().optional(),
  source_event_count: z.number(),
  last_event_id: z.string().nullable().optional(),
  created_at: z.string(),
  updated_at: z.string()
})

export const tradingMemoryReviewEvidenceSchema = z.object({
  key: z.string(),
  value: z.union([z.string(), z.number(), z.boolean(), z.null()]).optional(),
  detail: z.string().nullable().optional()
})

export const tradingMemoryReviewSchema = z.object({
  review_id: z.string(),
  trade_id: z.string(),
  model_name: z.string(),
  summary: z.string(),
  evidence: z.array(tradingMemoryReviewEvidenceSchema).default([]),
  created_at: z.string()
})

export const tradingMemoryAttachmentSchema = z.object({
  attachment_id: z.string(),
  trade_id: z.string(),
  kind: z.string(),
  label: z.string().nullable().optional(),
  timeframe: z.string().nullable().optional(),
  uri: z.string().nullable().optional(),
  note: z.string().nullable().optional(),
  created_at: z.string()
})

export const tradingMemoryTradeListItemSchema = z.object({
  trade: tradingMemoryTradeSchema,
  journal: tradingMemoryJournalSchema.nullable().optional(),
  review_count: z.number()
})

export const tradingMemoryTradeDetailSchema = apiEnvelope(
  z.object({
    trade: tradingMemoryTradeSchema,
    journal: tradingMemoryJournalSchema.nullable().optional(),
    reviews: z.array(tradingMemoryReviewSchema).default([]),
    attachments: z.array(tradingMemoryAttachmentSchema).default([])
  })
)

export const tradingMemoryTradesSchema = apiEnvelope(
  z.object({
    rows: z.array(tradingMemoryTradeListItemSchema),
    count: z.number()
  })
)

export const dailyJournalSchema = z.object({
  session_date: z.string(),
  market_regime: z.string().nullable().optional(),
  session_tags: z.array(z.string()).default([]),
  pre_market_plan: z.string().nullable().optional(),
  post_market_reflection: z.string().nullable().optional(),
  lessons_learned: z.string().nullable().optional(),
  created_at: z.string(),
  updated_at: z.string()
})

export const dailyJournalResponseSchema = apiEnvelope(dailyJournalSchema)

export const dailyTradeMetricsSchema = z.object({
  session_date: z.string(),
  trade_count: z.number(),
  closed_trade_count: z.number(),
  open_trade_count: z.number(),
  win_rate: z.number(),
  net_realized_pnl: z.number(),
  gross_fees: z.number(),
  avg_realized_pnl: z.number(),
  max_drawdown: z.number(),
  total_volume: z.number(),
  gross_notional: z.number().default(0),
  best_trade_pnl: z.number().nullable().optional(),
  worst_trade_pnl: z.number().nullable().optional()
})

export const playbookInsightSchema = z.object({
  title: z.string(),
  detail: z.string(),
  evidence: z.array(z.string()).default([]),
  tone: z.enum(['positive', 'warning', 'neutral'])
})

export const tradingDayListItemSchema = z.object({
  session_date: z.string(),
  label: z.string(),
  metrics: dailyTradeMetricsSchema,
  journal: dailyJournalSchema.nullable().optional()
})

export const tradingMemoryDaysSchema = apiEnvelope(
  z.object({
    rows: z.array(tradingDayListItemSchema),
    count: z.number()
  })
)

export const tradingDayDetailSchema = apiEnvelope(
  z.object({
    session_date: z.string(),
    label: z.string(),
    metrics: dailyTradeMetricsSchema,
    journal: dailyJournalSchema.nullable().optional(),
    trades: z.array(tradingMemoryTradeListItemSchema).default([]),
    top_setup_tags: z.array(tradingMemoryTagMetricSchema).default([]),
    top_mistake_tags: z.array(tradingMemoryTagMetricSchema).default([]),
    playbook_insights: z.array(playbookInsightSchema).default([])
  })
)

export const expectancyMetricSchema = z.object({
  label: z.string(),
  trade_count: z.number(),
  win_rate: z.number(),
  net_realized_pnl: z.number(),
  avg_realized_pnl: z.number()
})

export const heatmapCellSchema = z.object({
  label: z.string(),
  trade_count: z.number(),
  win_rate: z.number(),
  net_realized_pnl: z.number()
})

export const equityCurvePointSchema = z.object({
  session_date: z.string(),
  day_pnl: z.number(),
  cumulative_pnl: z.number()
})

export const tradingMemoryAnalyticsSchema = apiEnvelope(
  z.object({
    generated_at: z.string(),
    equity_curve: z.array(equityCurvePointSchema).default([]),
    setup_expectancy: z.array(expectancyMetricSchema).default([]),
    session_expectancy: z.array(expectancyMetricSchema).default([]),
    weekday_heatmap: z.array(heatmapCellSchema).default([]),
    playbook_insights: z.array(playbookInsightSchema).default([])
  })
)

export const tradingMemorySyncReportSchema = apiEnvelope(
  z.object({
    connector: z.string(),
    account_label: z.string(),
    synced_at: z.string(),
    inst_id: z.string().nullable().optional(),
    orders_scanned: z.number(),
    fills_scanned: z.number(),
    raw_event_count: z.number(),
    upserted_trade_count: z.number(),
    closed_trade_count: z.number(),
    open_trade_count: z.number(),
    warnings: z.array(z.string()).default([])
  })
)

export const tradingMemorySnapshotBackfillReportSchema = apiEnvelope(
  z.object({
    timeframe: z.string(),
    requested_count: z.number(),
    processed_count: z.number(),
    generated_count: z.number(),
    skipped_count: z.number(),
    failed_count: z.number(),
    trade_ids: z.array(z.string()).default([]),
    warnings: z.array(z.string()).default([]),
    generated_at: z.string()
  })
)

export const optimizeStreamEventSchema = z.discriminatedUnion('type', [
  z.object({
    version: z.literal(API_VERSION),
    type: z.literal('meta'),
    total: z.number()
  }).passthrough(),
  z.object({
    version: z.literal(API_VERSION),
    type: z.literal('heartbeat'),
    completed: z.number().optional(),
    total: z.number().optional(),
    progress: z.number().optional(),
    active: z.number().optional(),
    elapsed_s: z.number().optional()
  }).passthrough(),
  z.object({
    version: z.literal(API_VERSION),
    type: z.literal('batch'),
    runs: z.array(optimizationRunSchema),
    completed: z.number(),
    total: z.number(),
    progress: z.number(),
    best: optimizationRunSchema.nullable().optional()
  }).passthrough(),
  z.object({
    version: z.literal(API_VERSION),
    type: z.literal('complete'),
    best: optimizationRunSchema.nullable().optional(),
    completed: z.number().optional(),
    total: z.number().optional()
  }).passthrough(),
  z.object({
    version: z.literal(API_VERSION),
    type: z.literal('error'),
    message: z.string()
  }).passthrough()
])



export const runSummarySchema = z.object({
  run_id: z.string(),
  type: z.string().nullable().optional(),
  strategy: z.string().nullable().optional(),
  symbol: z.string().nullable().optional(),
  tf: z.string().nullable().optional(),
  start: z.string().nullable().optional(),
  end: z.string().nullable().optional(),
  created_at: z.string().nullable().optional(),
  metrics: z.record(z.any()).optional().default({})
})

export const runListSchema = apiEnvelope(
  z.object({
    runs: z.array(runSummarySchema)
  })
)

export const runDetailSchema = apiEnvelope(
  z.object({
    run_id: z.string(),
    config: z.record(z.any()).optional().default({}),
    metrics: z.record(z.any()).optional().default({})
  })
)
