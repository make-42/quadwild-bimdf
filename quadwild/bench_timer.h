// Lightweight wall/user timing for benchmark scripts.
// Prints one machine-readable line per finished stage:
//   BENCH stage=<name> wall_ms=<x> user_ms=<y>
#pragma once

#include <chrono>
#include <ctime>
#include <iomanip>
#include <iostream>
#include <string>

struct BenchTimer {
    std::string name;
    std::chrono::steady_clock::time_point t0;
    clock_t c0;
    explicit BenchTimer(std::string n) : name(std::move(n)),
        t0(std::chrono::steady_clock::now()), c0(std::clock()) {}
    ~BenchTimer() {
        auto wall = std::chrono::duration_cast<std::chrono::duration<double, std::milli>>(
                        std::chrono::steady_clock::now() - t0).count();
        double user = 1000.0 * double(std::clock() - c0) / CLOCKS_PER_SEC;
        std::cout << "BENCH stage=" << name
                  << " wall_ms=" << std::fixed << std::setprecision(1) << wall
                  << " user_ms=" << std::setprecision(1) << user << std::endl;
    }
};

inline void bench_report(const std::string& name,
                         std::chrono::steady_clock::time_point t0) {
    auto wall = std::chrono::duration_cast<std::chrono::duration<double, std::milli>>(
                    std::chrono::steady_clock::now() - t0).count();
    std::cout << "BENCH stage=" << name << " wall_ms=" << std::fixed << std::setprecision(1) << wall << std::endl;
}