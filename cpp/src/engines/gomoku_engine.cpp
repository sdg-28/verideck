#include "verideck/engines/gomoku_engine.hpp"
#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <stdexcept>

namespace verideck::engines {

namespace {
constexpr int kDirs[4][2] = {{0, 1}, {1, 0}, {1, 1}, {1, -1}};
} // namespace

GomokuEngine::GomokuEngine(GomokuRules rules) : rules_(rules) {
    rules_.board_size = std::clamp<uint8_t>(rules_.board_size, 5, GomokuState::MAX_DIM);
    rules_.win_length = std::clamp<uint8_t>(rules_.win_length, 3, std::min<uint8_t>(6, rules_.board_size));
}

GomokuState GomokuEngine::init_state(Rng& /*rng*/) const {
    GomokuState st;
    st.size = rules_.board_size;
    st.board.fill(0);
    st.current_player = 0;
    st.player_color[0] = 1;
    st.player_color[1] = 2;
    st.moves_played = 0;
    st.swapped = false;
    st.game_over = false;
    st.winner = -1;
    return st;
}

int GomokuEngine::count_dir(const State& st, int r, int c, int dr, int dc, uint8_t color) const {
    int n = static_cast<int>(st.size);
    int cnt = 0;
    int nr = r + dr;
    int nc = c + dc;
    while (nr >= 0 && nr < n && nc >= 0 && nc < n &&
           st.board[static_cast<std::size_t>(nr * n + nc)] == color) {
        cnt++;
        nr += dr;
        nc += dc;
    }
    return cnt;
}

// 统计黑棋在 (r, c) 落子后，沿方向 (dr, dc) 产生的“有效四（冲四/活四）”数量：
// 若存在空位 e 使再落 e 恰好成精确 win_length（非长连），则为有效四；
// 同一直线上若有两个成五点且跨度 > win_length（如 X_XX_X），计为 2 个四（单线四四禁手）。
int GomokuEngine::count_fours_in_dir(const State& st, int r, int c, int dr, int dc) const {
    const int n = static_cast<int>(st.size);
    const int wlen = static_cast<int>(rules_.win_length);
    const int rad = wlen + 1;
    // 1D 局部切片，中心下标 = rad，假定 (r, c) 已落黑子(1)
    uint8_t line[16]{};
    const int L = 2 * rad + 1;
    for (int k = -rad; k <= rad; ++k) {
        int rr = r + k * dr;
        int cc = c + k * dc;
        if (k == 0) {
            line[k + rad] = 1;
        } else if (rr < 0 || rr >= n || cc < 0 || cc >= n) {
            line[k + rad] = 3; // 棋盘边界
        } else {
            line[k + rad] = st.board[static_cast<std::size_t>(rr * n + cc)];
        }
    }

    auto run_len_at = [&](int pos) -> int {
        int cnt = 1;
        for (int p = pos + 1; p < L && line[p] == 1; ++p) cnt++;
        for (int p = pos - 1; p >= 0 && line[p] == 1; --p) cnt++;
        return cnt;
    };

    int win_spots[16]{};
    int spot_cnt = 0;
    for (int pos = std::max(0, rad - wlen + 1); pos <= std::min(L - 1, rad + wlen - 1); ++pos) {
        if (line[pos] != 0) continue;
        line[pos] = 1;
        int len = run_len_at(pos);
        // 确认成五段包含中心点 rad
        int left_b = pos;
        while (left_b > 0 && line[left_b - 1] == 1) left_b--;
        int right_b = pos;
        while (right_b + 1 < L && line[right_b + 1] == 1) right_b++;
        bool covers_center = (left_b <= rad && rad <= right_b);
        bool exact_five = rules_.forbid_overline ? (len == wlen) : (len >= wlen);
        line[pos] = 0;
        if (covers_center && exact_five) {
            win_spots[spot_cnt++] = pos;
        }
    }

    if (spot_cnt == 0) return 0;
    if (spot_cnt == 1) return 1;
    // 活四 _XXXX_ 的两个成五点距离恰为 wlen（两端空位夹着 wlen-1 颗连续黑子），计 1 个活四；
    // 若两个成五点之间还夹着己方/异位跳子（或超过 2 个点），则单线形成双四！
    if (spot_cnt == 2 && (win_spots[1] - win_spots[0] == wlen)) {
        bool all_black = true;
        for (int p = win_spots[0] + 1; p < win_spots[1]; ++p) {
            if (line[p] != 1) { all_black = false; break; }
        }
        if (all_black) return 1;
    }
    return 2;
}

// 教科书级 Renju 活三判定（同时覆盖连活三 _XXX_ 与跳活三 _X_XX_ / _XX_X_）：
// 在方向 (dr, dc) 上存在空位 e，使再落 e 后恰好形成包含中心点的“活四”（两端空且不成过长连）
bool GomokuEngine::is_open_three_in_dir(const State& st, int r, int c, int dr, int dc) const {
    const int n = static_cast<int>(st.size);
    const int wlen = static_cast<int>(rules_.win_length);
    if (wlen < 4) return false;
    const int rad = wlen + 1;
    uint8_t line[16]{};
    const int L = 2 * rad + 1;
    for (int k = -rad; k <= rad; ++k) {
        int rr = r + k * dr;
        int cc = c + k * dc;
        if (k == 0) {
            line[k + rad] = 1;
        } else if (rr < 0 || rr >= n || cc < 0 || cc >= n) {
            line[k + rad] = 3;
        } else {
            line[k + rad] = st.board[static_cast<std::size_t>(rr * n + cc)];
        }
    }

    for (int pos = std::max(1, rad - wlen + 1); pos <= std::min(L - 2, rad + wlen - 1); ++pos) {
        if (line[pos] != 0) continue;
        line[pos] = 1;
        int left_b = pos;
        while (left_b > 0 && line[left_b - 1] == 1) left_b--;
        int right_b = pos;
        while (right_b + 1 < L && line[right_b + 1] == 1) right_b++;
        int len = right_b - left_b + 1;
        bool covers_center = (left_b <= rad && rad <= right_b);
        bool open_left = (left_b > 0 && line[left_b - 1] == 0);
        bool open_right = (right_b + 1 < L && line[right_b + 1] == 0);
        // 活四两端之外若紧贴己方黑子且开启长连禁手，则该端无法成精确五
        bool overline_left = rules_.forbid_overline && (left_b >= 2 && line[left_b - 2] == 1);
        bool overline_right = rules_.forbid_overline && (right_b + 2 < L && line[right_b + 2] == 1);
        line[pos] = 0;

        if (covers_center && len == wlen - 1 && open_left && open_right && !overline_left && !overline_right) {
            return true;
        }
    }
    return false;
}

bool GomokuEngine::is_forbidden_black_move(const State& st, int r, int c) const {
    if (!rules_.forbid_overline && !rules_.forbid_double_three && !rules_.forbid_double_four) return false;
    int n = static_cast<int>(st.size);
    if (r < 0 || r >= n || c < 0 || c >= n) return false;
    if (st.board[static_cast<std::size_t>(r * n + c)] != 0) return false;

    bool exact_win = false;
    bool overline = false;
    int total_fours = 0;
    int open_threes = 0;

    for (const auto& d : kDirs) {
        int len = 1 + count_dir(st, r, c, d[0], d[1], 1) + count_dir(st, r, c, -d[0], -d[1], 1);
        if (len == static_cast<int>(rules_.win_length)) {
            exact_win = true;
        } else if (len > static_cast<int>(rules_.win_length)) {
            overline = true;
        } else {
            int f_cnt = (rules_.forbid_double_four || rules_.forbid_double_three)
                ? count_fours_in_dir(st, r, c, d[0], d[1])
                : 0;
            if (rules_.forbid_double_four) total_fours += f_cnt;
            if (rules_.forbid_double_three && f_cnt == 0 && is_open_three_in_dir(st, r, c, d[0], d[1])) {
                open_threes++;
            }
        }
    }
    if (exact_win) return false; // 精确成五立即获胜，不受禁手限制
    if (rules_.forbid_overline && overline) return true;
    if (rules_.forbid_double_four && total_fours >= 2) return true;
    if (rules_.forbid_double_three && open_threes >= 2) return true;
    return false;
}

void GomokuEngine::legal_actions(const State& st, std::vector<Action>& out) const {
    out.clear();
    if (st.game_over) return;

    int n = static_cast<int>(st.size);
    int center = n / 2;

    if (st.moves_played == 0) {
        if (rules_.swap_rule == 2) {
            out.push_back(Action{static_cast<int16_t>(center * n + center)});
            return;
        }
        int rad = (n <= 7) ? (n / 2) : 2;
        for (int r = std::max(0, center - rad); r <= std::min(n - 1, center + rad); ++r) {
            for (int c = std::max(0, center - rad); c <= std::min(n - 1, center + rad); ++c) {
                out.push_back(Action{static_cast<int16_t>(r * n + c)});
            }
        }
        return;
    }

    // Swap1（一手交换）：仅在第 1 步落子后且尚未交换时提供一次，根治无限互换死循环
    if (rules_.swap_rule == 1 && st.moves_played == 1 && !st.swapped) {
        out.push_back(Action{GomokuAction::SWAP_ACTION});
    }

    uint8_t my_color = st.player_color[st.current_player];
    bool check_forbidden = (my_color == 1) &&
        (rules_.forbid_overline || rules_.forbid_double_three || rules_.forbid_double_four);
    bool pro_restrict = (rules_.swap_rule == 2 && st.moves_played == 2 && my_color == 1);

    std::array<uint8_t, GomokuState::MAX_DIM * GomokuState::MAX_DIM> near{};
    for (int r = 0; r < n; ++r) {
        for (int c = 0; c < n; ++c) {
            if (st.board[static_cast<std::size_t>(r * n + c)] == 0) continue;
            int r0 = std::max(0, r - 2), r1 = std::min(n - 1, r + 2);
            int c0 = std::max(0, c - 2), c1 = std::min(n - 1, c + 2);
            for (int nr = r0; nr <= r1; ++nr) {
                for (int nc = c0; nc <= c1; ++nc) {
                    if (st.board[static_cast<std::size_t>(nr * n + nc)] == 0) {
                        near[static_cast<std::size_t>(nr * n + nc)] = 1;
                    }
                }
            }
        }
    }

    for (int r = 0; r < n; ++r) {
        for (int c = 0; c < n; ++c) {
            std::size_t idx = static_cast<std::size_t>(r * n + c);
            if (!near[idx]) continue;
            if (pro_restrict && std::max(std::abs(r - center), std::abs(c - center)) <= 2) continue;
            if (check_forbidden && is_forbidden_black_move(st, r, c)) continue;
            out.push_back(Action{static_cast<int16_t>(idx)});
        }
    }

    if (out.empty()) {
        for (int r = 0; r < n; ++r) {
            for (int c = 0; c < n; ++c) {
                std::size_t idx = static_cast<std::size_t>(r * n + c);
                if (st.board[idx] != 0) continue;
                if (pro_restrict && std::max(std::abs(r - center), std::abs(c - center)) <= 2) continue;
                if (check_forbidden && is_forbidden_black_move(st, r, c)) continue;
                out.push_back(Action{static_cast<int16_t>(idx)});
            }
        }
    }
    // 若剩余全部空位均为黑棋禁手（无合法非禁手着法），放行首个空位交由 apply_action 判黑棋禁手负
    if (out.empty()) {
        for (int r = 0; r < n; ++r) {
            for (int c = 0; c < n; ++c) {
                std::size_t idx = static_cast<std::size_t>(r * n + c);
                if (st.board[idx] == 0) {
                    out.push_back(Action{static_cast<int16_t>(idx)});
                    return;
                }
            }
        }
    }
}

void GomokuEngine::apply_action(State& st, const Action& act, Rng& /*rng*/) const {
    if (st.game_over) return;

    if (act.cell == GomokuAction::SWAP_ACTION) {
        if (st.swapped) return; // 保护：禁止二次交换
        st.swapped = true;
        std::swap(st.player_color[0], st.player_color[1]);
        st.current_player = static_cast<uint8_t>(1 - st.current_player);
        return;
    }

    int n = static_cast<int>(st.size);
    if (act.cell < 0 || act.cell >= n * n) return;
    std::size_t idx = static_cast<std::size_t>(act.cell);
    if (st.board[idx] != 0) return;

    uint8_t color = st.player_color[st.current_player];
    int r = act.cell / n;
    int c = act.cell % n;

    if (color == 1 && (rules_.forbid_overline || rules_.forbid_double_three || rules_.forbid_double_four) &&
        is_forbidden_black_move(st, r, c)) {
        st.game_over = true;
        st.winner = static_cast<int8_t>(1 - st.current_player);
        return;
    }

    st.board[idx] = color;
    st.moves_played++;

    bool won = false;
    for (const auto& d : kDirs) {
        int len = 1 + count_dir(st, r, c, d[0], d[1], color) + count_dir(st, r, c, -d[0], -d[1], color);
        if (color == 1 && rules_.forbid_overline) {
            if (len == static_cast<int>(rules_.win_length)) { won = true; break; }
        } else {
            if (len >= static_cast<int>(rules_.win_length)) { won = true; break; }
        }
    }

    if (won) {
        st.game_over = true;
        st.winner = static_cast<int8_t>(st.current_player);
        return;
    }

    if (st.moves_played >= static_cast<uint16_t>(n * n)) {
        st.game_over = true;
        st.winner = -1;
        return;
    }

    st.current_player = static_cast<uint8_t>(1 - st.current_player);
}

double GomokuEngine::score_color(const State& st, uint8_t color) const {
    int n = static_cast<int>(st.size);
    int wlen = static_cast<int>(rules_.win_length);
    double score = 0.0;

    for (int r = 0; r < n; ++r) {
        for (int c = 0; c < n; ++c) {
            if (st.board[static_cast<std::size_t>(r * n + c)] != color) continue;
            for (const auto& d : kDirs) {
                int pr = r - d[0], pc = c - d[1];
                if (pr >= 0 && pr < n && pc >= 0 && pc < n &&
                    st.board[static_cast<std::size_t>(pr * n + pc)] == color) {
                    continue;
                }
                int len = 1 + count_dir(st, r, c, d[0], d[1], color);
                int er = r + len * d[0], ec = c + len * d[1];
                int open_ends = 0;
                if (pr >= 0 && pr < n && pc >= 0 && pc < n &&
                    st.board[static_cast<std::size_t>(pr * n + pc)] == 0) open_ends++;
                if (er >= 0 && er < n && ec >= 0 && ec < n &&
                    st.board[static_cast<std::size_t>(er * n + ec)] == 0) open_ends++;

                if (len >= wlen) score += 200.0;
                else if (len == wlen - 1) score += (open_ends == 2) ? 45.0 : (open_ends == 1 ? 10.0 : 0.0);
                else if (len == wlen - 2) score += (open_ends == 2) ? 8.5 : (open_ends == 1 ? 1.8 : 0.0);
                else if (len == wlen - 3 && open_ends == 2) score += 1.2;
            }
        }
    }
    return score;
}

GomokuAction GomokuEngine::select_rollout_action(const State& st,
                                                 const std::vector<Action>& legal,
                                                 Rng& rng) const {
    if (legal.size() <= 1) return legal.empty() ? Action{-1} : legal[0];

    int n = static_cast<int>(st.size);
    int wlen = static_cast<int>(rules_.win_length);
    int center = n / 2;
    uint8_t my_color = st.player_color[st.current_player];
    uint8_t op_color = st.player_color[1 - st.current_player];

    double best_score = -1e9;
    Action best = legal[0];
    bool has_urgent = false;

    for (const auto& act : legal) {
        if (act.cell == GomokuAction::SWAP_ACTION) {
            double sc = 5.0 + static_cast<double>(rng.next_u64() >> 11) * (1.0 / 9007199254740992.0);
            if (sc > best_score) { best_score = sc; best = act; }
            continue;
        }
        int r = static_cast<int>(act.cell) / n;
        int c = static_cast<int>(act.cell) % n;

        int my_max = 1;
        int op_max = 1;
        int my_open4 = 0;
        int op_open4 = 0;
        int my_open3 = 0;
        int op_open3 = 0;

        for (const auto& d : kDirs) {
            int c1 = count_dir(st, r, c, d[0], d[1], my_color);
            int c2 = count_dir(st, r, c, -d[0], -d[1], my_color);
            int mlen = 1 + c1 + c2;
            if (mlen > my_max) my_max = mlen;
            if (mlen >= wlen - 2) {
                int r1 = r + (c1 + 1) * d[0], col1 = c + (c1 + 1) * d[1];
                int r2 = r - (c2 + 1) * d[0], col2 = c - (c2 + 1) * d[1];
                bool o1 = (r1 >= 0 && r1 < n && col1 >= 0 && col1 < n &&
                           st.board[static_cast<std::size_t>(r1 * n + col1)] == 0);
                bool o2 = (r2 >= 0 && r2 < n && col2 >= 0 && col2 < n &&
                           st.board[static_cast<std::size_t>(r2 * n + col2)] == 0);
                if (mlen == wlen - 1 && o1 && o2) my_open4++;
                else if (mlen == wlen - 2 && o1 && o2) my_open3++;
            }

            int o1c = count_dir(st, r, c, d[0], d[1], op_color);
            int o2c = count_dir(st, r, c, -d[0], -d[1], op_color);
            int olen = 1 + o1c + o2c;
            if (olen > op_max) op_max = olen;
            if (olen >= wlen - 2) {
                int r1 = r + (o1c + 1) * d[0], col1 = c + (o1c + 1) * d[1];
                int r2 = r - (o2c + 1) * d[0], col2 = c - (o2c + 1) * d[1];
                bool open1 = (r1 >= 0 && r1 < n && col1 >= 0 && col1 < n &&
                              st.board[static_cast<std::size_t>(r1 * n + col1)] == 0);
                bool open2 = (r2 >= 0 && r2 < n && col2 >= 0 && col2 < n &&
                              st.board[static_cast<std::size_t>(r2 * n + col2)] == 0);
                if (olen == wlen - 1 && open1 && open2) op_open4++;
                else if (olen == wlen - 2 && open1 && open2) op_open3++;
            }
        }

        // 1. 立即成五必胜：直接返回
        bool exact_win = (my_color == 1 && rules_.forbid_overline) ? (my_max == wlen) : (my_max >= wlen);
        if (exact_win) return act;

        double sc = 0.0;
        if (op_max >= wlen) {
            sc = 10000.0; // 必防对手成五
            has_urgent = true;
        } else if (my_open4 > 0) {
            sc = 4000.0 + my_open4 * 400.0;
            has_urgent = true;
        } else if (op_open4 > 0) {
            sc = 3000.0 + op_open4 * 400.0;
            has_urgent = true;
        } else {
            if (my_max == wlen - 1) sc += 900.0;
            if (op_max == wlen - 1) sc += 750.0;
            sc += my_open3 * 350.0 + op_open3 * 280.0;
            sc += (my_max >= 2 ? my_max * 25.0 : 0.0) + (op_max >= 2 ? op_max * 18.0 : 0.0);
            int dist = std::abs(r - center) + std::abs(c - center);
            sc += std::max(0, n - dist) * 1.5;
        }
        sc += static_cast<double>(rng.next_u64() >> 11) * (2.0 / 9007199254740992.0);
        if (sc > best_score) {
            best_score = sc;
            best = act;
        }
    }

    // 非紧急局面保留 15% 随机探索以维持 Rollout 覆盖度
    if (!has_urgent && rng.next_uint(7) == 0) {
        return legal[rng.next_uint(static_cast<uint32_t>(legal.size()))];
    }
    return best;
}

double GomokuEngine::evaluate(const State& st, uint8_t player) const {
    if (st.game_over) {
        if (st.winner == static_cast<int8_t>(player)) return 1.0;
        if (st.winner == -1) return 0.5;
        return 0.0;
    }
    const int n = static_cast<int>(st.size);
    const int wlen = static_cast<int>(rules_.win_length);
    const uint8_t act_color = st.player_color[st.current_player];
    const uint8_t def_color = st.player_color[1 - st.current_player];

    // 检查行动方是否存在一步必胜（活四/冲四）或对手是否存在无法单步化解的双活四/活四
    auto has_forcing_four = [&](uint8_t color, bool check_forb) -> int {
        int wins = 0;
        for (int r = 0; r < n; ++r) {
            for (int c = 0; c < n; ++c) {
                std::size_t idx = static_cast<std::size_t>(r * n + c);
                if (st.board[idx] != 0) continue;
                if (check_forb && is_forbidden_black_move(st, r, c)) continue;
                bool makes_win = false;
                for (const auto& d : kDirs) {
                    int len = 1 + count_dir(st, r, c, d[0], d[1], color) + count_dir(st, r, c, -d[0], -d[1], color);
                    if (color == 1 && rules_.forbid_overline) {
                        if (len == wlen) { makes_win = true; break; }
                    } else if (len >= wlen) {
                        makes_win = true; break;
                    }
                }
                if (makes_win) {
                    wins++;
                    if (wins >= 2) return wins;
                }
            }
        }
        return wins;
    };

    const bool act_forb = (act_color == 1) && (rules_.forbid_overline || rules_.forbid_double_three || rules_.forbid_double_four);
    if (has_forcing_four(act_color, act_forb) >= 1) {
        // 行动方手握直接成五点（含冲四/跳四），下步必胜
        return (st.current_player == player) ? 0.995 : 0.005;
    }
    const bool def_forb = (def_color == 1) && (rules_.forbid_overline || rules_.forbid_double_three || rules_.forbid_double_four);
    if (has_forcing_four(def_color, def_forb) >= 2) {
        // 防守方已形成双冲四/活四，行动方单步无法全堵
        return (st.current_player == player) ? 0.02 : 0.98;
    }

    double my_s = score_color(st, st.player_color[player]);
    double op_s = score_color(st, st.player_color[1 - player]);
    double tempo = (st.current_player == player) ? 1.5 : -1.5;
    double diff = (my_s - op_s) + tempo;
    return 1.0 / (1.0 + std::exp(-diff * 0.14));
}

RuleSweepResult run_gomoku_rule_sweep(const GomokuRules& base_rules,
                                      const std::string& param_name,
                                      const std::vector<int>& values,
                                      uint32_t games_per_value,
                                      uint32_t skill_games_per_value,
                                      uint32_t mcts_iters,
                                      uint32_t num_threads,
                                      uint64_t seed) {
    RuleSweepResult res;
    res.param_name = param_name;
    res.games_per_value = games_per_value;
    res.skill_games_per_value = skill_games_per_value;

    auto apply_param = [&](GomokuRules& r, int val, int& orig_out) {
        if (param_name == "board_size") {
            orig_out = r.board_size;
            if (val < 5 || val > GomokuState::MAX_DIM) {
                throw std::runtime_error("Gomoku board_size out of range [5, 19]: " + std::to_string(val));
            }
            r.board_size = static_cast<uint8_t>(val);
        } else if (param_name == "win_length") {
            orig_out = r.win_length;
            if (val < 3 || val > 6) {
                throw std::runtime_error("Gomoku win_length out of range [3, 6]: " + std::to_string(val));
            }
            r.win_length = static_cast<uint8_t>(val);
        } else if (param_name == "forbid_overline") {
            orig_out = r.forbid_overline ? 1 : 0;
            r.forbid_overline = (val != 0);
        } else if (param_name == "forbid_double_three") {
            orig_out = r.forbid_double_three ? 1 : 0;
            r.forbid_double_three = (val != 0);
        } else if (param_name == "forbid_double_four") {
            orig_out = r.forbid_double_four ? 1 : 0;
            r.forbid_double_four = (val != 0);
        } else if (param_name == "swap_rule") {
            orig_out = r.swap_rule;
            if (val < 0 || val > 2) {
                throw std::runtime_error("Gomoku swap_rule out of range [0, 2]: " + std::to_string(val));
            }
            r.swap_rule = static_cast<uint8_t>(val);
        } else {
            throw std::runtime_error("Unsupported Gomoku rule sweep parameter: '" + param_name +
                                     "'. Supported: board_size, win_length, forbid_overline, forbid_double_three, forbid_double_four, swap_rule");
        }
    };

    for (std::size_t idx = 0; idx < values.size(); ++idx) {
        GomokuRules mod = base_rules;
        int orig_v = 0;
        apply_param(mod, values[idx], orig_v);
        if (idx == 0) res.original_value = orig_v;

        GomokuEngine eng(mod);
        auto ev = verideck::core::run_generic_eval(
            eng, games_per_value, skill_games_per_value, mcts_iters, num_threads, seed, false);

        RuleSweepPoint pt;
        pt.value = values[idx];
        pt.first_player_wr = ev.first_player_wr;
        pt.ci_low = ev.ci_low;
        pt.ci_high = ev.ci_high;
        pt.avg_turns = ev.avg_turns;
        pt.draw_rate = ev.draw_rate;
        pt.infinite_loops = ev.infinite_loops;
        pt.skill_wr = ev.skill_wr;
        res.points.push_back(pt);
    }
    return res;
}

} // namespace verideck::engines
