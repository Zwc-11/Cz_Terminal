# Exact Paper Method Specs

Date: 2026-03-08

Purpose: freeze the actual source-method details before writing any more strategy
code. If an implementation diverges from these specs, it is not a paper
replication.

## 1. Dynamic Grid Trading Strategy: From Zero Expectation to Market Outperformance

Source:
- `https://arxiv.org/abs/2506.11921`
- HTML mirror used for method extraction:
  `https://ar5iv.labs.arxiv.org/html/2506.11921v1`
- linked code repository from the paper page:
  `https://github.com/colachenkc/Dynamic-Grid-Trading`

Paper-extracted method:
- asset universe:
  - BTC and ETH
- data:
  - Binance spot klines
  - 1-minute candles
  - sample: January 2021 to July 2024
- execution assumption:
  - no more than one transaction per minute
- fee model:
  - `0.0008`
  - described as Level 1 maker fee on OKX
- parameters explored:
  - `grid size`
  - `grid numbers half`
- grid geometry:
  - geometric grid around a central price
- state logic:
  - if price rises and crosses a grid level, sell a fraction of held crypto
  - if price falls and crosses a grid level, spend a fraction of held USDT to buy crypto
- termination rule of static grid:
  - terminate when price exceeds upper limit or falls below lower limit
- DGT modification:
  - do not stop permanently at the boundary
  - when price breaks above upper limit:
    - recover initial capital
    - reinvest into the next grid centered at the current price
  - when price breaks below lower limit:
    - hold the crypto
    - use realized arbitrage profits as principal for the new grid
    - recenter grid at the current price
- reported evaluation metrics:
  - IRR
  - MDD

Paper-extracted lines:
- ar5iv lines 121-123, 160-166
- ar5iv lines 44-50

Implementation guardrail:
- this is a spot grid paper, not a perpetual futures directional signal paper
- if we run it in our event-driven system, the implementation must preserve:
  - one-step-per-minute grid logic
  - reset-and-recenter wallet logic
  - fee assumption

## 2. Copula-based trading of cointegrated cryptocurrency Pairs

Source:
- `https://link.springer.com/article/10.1186/s40854-024-00702-7`
- full-text host:
  `https://jfin-swufe.springeropen.com/articles/10.1186/s40854-024-00702-7`

Paper-extracted method:
- asset universe:
  - BTCUSDT as reference asset
  - 19 altcoins
- data:
  - 5-minute level data
- cycle structure:
  - one month cycle
  - 3 weeks formation
  - 1 week trading
  - 104 rolling cycles
- spread definition:
  - `S_t^i = BTCUSDT_t - beta_i * P_t^i`
- selection logic:
  - identify stationary spread processes using:
    - Engle-Granger two-step test
    - KSS nonlinear cointegration test
  - among eligible spreads, compute Kendall's Tau
  - select the two altcoins with highest Kendall's Tau with BTCUSDT
- pair traded:
  - not coin-vs-coin directly
  - pair of spreads, each containing BTCUSDT as intermediary
- marginal fitting:
  - candidate marginals include:
    - Gaussian
    - Student-t
    - Cauchy
  - choose by AIC
- copula fitting:
  - fit candidate copulas to transformed uniforms
  - choose by AIC
- reference-asset copula signal:
  - entry threshold `alpha_1 = 10%, 15%, 20%`
  - exit threshold `alpha_2 = 10%`
- comparison baselines in the paper:
  - cointegration z-score strategy:
    - entry `+-2`
    - exit `+-1`
    - lookback `1 day = 24h`
  - return-based copula
  - level-based copula
- test assumptions:
  - if fewer than two stationary spread processes are found, do not trade that week
  - positions opened during the trading week are closed at the end of that week
  - ADF significance level `10%`
  - KSS asymptotic critical value at `10%` is `-1.92`
  - transaction fees included in all calculations

Paper-extracted lines:
- full text lines 347-366
- full text lines 389-401

Implementation guardrail:
- this is a multi-asset spread-pair paper
- reducing the universe to only BTC/ETH/SOL is not the full paper

## 3. Cryptocurrency momentum has (not) its moments

Source:
- `https://link.springer.com/article/10.1007/s11408-025-00474-9`

Paper-extracted method:
- asset universe:
  - top 30 cryptocurrencies by market capitalization
  - the top-30 set is redefined at the end of December of each year
- data:
  - weekly observations
  - sample from first week of January 2016 to fourth week of December 2023
- plain momentum construction:
  - sort into quintiles
  - long portfolio group 5 winners
  - short portfolio group 1 losers
  - equal-weighted zero-cost portfolio
  - formation period:
    - `1 month`
  - skip:
    - `1 trading day`
  - holding period:
    - `1 week ahead`
  - rebalance:
    - weekly at the beginning of each week
- risk-managed momentum:
  - `r_rm_mom = (c / sigma_hat_t,j) * r_mom_t`
  - `sigma_hat_t,j = sqrt(sum_{k=1..j} (r_mom_{t-k}^2) / j)`
  - `j in {4, 8, 12}`
  - `c = 10`
- reported findings:
  - plain strategy overall sample:
    - `0.90%` per week, insignificant
  - sample ending July 2020:
    - `1.74%` per week
  - risk-managed:
    - `1.86%` per week for `j=8`
    - `2.40%` per week for `j=4`
  - risk-adjusted alpha:
    - `0.76%` to `1.69%` per week

Paper-extracted lines:
- springer lines 162-175
- springer lines 192-221

Implementation guardrail:
- this is a weekly cross-sectional long/short portfolio paper
- converting it to BTC-only intraday momentum would not be the paper

## 4. Nonlinear relationship between cryptocurrency returns and price sensitivity to market uncertainty

Source:
- `https://www.sciencedirect.com/science/article/pii/S1544612324010468`

Accessible primary-source extraction available from source summary:
- sample:
  - June 2018 to February 2023
- signal concept:
  - sort cryptocurrencies by sensitivity to unexpected changes in market uncertainty
  - uncertainty is measured using U.S. stock market volatility
  - paper summary explicitly refers to `VIX betas`
- portfolio result:
  - cryptocurrencies with intermediate uncertainty risk earn
    `5.73% higher weekly risk-adjusted returns`
    than low- and high-risk groups
- robustness checks:
  - two-pass cross-sectional regressions
  - various quantile portfolios
  - alternative risk factors
- controls mentioned:
  - market
  - size
  - reversal
  - liquidity

Implementation guardrail:
- this is a cross-sectional asset-pricing / sorted-portfolio paper
- exact replication requires:
  - broad crypto universe
  - weekly portfolio sorts by estimated uncertainty beta
  - the same factor-control framework
- it is not a single-BTC timing rule

## 5. Tech titans and crypto giants: Mutual returns predictability and trading strategy implications

Source:
- `https://www.sciencedirect.com/science/article/pii/S1042443124001756`

Accessible primary-source extraction:
- markets:
  - S&P 500 and technology-sector / semiconductor / Nvidia series
  - BTC, ETH, DOGE
- methodology:
  - cross-quantilogram / partial cross-quantilogram predictability
  - controls include U.S. dollar and treasury markets
- backtest period for strategy section:
  - January 1, 2023 to February 8, 2024
- strategy framing from source text:
  - strategy 1:
    - allocate 100% of portfolio to each cryptocurrency
    - trade based on signals generated by S&P 500
  - strategy 2:
    - allocate 100% of portfolio to each S&P 500 index
    - trade based on signals generated by BTC
- benchmark:
  - always-long hold from beginning to end of test period
- metrics:
  - Sharpe
  - Sortino
  - VaR 95%
  - CVaR 95%
  - max drawdown

Implementation guardrail:
- this paper is not crypto-only
- exact replication requires stock data and macro control series

## Engineering rule

No more generic TA substitutions.

For every paper run:
- preserve the source asset universe
- preserve the source rebalance horizon
- preserve the source signal formula
- preserve the source cost model where disclosed
- explicitly label any reduced-universe or portability test as `paper-inspired`,
  not `exact`
