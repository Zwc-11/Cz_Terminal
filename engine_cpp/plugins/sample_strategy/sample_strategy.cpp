#include "engine.hpp"

using namespace bmxbt;

namespace {

class SampleStrategy : public IStrategy {
public:
    std::vector<StrategyCommand> on_bar(const Bar& bar) override {
        std::vector<StrategyCommand> commands;
        bar_count_++;
        if (bar_count_ == 1) {
            StrategyCommand cmd{};
            cmd.type = CommandType::New;
            cmd.order = {1, OrderType::Market, 1.0f, 0.0f};
            commands.push_back(cmd);
        } else if (bar_count_ == 2) {
            StrategyCommand cmd{};
            cmd.type = CommandType::New;
            cmd.order = {-1, OrderType::Market, 1.0f, 0.0f};
            commands.push_back(cmd);
        }
        return commands;
    }

private:
    int bar_count_ = 0;
};

}  // namespace

#ifdef _WIN32
#define BMXBT_EXPORT __declspec(dllexport)
#else
#define BMXBT_EXPORT __attribute__((visibility("default")))
#endif

extern "C" BMXBT_EXPORT IStrategy* create_strategy() {
    return new SampleStrategy();
}

extern "C" BMXBT_EXPORT void destroy_strategy(IStrategy* strategy) {
    delete strategy;
}
