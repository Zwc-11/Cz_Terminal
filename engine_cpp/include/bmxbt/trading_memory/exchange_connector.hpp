#pragma once

#include <string>
#include <vector>

#include "bmxbt/trading_memory/types.hpp"

namespace bmxbt::trading_memory {

class PrivateEventSink {
public:
    virtual ~PrivateEventSink() = default;
    virtual void on_event(const NormalizedExecutionEvent& event) = 0;
};

class ExchangeConnector {
public:
    virtual ~ExchangeConnector() = default;

    virtual std::string name() const = 0;
    virtual void backfill_private_events(
        TimestampMs start_ts,
        TimestampMs end_ts,
        std::vector<NormalizedExecutionEvent>& out
    ) = 0;
    virtual bool supports_private_stream() const noexcept = 0;
    virtual void subscribe_private_stream(PrivateEventSink& sink) = 0;
};

class DeepcoinConnector final : public ExchangeConnector {
public:
    std::string name() const override;
    void backfill_private_events(
        TimestampMs start_ts,
        TimestampMs end_ts,
        std::vector<NormalizedExecutionEvent>& out
    ) override;
    bool supports_private_stream() const noexcept override;
    void subscribe_private_stream(PrivateEventSink& sink) override;
};

}  // namespace bmxbt::trading_memory
