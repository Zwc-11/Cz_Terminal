const actions = [
  {
    id: 'help',
    key: 'F1',
    label: 'HELP',
    command: 'HELP',
    description: 'Shortcut list and examples',
    keywords: ['help', '?']
  },
  {
    id: 'watch',
    key: 'F2',
    label: 'JRNL',
    command: 'JRNL',
    description: 'Trading journal workspace',
    keywords: ['journal', 'jrnl', 'trades']
  },
  {
    id: 'backtest',
    key: 'F3',
    label: 'BTST',
    command: 'BTST',
    description: 'Backtesting terminal',
    keywords: ['backtest', 'btst']
  },
  {
    id: 'strategy',
    key: 'F4',
    label: 'STRAT',
    command: 'STRAT',
    description: 'Strategy editor',
    keywords: ['strategy', 'strat']
  },
  {
    id: 'runs',
    key: 'F5',
    label: 'RUNS',
    command: 'RUNS',
    description: 'Run history',
    keywords: ['runs', 'history']
  },
  {
    id: 'orderbook',
    key: 'F6',
    label: 'OB',
    command: 'OB',
    description: 'Order book / ladder',
    keywords: ['orderbook', 'ob', 'ladder']
  },
  {
    id: 'timesales',
    key: 'F7',
    label: 'TS',
    command: 'TS',
    description: 'Time & Sales',
    keywords: ['time', 'sales', 'ts']
  },
  {
    id: 'equity',
    key: 'F8',
    label: 'EQ',
    command: 'EQ',
    description: 'Equity / metrics',
    keywords: ['equity', 'metrics', 'eq']
  },
  {
    id: 'logs',
    key: 'F9',
    label: 'LOG',
    command: 'LOG',
    description: 'Logs / console',
    keywords: ['logs', 'console']
  },
  {
    id: 'settings',
    key: 'F10',
    label: 'SETTINGS',
    command: 'SETTINGS',
    description: 'Preferences and endpoints',
    keywords: ['settings', 'prefs']
  }
]

const functionKeyMap = actions.reduce((acc, item) => {
  acc[item.key] = item.id
  return acc
}, {})

const ctrlAltMap = {
  '1': 'help',
  '2': 'watch',
  '3': 'backtest',
  '4': 'strategy',
  '5': 'runs',
  '6': 'orderbook',
  '7': 'timesales',
  '8': 'equity',
  '9': 'logs',
  '0': 'settings'
}

const panelTitles = {
  help: 'Help',
  watch: 'Watchlist',
  backtest: 'Backtest',
  strategy: 'Strategy Editor',
  runs: 'Run History',
  orderbook: 'Order Book / Ladder',
  timesales: 'Time & Sales',
  equity: 'Equity & Metrics',
  logs: 'Logs',
  settings: 'Settings'
}

export const PANEL_ACTIONS = actions
export const FUNCTION_KEY_MAP = functionKeyMap
export const CTRL_ALT_MAP = ctrlAltMap
export const PANEL_TITLES = panelTitles
