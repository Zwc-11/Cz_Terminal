add_library(signal_schedule SHARED
    signal_schedule.cpp
)

target_include_directories(signal_schedule
    PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/../../include
)

if (WIN32)
    target_compile_definitions(signal_schedule PRIVATE NOMINMAX WIN32_LEAN_AND_MEAN)
endif()
