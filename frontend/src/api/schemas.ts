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
    positions: z.array(positionRowSchema).default([])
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

export const runStatusSchema = apiEnvelope(
  z.object({
    active: z.boolean(),
    id: z.string().nullable().optional(),
    progress: z.number(),
    eventsPerSec: z.number()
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
