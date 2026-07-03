#pragma once

#include <cstdint>
#include <optional>
#include <string>
#include <vector>

namespace bmxbt::trading_memory {

using TimestampMs = std::int64_t;

enum class EventKind : std::uint8_t {
    Unknown = 0,
    OrderAccepted = 1,
    Fill = 2,
    PositionSnapshot = 3,
    Fee = 4,
    Cancelled = 5,
};

enum class ExecutionSide : std::uint8_t {
    Unknown = 0,
    Buy = 1,
    Sell = 2,
};

enum class TradeDirection : std::uint8_t {
    Flat = 0,
    Long = 1,
    Short = 2,
};

enum class TradeStatus : std::uint8_t {
    Open = 1,
    Closed = 2,
};

struct NormalizedExecutionEvent {
    std::string event_id;
    std::string exchange;
    std::string account_label;
    std::string symbol;
    EventKind kind = EventKind::Unknown;
    ExecutionSide side = ExecutionSide::Unknown;
    TimestampMs event_ts = 0;
    std::string order_id;
    std::string position_id;
    double price = 0.0;
    double quantity = 0.0;
    double fee = 0.0;
    double realized_pnl = 0.0;
    double leverage = 0.0;
};

struct TradeLifecycle {
    std::string trade_id;
    std::string exchange;
    std::string account_label;
    std::string symbol;
    TradeDirection direction = TradeDirection::Flat;
    TradeStatus status = TradeStatus::Open;
    TimestampMs opened_at = 0;
    std::optional<TimestampMs> closed_at;
    double quantity = 0.0;
    double entry_price = 0.0;
    double exit_price = 0.0;
    double realized_pnl = 0.0;
    double fees = 0.0;
    int scale_in_count = 0;
    int scale_out_count = 0;
    int source_event_count = 0;
    std::string last_event_id;
};

struct RuleContext {
    double max_size_ratio = 0.0;
    int consecutive_losses = 0;
    double planned_stop_distance_bps = 0.0;
    bool in_cooldown = false;
    bool followed_playbook = true;
};

struct RuleViolation {
    std::string code;
    std::string message;
};

}  // namespace bmxbt::trading_memory
