#include "engine.hpp"

#include <cstdlib>
#include <cctype>
#include <fstream>
#include <regex>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

using namespace bmxbt;

namespace {

std::vector<std::pair<uint64_t, float>> load_signal_changes() {
    const char* path_raw = std::getenv("BMXBT_SIGNAL_CHANGES_FILE");
    if (path_raw == nullptr || *path_raw == '\0') {
        throw std::runtime_error("BMXBT_SIGNAL_CHANGES_FILE is not set");
    }

    std::ifstream handle(path_raw, std::ios::binary);
    if (!handle) {
        throw std::runtime_error("Could not open signal changes file");
    }

    std::string blob((std::istreambuf_iterator<char>(handle)), std::istreambuf_iterator<char>());
    std::regex pair_re(R"(\[\s*([0-9]+)\s*,\s*(-?[0-9]+(?:\.[0-9]+)?(?:[eE][-+]?[0-9]+)?)\s*\])");
    std::sregex_iterator it(blob.begin(), blob.end(), pair_re);
    std::sregex_iterator end;

    std::vector<std::pair<uint64_t, float>> changes;
    for (; it != end; ++it) {
        uint64_t ts = static_cast<uint64_t>(std::stoull((*it)[1].str()));
        float target = std::stof((*it)[2].str());
        changes.emplace_back(ts, target);
    }
    return changes;
}

uint64_t bar_interval_ms() {
    const char* raw = std::getenv("BMXBT_BAR_INTERVAL_MS");
    if (raw == nullptr || *raw == '\0') {
        throw std::runtime_error("BMXBT_BAR_INTERVAL_MS is not set");
    }
    return static_cast<uint64_t>(std::stoull(raw));
}

// Each change is stamped with the moment it was decided, the close of its bar
// (Backtesting/common/schedule.py). bar.ts is when a bar opens.
class SignalScheduleStrategy : public IStrategy {
public:
    SignalScheduleStrategy() : changes_(load_signal_changes()), interval_(bar_interval_ms()) {}

    std::vector<StrategyCommand> on_bar(const Bar& bar) override {
        float target = current_target_;
        while (next_idx_ < changes_.size() && changes_[next_idx_].first <= bar.ts + interval_) {
            target = changes_[next_idx_].second;
            next_idx_++;
        }
        if (target == current_target_) {
            return {};
        }

        float delta = target - current_target_;
        current_target_ = target;

        StrategyCommand cmd{};
        cmd.type = CommandType::New;
        cmd.order = {
            delta > 0.0f ? 1 : -1,
            OrderType::Market,
            static_cast<float>(std::abs(delta)),
            0.0f,
        };
        return {cmd};
    }

private:
    std::vector<std::pair<uint64_t, float>> changes_;
    uint64_t interval_;
    std::size_t next_idx_ = 0;
    float current_target_ = 0.0f;
};

}  // namespace

#ifdef _WIN32
#define BMXBT_EXPORT __declspec(dllexport)
#else
#define BMXBT_EXPORT __attribute__((visibility("default")))
#endif

extern "C" BMXBT_EXPORT IStrategy* create_strategy() {
    return new SignalScheduleStrategy();
}

extern "C" BMXBT_EXPORT void destroy_strategy(IStrategy* strategy) {
    delete strategy;
}
