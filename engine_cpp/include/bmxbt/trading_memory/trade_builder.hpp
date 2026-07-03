#pragma once

#include <optional>

#include "bmxbt/trading_memory/types.hpp"

namespace bmxbt::trading_memory {

class TradeBuilder {
public:
    std::optional<TradeLifecycle> apply(const NormalizedExecutionEvent& event);
    const std::optional<TradeLifecycle>& active_trade() const noexcept { return active_trade_; }
    void reset() noexcept;

private:
    void open_trade(const NormalizedExecutionEvent& event, double quantity, double fee);
    double signed_quantity(const NormalizedExecutionEvent& event) const noexcept;
    double realized_exit_pnl(
        double close_quantity,
        double exit_price,
        double explicit_realized_pnl
    ) const noexcept;

    std::optional<TradeLifecycle> active_trade_;
    double open_quantity_ = 0.0;
    std::uint64_t trade_sequence_ = 0;
};

}  // namespace bmxbt::trading_memory
