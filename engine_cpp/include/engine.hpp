#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace bmxbt {

enum class EventType : uint8_t {
    Trade = 1,
    Snapshot = 2,
};

enum class OrderType : uint8_t {
    Market = 1,
    Limit = 2,
};

enum class OrderStatus : uint8_t {
    Pending = 1,
    Open = 2,
    Partial = 3,
    Filled = 4,
    Cancelled = 5,
};

#pragma pack(push, 1)
struct EventRecord {
    uint64_t ts;
    EventType type;
    int8_t side;
    uint16_t reserved;
    float price;
    float qty;
};
#pragma pack(pop)

struct BookLevel {
    float price;
    float qty;
};

struct Bar {
    uint64_t ts;
    float open;
    float high;
    float low;
    float close;
    float volume;
};

struct OrderRequest {
    int side;
    OrderType type;
    float qty;
    float price;
};

enum class CommandType : uint8_t {
    New = 1,
    Cancel = 2,
    Replace = 3,
};

struct StrategyCommand {
    CommandType type = CommandType::New;
    uint64_t order_id = 0;
    OrderRequest order{};
    float new_qty = 0.0f;
    float new_price = 0.0f;
};

struct Fill {
    uint64_t ts;
    int side;
    float qty;
    float price;
    float fee;
};

class IStrategy {
public:
    virtual ~IStrategy() = default;
    virtual std::vector<StrategyCommand> on_bar(const Bar& bar) = 0;
};

}  // namespace bmxbt
