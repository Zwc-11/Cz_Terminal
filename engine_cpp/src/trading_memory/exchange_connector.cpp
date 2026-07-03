#include "bmxbt/trading_memory/exchange_connector.hpp"

namespace bmxbt::trading_memory {

std::string DeepcoinConnector::name() const {
    return "deepcoin";
}

void DeepcoinConnector::backfill_private_events(
    TimestampMs start_ts,
    TimestampMs end_ts,
    std::vector<NormalizedExecutionEvent>& out
) {
    (void)start_ts;
    (void)end_ts;
    out.clear();
}

bool DeepcoinConnector::supports_private_stream() const noexcept {
    return true;
}

void DeepcoinConnector::subscribe_private_stream(PrivateEventSink& sink) {
    (void)sink;
}

}  // namespace bmxbt::trading_memory
