#pragma once

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <numeric>
#include <set>
#include <utility>
#include <vector>

namespace verideck::core {

inline std::pair<double, double> wilson_interval(double wins, uint32_t n) {
    if (n == 0) return {0.0, 1.0};
    constexpr double z = 1.959963984540054;
    double dn = static_cast<double>(n);
    double p = std::clamp(wins / dn, 0.0, 1.0);
    double denom = 1.0 + (z * z) / dn;
    double center = (p + (z * z) / (2.0 * dn)) / denom;
    double margin = (z / denom) * std::sqrt((p * (1.0 - p)) / dn + (z * z) / (4.0 * dn * dn));
    return {std::max(0.0, center - margin), std::min(1.0, center + margin)};
}

inline double compute_paired_se(const std::vector<double>& diffs, double mean) {
    if (diffs.size() <= 1) return 0.0;
    double sq = 0.0;
    for (double d : diffs) {
        double e = d - mean;
        sq += e * e;
    }
    double var = sq / static_cast<double>(diffs.size() - 1);
    return std::sqrt(var / static_cast<double>(diffs.size()));
}

inline std::vector<uint32_t> allocate_largest_remainder(const std::vector<double>& weights, uint32_t total) {
    std::vector<uint32_t> alloc(weights.size(), 0);
    if (weights.empty() || total == 0) return alloc;
    double sum_w = 0.0;
    for (double w : weights) sum_w += std::max(0.0, w);
    if (sum_w <= 1e-12) {
        for (uint32_t i = 0; i < total; ++i) alloc[i % weights.size()]++;
        return alloc;
    }
    std::vector<std::pair<double, std::size_t>> rems;
    rems.reserve(weights.size());
    uint32_t assigned = 0;
    for (std::size_t i = 0; i < weights.size(); ++i) {
        double exact = (std::max(0.0, weights[i]) / sum_w) * static_cast<double>(total);
        uint32_t fl = static_cast<uint32_t>(std::floor(exact));
        alloc[i] = fl;
        assigned += fl;
        rems.push_back({exact - static_cast<double>(fl), i});
    }
    std::sort(rems.begin(), rems.end(), [](const auto& a, const auto& b) {
        if (a.first != b.first) return a.first > b.first;
        return a.second < b.second;
    });
    for (std::size_t i = 0; assigned < total && i < rems.size(); ++i) {
        alloc[rems[i].second]++;
        assigned++;
    }
    return alloc;
}

inline std::vector<double> solve_mwu_nash(const std::vector<std::vector<double>>& payoff_matrix,
                                          uint32_t iterations = 1000) {
    std::size_t n = payoff_matrix.size();
    if (n == 0) return {};
    if (n == 1) return {1.0};
    uint32_t T = std::max<uint32_t>(1, iterations);
    double eta = std::sqrt(2.0 * std::log(static_cast<double>(n)) / static_cast<double>(T));
    std::vector<double> w(n, 1.0 / static_cast<double>(n));
    std::vector<double> sum_w(n, 0.0);
    std::vector<double> u(n, 0.0);

    for (uint32_t t = 0; t < T; ++t) {
        for (std::size_t i = 0; i < n; ++i) sum_w[i] += w[i];
        double max_u = -1e18;
        for (std::size_t i = 0; i < n; ++i) {
            double acc = 0.0;
            const auto& row = payoff_matrix[i];
            for (std::size_t j = 0; j < n && j < row.size(); ++j) {
                acc += row[j] * w[j];
            }
            u[i] = acc;
            if (acc > max_u) max_u = acc;
        }
        double norm = 0.0;
        for (std::size_t i = 0; i < n; ++i) {
            w[i] *= std::exp(eta * (u[i] - max_u));
            norm += w[i];
        }
        if (norm > 1e-18) {
            for (double& x : w) x /= norm;
        } else {
            std::fill(w.begin(), w.end(), 1.0 / static_cast<double>(n));
        }
    }
    double total = 0.0;
    for (double& x : sum_w) {
        x /= static_cast<double>(T);
        total += x;
    }
    if (total > 1e-18) {
        for (double& x : sum_w) x /= total;
    }
    return sum_w;
}

inline std::vector<std::pair<uint32_t, uint32_t>> build_circulant_pairings(uint32_t n, uint32_t target_deg) {
    std::vector<std::pair<uint32_t, uint32_t>> edges;
    if (n < 2 || target_deg == 0) return edges;
    uint32_t eff_deg = std::min<uint32_t>(target_deg, n - 1);
    std::set<std::pair<uint32_t, uint32_t>> seen;
    auto add_edge = [&](uint32_t u, uint32_t v) {
        if (u == v) return;
        if (u > v) std::swap(u, v);
        if (seen.insert({u, v}).second) edges.emplace_back(u, v);
    };
    auto add_stride = [&](uint32_t s) {
        for (uint32_t i = 0; i < n; ++i) add_edge(i, (i + s) % n);
    };

    uint32_t used_deg = 0;
    std::vector<bool> used_stride(n / 2 + 1, false);
    if (eff_deg >= 2 && n >= 3) {
        uint32_t ideal = std::max<uint32_t>(1, n / 4);
        uint32_t best_s = 1;
        uint32_t best_dist = n;
        for (uint32_t s = 1; s <= n / 2; ++s) {
            if (std::gcd(s, n) == 1) {
                uint32_t d = (s >= ideal) ? (s - ideal) : (ideal - s);
                if (d < best_dist || (d == best_dist && s >= ideal)) {
                    best_dist = d;
                    best_s = s;
                }
            }
        }
        add_stride(best_s);
        used_stride[best_s] = true;
        used_deg += (n % 2 == 0 && best_s * 2 == n) ? 1 : 2;

        for (uint32_t s = 1; s < (n + 1) / 2 && used_deg + 2 <= eff_deg; ++s) {
            if (used_stride[s]) continue;
            add_stride(s);
            used_stride[s] = true;
            used_deg += 2;
        }
    }
    if (used_deg < eff_deg) {
        if (n % 2 == 0) {
            add_stride(n / 2);
        } else if (n >= 3) {
            uint32_t half = n / 2;
            for (uint32_t i = 0; i < half; ++i) add_edge(i, i + half);
        }
    }
    return edges;
}

inline std::vector<double> solve_bradley_terry_mm(const std::vector<double>& heur_wr,
                                                  const std::vector<double>& wins,
                                                  const std::vector<std::vector<uint32_t>>& games_matrix,
                                                  double k0 = 2.0,
                                                  uint32_t iterations = 30) {
    const std::size_t n = heur_wr.size();
    if (n == 0) return {};
    std::vector<double> h(n, 0.5);
    std::vector<double> pi(n, 1.0);
    for (std::size_t i = 0; i < n; ++i) {
        h[i] = std::clamp(heur_wr[i], 0.05, 0.95);
        pi[i] = h[i] / (1.0 - h[i]);
    }
    std::vector<double> next_pi(n, 1.0);
    for (uint32_t iter = 0; iter < iterations; ++iter) {
        for (std::size_t i = 0; i < n; ++i) {
            double num = wins[i] + k0 * h[i];
            double den = k0 / (pi[i] + 1.0);
            for (std::size_t j = 0; j < n; ++j) {
                if (i != j && games_matrix[i][j] > 0) {
                    den += static_cast<double>(games_matrix[i][j]) / (pi[i] + pi[j]);
                }
            }
            next_pi[i] = (den > 1e-12) ? (num / den) : 1.0;
        }
        pi.swap(next_pi);
    }
    std::vector<double> fitness(n, 0.5);
    for (std::size_t i = 0; i < n; ++i) {
        fitness[i] = pi[i] / (pi[i] + 1.0);
    }
    return fitness;
}

// Home-Advantage Bradley-Terry (MM)：联合估计去先手偏差的实体强度 pi_i 与全局先手系数 gamma
// P(i 先手胜 j) = (gamma * pi_i) / (gamma * pi_i + pi_j)
struct HomeAdvantageBTResult {
    std::vector<double> pi;       // 原始强度参数 (anchor = 1.0)
    std::vector<double> rating;   // 归一化胜率评分 pi_i / (pi_i + 1)
    double gamma = 1.0;           // 先手优势乘子（同强度镜像局先手胜率 = gamma / (gamma + 1)）
};

inline HomeAdvantageBTResult solve_home_advantage_bt_mm(
    const std::vector<double>& heur_wr,
    const std::vector<std::vector<double>>& p0_wins,
    const std::vector<std::vector<uint32_t>>& p0_games,
    double k0 = 2.0,
    double k_gamma = 2.0,
    uint32_t iterations = 40) {
    HomeAdvantageBTResult out;
    const std::size_t n = heur_wr.size();
    if (n == 0) return out;

    std::vector<double> h(n, 0.5);
    out.pi.assign(n, 1.0);
    for (std::size_t i = 0; i < n; ++i) {
        h[i] = std::clamp(heur_wr[i], 0.05, 0.95);
        out.pi[i] = h[i] / (1.0 - h[i]);
    }
    out.gamma = 1.0;

    std::vector<double> total_w(n, 0.0);
    double total_p0_w = 0.0;
    for (std::size_t i = 0; i < n; ++i) {
        for (std::size_t j = 0; j < n; ++j) {
            if (i == j || p0_games[i][j] == 0) continue;
            double wij = p0_wins[i][j];
            double nij = static_cast<double>(p0_games[i][j]);
            total_w[i] += wij;
            total_w[j] += (nij - wij);
            total_p0_w += wij;
        }
    }

    std::vector<double> next_pi(n, 1.0);
    for (uint32_t iter = 0; iter < iterations; ++iter) {
        // 1. 更新每个实体强度 pi_i
        for (std::size_t i = 0; i < n; ++i) {
            double num = total_w[i] + k0 * h[i];
            double den = k0 / (out.pi[i] + 1.0);
            for (std::size_t j = 0; j < n; ++j) {
                if (i == j) continue;
                if (p0_games[i][j] > 0) {
                    den += (out.gamma * static_cast<double>(p0_games[i][j])) /
                           (out.gamma * out.pi[i] + out.pi[j]);
                }
                if (p0_games[j][i] > 0) {
                    den += static_cast<double>(p0_games[j][i]) /
                           (out.gamma * out.pi[j] + out.pi[i]);
                }
            }
            next_pi[i] = (den > 1e-12) ? (num / den) : 1.0;
        }
        out.pi.swap(next_pi);

        // 2. 更新全局先手系数 gamma
        double g_num = total_p0_w + 0.5 * k_gamma;
        double g_den = k_gamma / (out.gamma + 1.0);
        for (std::size_t i = 0; i < n; ++i) {
            for (std::size_t j = 0; j < n; ++j) {
                if (i != j && p0_games[i][j] > 0) {
                    g_den += (out.pi[i] * static_cast<double>(p0_games[i][j])) /
                             (out.gamma * out.pi[i] + out.pi[j]);
                }
            }
        }
        out.gamma = (g_den > 1e-12) ? std::clamp(g_num / g_den, 0.1, 10.0) : 1.0;
    }

    out.rating.resize(n);
    for (std::size_t i = 0; i < n; ++i) {
        out.rating[i] = out.pi[i] / (out.pi[i] + 1.0);
    }
    return out;
}

// 零参数 Fisher 信息 James-Stein 经验贝叶斯收缩（C++20 与 Python analyze_report.py 严格同口径）
// 当小样本热手采样方差 mean(sigma_i^2) 接近或超过表观方差 Var(theta) 时自动向均值收缩，
// 高信号大样本下 shrink_factor -> 1.0 几乎无损保留原 BT 强度。
struct JamesSteinBTResult {
    std::vector<double> pi;            // 收缩后实体强度 exp(w_i * (theta_i - mean_theta))
    std::vector<double> rating;        // 归一化胜率评分 pi_i / (pi_i + 1)
    double mean_shrink_factor = 1.0;   // 平均收缩权重 w_bar in [0, 1]
};

inline JamesSteinBTResult shrink_bt_ratings_james_stein(
    const std::vector<double>& bt_pi,
    const std::vector<std::vector<uint32_t>>& p0_games,
    double gamma,
    double k0 = 1.5) {
    JamesSteinBTResult out;
    const std::size_t n = bt_pi.size();
    if (n <= 1) {
        out.pi = bt_pi;
        out.rating.resize(n);
        for (std::size_t i = 0; i < n; ++i) out.rating[i] = bt_pi[i] / (bt_pi[i] + 1.0);
        out.mean_shrink_factor = 1.0;
        return out;
    }
    std::vector<double> thetas(n, 0.0);
    double mean_t = 0.0;
    for (std::size_t i = 0; i < n; ++i) {
        thetas[i] = std::log(std::max(1e-9, bt_pi[i]));
        mean_t += thetas[i];
    }
    mean_t /= static_cast<double>(n);

    std::vector<double> centered(n, 0.0);
    double ss = 0.0;
    for (std::size_t i = 0; i < n; ++i) {
        centered[i] = thetas[i] - mean_t;
        ss += centered[i] * centered[i];
    }
    const double g = std::max(1e-6, gamma);
    std::vector<double> sig2(n, 0.0);
    double sum_sig2 = 0.0;
    for (std::size_t i = 0; i < n; ++i) {
        double info = std::max(1e-6, k0) * 0.25;
        for (std::size_t j = 0; j < n; ++j) {
            if (i == j) continue;
            if (p0_games[i][j] > 0) {
                double p = (g * bt_pi[i]) / std::max(1e-12, g * bt_pi[i] + bt_pi[j]);
                info += static_cast<double>(p0_games[i][j]) * p * (1.0 - p);
            }
            if (p0_games[j][i] > 0) {
                double p = (g * bt_pi[j]) / std::max(1e-12, g * bt_pi[j] + bt_pi[i]);
                info += static_cast<double>(p0_games[j][i]) * p * (1.0 - p);
            }
        }
        sig2[i] = 1.0 / std::max(1e-6, info);
        sum_sig2 += sig2[i];
    }
    const double sample_var = ss / static_cast<double>(std::max<std::size_t>(1, n - 1));
    const double mean_sig2 = sum_sig2 / static_cast<double>(n);
    const double tau2 = std::max(0.0, sample_var - mean_sig2);

    out.pi.resize(n, 1.0);
    out.rating.resize(n, 0.5);
    double sum_w = 0.0;
    for (std::size_t i = 0; i < n; ++i) {
        double denom = tau2 + sig2[i];
        double w = (denom > 1e-12) ? (tau2 / denom) : 0.0;
        sum_w += w;
        out.pi[i] = std::exp(w * centered[i]);
        out.rating[i] = out.pi[i] / (out.pi[i] + 1.0);
    }
    out.mean_shrink_factor = sum_w / static_cast<double>(n);
    return out;
}

// 稀疏支付矩阵 Empirical Bayes 收缩：未交手/小样本向 BT 预测胜率收缩，消除 0.5 盲填失真
inline std::vector<std::vector<double>> shrink_payoff_matrix_eb(
    const std::vector<std::vector<double>>& sym_wins,
    const std::vector<std::vector<uint32_t>>& sym_games,
    const std::vector<double>& bt_pi,
    double kappa = 4.0) {
    const std::size_t n = bt_pi.size();
    std::vector<std::vector<double>> M(n, std::vector<double>(n, 0.5));
    for (std::size_t i = 0; i < n; ++i) {
        for (std::size_t j = 0; j < n; ++j) {
            if (i == j) {
                M[i][j] = 0.5;
                continue;
            }
            double p_bt = bt_pi[i] / std::max(1e-12, bt_pi[i] + bt_pi[j]);
            double nij = static_cast<double>(sym_games[i][j]);
            double wij = sym_wins[i][j];
            M[i][j] = (wij + kappa * p_bt) / (nij + kappa);
        }
    }
    return M;
}

// 单种群对称双人博弈 alpha-Rank（Omidshafiei et al. 2019）：稳健处理循环克制与稀疏噪声
inline std::vector<double> solve_alpha_rank(const std::vector<std::vector<double>>& payoff_matrix,
                                            double alpha = 10.0,
                                            uint32_t pop_m = 50,
                                            uint32_t max_iters = 500) {
    const std::size_t n = payoff_matrix.size();
    if (n == 0) return {};
    if (n == 1) return {1.0};

    std::vector<std::vector<double>> C(n, std::vector<double>(n, 0.0));
    const double inv_n1 = 1.0 / static_cast<double>(n - 1);
    const double inv_m = 1.0 / static_cast<double>(std::max<uint32_t>(1, pop_m));

    for (std::size_t i = 0; i < n; ++i) {
        double off_sum = 0.0;
        for (std::size_t j = 0; j < n; ++j) {
            if (i == j) continue;
            // 从策略 i 突变至策略 j 的适应度差：payoff[j][i] - payoff[i][j]
            double diff = payoff_matrix[j][i] - payoff_matrix[i][j];
            double rho = inv_m;
            double x = alpha * diff;
            if (std::abs(x) > 1e-8) {
                if (x > 0.0) {
                    // 数值稳定写法：rho = (1 - e^{-x}) / (1 - e^{-m*x})
                    double num = 1.0 - std::exp(-x);
                    double den = 1.0 - std::exp(-static_cast<double>(pop_m) * x);
                    rho = (den > 1e-15) ? (num / den) : num;
                } else {
                    // x < 0: 分子分母同乘 e^{m*x} 避免大 y 时 exp(y) 溢出
                    double y = -x;
                    double emy = std::exp(-static_cast<double>(pop_m) * y);
                    double num = std::exp(-static_cast<double>(pop_m - 1) * y) - emy;
                    double den = 1.0 - emy;
                    rho = (den > 1e-15) ? (num / den) : 0.0;
                }
            }
            rho = std::clamp(rho, 1e-12, 1.0);
            C[i][j] = inv_n1 * rho;
            off_sum += C[i][j];
        }
        C[i][i] = std::max(0.0, 1.0 - off_sum);
    }

    // 幂迭代求马尔可夫链平稳分布 pi = pi * C
    std::vector<double> pi(n, 1.0 / static_cast<double>(n));
    std::vector<double> next(n, 0.0);
    for (uint32_t it = 0; it < max_iters; ++it) {
        std::fill(next.begin(), next.end(), 0.0);
        for (std::size_t i = 0; i < n; ++i) {
            for (std::size_t j = 0; j < n; ++j) {
                next[j] += pi[i] * C[i][j];
            }
        }
        double norm = 0.0;
        double max_diff = 0.0;
        for (std::size_t i = 0; i < n; ++i) norm += next[i];
        if (norm > 1e-15) {
            for (std::size_t i = 0; i < n; ++i) {
                next[i] /= norm;
                max_diff = std::max(max_diff, std::abs(next[i] - pi[i]));
            }
        }
        pi.swap(next);
        if (max_diff < 1e-10) break;
    }
    return pi;
}

} // namespace verideck::core
