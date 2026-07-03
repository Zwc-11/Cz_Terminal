cmake_minimum_required(VERSION 3.16)
project(replay_engine LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

add_library(trading_memory_core
    src/trading_memory/event_normalizer.cpp
    src/trading_memory/trade_builder.cpp
    src/trading_memory/rules_engine.cpp
    src/trading_memory/exchange_connector.cpp
)

target_include_directories(trading_memory_core
    PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include
)

add_executable(replay_engine
    src/replay_engine.cpp
)

target_include_directories(replay_engine
    PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/include
)

target_link_libraries(replay_engine
    PRIVATE trading_memory_core
)

if (WIN32)
    target_compile_definitions(trading_memory_core PRIVATE NOMINMAX WIN32_LEAN_AND_MEAN)
    target_compile_definitions(replay_engine PRIVATE NOMINMAX WIN32_LEAN_AND_MEAN)
endif()

add_subdirectory(plugins/sample_strategy)
add_subdirectory(plugins/signal_schedule)
