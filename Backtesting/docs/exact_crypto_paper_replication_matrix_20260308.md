# Exact Crypto Paper Replication Matrix

Date: 2026-03-08

Purpose: document which requested research papers can be replicated exactly with the
current local market-data universe and which cannot.

Current local universe observed under `data/lake` and `data/cache/bars`:

- `BTCUSDT`
- `ETHUSDT`
- `SOLUSDT`

This matters because several requested papers are not single-asset BTC strategies.
They are cross-asset, cross-sectional, or stock-plus-crypto strategies.

## Requested papers

### 1. Copula-based trading of cointegrated cryptocurrency Pairs
- Source:
  - `https://link.springer.com/article/10.1186/s40854-024-00702-7`
  - `https://jfin-swufe.springeropen.com/articles/10.1186/s40854-024-00702-7`
- Paper type:
  - crypto-only
  - pair trading / statistical arbitrage
- Natural data requirement:
  - multiple cryptocurrencies
  - 5-minute data in the reported implementation
  - cointegration test plus copula-based mispricing signal
- Exact replication status with current local data:
  - partially feasible
- Why only partial:
  - exact paper replication requires a larger candidate universe for pair selection
  - local data currently exposes only three symbols
  - we can still run a reduced-universe version over `BTCUSDT`, `ETHUSDT`, `SOLUSDT`
- What is still faithful:
  - pair-selection logic
  - cointegration test
  - copula signal
  - pair entry/exit on mispricing threshold
- What is not fully faithful with current data:
  - the paper's broader search space across many coin pairs

### 2. Tech titans and crypto giants: Mutual returns predictability and trading strategy implications
- Source:
  - `https://www.sciencedirect.com/science/article/pii/S1042443124001756`
- Paper type:
  - not crypto-only
  - cross-market predictability between U.S. tech stocks and crypto
- Natural data requirement:
  - crypto prices
  - U.S. stock / semiconductor / Nvidia / tech-sector data
  - dollar and treasury control variables
- Exact replication status with current user rule:
  - not feasible
- Why:
  - user explicitly restricted the work to crypto-only
  - the paper is not crypto-only by construction

### 3. Dynamic Grid Trading Strategy: From Zero Expectation to Market Outperformance
- Source:
  - `https://arxiv.org/abs/2506.11921`
- Paper type:
  - crypto-only
  - dynamic grid / inventory strategy
- Natural data requirement:
  - single asset is acceptable
  - minute-level data is acceptable
- Exact replication status with current local data:
  - feasible
- Notes:
  - this is the cleanest exact-fit paper for a single-asset BTC replay
  - it should be implemented directly on BTC first, then replayed with event-time fills

### 4. Cryptocurrency momentum has (not) its moments
- Source:
  - `https://link.springer.com/article/10.1007/s11408-025-00474-9`
- Paper type:
  - crypto-only
  - cross-sectional long/short momentum portfolio
  - volatility-managed momentum
- Natural data requirement:
  - a large-cap cryptocurrency universe
  - weekly sorting / formation / holding logic
  - long winners, short losers
  - volatility scaling overlay
- Exact replication status with current local data:
  - not feasible
- Why:
  - the local universe has only three coins
  - the paper is a portfolio sort, not a single-BTC timing strategy
  - forcing it into `BTC 1m/5m/15m` would no longer be the paper

### 5. Nonlinear relationship between cryptocurrency returns and price sensitivity to market uncertainty
- Source:
  - `https://www.sciencedirect.com/science/article/pii/S1544612324010468`
- Paper type:
  - crypto-only asset universe, but not crypto-only feature set
  - cross-sectional uncertainty-risk sorted portfolios
- Natural data requirement:
  - many cryptocurrencies
  - uncertainty beta estimation against market uncertainty proxy
  - weekly portfolio sorts
- Exact replication status with current local data:
  - not feasible
- Why:
  - the local universe is too small for a portfolio-sort paper
  - the signal is built from cross-sectional sorting by uncertainty sensitivity, not single-BTC direction

## What went wrong in the previous run

The prior `crypto_only_papers` runner was not an implementation of the paper list
above. It mixed:

- one dynamic-grid strategy
- one adaptive dual-moving-average paper
- three indicator timing rules from a different Sensors paper

That bundle is a legacy prototype. It is not the ranked-paper set.

## Correct path forward

### Exact with current data
- `dynamic_grid_2506_11921` on BTC
- reduced-universe `copula_pairs_cryptocurrency` on BTC/ETH/SOL

### Not exact until the local universe is expanded
- volatility-managed crypto momentum
- uncertainty-risk sorted crypto portfolio

### Not allowed under current user rule
- tech titans -> crypto predictability

## Engineering rule

From this point on:

- call something `exact paper replication` only if the asset universe, signal
  construction, and portfolio formation match the paper
- call something `paper-inspired` if we port the logic into a different setup
- do not present reduced-universe or single-asset approximations as the paper
