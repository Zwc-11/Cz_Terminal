#pragma once

#include <vector>

#include "bmxbt/trading_memory/types.hpp"

namespace bmxbt::trading_memory {

class RulesEngine {
public:
    std::vector<RuleViolation> evaluate(
        const TradeLifecycle& trade,
        const RuleContext& context
    ) const;
};

}  // namespace bmxbt::trading_memory
