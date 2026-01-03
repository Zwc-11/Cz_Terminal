add_library(sample_strategy SHARED
    sample_strategy.cpp
)

target_include_directories(sample_strategy
    PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/../../include
)

if (WIN32)
    target_compile_definitions(sample_strategy PRIVATE NOMINMAX WIN32_LEAN_AND_MEAN)
endif()
