#pragma once

#include <string>

#include "bmxbt/trading_memory/types.hpp"

namespace bmxbt::trading_memory {

class EventNormalizer {
public:
    NormalizedExecutionEvent normalize(NormalizedExecutionEvent event) const;
    std::string make_trade_id(const NormalizedExecutionEvent& event) const;
};

}  // namespace bmxbt::trading_memory
