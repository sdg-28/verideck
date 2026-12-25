#pragma once

#include "verideck/engine.hpp"
#include "verideck/ismcts.hpp"
#include <cstdint>
#include <string>
#include <vector>

namespace verideck {

struct EvolutionConfig {
    uint32_t population_size = 16;
    uint32_t generations = 15;
    uint32_t deck_size = 20;
    uint32_t max_copies = 2;
    uint32_t top_decks_for_matrix = 6;
    uint32_t matrix_games_per_pair = 24;
    uint32_t matrix_ismcts_iters = 60;
    uint32_t mcts_eval_interval = 5;     // 每隔 N 代切入轻量瑞士制 IS-MCTS（0 表示关闭）
    uint32_t mcts_swiss_iters = 20;      // 周期瑞士制 MCTS 迭代次数
    uint32_t mcts_swiss_opponents = 3;   // 瑞士制每套卡组对战相邻对手数（每对手先后手各 1 局）
    uint32_t num_threads = 2;
};

struct EvolvedDeckInfo {
    std::vector<uint16_t> cards;
    double fitness = 0.5;
};

// v2.3: 规则自适应 2D MAP-Elites 生态档案库
struct MapElitesCell {
    uint32_t row = 0;
    uint32_t col = 0;
    bool occupied = false;
    uint32_t generation = 0;
    double fitness = 0.0;
    double avg_cost = 0.0;
    double spell_ratio = 0.0;
    std::vector<uint16_t> cards;
};

struct MapElitesArchive {
    std::string axis0_name;
    std::string axis1_name = "Mana Curve Quartile";
    std::vector<std::string> axis0_labels;
    std::vector<std::string> axis1_labels;
    std::vector<MapElitesCell> cells; // row-major: rows * cols
    double coverage = 0.0;
    double qd_score = 0.0;
};

struct EvolutionResult {
    std::vector<double> card_inclusion_rate;
    std::vector<EvolvedDeckInfo> top_decks;
    std::vector<std::vector<double>> payoff_matrix;
    std::vector<double> nash_weights;    // 纯 C++ MWU 时间平均近似最大熵纳什权重
    MapElitesArchive map_elites;         // v2.3: 2D 生态档案库
};

// v2.3.1: Best-Response 红队反制与轻量 PSRO 闭环配置/结果
struct RedTeamConfig {
    uint32_t psro_rounds = 2;
    uint32_t red_pop_size = 14;
    uint32_t red_generations = 8;
    uint32_t search_games_per_deck = 12;
    uint32_t stage1_mcts_rerank_iters = 16; // Stage 1 末代轻量 IS-MCTS 精排（防止漏掉慢热 Combo）
    uint32_t top_candidates_to_verify = 3;
    uint32_t stage2a_val_pairs = 10;        // Stage 2a 选冠独立验证集对数（= 20 局，隔离 Max-of-K 偏置）
    uint32_t holdout_pairs = 30;            // Stage 2b 唯一冠军独立 Final Hold-out 对数（= 60 局）
    uint32_t holdout_ismcts_iters = 40;
    uint32_t matrix_games_per_pair = 24;    // 与 EvolutionConfig 保持完全同口径
    uint32_t matrix_ismcts_iters = 60;      // 与 EvolutionConfig 保持完全同口径
    uint32_t deck_size = 20;
    uint32_t max_copies = 2;
    double exploit_ci_threshold = 0.52;     // Hold-out 95% Wilson CI 下界 > 0.52 判定有效漏洞
    bool use_alpha_rank_meta = false;       // false=MWU Max-Entropy Nash, true=alpha-Rank
    uint32_t num_threads = 2;
};

struct PsroRoundResult {
    uint32_t round_idx = 0;
    uint32_t meta_size = 0;
    double meta_entropy = 0.0;
    std::vector<uint16_t> br_deck;
    double br_search_wr = 0.5;
    double br_holdout_wr = 0.5;
    double br_ci_low = 0.0;
    double br_ci_high = 1.0;
    double exploitability = 0.0;         // Empirical exploitability (finite-budget BR lower bound): max(0, br_holdout_wr - 0.5)
    uint32_t holdout_games = 0;
    uint32_t red_pop_size = 0;
    uint32_t red_generations = 0;
    uint32_t holdout_ismcts_iters = 0;
    bool added_to_meta = false;

    // v3.1: 可复现反例见证（Reproducible Witness Replay）
    uint64_t witness_seed = 0;
    uint32_t witness_meta_idx = 0;
    bool witness_br_first = true;
    uint32_t witness_turns = 0;
    std::vector<uint16_t> witness_meta_deck;
    std::vector<std::string> witness_replay_log;
};

struct AblationResult {
    double delta = 0.0;
    double paired_se = 0.0;
    uint32_t pairs = 0;
};

struct MetaAblationEntry {
    bool evaluated = false;
    double delta = 0.0;
    double paired_se = 0.0;
    uint32_t pairs_evaluated = 0;
    uint32_t copies_replaced = 0;
    std::string status = "not_in_top_n"; // "evaluated" | "not_in_top_n" | "no_legal_substitute"
};

enum class SweepAxis : uint8_t {
    Cost = 0,
    Atk = 1,
    Hp = 2
};

struct CostSweepPoint {
    int value = 0;          // 通用轴值（Cost / Atk / Hp）
    uint8_t cost = 0;       // 兼容旧接口字段（当 axis == Cost 时等于 value）
    double ablation_delta = 0.0;
    double paired_se = 0.0;
};

struct CostSweepResult {
    uint16_t card_id = 0;
    std::string card_name;
    SweepAxis axis = SweepAxis::Cost;
    std::string axis_name = "cost";
    int original_value = 0;
    uint8_t original_cost = 0;
    std::vector<CostSweepPoint> points;
};

struct RuleSweepPoint {
    int value = 0;
    double first_player_wr = 0.5;
    double ci_low = 0.0;
    double ci_high = 1.0;
    double avg_turns = 0.0;
    double draw_rate = 0.0;
    uint32_t infinite_loops = 0;
    double skill_wr = 0.5;
};

struct RuleSweepResult {
    std::string param_name;
    int original_value = 0;
    uint32_t games_per_value = 0;
    uint32_t skill_games_per_value = 0;
    std::vector<RuleSweepPoint> points;
};

// 生成满足 max_copies 与 max_factions 构筑约束的合法随机卡组
std::vector<uint16_t> build_legal_random_deck(const CardDatabase& db,
                                              uint32_t deck_size,
                                              uint32_t max_copies,
                                              Rng& rng);

// 纯 C++ Multiplicative Weights Update (MWU) 时间平均近似最大熵纳什均衡求解
std::vector<double> solve_mwu_nash(const std::vector<std::vector<double>>& payoff_matrix,
                                   uint32_t iterations = 1000);

// 互质步长循环扩展图配对（连通、度数均衡、任意 N 无孤岛）
std::vector<std::pair<uint32_t, uint32_t>> build_circulant_pairings(uint32_t n, uint32_t target_deg);

// 锚定 Bradley-Terry (MM) 迭代排位（严格凹必收敛，无对局时退化为 clamp(heur_wr, 0.05, 0.95)）
std::vector<double> solve_bradley_terry_mm(const std::vector<double>& heur_wr,
                                           const std::vector<double>& wins,
                                           const std::vector<std::vector<uint32_t>>& games_matrix,
                                           double k0 = 2.0,
                                           uint32_t iterations = 30);

// 原地替换 host_deck 中全部 cid 槽位（不重排保持 CRN 抽牌对齐，优先选同阵营/中立中费用最近者）
bool build_substituted_deck(const CardDatabase& db,
                            const std::vector<uint16_t>& host_deck,
                            uint16_t cid,
                            uint32_t max_copies,
                            Rng& rng,
                            std::vector<uint16_t>& out_sub,
                            uint32_t& out_replaced);

// 协同进化（含阵营/曲线多样性保底 + 周期循环图 IS-MCTS 锚定 BT 排位 + MWU 纳什权重）
EvolutionResult run_deck_evolution(const GameEngine& engine,
                                   const EvolutionConfig& cfg,
                                   uint64_t seed);

// 轨道 1：随机合法卡组单卡消融（带配对样本标准误）
std::vector<AblationResult> run_card_ablation_detailed(const GameEngine& engine,
                                                       uint32_t deck_size,
                                                       uint32_t pairs_per_card,
                                                       uint32_t ismcts_iters,
                                                       uint32_t num_threads,
                                                       uint64_t seed);

// 兼容旧签名：仅返回消融 ΔWR 向量
std::vector<double> run_card_ablation(const GameEngine& engine,
                                      uint32_t deck_size,
                                      uint32_t pairs_per_card,
                                      uint32_t ismcts_iters,
                                      uint32_t num_threads,
                                      uint64_t seed);

// 轨道 2：双轨 Meta-Deck 留一法替换消融（对抗 Top-N 纳什环境池，CRN 配对）
std::vector<MetaAblationEntry> run_meta_deck_ablation(const GameEngine& engine,
                                                      const EvolutionResult& evo,
                                                      uint32_t pairs_per_card,
                                                      uint32_t ismcts_iters,
                                                      uint32_t num_threads,
                                                      uint64_t seed);

// 管线 A：单卡 1D 轴灵敏度扫描（支持 cost / atk / hp，拒绝法术扫 atk/hp，CRN 配对 SE）
CostSweepResult run_card_axis_sweep(const CardDatabase& base_db,
                                    uint16_t target_card_id,
                                    SweepAxis axis,
                                    uint32_t deck_size,
                                    uint32_t pairs_per_level,
                                    uint32_t ismcts_iters,
                                    uint32_t num_threads,
                                    uint64_t seed,
                                    HeuristicWeights weights = HeuristicWeights{});

// 兼容旧签名：单卡费用灵敏度扫描
CostSweepResult run_cost_sweep(const CardDatabase& base_db,
                               uint16_t target_card_id,
                               uint32_t deck_size,
                               uint32_t pairs_per_cost,
                               uint32_t ismcts_iters,
                               uint32_t num_threads,
                               uint64_t seed,
                               HeuristicWeights weights = HeuristicWeights{});

// 管线 B：独立轻量全局规则参数扫描（CRN 自博弈 + 95% Wilson CI + 平局/死循环监控 + 技巧深度）
RuleSweepResult run_global_rule_sweep(const CardDatabase& base_db,
                                      const std::string& param_name,
                                      const std::vector<int>& values,
                                      uint32_t deck_size,
                                      uint32_t games_per_value,
                                      uint32_t skill_games_per_value,
                                      uint32_t ismcts_iters,
                                      uint32_t num_threads,
                                      uint64_t seed,
                                      HeuristicWeights weights = HeuristicWeights{});

struct RedTeamPsroResult {
    std::string meta_solver = "mwu_nash"; // "mwu_nash" | "alpha_rank"
    std::string status = "ROBUST_META";   // "ROBUST_META" | "ABSORBED_BY_META" | "EXPLOIT_FOUND_UNEXPANDED" | "UNCOUNTERED_THREAT"
    std::vector<PsroRoundResult> rounds;
    std::vector<EvolvedDeckInfo> final_meta_decks;
    std::vector<std::vector<double>> final_payoff_matrix;
    std::vector<double> final_meta_weights;
};

// v2.3: Best-Response 红队搜索 + 独立 Hold-out CRN 复验 + 轻量 PSRO 闭环
RedTeamPsroResult run_red_team_psro(const GameEngine& engine,
                                    const EvolutionResult& base_evo,
                                    const RedTeamConfig& cfg,
                                    uint64_t seed);

} // namespace verideck
