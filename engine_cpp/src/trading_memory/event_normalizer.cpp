#include "bmxbt/trading_memory/event_normalizer.hpp"

#include <cmath>

namespace bmxbt::trading_memory {

NormalizedExecutionEvent EventNormalizer::normalize(NormalizedExecutionEvent event) const {
    if (event.account_label.empty()) {
        event.account_label = "default";
    }
    if (event.exchange.empty()) {
        event.exchange = "unknown";
    }
    if (event.quantity < 0.0) {
        event.quantity = std::abs(event.quantity);
        if (event.side == ExecutionSide::Buy) {
            event.side = ExecutionSide::Sell;
        } else if (event.side == ExecutionSide::Sell) {
            event.side = ExecutionSide::Buy;
        }
    }
    if (event.kind == EventKind::Unknown && event.quantity > 0.0 && event.price > 0.0) {
        event.kind = EventKind::Fill;
    }
    return event;
}

std::string EventNormalizer::make_trade_id(const NormalizedExecutionEvent& event) const {
    if (!event.position_id.empty()) {
        return event.exchange + ":" + event.account_label + ":" + event.symbol + ":" +
               event.position_id;
    }
    if (!event.order_id.empty()) {
        return event.exchange + ":" + event.account_label + ":" + event.symbol + ":" +
               event.order_id;
    }
    return event.exchange + ":" + event.account_label + ":" + event.symbol + ":" +
           event.event_id;
}

}  // namespace bmxbt::trading_memory
