cmake_minimum_required(VERSION 3.20)
project(VeriDeck VERSION 6.0.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

option(VERIDECK_BUILD_TESTS "Build C++ unit test suite" ON)
option(VERIDECK_BUILD_CAPI "Build C ABI shared library (verideck_capi)" ON)
option(VERIDECK_BUILD_EXAMPLES "Build standalone cross-language external engine examples" ON)

find_package(Threads REQUIRED)

add_library(verideck_core STATIC
    cpp/src/dsl_parser.cpp
    cpp/src/engine.cpp
    cpp/src/ismcts.cpp
    cpp/src/evolution.cpp
    cpp/src/patch.cpp
    cpp/src/engines/gomoku_engine.cpp
)

set_target_properties(verideck_core PROPERTIES POSITION_INDEPENDENT_CODE ON)

target_include_directories(verideck_core
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}/cpp/include
)

target_link_libraries(verideck_core PUBLIC Threads::Threads)

if (MINGW)
    get_filename_component(_verideck_mingw_bin "${CMAKE_CXX_COMPILER}" DIRECTORY)
    find_file(VERIDECK_WINPTHREAD_DLL
        NAMES libwinpthread-1.dll
        HINTS "${_verideck_mingw_bin}"
        NO_DEFAULT_PATH
    )
endif()

function(verideck_apply_warnings target_name)
    if (MSVC)
        # 不硬编码 /O2，避免与 Debug 构建的 /RTC1 冲突；由 CMAKE_BUILD_TYPE 控制优化级别
        target_compile_options(${target_name} PRIVATE /W4)
    else()
        target_compile_options(${target_name} PRIVATE -Wall -Wextra -Wpedantic)
    endif()
    if (MINGW)
        # Avoid 0xC0000135 / 0xC000007B DLL load failures in plain Windows PowerShell:
        # statically link libgcc/libstdc++ and co-locate matching 64-bit libwinpthread-1.dll
        get_target_property(_t_type ${target_name} TYPE)
        if (_t_type STREQUAL "EXECUTABLE" OR _t_type STREQUAL "SHARED_LIBRARY")
            target_link_options(${target_name} PRIVATE -static-libgcc -static-libstdc++)
            if (VERIDECK_WINPTHREAD_DLL)
                add_custom_command(TARGET ${target_name} POST_BUILD
                    COMMAND ${CMAKE_COMMAND} -E copy_if_different
                        "${VERIDECK_WINPTHREAD_DLL}"
                        "$<TARGET_FILE_DIR:${target_name}>/libwinpthread-1.dll"
                )
            endif()
        endif()
    endif()
endfunction()

verideck_apply_warnings(verideck_core)

if (VERIDECK_BUILD_CAPI)
    add_library(verideck_capi SHARED
        cpp/src/c_api.cpp
    )
    target_compile_definitions(verideck_capi PRIVATE VERIDECK_CAPI_EXPORTS)
    target_link_libraries(verideck_capi PRIVATE verideck_core)
    verideck_apply_warnings(verideck_capi)
endif()

add_executable(verideck_cli
    cpp/src/main.cpp
)
target_link_libraries(verideck_cli PRIVATE verideck_core)
verideck_apply_warnings(verideck_cli)

if (VERIDECK_BUILD_EXAMPLES)
    # Intentionally links NO verideck_core headers/libraries: pure standalone C++20 JSON-Stdio demo
    add_executable(verideck_cpp_arena_demo
        examples/cpp_stdio_arena/arena_server.cpp
    )
    verideck_apply_warnings(verideck_cpp_arena_demo)
endif()

if (VERIDECK_BUILD_TESTS)
    enable_testing()
    add_executable(verideck_tests
        cpp/tests/test_verideck.cpp
        cpp/src/c_api.cpp
    )
    target_link_libraries(verideck_tests PRIVATE verideck_core)
    verideck_apply_warnings(verideck_tests)
    target_compile_definitions(verideck_tests PRIVATE
        VERIDECK_SOURCE_DIR="${CMAKE_CURRENT_SOURCE_DIR}"
        VERIDECK_CAPI_STATIC
    )
    add_test(NAME verideck_dsl_tests COMMAND verideck_tests --suite dsl WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR})
    add_test(NAME verideck_core_engine_tests COMMAND verideck_tests --suite core WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR})
    add_test(NAME verideck_mcts_tests COMMAND verideck_tests --suite mcts WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR})
    add_test(NAME verideck_evolution_redteam_tests COMMAND verideck_tests --suite evolution WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR})
    add_test(NAME verideck_patch_gate_tests COMMAND verideck_tests --suite patch WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR})
    add_test(NAME verideck_cache_fingerprint_tests COMMAND verideck_tests --suite cache WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR})
    add_test(NAME verideck_stats_and_capi_tests COMMAND verideck_tests --suite stats_capi WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR})
endif()
