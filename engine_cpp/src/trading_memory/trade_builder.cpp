#include "bmxbt/trading_memory/trade_builder.hpp"

#include <algorithm>
#include <cmath>

namespace bmxbt::trading_memory {

namespace {

TradeDirection direction_from_signed(double signed_quantity) {
    if (signed_quantity > 0.0) {
        return TradeDirection::Long;
    }
    if (signed_quantity < 0.0) {
        return TradeDirection::Short;
    }
    return TradeDirection::Flat;
}

}  // namespace

void TradeBuilder::reset() noexcept {
    active_trade_.reset();
    open_quantity_ = 0.0;
}

double TradeBuilder::signed_quantity(const NormalizedExecutionEvent& event) const noexcept {
    if (event.side == ExecutionSide::Buy) {
        return event.quantity;
    }
    if (event.side == ExecutionSide::Sell) {
        return -event.quantity;
    }
    return 0.0;
}

double TradeBuilder::realized_exit_pnl(
    double close_quantity,
    double exit_price,
    double explicit_realized_pnl
) const noexcept {
    if (explicit_realized_pnl != 0.0) {
        return explicit_realized_pnl;
    }
    if (!active_trade_.has_value()) {
        return 0.0;
    }
    const double entry_price = active_trade_->entry_price;
    if (active_trade_->direction == TradeDirection::Long) {
        return close_quantity * (exit_price - entry_price);
    }
    if (active_trade_->direction == TradeDirection::Short) {
        return close_quantity * (entry_price - exit_price);
    }
    return 0.0;
}

void TradeBuilder::open_trade(
    const NormalizedExecutionEvent& event,
    double quantity,
    double fee
) {
    active_trade_ = TradeLifecycle{};
    active_trade_->trade_id = event.symbol + ":" + std::to_string(++trade_sequence_);
    active_trade_->exchange = event.exchange;
    active_trade_->account_label = event.account_label;
    active_trade_->symbol = event.symbol;
    active_trade_->direction = direction_from_signed(signed_quantity(event));
    active_trade_->status = TradeStatus::Open;
    active_trade_->opened_at = event.event_ts;
    active_trade_->quantity = quantity;
    active_trade_->entry_price = event.price;
    active_trade_->fees = fee;
    active_trade_->source_event_count = 1;
    active_trade_->last_event_id = event.event_id;
    open_quantity_ = quantity;
}

std::optional<TradeLifecycle> TradeBuilder::apply(const NormalizedExecutionEvent& event) {
    if (event.kind != EventKind::Fill || event.quantity <= 0.0 || event.price <= 0.0) {
        return std::nullopt;
    }

    const double signed_qty = signed_quantity(event);
    if (signed_qty == 0.0) {
        return std::nullopt;
    }

    if (!active_trade_.has_value()) {
        open_trade(event, std::abs(signed_qty), event.fee);
        return std::nullopt;
    }

    const double active_signed_qty =
        active_trade_->direction == TradeDirection::Long ? open_quantity_ : -open_quantity_;

    if (active_signed_qty * signed_qty > 0.0) {
        const double add_qty = std::abs(signed_qty);
        const double new_open_qty = open_quantity_ + add_qty;
        active_trade_->entry_price =
            ((active_trade_->entry_price * open_quantity_) + (event.price * add_qty)) /
            new_open_qty;
        active_trade_->quantity = std::max(active_trade_->quantity, new_open_qty);
        active_trade_->fees += event.fee;
        active_trade_->scale_in_count += 1;
        active_trade_->source_event_count += 1;
        active_trade_->last_event_id = event.event_id;
        open_quantity_ = new_open_qty;
        return std::nullopt;
    }

    const double close_qty = std::min(open_quantity_, std::abs(signed_qty));
    const double residual_qty = std::max(std::abs(signed_qty) - close_qty, 0.0);
    const double fee_ratio = event.quantity > 0.0 ? close_qty / event.quantity : 1.0;
    const double close_fee = event.fee * fee_ratio;
    const double open_fee = event.fee - close_fee;

    active_trade_->realized_pnl += realized_exit_pnl(close_qty, event.price, event.realized_pnl);
    active_trade_->fees += close_fee;
    active_trade_->exit_price = event.price;
    active_trade_->scale_out_count += 1;
    active_trade_->source_event_count += 1;
    active_trade_->last_event_id = event.event_id;
    open_quantity_ -= close_qty;

    if (open_quantity_ > 0.0) {
        active_trade_->source_event_count += 0;
        return std::nullopt;
    }

    TradeLifecycle closed_trade = *active_trade_;
    closed_trade.status = TradeStatus::Closed;
    closed_trade.closed_at = event.event_ts;
    active_trade_.reset();
    open_quantity_ = 0.0;

    if (residual_qty > 0.0) {
        NormalizedExecutionEvent residual_event = event;
        residual_event.quantity = residual_qty;
        residual_event.fee = open_fee;
        residual_event.realized_pnl = 0.0;
        open_trade(residual_event, residual_qty, open_fee);
    }

    return closed_trade;
}

}  // namespace bmxbt::trading_memory
