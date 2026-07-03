# Smart Wallet Tracking Research (2026-02-09)

This document summarizes the smart-wallet platforms and API surfaces reviewed for integrating wallet discovery, performance tracking, and trade-following into `Cz_Terminal`.

## Scope
- Cross-check public REST/WebSocket/API docs.
- Prioritize providers that expose address-level activity (fills/trades/transfers/portfolio).
- Include both English and non-English documentation sources.

## Sources Reviewed

### 1) Hyperliquid (public, no key for user fills)
- Docs: https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint
- Docs (WebSocket): https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/websocket/subscriptions
- Useful for:
  - `userFills` / `userFillsByTime` via `/info`
  - Real wallet-level trading activity
- Integration status: Implemented as primary live provider.

### 2) Nansen Smart Money API (paid key)
- Docs: https://docs.nansen.ai/api/smart-money/perp-trades
- Docs (DEX trades): https://docs.nansen.ai/api/smart-money/dex-trades
- Useful for:
  - Smart-money wallet discovery from perp/DEX flow
  - Labeled wallet metadata (`trader_address_label`)
- Integration status: Implemented discovery/feed path when `NANSEN_API_KEY` is provided.

### 3) Arkham Intel API (paid key, entity intelligence)
- Docs root: https://docs.intel.arkm.com/
- API reference: https://docs.intel.arkm.com/api-reference/introduction
- Useful for:
  - Address/entity intelligence and transfer monitoring
  - WS stream support
- Integration status: Added as researched provider in catalog; full connector left as next step after key + endpoint-plan finalization.

### 4) DeBank OpenAPI (paid `AccessKey`)
- Readme: https://docs.cloud.debank.com/en/readme/api-pro-reference/readme
- User API: https://docs.cloud.debank.com/en/readme/api-pro-reference/user
- Useful for:
  - Multi-chain portfolio totals
  - User history/protocol positions
- Integration status: Implemented optional connector path (env `DEBANK_ACCESS_KEY`).

### 5) Ethplorer API (freemium)
- Docs: https://github.com/EverexIO/Ethplorer/wiki/ethplorer-api
- Useful for:
  - EVM address token holdings/history with `freekey` (rate-limited)
- Integration status: Implemented optional connector path (defaults to `freekey`).

### 6) Etherscan V2 API (freemium key)
- Tx list endpoint: https://docs.etherscan.io/api-reference/endpoint/txlist
- Useful for:
  - Direct address tx stream + transfer history
- Integration status: Implemented optional connector path (`ETHERSCAN_API_KEY`).

### 7) Solscan Pro API (paid)
- Coverage/docs: https://docs.solscan.io/solscan-pro-api-data-coverage
- Useful for:
  - Solana wallet portfolio and tx endpoints
- Integration status: cataloged for expansion.

### 8) ChainInsight API (Chinese docs, KOL/smart-money focus)
- Docs (CN): https://chaininsight-3.gitbook.io/api/documentation
- Useful for:
  - Wallet tags, KOL flows, push API streams
- Integration status: cataloged for expansion (non-English source included).

## Practical Findings
- Truly high-quality “smart money” discovery APIs are mostly paid (Nansen, Arkham, DeBank, Solscan Pro).
- The best public/no-key wallet trade-following surface for derivatives is Hyperliquid.
- For EVM, Ethplorer + Etherscan provide useful fallback coverage with lower signal quality than paid intelligence providers.
- Non-English smart-wallet APIs exist (e.g., ChainInsight CN docs), but usually require commercial access and onboarding.

## Integration Strategy Used
- Production-ready right now:
  - Hyperliquid wallet feeds and performance scoring.
  - Watchlist persistence + ranking + copy-style signal generation.
- Optional upgrade paths:
  - Nansen discovery and smart-wallet import when key present.
  - DeBank/Etherscan/Ethplorer enrichment for address-level coverage.

