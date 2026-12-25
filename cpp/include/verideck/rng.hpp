#pragma once

#include <cstdint>
#include <algorithm>

namespace verideck {

// 确定性高性能 xoshiro256** PRNG，保证任意异常对局仅凭 uint64_t 种子即可 100% 复现
class Rng {
public:
    explicit Rng(uint64_t seed = 0x9e3779b97f4a7c15ULL) {
        reseed(seed);
    }

    void reseed(uint64_t seed) {
        // SplitMix64 初始化状态，避免全零种子退化
        auto next_splitmix = [&seed]() -> uint64_t {
            uint64_t z = (seed += 0x9e3779b97f4a7c15ULL);
            z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
            z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
            return z ^ (z >> 31);
        };
        for (int i = 0; i < 4; ++i) {
            s_[i] = next_splitmix();
        }
    }

    uint64_t next_u64() {
        const uint64_t result = rotl(s_[1] * 5, 7) * 9;
        const uint64_t t = s_[1] << 17;
        s_[2] ^= s_[0];
        s_[3] ^= s_[1];
        s_[1] ^= s_[2];
        s_[0] ^= s_[3];
        s_[2] ^= t;
        s_[3] = rotl(s_[3], 45);
        return result;
    }

    // 返回 [0, bound) 内的均匀随机整数
    uint32_t next_uint(uint32_t bound) {
        if (bound <= 1) return 0;
        return static_cast<uint32_t>(next_u64() % bound);
    }

    // 返回 [0.0, 1.0) 内的 53-bit 均匀随机浮点数
    double next_double() {
        return static_cast<double>(next_u64() >> 11) * (1.0 / 9007199254740992.0);
    }

    // Fisher-Yates 洗牌
    template <typename T>
    void shuffle(T* data, std::size_t count) {
        if (count <= 1) return;
        for (std::size_t i = count - 1; i > 0; --i) {
            std::size_t j = static_cast<std::size_t>(next_u64() % (i + 1));
            std::swap(data[i], data[j]);
        }
    }

private:
    static constexpr uint64_t rotl(const uint64_t x, int k) {
        return (x << k) | (x >> (64 - k));
    }

    uint64_t s_[4]{};
};

} // namespace verideck
