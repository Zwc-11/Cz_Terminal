cmake_minimum_required(VERSION 3.16)
project(replay_engine LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

add_executable(replay_engine
    src/replay_engine.cpp
)

target_include_directories(replay_engine
    PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/include
)

if (WIN32)
    target_compile_definitions(replay_engine PRIVATE NOMINMAX WIN32_LEAN_AND_MEAN)
endif()

add_subdirectory(plugins/sample_strategy)
