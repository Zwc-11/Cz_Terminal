# Strategy: Lasso-Type Factor Model (10.1016/j.ribaf.2026.103298)

## Implementation Mapping
- Core factors from paper summary integrated explicitly:
  - `MKT`
  - `MOM2`
  - `RMOM`
- Additional anomaly-style factors are included in a factor library.
- Model: `LassoCV` to select predictive factors.
- Signal: thresholded prediction into long/short/flat.
- Execution: replay engine trade-by-trade fills.

## Notes
- The published journal article is paywalled in this environment; implementation uses the available abstract/working-paper summary and enforces inclusion of the paper’s reported core factors.
