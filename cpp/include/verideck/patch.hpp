#pragma once

#include "verideck/card_def.hpp"
#include "verideck/evolution.hpp"
#include <cstdint>
#include <optional>
#include <string>
#include <tuple>
#include <utility>
#include <vector>

namespace verideck {

struct CardPatch {
    std::string name;
    std::optional<int> cost;
    std::optional<int> atk;
    std::optional<int> hp;
};

struct PatchThresholds {
    double max_first_player_dev = 0.08;      // |P0_WR - 0.5| 相对回归上限
    double abs_max_first_player_dev = 0.15;  // |P0_WR - 0.5| 绝对红线（防温水煮青蛙漂移）
    double max_exploitability = 0.08;        // 红队终态 Hold-out 可利用度上限
    double max_exploit_increase = 0.03;      // 红队可利用度较基线最大允许增幅
    double max_cross_version_exploit = 0.12; // 跨版本红队（新版本冠军打基线 Meta）可利用度上限
    // v5.1.0 (Direction E): Cross-Version Hold-out 确认阈值 + 序贯功效感知增补（Sequential Power-Aware Top-up）
    // 初始 24 对 Hold-out 的 95% CI 下界须 > cross_version_ci_threshold 才判 Meta Break；
    // 若因果/可利用度条件已全部满足但 ci_low 落在 [cross_version_topup_ci_floor, cross_version_ci_threshold]
    // 的模糊带，仅对该单一候选按独立派生种子追加 Hold-out 对至 cross_version_topup_target_pairs 并合并重算。
    double cross_version_ci_threshold = 0.54;
    double cross_version_topup_ci_floor = 0.42;
    uint32_t cross_version_topup_target_pairs = 96;
    bool enable_cross_version_topup = true;
    double min_entropy_drop = 0.35;          // Meta 归一化熵最大允许跌幅（且新熵 < 0.35 即有效卡组 < 1.87 垄断才触发）
    double min_skill_wr = 0.80;              // 技巧深度下限
    double max_otk_rate = 0.30;              // <=4T 极速斩杀率上限
    double max_card_abs_delta = 0.30;        // 单卡绝对消融 ΔWR 上限
};

struct BalanceLossWeights {
    double first_player_dev = 1.5;
    double exploitability = 2.0;
    double uncountered_threat_penalty = 0.25;
    double entropy_deficit = 0.4;
    double fast_otk = 0.8;
    double skill_gap = 1.5;
    double max_card_delta = 1.2;
    double target_skill_wr = 0.85;
};

struct PatchSpec {
    std::vector<CardPatch> cards;
    std::vector<std::pair<std::string, int>> rules;
    PatchThresholds thresholds;
    BalanceLossWeights loss_weights;
};

struct PatchVerifyConfig {
    uint32_t games = 80;
    uint32_t skill_games = 40;
    uint32_t ismcts_iters = 35;
    uint32_t deck_size = 20;
    uint32_t ablation_pairs = 24;
    uint32_t psro_rounds = 2;
    uint32_t num_threads = 2;
    bool run_red_team = true;
    std::string meta_solver = "mwu";
    HeuristicWeights weights;
};

struct SnapshotMetrics {
    double first_player_wr = 0.5;
    double draw_rate = 0.0;
    double avg_turns = 0.0;
    double fast_otk_rate = 0.0;
    uint32_t infinite_loops = 0;
    double skill_wr = 0.5;
    double norm_entropy = 0.0;
    double map_elites_coverage = 0.0;
    double map_elites_qd = 0.0;
    double initial_exploitability = 0.0;   // Round 0 初始红队经验可利用度（有限预算 BR 下界）
    double residual_exploitability = 0.0;  // 终态 (最后一轮 PSRO 后) 残余经验可利用度
    double exploitability = 0.0;           // 门禁与损失统一口径（= residual_exploitability）
    double br_holdout_wr = 0.5;
    double br_ci_low = 0.0;
    uint32_t red_team_holdout_games = 0;
    uint32_t red_team_iters = 0;
    std::string red_team_status = "SKIPPED";
    double max_abs_card_delta = 0.0;
    std::vector<AblationResult> card_ablation;

    // v3.1: 红队反例可复现见证（用于 CI 失败溯源与策划定位）
    std::vector<uint16_t> witness_br_deck;
    std::vector<uint16_t> witness_meta_deck;
    uint64_t witness_seed = 0;
    bool witness_br_first = true;
    uint32_t witness_turns = 0;
    std::vector<std::string> witness_replay_log;

    // v3.2: 保存终态 Meta 卡组与纳什权重，支撑跨版本红队检测 (Cross-Version Meta Break)
    std::vector<std::vector<uint16_t>> meta_decks;
    std::vector<double> meta_weights;
};

struct ModifiedCardDiff {
    uint16_t card_id = 0;
    std::string name;
    int base_cost = 0, patched_cost = 0;
    int base_atk = 0, patched_atk = 0;
    int base_hp = 0, patched_hp = 0;
    double base_delta = 0.0, base_se = 0.0;
    double patched_delta = 0.0, patched_se = 0.0;
};

struct CounterfactualTwinWitness {
    uint64_t seed = 0;
    bool br_first = true;
    bool causal_flip = false;
    std::vector<uint16_t> br_deck;
    std::vector<uint16_t> meta_deck;
    int8_t base_winner = -1;
    uint32_t base_turns = 0;
    std::vector<std::string> base_replay_log;
    int8_t patched_winner = -1;
    uint32_t patched_turns = 0;
    std::vector<std::string> patched_replay_log;
};

struct PatchVerifyResult {
    SnapshotMetrics baseline;
    SnapshotMetrics patched;
    std::vector<ModifiedCardDiff> modified_cards;
    bool gate_passed = true;
    std::vector<std::string> gate_reasons;
    double base_loss = 0.0;
    double patched_loss = 0.0;
    // v3.2 / v3.3 / v3.6: 跨版本红队检测（新版本冠军卡组 vs 非镜像基线 Meta 池，CRN 反事实差分 + 双生见证回放）
    double cross_version_br_wr = 0.5;
    double cross_version_base_wr = 0.5;
    double cross_version_causal_delta = 0.0;
    double cross_version_diff_z = 0.0;
    double cross_version_ci_low = 0.0;
    double cross_version_exploit = 0.0;
    uint32_t cross_version_games = 0;
    std::vector<uint16_t> cross_version_deck;
    CounterfactualTwinWitness cross_version_witness;
    // v5.1.0 (Direction E): 序贯功效感知增补（Sequential Power-Aware Top-up）审计字段
    // 顶层 cross_version_* 始终为门禁实际使用的最终统计（未增补时 == initial_*）。
    bool cross_version_topup_triggered = false;
    uint32_t cross_version_initial_pairs = 0;
    uint32_t cross_version_topup_added_pairs = 0;
    uint32_t cross_version_final_pairs = 0;
    double cross_version_initial_br_wr = 0.5;
    double cross_version_initial_base_wr = 0.5;
    double cross_version_initial_causal_delta = 0.0;
    double cross_version_initial_diff_z = 0.0;
    double cross_version_initial_ci_low = 0.0;
    double cross_version_initial_exploit = 0.0;
    uint32_t cross_version_initial_games = 0;
};

// 计算 CardDatabase 全量内容指纹（覆盖全部规则参数、阵营表、卡牌属性、光环/奥秘与字节码），杜绝跨规则缓存污染
std::string database_fingerprint(const CardDatabase& db);

// 解析 patch.json（无外部依赖、严格白名单与 \uXXXX UTF-8 支持的 JSON 解析器）
PatchSpec parse_patch_json_string(const std::string& json_text);
PatchSpec parse_patch_json_file(const std::string& filepath);

// 将 PatchSpec 应用到 CardDatabase 副本并做完整合法性校验（如拒绝修改法术攻血、越界规则参数）
CardDatabase apply_patch(const CardDatabase& base_db, const PatchSpec& patch);

// 综合失衡损失函数（支持自定义目标权重，与 python/auto_balance.py 同口径，基于终态 residual_exploitability）
double compute_balance_loss(const SnapshotMetrics& m,
                            const BalanceLossWeights& weights = BalanceLossWeights{});

// 评测单个规则库快照（可用于基线缓存复用）
SnapshotMetrics evaluate_snapshot(const CardDatabase& db,
                                  const PatchVerifyConfig& cfg,
                                  uint64_t seed);

// 基线快照缓存读写（严格校验规则内容指纹、引擎/缓存版本、seed 与核心配置一致性，杜绝跨规则污染）
void save_snapshot_cache_file(const std::string& filepath,
                              const SnapshotMetrics& snap,
                              const CardDatabase& base_db,
                              uint64_t seed,
                              const PatchVerifyConfig& cfg);
bool load_snapshot_cache_file(const std::string& filepath,
                              SnapshotMetrics& out,
                              const CardDatabase& expected_db,
                              uint64_t expected_seed,
                              const PatchVerifyConfig& expected_cfg);

// 纯函数：配对 CRN Hold-out 汇总，与 Python external_sim_bridge.summarize_paired_crn 同口径：
// 返回 (mean_pat, ci_low, mean_diff, diff_z)；配对 SE 用 ddof=1，ci_low = clamp(mean_pat - 1.96*se_pat, 0, 1)。
// 供 Stage-2b 跨版本 Hold-out 与双端 parity 单测复用，保证两端在相同输入上给出相同数字。
std::tuple<double, double, double, double> summarize_paired_crn(
    const std::vector<double>& pair_pat, const std::vector<double>& pair_diff);

// 纯函数评估核心回归门禁（无限循环、先手偏差、技巧深度、极速斩杀、残余红队、Meta 熵崩塌与跨版本反事实门禁）
void evaluate_snapshot_gates(PatchVerifyResult& res,
                             const PatchThresholds& th,
                             bool run_red_team);

// 严格同 CRN 种子对比 Baseline vs Patched 并执行 CI 回归门禁判定（可选传入已缓存基线）
PatchVerifyResult run_patch_verification(const CardDatabase& base_db,
                                         const PatchSpec& patch,
                                         const PatchVerifyConfig& cfg,
                                         uint64_t seed,
                                         const SnapshotMetrics* cached_baseline = nullptr);

} // namespace verideck
