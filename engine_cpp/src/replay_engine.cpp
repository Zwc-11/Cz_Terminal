#include "engine.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <mutex>
#include <optional>
#include <random>
#include <sstream>
#include <string>
#include <thread>
#include <unordered_map>
#include <vector>
#include <cstring>

#ifdef _WIN32
#include <windows.h>
#include <psapi.h>
#else
#include <dlfcn.h>
#include <unistd.h>
#include <fcntl.h>
#include <sys/mman.h>
#endif

namespace fs = std::filesystem;

namespace bmxbt {

#pragma pack(push, 1)
struct FileHeader {
    char magic[4];
    uint16_t version;
    uint16_t depth_levels;
    uint32_t record_size;
    uint64_t event_count;
    uint64_t start_ts;
    uint64_t end_ts;
};
#pragma pack(pop)
static_assert(sizeof(FileHeader) == 36, "FileHeader must match on-disk layout");

struct MarketState {
    uint64_t ts = 0;
    float last_price = 0.0f;
    std::vector<BookLevel> bids;
    std::vector<BookLevel> asks;

    float best_bid() const { return bids.empty() ? 0.0f : bids.front().price; }
    float best_ask() const { return asks.empty() ? 0.0f : asks.front().price; }
};

struct Portfolio {
    double cash = 100000.0;
    double position = 0.0;
    double avg_price = 0.0;
};

struct EngineConfig {
    fs::path input_path;
    fs::path trades_path;
    fs::path snapshots_path;
    fs::path output_dir;
    uint32_t bar_interval_ms = 60000;
    uint32_t progress_interval_ms = 200;
    float fees_bps = 2.0f;
    std::string fill_model = "depth";
    std::string market_fill = "depth";
    float slippage_bps = 0.0f;
    float queue_alpha = 0.6f;
    uint32_t latency_ms = 0;
    uint64_t seed = 42;
    bool deterministic = true;
    bool verify_only = false;
    bool trade_through = false;
    bool use_mmap = false;
    fs::path python_bridge_dir;
    fs::path strategy_plugin;
    std::string run_id = "CPP";
};

class NoopStrategy : public IStrategy {
public:
    std::vector<StrategyCommand> on_bar(const Bar&) override { return {}; }
};

enum class FillModel : uint8_t {
    Optimistic = 1,
    Conservative = 2,
    Probabilistic = 3,
};

enum class MarketFill : uint8_t {
    Mid = 1,
    Top = 2,
    Depth = 3,
};

struct OrderState {
    uint64_t order_id = 0;
    int side = 0;
    OrderType type = OrderType::Market;
    float qty = 0.0f;
    float price = 0.0f;
    OrderStatus status = OrderStatus::Pending;
    uint64_t placed_ts = 0;
    uint64_t arrival_ts = 0;
    float filled_qty = 0.0f;
    float avg_price = 0.0f;
    float queue_qty = 0.0f;
    float cum_volume = 0.0f;

    float remaining() const { return std::max(qty - filled_qty, 0.0f); }
};

struct PerfStats {
    double decode_s = 0.0;
    double replay_s = 0.0;
    double strategy_s = 0.0;
    double sink_s = 0.0;
    size_t events_processed = 0;
    double rss_peak_mb = 0.0;
    size_t pending_orders_max = 0;
};

struct EventView {
    const EventRecord* rec = nullptr;
    const float* levels = nullptr;
};

class EventStream {
public:
    EventStream() = default;
    ~EventStream() { close(); }

    bool open(const fs::path& path, bool use_mmap) {
        close();
        path_ = path;
        use_mmap_ = use_mmap;
        if (use_mmap_) {
#ifdef _WIN32
            file_handle_ = CreateFileW(path.wstring().c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
            if (file_handle_ == INVALID_HANDLE_VALUE) return false;
            LARGE_INTEGER size{};
            if (!GetFileSizeEx(file_handle_, &size)) return false;
            mapped_size_ = static_cast<size_t>(size.QuadPart);
            mapping_handle_ = CreateFileMappingW(file_handle_, nullptr, PAGE_READONLY, 0, 0, nullptr);
            if (!mapping_handle_) return false;
            mapped_ = static_cast<const char*>(MapViewOfFile(mapping_handle_, FILE_MAP_READ, 0, 0, 0));
            if (!mapped_) return false;
#else
            fd_ = ::open(path.c_str(), O_RDONLY);
            if (fd_ < 0) return false;
            off_t size = lseek(fd_, 0, SEEK_END);
            if (size <= 0) return false;
            mapped_size_ = static_cast<size_t>(size);
            mapped_ = static_cast<const char*>(mmap(nullptr, mapped_size_, PROT_READ, MAP_PRIVATE, fd_, 0));
            if (mapped_ == MAP_FAILED) {
                mapped_ = nullptr;
                return false;
            }
#endif
            if (mapped_size_ < sizeof(FileHeader)) return false;
            std::memcpy(&header_, mapped_, sizeof(FileHeader));
            record_size_ = header_.record_size;
            depth_levels_ = header_.depth_levels;
            event_count_ = header_.event_count;
            offset_ = sizeof(FileHeader);
            return true;
        }

        file_.open(path, std::ios::binary);
        if (!file_) return false;
        file_.read(reinterpret_cast<char*>(&header_), sizeof(header_));
        if (!file_) return false;
        record_size_ = header_.record_size;
        depth_levels_ = header_.depth_levels;
        event_count_ = header_.event_count;
        buffer_.resize(record_size_);
        return true;
    }

    bool next(EventView& view) {
        if (use_mmap_) {
            if (!mapped_) return false;
            if (offset_ + record_size_ > mapped_size_) return false;
            view.rec = reinterpret_cast<const EventRecord*>(mapped_ + offset_);
            view.levels = reinterpret_cast<const float*>(mapped_ + offset_ + sizeof(EventRecord));
            offset_ += record_size_;
            return true;
        }
        if (!file_.read(buffer_.data(), buffer_.size())) return false;
        view.rec = reinterpret_cast<const EventRecord*>(buffer_.data());
        view.levels = reinterpret_cast<const float*>(buffer_.data() + sizeof(EventRecord));
        return true;
    }

    const FileHeader& header() const { return header_; }
    uint32_t record_size() const { return record_size_; }
    uint16_t depth_levels() const { return depth_levels_; }
    uint64_t event_count() const { return event_count_; }

    void close() {
        if (use_mmap_) {
#ifdef _WIN32
            if (mapped_) {
                UnmapViewOfFile(mapped_);
                mapped_ = nullptr;
            }
            if (mapping_handle_) {
                CloseHandle(mapping_handle_);
                mapping_handle_ = nullptr;
            }
            if (file_handle_ != INVALID_HANDLE_VALUE) {
                CloseHandle(file_handle_);
                file_handle_ = INVALID_HANDLE_VALUE;
            }
#else
            if (mapped_) {
                munmap(const_cast<char*>(mapped_), mapped_size_);
                mapped_ = nullptr;
            }
            if (fd_ >= 0) {
                ::close(fd_);
                fd_ = -1;
            }
#endif
        }
        if (file_.is_open()) {
            file_.close();
        }
        buffer_.clear();
        mapped_size_ = 0;
        offset_ = 0;
    }

private:
    fs::path path_;
    bool use_mmap_ = false;
    FileHeader header_{};
    uint32_t record_size_ = 0;
    uint16_t depth_levels_ = 0;
    uint64_t event_count_ = 0;
    size_t offset_ = 0;
    std::ifstream file_;
    std::vector<char> buffer_;
    const char* mapped_ = nullptr;
    size_t mapped_size_ = 0;
#ifdef _WIN32
    HANDLE file_handle_ = INVALID_HANDLE_VALUE;
    HANDLE mapping_handle_ = nullptr;
#else
    int fd_ = -1;
#endif
};

using CreateStrategyFn = IStrategy* (*)();
using DestroyStrategyFn = void (*)(IStrategy*);

class PluginStrategy {
public:
    explicit PluginStrategy(const fs::path& path) {
        if (path.empty()) return;
#ifdef _WIN32
        handle_ = LoadLibraryA(path.string().c_str());
        if (!handle_) return;
        create_ = reinterpret_cast<CreateStrategyFn>(GetProcAddress(handle_, "create_strategy"));
        destroy_ = reinterpret_cast<DestroyStrategyFn>(GetProcAddress(handle_, "destroy_strategy"));
#else
        handle_ = dlopen(path.string().c_str(), RTLD_LAZY);
        if (!handle_) return;
        create_ = reinterpret_cast<CreateStrategyFn>(dlsym(handle_, "create_strategy"));
        destroy_ = reinterpret_cast<DestroyStrategyFn>(dlsym(handle_, "destroy_strategy"));
#endif
        if (create_) {
            instance_ = create_();
        }
    }

    ~PluginStrategy() {
        if (instance_ && destroy_) {
            destroy_(instance_);
        }
#ifdef _WIN32
        if (handle_) {
            FreeLibrary(handle_);
        }
#else
        if (handle_) {
            dlclose(handle_);
        }
#endif
    }

    IStrategy* get() const { return instance_; }
    bool valid() const { return instance_ != nullptr; }

private:
#ifdef _WIN32
    HMODULE handle_ = nullptr;
#else
    void* handle_ = nullptr;
#endif
    CreateStrategyFn create_ = nullptr;
    DestroyStrategyFn destroy_ = nullptr;
    IStrategy* instance_ = nullptr;
};

class PythonBridgeStrategy : public IStrategy {
public:
    explicit PythonBridgeStrategy(const fs::path& bridge_dir)
        : bridge_dir_(bridge_dir),
          feed_path_(bridge_dir / "bar_feed.jsonl"),
          orders_path_(bridge_dir / "orders.json") {
        fs::create_directories(bridge_dir_);
        feed_stream_.open(feed_path_, std::ios::app);
    }

    std::vector<StrategyCommand> on_bar(const Bar& bar) override {
        if (!feed_stream_.is_open()) return {};
        feed_stream_ << "{\"ts\":" << bar.ts
                     << ",\"open\":" << bar.open
                     << ",\"high\":" << bar.high
                     << ",\"low\":" << bar.low
                     << ",\"close\":" << bar.close
                     << ",\"volume\":" << bar.volume
                     << "}\n";
        feed_stream_.flush();
        return poll_orders();
    }

private:
    std::vector<StrategyCommand> poll_orders() {
        std::vector<StrategyCommand> commands;
        std::error_code ec;
        auto mtime = fs::last_write_time(orders_path_, ec);
        if (ec) return commands;
        if (mtime == last_orders_mtime_) return commands;
        last_orders_mtime_ = mtime;

        std::ifstream in(orders_path_);
        if (!in) return commands;
        std::string line;
        std::getline(in, line);
        if (line.empty()) return commands;

        return parse_commands(line);
    }

    static std::optional<std::string> extract_string(const std::string& obj, const std::string& key) {
        auto key_pos = obj.find("\"" + key + "\"");
        if (key_pos == std::string::npos) return std::nullopt;
        auto colon = obj.find(":", key_pos);
        if (colon == std::string::npos) return std::nullopt;
        auto start = obj.find("\"", colon + 1);
        if (start == std::string::npos) return std::nullopt;
        auto end = obj.find("\"", start + 1);
        if (end == std::string::npos) return std::nullopt;
        return obj.substr(start + 1, end - start - 1);
    }

    static std::optional<double> extract_number(const std::string& obj, const std::string& key) {
        auto key_pos = obj.find("\"" + key + "\"");
        if (key_pos == std::string::npos) return std::nullopt;
        auto colon = obj.find(":", key_pos);
        if (colon == std::string::npos) return std::nullopt;
        auto start = obj.find_first_not_of(" \t", colon + 1);
        if (start == std::string::npos) return std::nullopt;
        auto end = obj.find_first_of(",}", start);
        if (end == std::string::npos) return std::nullopt;
        std::string token = obj.substr(start, end - start);
        try {
            return std::stod(token);
        } catch (...) {
            return std::nullopt;
        }
    }

    std::vector<StrategyCommand> parse_commands(const std::string& payload) {
        std::vector<StrategyCommand> commands;
        auto orders_pos = payload.find("\"orders\"");
        if (orders_pos == std::string::npos) return commands;
        auto list_start = payload.find("[", orders_pos);
        auto list_end = payload.find("]", list_start);
        if (list_start == std::string::npos || list_end == std::string::npos) return commands;
        std::string list = payload.substr(list_start + 1, list_end - list_start - 1);

        size_t cursor = 0;
        while (true) {
            auto obj_start = list.find("{", cursor);
            if (obj_start == std::string::npos) break;
            auto obj_end = list.find("}", obj_start);
            if (obj_end == std::string::npos) break;
            std::string obj = list.substr(obj_start + 1, obj_end - obj_start - 1);
            cursor = obj_end + 1;

            auto action = extract_string(obj, "action").value_or("new");
            StrategyCommand cmd{};

            if (action == "cancel") {
                cmd.type = CommandType::Cancel;
                cmd.order_id = static_cast<uint64_t>(extract_number(obj, "order_id").value_or(0));
                commands.push_back(cmd);
                continue;
            }
            if (action == "replace") {
                cmd.type = CommandType::Replace;
                cmd.order_id = static_cast<uint64_t>(extract_number(obj, "order_id").value_or(0));
                cmd.new_qty = static_cast<float>(extract_number(obj, "qty").value_or(
                    extract_number(obj, "new_qty").value_or(0.0)
                ));
                cmd.new_price = static_cast<float>(extract_number(obj, "price").value_or(
                    extract_number(obj, "new_price").value_or(0.0)
                ));
                commands.push_back(cmd);
                continue;
            }

            cmd.type = CommandType::New;
            int side = 1;
            if (auto side_raw = extract_string(obj, "side")) {
                side = (*side_raw == "sell" || *side_raw == "short" || *side_raw == "-1") ? -1 : 1;
            } else if (auto side_num = extract_number(obj, "side")) {
                side = (*side_num < 0.0) ? -1 : 1;
            }
            float qty = static_cast<float>(extract_number(obj, "qty").value_or(0.0));
            auto type_raw = extract_string(obj, "type").value_or("market");
            float price = static_cast<float>(extract_number(obj, "price").value_or(0.0));
            if (qty <= 0.0f) {
                continue;
            }
            cmd.order = {
                side,
                type_raw == "limit" ? OrderType::Limit : OrderType::Market,
                qty,
                price,
            };
            cmd.order_id = static_cast<uint64_t>(extract_number(obj, "order_id").value_or(0));
            commands.push_back(cmd);
        }
        return commands;
    }

    fs::path bridge_dir_;
    fs::path feed_path_;
    fs::path orders_path_;
    std::ofstream feed_stream_;
    fs::file_time_type last_orders_mtime_{};
};

static void write_json(const fs::path& path, const std::string& payload) {
    fs::create_directories(path.parent_path());
    fs::path tmp = path;
    tmp += ".tmp";
    std::ofstream out(tmp, std::ios::binary);
    out << payload;
    out.close();
    std::error_code ec;
    fs::rename(tmp, path, ec);
    if (ec) {
        std::ofstream out2(path, std::ios::binary);
        out2 << payload;
    }
}

static double read_rss_mb() {
#ifdef _WIN32
    PROCESS_MEMORY_COUNTERS counters{};
    if (GetProcessMemoryInfo(GetCurrentProcess(), &counters, sizeof(counters))) {
        return static_cast<double>(counters.WorkingSetSize) / (1024.0 * 1024.0);
    }
    return 0.0;
#else
    std::ifstream statm("/proc/self/statm");
    long pages = 0;
    statm >> pages;
    if (pages <= 0) return 0.0;
    long page_size = sysconf(_SC_PAGESIZE);
    return static_cast<double>(pages * page_size) / (1024.0 * 1024.0);
#endif
}

static std::string build_progress_json(
    const std::string& run_id,
    uint64_t processed,
    uint64_t total,
    double ev_per_s,
    uint64_t ts_ms,
    const std::string& stage
) {
    std::ostringstream oss;
    double pct = total > 0 ? (double)processed / (double)total * 100.0 : 0.0;
    oss << "{\"run_id\":\"" << run_id << "\",\"stage\":\"" << stage
        << "\",\"processed_events\":" << processed
        << ",\"total_events_est\":" << total
        << ",\"pct\":" << pct
        << ",\"ev_per_s\":" << ev_per_s
        << ",\"ts\":" << ts_ms
        << "}";
    return oss.str();
}

static bool parse_arg(const std::string& arg, const std::string& key, std::string& out) {
    if (arg == key) return true;
    return false;
}

static FillModel parse_fill_model(const std::string& value) {
    if (value == "optimistic") return FillModel::Optimistic;
    if (value == "probabilistic") return FillModel::Probabilistic;
    return FillModel::Conservative;
}

static MarketFill parse_market_fill(const std::string& value) {
    if (value == "mid") return MarketFill::Mid;
    if (value == "top") return MarketFill::Top;
    return MarketFill::Depth;
}

static bool parse_bool(const std::string& value, bool default_value) {
    if (value == "1" || value == "true" || value == "yes") return true;
    if (value == "0" || value == "false" || value == "no") return false;
    return default_value;
}

static EngineConfig parse_args(int argc, char** argv) {
    EngineConfig cfg;
    for (int i = 1; i < argc; ++i) {
        std::string arg = argv[i];
        if (arg == "--input" && i + 1 < argc) cfg.input_path = argv[++i];
        else if (arg == "--output" && i + 1 < argc) cfg.output_dir = argv[++i];
        else if (arg == "--bar-interval-ms" && i + 1 < argc) cfg.bar_interval_ms = std::stoul(argv[++i]);
        else if (arg == "--progress-interval-ms" && i + 1 < argc) cfg.progress_interval_ms = std::stoul(argv[++i]);
        else if (arg == "--fees-bps" && i + 1 < argc) cfg.fees_bps = std::stof(argv[++i]);
        else if (arg == "--fill-model" && i + 1 < argc) cfg.fill_model = argv[++i];
        else if (arg == "--market-fill" && i + 1 < argc) cfg.market_fill = argv[++i];
        else if (arg == "--slippage-bps" && i + 1 < argc) cfg.slippage_bps = std::stof(argv[++i]);
        else if (arg == "--queue-alpha" && i + 1 < argc) cfg.queue_alpha = std::stof(argv[++i]);
        else if (arg == "--latency-ms" && i + 1 < argc) cfg.latency_ms = std::stoul(argv[++i]);
        else if (arg == "--seed" && i + 1 < argc) cfg.seed = std::stoull(argv[++i]);
        else if (arg == "--deterministic" && i + 1 < argc) cfg.deterministic = parse_bool(argv[++i], true);
        else if (arg == "--verify-data") cfg.verify_only = true;
        else if (arg == "--trade-through") cfg.trade_through = true;
        else if (arg == "--mmap") cfg.use_mmap = true;
        else if (arg == "--trades" && i + 1 < argc) cfg.trades_path = argv[++i];
        else if (arg == "--snapshots" && i + 1 < argc) cfg.snapshots_path = argv[++i];
        else if (arg == "--python-bridge" && i + 1 < argc) cfg.python_bridge_dir = argv[++i];
        else if (arg == "--strategy-plugin" && i + 1 < argc) cfg.strategy_plugin = argv[++i];
        else if (arg == "--run-id" && i + 1 < argc) cfg.run_id = argv[++i];
    }
    return cfg;
}

static void update_book(MarketState& market, const float* levels, uint16_t depth_levels) {
    market.bids.clear();
    market.asks.clear();
    market.bids.reserve(depth_levels);
    market.asks.reserve(depth_levels);
    const float* bid_px = levels;
    const float* bid_qty = levels + depth_levels;
    const float* ask_px = levels + depth_levels * 2;
    const float* ask_qty = levels + depth_levels * 3;
    for (uint16_t i = 0; i < depth_levels; ++i) {
        if (bid_px[i] > 0.0f && bid_qty[i] > 0.0f) market.bids.push_back({bid_px[i], bid_qty[i]});
        if (ask_px[i] > 0.0f && ask_qty[i] > 0.0f) market.asks.push_back({ask_px[i], ask_qty[i]});
    }
}

static std::optional<Fill> fill_market_order(
    const MarketState& market,
    OrderState& order,
    MarketFill fill_model,
    float fees_bps,
    float slippage_bps,
    float trade_price = 0.0f
) {
    if (order.remaining() <= 0.0f) return std::nullopt;
    float qty = order.remaining();
    float fill_price = 0.0f;

    if (fill_model == MarketFill::Mid) {
        if (market.best_bid() > 0.0f && market.best_ask() > 0.0f) {
            fill_price = (market.best_bid() + market.best_ask()) * 0.5f;
        }
    } else if (fill_model == MarketFill::Top) {
        fill_price = order.side > 0 ? market.best_ask() : market.best_bid();
    } else {
        const auto& levels = order.side > 0 ? market.asks : market.bids;
        if (!levels.empty()) {
            float remaining = qty;
            double notional = 0.0;
            for (const auto& lvl : levels) {
                if (remaining <= 0.0f) break;
                float take = std::min(lvl.qty, remaining);
                notional += take * lvl.price;
                remaining -= take;
            }
            if (remaining > 0.0f) {
                notional += remaining * (market.last_price > 0.0f ? market.last_price : levels.front().price);
            }
            fill_price = static_cast<float>(notional / qty);
        }
    }

    if (fill_price <= 0.0f) {
        fill_price = market.last_price;
    }
    if (fill_price <= 0.0f) return std::nullopt;

    // Woken by a trade, the order meets a book that may be older than that trade: take the worse.
    if (trade_price > 0.0f) {
        fill_price = order.side > 0 ? std::max(fill_price, trade_price) : std::min(fill_price, trade_price);
    }

    if (slippage_bps > 0.0f) {
        float slip = slippage_bps / 10000.0f;
        fill_price = fill_price * (order.side > 0 ? (1.0f + slip) : (1.0f - slip));
    }

    float fee = fill_price * qty * fees_bps / 10000.0f;
    order.filled_qty += qty;
    order.avg_price = fill_price;
    order.status = OrderStatus::Filled;
    return Fill{market.ts, order.side, qty, fill_price, fee};
}

static bool trade_crosses(const OrderState& order, float trade_price, int trade_side) {
    if (order.price <= 0.0f) return false;
    if (order.side > 0) {
        return trade_price <= order.price && trade_side < 0;
    }
    return trade_price >= order.price && trade_side > 0;
}

static void apply_trade_through(MarketState& market, float trade_price, float trade_qty, int trade_side) {
    if (trade_qty <= 0.0f) return;
    float remaining = trade_qty;
    if (trade_side > 0) {
        for (auto& level : market.asks) {
            if (remaining <= 0.0f) break;
            if (level.price > trade_price) break;
            float take = std::min(level.qty, remaining);
            level.qty -= take;
            remaining -= take;
        }
        market.asks.erase(
            std::remove_if(market.asks.begin(), market.asks.end(), [](const BookLevel& lvl) { return lvl.qty <= 0.0f; }),
            market.asks.end()
        );
    } else if (trade_side < 0) {
        for (auto& level : market.bids) {
            if (remaining <= 0.0f) break;
            if (level.price < trade_price) break;
            float take = std::min(level.qty, remaining);
            level.qty -= take;
            remaining -= take;
        }
        market.bids.erase(
            std::remove_if(market.bids.begin(), market.bids.end(), [](const BookLevel& lvl) { return lvl.qty <= 0.0f; }),
            market.bids.end()
        );
    }
}

static std::optional<Fill> fill_limit_order(
    OrderState& order,
    float trade_price,
    float trade_qty,
    int trade_side,
    float fees_bps,
    FillModel model,
    float queue_alpha,
    std::mt19937& rng,
    bool deterministic,
    uint64_t ts
) {
    if (order.remaining() <= 0.0f || order.status == OrderStatus::Cancelled) return std::nullopt;
    if (!trade_crosses(order, trade_price, trade_side)) return std::nullopt;
    order.cum_volume += trade_qty;
    float queue_target = queue_alpha * order.queue_qty + order.remaining();

    float fill_qty = 0.0f;
    if (model == FillModel::Optimistic) {
        fill_qty = std::min(order.remaining(), trade_qty);
    } else if (model == FillModel::Conservative) {
        if (order.cum_volume < queue_target) return std::nullopt;
        fill_qty = order.remaining();
    } else {
        float denom = std::max(queue_target, 1e-6f);
        float ratio = std::min(order.cum_volume / denom, 1.0f);
        if (deterministic) {
            std::uniform_real_distribution<float> dist(0.0f, 1.0f);
            if (dist(rng) > ratio) return std::nullopt;
        }
        fill_qty = std::min(order.remaining(), trade_qty * ratio);
    }

    if (fill_qty <= 0.0f) return std::nullopt;
    order.filled_qty += fill_qty;
    order.avg_price = order.price;
    order.status = order.filled_qty >= order.qty ? OrderStatus::Filled : OrderStatus::Partial;
    float fee = order.price * fill_qty * fees_bps / 10000.0f;
    return Fill{ts, order.side, fill_qty, order.price, fee};
}

static void apply_fill(Portfolio& portfolio, const Fill& fill) {
    double signed_qty = static_cast<double>(fill.side) * fill.qty;
    double new_pos = portfolio.position + signed_qty;
    if (portfolio.position == 0.0 || (portfolio.position > 0 && signed_qty > 0) || (portfolio.position < 0 && signed_qty < 0)) {
        double total_qty = std::abs(portfolio.position) + fill.qty;
        portfolio.avg_price = ((std::abs(portfolio.position) * portfolio.avg_price) + (fill.qty * fill.price)) / total_qty;
    } else if (new_pos == 0.0) {
        portfolio.avg_price = 0.0;
    }
    portfolio.position = new_pos;
    portfolio.cash -= signed_qty * fill.price;
    portfolio.cash -= fill.fee;
}

}  // namespace bmxbt

int main(int argc, char** argv) {
    using namespace bmxbt;
    EngineConfig cfg = parse_args(argc, argv);
    if (cfg.input_path.empty() || (cfg.output_dir.empty() && !cfg.verify_only)) {
        std::cerr << "Usage: replay_engine --input <events.bin> --output <dir> [--verify-data] [--trades <bin> --snapshots <bin>] [--python-bridge <dir>] [--strategy-plugin <dll>]\n";
        return 1;
    }

    bool use_split = !cfg.trades_path.empty() || !cfg.snapshots_path.empty();
    if (use_split && (cfg.trades_path.empty() || cfg.snapshots_path.empty())) {
        std::cerr << "Both --trades and --snapshots are required when using split inputs.\n";
        return 1;
    }

    auto open_stream = [&](const fs::path& path, EventStream& stream) -> bool {
        if (!stream.open(path, cfg.use_mmap)) {
            std::cerr << "Failed to open input file: " << path << "\n";
            return false;
        }
        const auto& header = stream.header();
        if (std::string(header.magic, 4) != "BMXE") {
            std::cerr << "Invalid event file header: " << path << "\n";
            return false;
        }
        return true;
    };

    auto verify_stream = [&](const fs::path& path) -> bool {
        EventStream stream;
        if (!open_stream(path, stream)) return false;
        uint64_t prev_ts = 0;
        uint64_t count = 0;
        EventView view{};
        while (stream.next(view)) {
            if (count > 0 && view.rec->ts < prev_ts) {
                std::cerr << "verify failed: timestamp order at index=" << count << " for " << path << "\n";
                return false;
            }
            prev_ts = view.rec->ts;
            count++;
        }
        uint64_t expected = stream.header().event_count;
        if (expected && count != expected) {
            std::cerr << "verify failed: expected " << expected << " events, got " << count << " for " << path << "\n";
            return false;
        }
        std::cout << "verify ok events=" << count << " file=" << path << "\n";
        return true;
    };

    if (cfg.verify_only) {
        if (use_split) {
            if (!verify_stream(cfg.trades_path) || !verify_stream(cfg.snapshots_path)) {
                return 1;
            }
        } else {
            if (!verify_stream(cfg.input_path)) {
                return 1;
            }
        }
        return 0;
    }

    EventStream main_stream;
    EventStream trades_stream;
    EventStream snaps_stream;
    uint16_t depth_levels = 0;
    uint32_t record_size = 0;
    uint64_t total = 0;
    if (use_split) {
        if (!open_stream(cfg.trades_path, trades_stream) || !open_stream(cfg.snapshots_path, snaps_stream)) {
            return 1;
        }
        if (trades_stream.depth_levels() != snaps_stream.depth_levels()) {
            std::cerr << "Depth levels mismatch between trades and snapshots.\n";
            return 1;
        }
        depth_levels = trades_stream.depth_levels();
        record_size = trades_stream.record_size();
        total = trades_stream.event_count() + snaps_stream.event_count();
    } else {
        if (!open_stream(cfg.input_path, main_stream)) {
            return 1;
        }
        depth_levels = main_stream.depth_levels();
        record_size = main_stream.record_size();
        total = main_stream.event_count();
    }

    std::unique_ptr<IStrategy> owned_strategy;
    PluginStrategy plugin(cfg.strategy_plugin);
    IStrategy* strategy = nullptr;
    if (plugin.valid()) {
        strategy = plugin.get();
    } else if (!cfg.python_bridge_dir.empty()) {
        owned_strategy = std::make_unique<PythonBridgeStrategy>(cfg.python_bridge_dir);
        strategy = owned_strategy.get();
    } else {
        owned_strategy = std::make_unique<NoopStrategy>();
        strategy = owned_strategy.get();
    }

    MarketState market{};
    Portfolio portfolio{};
    std::vector<double> equity_curve;
    FillModel fill_model = parse_fill_model(cfg.fill_model);
    MarketFill market_fill = parse_market_fill(cfg.market_fill);
    std::mt19937 rng(cfg.deterministic ? cfg.seed : std::random_device{}());
    PerfStats perf{};

    uint64_t processed = 0;
    auto start_clock = std::chrono::steady_clock::now();
    auto last_progress = start_clock;
    uint64_t last_progress_count = 0;
    uint64_t bar_start = 0;
    Bar bar{};
    bool bar_active = false;
    uint64_t next_order_id = 1;
    std::vector<OrderState> orders;
    std::unordered_map<uint64_t, size_t> order_index;
    size_t fill_count = 0;

    fs::create_directories(cfg.output_dir);
    fs::path progress_path = cfg.output_dir / "progress.json";
    fs::path blotter_path = cfg.output_dir / "blotter.jsonl";
    fs::path equity_path = cfg.output_dir / "equity.jsonl";
    std::ofstream blotter_out(blotter_path, std::ios::app);
    std::ofstream equity_out(equity_path, std::ios::app);

    auto estimate_queue = [&](const OrderState& order) -> float {
        const auto& levels = order.side > 0 ? market.bids : market.asks;
        for (const auto& lvl : levels) {
            if (lvl.price == order.price) {
                return lvl.qty;
            }
        }
        return 0.0f;
    };

    auto activate_pending = [&](uint64_t ts) {
        for (auto& order : orders) {
            if (order.status != OrderStatus::Pending) continue;
            if (order.arrival_ts > ts) continue;
            order.status = OrderStatus::Open;
            if (order.type == OrderType::Limit) {
                order.queue_qty = estimate_queue(order);
            }
        }
    };

    auto submit_new_order = [&](const StrategyCommand& cmd, uint64_t ts) {
        if (cmd.type != CommandType::New) return;
        OrderState order{};
        order.order_id = cmd.order_id > 0 ? cmd.order_id : next_order_id++;
        order.side = cmd.order.side;
        order.type = cmd.order.type;
        order.qty = cmd.order.qty;
        order.price = cmd.order.price;
        order.status = OrderStatus::Pending;
        order.placed_ts = ts;
        order.arrival_ts = ts + cfg.latency_ms;
        orders.push_back(order);
        order_index[order.order_id] = orders.size() - 1;
    };

    auto cancel_order = [&](uint64_t order_id, uint64_t ts) {
        auto it = order_index.find(order_id);
        if (it == order_index.end()) return;
        auto& order = orders[it->second];
        if (order.status == OrderStatus::Filled || order.status == OrderStatus::Cancelled) return;
        order.status = OrderStatus::Cancelled;
        order.cum_volume = 0.0f;
        order.arrival_ts = ts;
    };

    auto replace_order = [&](uint64_t order_id, float qty, float price, uint64_t ts) {
        auto it = order_index.find(order_id);
        if (it == order_index.end()) return;
        auto& order = orders[it->second];
        if (order.status == OrderStatus::Filled || order.status == OrderStatus::Cancelled) return;
        if (qty > 0.0f) order.qty = qty;
        if (price > 0.0f) order.price = price;
        order.queue_qty = estimate_queue(order);
        order.cum_volume = 0.0f;
        order.arrival_ts = ts;
    };

    auto handle_commands = [&](const std::vector<StrategyCommand>& commands, uint64_t ts) {
        for (const auto& cmd : commands) {
            if (cmd.type == CommandType::New) {
                submit_new_order(cmd, ts);
            } else if (cmd.type == CommandType::Cancel) {
                cancel_order(cmd.order_id, ts);
            } else if (cmd.type == CommandType::Replace) {
                replace_order(cmd.order_id, cmd.new_qty, cmd.new_price, ts);
            }
        }
    };

    auto advance_stream = [&](EventStream& stream, EventView& view) -> bool {
        auto decode_start = std::chrono::steady_clock::now();
        bool ok = stream.next(view);
        auto decode_end = std::chrono::steady_clock::now();
        perf.decode_s += std::chrono::duration<double>(decode_end - decode_start).count();
        return ok;
    };

    auto process_event = [&](const EventRecord* rec, const float* levels) {
        market.ts = rec->ts;
        auto event_start = std::chrono::steady_clock::now();
        double event_strategy_s = 0.0;
        double event_sink_s = 0.0;
        auto write_blotter = [&](const Fill& fill) {
            auto sink_start = std::chrono::steady_clock::now();
            blotter_out << "{\"ts\":" << fill.ts
                        << ",\"side\":\"" << (fill.side > 0 ? "BUY" : "SELL")
                        << "\",\"qty\":" << fill.qty
                        << ",\"price\":" << fill.price
                        << ",\"fee\":" << fill.fee
                        << "}\n";
            fill_count++;
            auto sink_end = std::chrono::steady_clock::now();
            double sink_s = std::chrono::duration<double>(sink_end - sink_start).count();
            event_sink_s += sink_s;
            perf.sink_s += sink_s;
        };
        if (rec->type == EventType::Snapshot) {
            if (levels) {
                update_book(market, levels, depth_levels);
            }
            activate_pending(rec->ts);
            for (auto& order : orders) {
                if (order.status == OrderStatus::Open && order.type == OrderType::Market && order.remaining() > 0.0f) {
                    auto fill = fill_market_order(market, order, market_fill, cfg.fees_bps, cfg.slippage_bps);
                    if (fill) {
                        apply_fill(portfolio, *fill);
                        write_blotter(*fill);
                    }
                }
            }
        } else if (rec->type == EventType::Trade) {
            market.last_price = rec->price;
            if (cfg.trade_through) {
                apply_trade_through(market, rec->price, rec->qty, rec->side);
            }
            activate_pending(rec->ts);
            for (auto& order : orders) {
                if (order.status == OrderStatus::Open && order.type == OrderType::Market && order.remaining() > 0.0f) {
                    auto fill = fill_market_order(market, order, market_fill, cfg.fees_bps, cfg.slippage_bps, rec->price);
                    if (fill) {
                        apply_fill(portfolio, *fill);
                        write_blotter(*fill);
                    }
                }
            }
            for (auto& order : orders) {
                if (order.status == OrderStatus::Open || order.status == OrderStatus::Partial) {
                    if (order.type == OrderType::Limit && order.remaining() > 0.0f) {
                        auto fill = fill_limit_order(
                            order,
                            rec->price,
                            rec->qty,
                            rec->side,
                            cfg.fees_bps,
                            fill_model,
                            cfg.queue_alpha,
                            rng,
                            cfg.deterministic,
                            rec->ts
                        );
                        if (fill) {
                            apply_fill(portfolio, *fill);
                            write_blotter(*fill);
                        }
                    }
                }
            }
            if (!bar_active) {
                bar_start = rec->ts - (rec->ts % cfg.bar_interval_ms);
                bar = {bar_start, rec->price, rec->price, rec->price, rec->price, rec->qty};
                bar_active = true;
            } else if (rec->ts >= bar_start + cfg.bar_interval_ms) {
                auto strategy_start = std::chrono::steady_clock::now();
                auto commands = strategy->on_bar(bar);
                auto strategy_end = std::chrono::steady_clock::now();
                event_strategy_s += std::chrono::duration<double>(strategy_end - strategy_start).count();
                perf.strategy_s += event_strategy_s;
                // Sent now, at the first trade after the bar. The opening time of the bar would make
                // any latency shorter than a bar disappear.
                handle_commands(commands, rec->ts);
                double equity = portfolio.cash + portfolio.position * market.last_price;
                equity_curve.push_back(equity);
                auto sink_start = std::chrono::steady_clock::now();
                equity_out << "{\"ts\":" << bar.ts << ",\"equity\":" << equity << "}\n";
                auto sink_end = std::chrono::steady_clock::now();
                double sink_s = std::chrono::duration<double>(sink_end - sink_start).count();
                event_sink_s += sink_s;
                perf.sink_s += sink_s;

                bar_start = rec->ts - (rec->ts % cfg.bar_interval_ms);
                bar = {bar_start, rec->price, rec->price, rec->price, rec->price, rec->qty};
            } else {
                bar.high = std::max(bar.high, rec->price);
                bar.low = std::min(bar.low, rec->price);
                bar.close = rec->price;
                bar.volume += rec->qty;
            }
        }
        processed++;
        perf.events_processed = processed;
        perf.pending_orders_max = std::max(perf.pending_orders_max, orders.size());
        auto event_end = std::chrono::steady_clock::now();
        double total_s = std::chrono::duration<double>(event_end - event_start).count();
        double replay_s = total_s - event_strategy_s - event_sink_s;
        if (replay_s > 0.0) {
            perf.replay_s += replay_s;
        }

        auto now = std::chrono::steady_clock::now();
        auto elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(now - last_progress).count();
        if (elapsed >= static_cast<int64_t>(cfg.progress_interval_ms)) {
            double secs = std::max(elapsed / 1000.0, 0.001);
            double ev_per_s = (processed - last_progress_count) / secs;
            auto ts_ms = static_cast<uint64_t>(
                std::chrono::duration_cast<std::chrono::milliseconds>(
                    std::chrono::system_clock::now().time_since_epoch()
                ).count()
            );
            write_json(progress_path, build_progress_json(cfg.run_id, processed, total, ev_per_s, ts_ms, "replay"));
            last_progress = now;
            last_progress_count = processed;
            perf.rss_peak_mb = std::max(perf.rss_peak_mb, read_rss_mb());
        }
    };

    if (use_split) {
        EventView trade_view{};
        EventView snap_view{};
        bool has_trade = advance_stream(trades_stream, trade_view);
        bool has_snap = advance_stream(snaps_stream, snap_view);
        while (has_trade || has_snap) {
            if (!has_snap) {
                process_event(trade_view.rec, trade_view.levels);
                has_trade = advance_stream(trades_stream, trade_view);
                continue;
            }
            if (!has_trade) {
                process_event(snap_view.rec, snap_view.levels);
                has_snap = advance_stream(snaps_stream, snap_view);
                continue;
            }
            if (trade_view.rec->ts < snap_view.rec->ts) {
                process_event(trade_view.rec, trade_view.levels);
                has_trade = advance_stream(trades_stream, trade_view);
                continue;
            }
            if (snap_view.rec->ts < trade_view.rec->ts) {
                process_event(snap_view.rec, snap_view.levels);
                has_snap = advance_stream(snaps_stream, snap_view);
                continue;
            }
            process_event(snap_view.rec, snap_view.levels);
            has_snap = advance_stream(snaps_stream, snap_view);
            process_event(trade_view.rec, trade_view.levels);
            has_trade = advance_stream(trades_stream, trade_view);
        }
    } else {
        EventView view{};
        while (advance_stream(main_stream, view)) {
            process_event(view.rec, view.levels);
        }
    }

    auto ts_ms = static_cast<uint64_t>(
        std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::system_clock::now().time_since_epoch()
        ).count()
    );
    write_json(progress_path, build_progress_json(cfg.run_id, processed, total, 0.0, ts_ms, "complete"));

    double initial_equity = 100000.0;
    double final_equity = equity_curve.empty() ? initial_equity : equity_curve.back();
    double total_return = initial_equity > 0.0 ? (final_equity - initial_equity) / initial_equity : 0.0;
    double peak = initial_equity;
    double max_drawdown = 0.0;
    std::vector<double> returns;
    returns.reserve(equity_curve.size() > 1 ? equity_curve.size() - 1 : 0);
    double prev_equity = initial_equity;
    for (double equity : equity_curve) {
        if (equity > peak) peak = equity;
        if (peak > 0.0) {
            double dd = (equity - peak) / peak;
            if (dd < max_drawdown) max_drawdown = dd;
        }
        if (prev_equity > 0.0) {
            returns.push_back((equity - prev_equity) / prev_equity);
        }
        prev_equity = equity;
    }
    double sharpe = 0.0;
    if (!returns.empty()) {
        double mean = 0.0;
        for (double r : returns) mean += r;
        mean /= static_cast<double>(returns.size());
        double var = 0.0;
        for (double r : returns) {
            double diff = r - mean;
            var += diff * diff;
        }
        var /= static_cast<double>(returns.size());
        double stddev = std::sqrt(var);
        double bars_per_day = cfg.bar_interval_ms > 0 ? (86400000.0 / cfg.bar_interval_ms) : 1.0;
        double annual = std::sqrt(252.0 * bars_per_day);
        if (stddev > 0.0) {
            sharpe = mean / stddev * annual;
        }
    }
    {
        std::ostringstream metrics;
        metrics << "{"
                << "\"initial_equity\":" << initial_equity << ","
                << "\"final_equity\":" << final_equity << ","
                << "\"total_return\":" << total_return << ","
                << "\"max_drawdown\":" << max_drawdown << ","
                << "\"sharpe\":" << sharpe << ","
                << "\"fills\":" << fill_count << ","
                << "\"bars\":" << equity_curve.size()
                << "}";
        write_json(cfg.output_dir / "metrics.json", metrics.str());
    }
    perf.rss_peak_mb = std::max(perf.rss_peak_mb, read_rss_mb());
    {
        std::ostringstream oss;
        oss << "{"
            << "\"engine\":\"cpp\","
            << "\"events_processed\":" << perf.events_processed << ","
            << "\"decode_s\":" << perf.decode_s << ","
            << "\"replay_s\":" << perf.replay_s << ","
            << "\"strategy_s\":" << perf.strategy_s << ","
            << "\"sink_s\":" << perf.sink_s << ","
            << "\"rss_peak_mb\":" << perf.rss_peak_mb << ","
            << "\"pending_orders_max\":" << perf.pending_orders_max << ","
            << "\"fill_model\":\"" << cfg.fill_model << "\","
            << "\"market_fill\":\"" << cfg.market_fill << "\","
            << "\"slippage_bps\":" << cfg.slippage_bps << ","
            << "\"queue_alpha\":" << cfg.queue_alpha << ","
            << "\"latency_ms\":" << cfg.latency_ms << ","
            << "\"trade_through\":" << (cfg.trade_through ? "true" : "false") << ","
            << "\"use_mmap\":" << (cfg.use_mmap ? "true" : "false") << ","
            << "\"deterministic\":" << (cfg.deterministic ? "true" : "false")
            << "}";
        write_json(cfg.output_dir / "perf.json", oss.str());
    }
    std::cout << "done events=" << processed << "\n";
    return 0;
}
