#include "bmxbt/trading_memory/rules_engine.hpp"

namespace bmxbt::trading_memory {

std::vector<RuleViolation> RulesEngine::evaluate(
    const TradeLifecycle& trade,
    const RuleContext& context
) const {
    std::vector<RuleViolation> violations;

    if (context.max_size_ratio > 1.0) {
        violations.push_back(
            {"size_limit_broken", "Position size exceeded the allowed plan ratio."}
        );
    }

    if (context.in_cooldown) {
        violations.push_back(
            {"cooldown_broken", "Trade was opened while cooldown protection was active."}
        );
    }

    if (!context.followed_playbook) {
        violations.push_back(
            {"playbook_deviation", "Trade metadata indicates the playbook was not followed."}
        );
    }

    if (context.consecutive_losses >= 2 && trade.scale_in_count > 0) {
        violations.push_back(
            {
                "loss_streak_add",
                "Trade added size while already in a multi-loss streak.",
            }
        );
    }

    if (context.planned_stop_distance_bps <= 0.0) {
        violations.push_back(
            {"missing_invalidation", "Trade was missing a planned stop or invalidation distance."}
        );
    }

    return violations;
}

}  // namespace bmxbt::trading_memory
