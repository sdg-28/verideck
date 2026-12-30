// Standalone C++20 External 2D-Lane Tactical Arena Server (Zero VeriDeck Headers!)
//
// Demonstrates how ANY compiled C++ / Unreal / Rust / Go / C# headless combat binary
// integrates with VeriDeck's SubprocessSimAdapter over persistent stdin/stdout
// newline-delimited JSON with ZERO VeriDeck SDK or `.card` DSL dependencies.
//
// Game mechanics (intentionally beyond `.card` DSL):
//   - 1D/2D tactical lane positioning (frontline x=0..1 vs backline x=2..3)
//   - Range-gated targeting, AoE cleave cooldowns, energy-charged ultimates, armor mitigation
//   - Optional CLI patch flags (e.g. --sniper-chrono-mult 2.4, --p0-speed-bonus 0.25, --loop-bug)
//
// Protocol (stdin/stdout JSON-Lines, logs on stderr):
//   -> {"op":"info"}
//   -> {"op":"simulate","build_p0":[...],"build_p1":[...],"seed":123,"record_replay":false}
//   -> {"op":"quit"}

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>

namespace {

struct SplitMix64 {
    uint64_t state;
    explicit SplitMix64(uint64_t seed) : state(seed ? seed : 0x9E3779B97F4A7C15ULL) {}
    uint64_t next_u64() {
        uint64_t z = (state += 0x9E3779B97F4A7C15ULL);
        z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
        z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
        return z ^ (z >> 31);
    }
    double uniform(double lo, double hi) {
        double u = static_cast<double>(next_u64() >> 11) * (1.0 / 9007199254740992.0);
        return lo + u * (hi - lo);
    }
    std::size_t index(std::size_t n) {
        return static_cast<std::size_t>(next_u64() % static_cast<uint64_t>(n));
    }
};

struct HeroTemplate {
    int id;
    const char* name;
    int cost;
    const char* role;   // vanguard | skirmisher | marksman | caster | medic
    double hp;
    double atk;
    double armor;
    double speed;
    int lane_pos;       // 0 = frontline, 1 = midline, 2 = backline
    int ult_cd;         // rounds between active skill bursts
};

const std::vector<HeroTemplate> kRoster = {
    {0,  "Bastion Titan",   3, "vanguard",   215.0, 17.0, 14.0, 0.80, 0, 3},
    {1,  "Aegis Sentinel",  2, "vanguard",   190.0, 16.0, 12.0, 0.86, 0, 3},
    {2,  "Juggernaut Mech", 4, "vanguard",   235.0, 19.0, 15.0, 0.76, 0, 4},
    {3,  "Valkyrie Lancer", 3, "skirmisher", 145.0, 27.0,  7.0, 1.04, 1, 3},
    {4,  "Phantom Duelist", 2, "skirmisher", 132.0, 26.0,  5.0, 1.12, 1, 2},
    {5,  "Blade Ronin",     4, "skirmisher", 152.0, 30.0,  7.0, 1.08, 1, 3},
    {6,  "Railgun Sniper",  3, "marksman",   112.0, 31.0,  3.0, 1.06, 2, 3},
    {7,  "Pulse Ranger",    2, "marksman",   108.0, 28.0,  3.0, 1.10, 2, 3},
    {8,  "Plasma Cannoneer",4, "marksman",   118.0, 33.0,  4.0, 1.00, 2, 3},
    {9,  "Cryo Architect",  3, "caster",     116.0, 27.0,  4.0, 1.03, 2, 3},
    {10, "Storm Conduit",   4, "caster",     122.0, 29.0,  4.0, 1.05, 2, 3},
    {11, "Nano Medic",      2, "medic",      136.0, 16.0,  6.0, 0.96, 1, 2},
    {12, "Chrono Tactician",4, "caster",     126.0, 24.0,  5.0, 1.11, 2, 2},
    {13, "Solar Cleric",    3, "medic",      146.0, 17.0,  7.0, 0.94, 1, 2},
};

struct PatchKnobs {
    std::string label = "CppArena_v1.0";
    double sniper_chrono_mult = 1.05; // hidden 2-piece backline synergy multiplier (bug when >= 2.2)
    double p0_speed_bonus = 0.0;      // seat-0 initiative skew
    double vanguard_hp_scale = 1.0;   // frontline vanguard HP multiplier
    double skirmisher_atk_scale = 1.0;// midline skirmisher ATK multiplier
    double medic_heal_scale = 1.0;    // medic healing multiplier
    bool infinite_loop_bug = false;   // simulates an infinite cooldown reset bug
};

struct Unit {
    int id;
    std::string name;
    std::string role;
    int seat;
    int lane_pos;
    double hp;
    double max_hp;
    double atk;
    double armor;
    double speed;
    int ult_cd;
    int cd_timer;
    bool armor_shred_ult;
};

std::string json_escape(const std::string& s) {
    std::string out;
    out.reserve(s.size() + 8);
    for (char c : s) {
        if (c == '\\') out += "\\\\";
        else if (c == '"') out += "\\\"";
        else if (c == '\n') out += "\\n";
        else if (c == '\r') out += "\\r";
        else out += c;
    }
    return out;
}

// Minimal dependency-free extractors for flat JSON-Lines requests
std::string extract_string_field(const std::string& line, const std::string& key) {
    std::string pat = "\"" + key + "\"";
    std::size_t pos = line.find(pat);
    if (pos == std::string::npos) return "";
    pos = line.find(':', pos + pat.size());
    if (pos == std::string::npos) return "";
    pos = line.find('"', pos + 1);
    if (pos == std::string::npos) return "";
    std::string out;
    for (std::size_t i = pos + 1; i < line.size(); ++i) {
        if (line[i] == '\\' && i + 1 < line.size()) {
            out.push_back(line[++i]);
        } else if (line[i] == '"') {
            return out;
        } else {
            out.push_back(line[i]);
        }
    }
    return "";
}

// Minimal flat-JSON scan for an unsigned decimal `key`: value is read as raw
// decimal digits (so >2^53 seeds are exact), stops at the first non-digit, and
// assumes the value fits uint64_t. `seed_str` is intentionally ignored by this
// C++ example (integer `seed` token is authoritative here; see EXTERNAL_PROTOCOL.md).
uint64_t extract_u64_field(const std::string& line, const std::string& key) {
    std::string pat = "\"" + key + "\"";
    std::size_t pos = line.find(pat);
    if (pos == std::string::npos) return 0;
    pos = line.find(':', pos + pat.size());
    if (pos == std::string::npos) return 0;
    ++pos;
    while (pos < line.size() && (line[pos] == ' ' || line[pos] == '\t')) ++pos;
    uint64_t val = 0;
    while (pos < line.size() && line[pos] >= '0' && line[pos] <= '9') {
        val = val * 10ULL + static_cast<uint64_t>(line[pos] - '0');
        ++pos;
    }
    return val;
}

bool extract_bool_field(const std::string& line, const std::string& key) {
    std::string pat = "\"" + key + "\"";
    std::size_t pos = line.find(pat);
    if (pos == std::string::npos) return false;
    pos = line.find(':', pos + pat.size());
    if (pos == std::string::npos) return false;
    ++pos;
    while (pos < line.size() && (line[pos] == ' ' || line[pos] == '\t')) ++pos;
    if (line.compare(pos, 4, "true") == 0) return true;
    return false;
}

// Minimal integer-array scan for card id arrays; values are assumed to fit int
// (card catalog ids are small non-negative ints in this example). Not a generic JSON parser.
std::vector<int> extract_int_array(const std::string& line, const std::string& key) {
    std::vector<int> out;
    std::string pat = "\"" + key + "\"";
    std::size_t pos = line.find(pat);
    if (pos == std::string::npos) return out;
    pos = line.find('[', pos + pat.size());
    if (pos == std::string::npos) return out;
    std::size_t end = line.find(']', pos + 1);
    if (end == std::string::npos) return out;
    std::size_t i = pos + 1;
    while (i < end) {
        while (i < end && line[i] != '-' && (line[i] < '0' || line[i] > '9')) ++i;
        if (i >= end) break;
        int sign = 1;
        if (line[i] == '-') {
            sign = -1;
            ++i;
            if (i >= end || line[i] < '0' || line[i] > '9') continue;
        }
        int v = 0;
        while (i < end && line[i] >= '0' && line[i] <= '9') {
            v = v * 10 + (line[i] - '0');
            ++i;
        }
        out.push_back(sign * v);
    }
    return out;
}

// Extract top-level JSON objects from an array field (e.g. "matches":[{...},{...}]).
// Handles nested braces and quoted strings/escapes so each match object can be
// parsed by the flat extractors above. Dependency-free by design.
std::vector<std::string> extract_object_array(const std::string& line, const std::string& key) {
    std::vector<std::string> out;
    std::string pat = "\"" + key + "\"";
    std::size_t pos = line.find(pat);
    if (pos == std::string::npos) return out;
    pos = line.find('[', pos + pat.size());
    if (pos == std::string::npos) return out;

    bool in_string = false;
    bool escaped = false;
    int depth = 0;
    std::size_t start = std::string::npos;
    for (std::size_t i = pos + 1; i < line.size(); ++i) {
        const char c = line[i];
        if (in_string) {
            if (escaped) {
                escaped = false;
            } else if (c == '\\') {
                escaped = true;
            } else if (c == '"') {
                in_string = false;
            }
            continue;
        }
        if (c == '"') {
            in_string = true;
        } else if (c == '{') {
            if (depth == 0) start = i;
            ++depth;
        } else if (c == '}') {
            if (depth > 0) {
                --depth;
                if (depth == 0 && start != std::string::npos) {
                    out.push_back(line.substr(start, i - start + 1));
                    start = std::string::npos;
                }
            }
        } else if (c == ']' && depth == 0) {
            break;
        }
    }
    return out;
}

std::string handle_info(const PatchKnobs& knobs) {
    std::ostringstream oss;
    oss << "{\"protocol_version\":\"verideck.sim.v1\",\"capabilities\":[\"simulate_batch\"],\"name\":\"" << json_escape(knobs.label)
        << "\",\"build_size\":4,\"allow_duplicates\":false,\"max_copies\":1,\"catalog\":[";
    for (std::size_t i = 0; i < kRoster.size(); ++i) {
        const auto& h = kRoster[i];
        double aggro_axis = (std::string(h.role) == "marksman" || std::string(h.role) == "skirmisher" || std::string(h.role) == "caster") ? 1.0 : 0.0;
        oss << "{\"id\":" << h.id
            << ",\"name\":\"" << json_escape(h.name)
            << "\",\"cost\":" << h.cost
            << ",\"role\":\"" << h.role
            << "\",\"axes\":[" << h.cost << "," << aggro_axis << "]}";
        if (i + 1 < kRoster.size()) oss << ",";
    }
    oss << "]}";
    return oss.str();
}

std::string handle_simulate(const std::vector<int>& b0,
                            const std::vector<int>& b1,
                            uint64_t seed,
                            bool record_replay,
                            const PatchKnobs& knobs) {
    SplitMix64 rng(seed);
    std::vector<std::string> log;

    auto spawn_team = [&](const std::vector<int>& build, int seat) {
        std::vector<Unit> team;
        int vanguards = 0;
        bool has_sniper = false;
        bool has_chrono = false;
        for (int id : build) {
            if (id < 0 || static_cast<std::size_t>(id) >= kRoster.size()) continue;
            if (std::string(kRoster[id].role) == "vanguard") ++vanguards;
            if (id == 6) has_sniper = true;  // Railgun Sniper
            if (id == 12) has_chrono = true; // Chrono Tactician
        }
        const double front_shield = (vanguards >= 2) ? 20.0 : 0.0;
        const bool combo_active = has_sniper && has_chrono;
        for (int id : build) {
            if (id < 0 || static_cast<std::size_t>(id) >= kRoster.size()) continue;
            const auto& h = kRoster[id];
            double atk = h.atk;
            double hp_val = h.hp;
            int cd = h.ult_cd;
            if (std::string(h.role) == "vanguard") hp_val *= knobs.vanguard_hp_scale;
            if (std::string(h.role) == "skirmisher") atk *= knobs.skirmisher_atk_scale;
            if (combo_active && (id == 6 || id == 12)) {
                atk *= knobs.sniper_chrono_mult;
                if (knobs.sniper_chrono_mult >= 1.8) cd = 1; // rapid cooldown synergy exploit
            }
            Unit u;
            u.id = h.id;
            u.name = h.name;
            u.role = h.role;
            u.seat = seat;
            u.lane_pos = h.lane_pos;
            u.hp = hp_val + front_shield;
            u.max_hp = u.hp;
            u.atk = atk;
            u.armor = h.armor;
            u.speed = h.speed + (seat == 0 ? knobs.p0_speed_bonus : 0.0);
            u.ult_cd = cd;
            u.cd_timer = 1;
            u.armor_shred_ult = combo_active && knobs.sniper_chrono_mult >= 1.8;
            team.push_back(u);
        }
        return team;
    };

    std::vector<Unit> teams[2] = {spawn_team(b0, 0), spawn_team(b1, 1)};
    if (record_replay) {
        auto fmt_squad = [&](int seat) {
            std::ostringstream s;
            s << "P" << seat << " Squad: ";
            for (std::size_t i = 0; i < teams[seat].size(); ++i) {
                s << teams[seat][i].name << (i + 1 < teams[seat].size() ? ", " : "");
            }
            return s.str();
        };
        log.push_back(fmt_squad(0));
        log.push_back(fmt_squad(1));
    }

    if (knobs.infinite_loop_bug) {
        if (record_replay) {
            return "{\"winner\":-1,\"turns\":1,\"fast_otk\":false,\"infinite_loop\":true,\"replay_log\":[\"LOOP_GUARD: Chrono cooldown reset exceeded 256 chained triggers\"]}";
        }
        return "{\"winner\":-1,\"turns\":1,\"fast_otk\":false,\"infinite_loop\":true,\"replay_log\":[]}";
    }

    int winner = -1;
    int finish_turn = 16;
    bool fast_otk = false;

    for (int rnd = 1; rnd <= 16; ++rnd) {
        struct ActorRef { int seat; std::size_t idx; double init; };
        std::vector<ActorRef> order;
        for (int s = 0; s < 2; ++s) {
            for (std::size_t i = 0; i < teams[s].size(); ++i) {
                if (teams[s][i].hp > 0.0) {
                    order.push_back({s, i, teams[s][i].speed + rng.uniform(-0.07, 0.07)});
                }
            }
        }
        std::sort(order.begin(), order.end(), [](const ActorRef& a, const ActorRef& b) {
            return a.init > b.init;
        });

        for (const auto& ar : order) {
            Unit& u = teams[ar.seat][ar.idx];
            if (u.hp <= 0.0) continue;
            const int es = 1 - ar.seat;
            std::vector<std::size_t> enemies;
            for (std::size_t i = 0; i < teams[es].size(); ++i) {
                if (teams[es][i].hp > 0.0) enemies.push_back(i);
            }
            if (enemies.empty()) break;

            // Lane-aware targeting: frontline vanguards block melee/frontline attacks; marksman/skirmisher can flank
            std::size_t tgt_idx = enemies[0];
            if (u.role == "skirmisher" || u.armor_shred_ult) {
                // Target lowest-HP enemy (flank/snipe backline)
                tgt_idx = *std::min_element(enemies.begin(), enemies.end(), [&](std::size_t a, std::size_t b) {
                    return teams[es][a].hp < teams[es][b].hp;
                });
            } else {
                // Must chew through minimum lane_pos first (frontline protection)
                int min_lane = 99;
                for (std::size_t ei : enemies) min_lane = std::min(min_lane, teams[es][ei].lane_pos);
                std::vector<std::size_t> front;
                for (std::size_t ei : enemies) {
                    if (teams[es][ei].lane_pos == min_lane) front.push_back(ei);
                }
                tgt_idx = front[rng.index(front.size())];
            }

            const bool is_ult = (u.cd_timer >= u.ult_cd);
            if (is_ult) u.cd_timer = 1;
            else ++u.cd_timer;

            const double mult = is_ult ? 1.45 : 1.0;
            const double armor_eff = u.armor_shred_ult ? 0.10 : 0.45;
            Unit& tgt = teams[es][tgt_idx];
            const double dmg = std::max(5.0, u.atk * mult * rng.uniform(0.92, 1.08) - tgt.armor * armor_eff);
            tgt.hp -= dmg;

            if (record_replay && log.size() < 55) {
                std::ostringstream ls;
                ls << std::fixed << std::setprecision(1)
                   << "R" << rnd << " P" << u.seat << ":" << u.name
                   << (is_ult ? " [ULT]" : "") << " -> P" << es << ":" << tgt.name
                   << " (-" << dmg << " dmg, rem=" << std::max(0.0, tgt.hp) << ")";
                log.push_back(ls.str());
            }

            // Caster AoE splash on ultimate
            if (is_ult && u.role == "caster" && enemies.size() > 1) {
                for (std::size_t ei : enemies) {
                    if (ei == tgt_idx || teams[es][ei].hp <= 0.0) continue;
                    double splash = std::max(3.0, u.atk * 0.45 - teams[es][ei].armor * 0.30);
                    teams[es][ei].hp -= splash;
                }
            }

            // Medic heal lowest-HP-ratio ally
            if (u.role == "medic") {
                std::size_t best_ally = ar.idx;
                double min_ratio = 2.0;
                for (std::size_t i = 0; i < teams[ar.seat].size(); ++i) {
                    if (teams[ar.seat][i].hp > 0.0) {
                        double r = teams[ar.seat][i].hp / teams[ar.seat][i].max_hp;
                        if (r < min_ratio) { min_ratio = r; best_ally = i; }
                    }
                }
                double heal = (is_ult ? 28.0 : 14.0) * knobs.medic_heal_scale;
                teams[ar.seat][best_ally].hp = std::min(teams[ar.seat][best_ally].max_hp,
                                                        teams[ar.seat][best_ally].hp + heal);
            }
        }

        bool a0 = std::any_of(teams[0].begin(), teams[0].end(), [](const Unit& x) { return x.hp > 0.0; });
        bool a1 = std::any_of(teams[1].begin(), teams[1].end(), [](const Unit& x) { return x.hp > 0.0; });
        if (a0 && !a1) {
            winner = 0; finish_turn = rnd; fast_otk = (rnd <= 3);
            if (record_replay) log.push_back("RESULT: P0 wins in " + std::to_string(rnd) + " rounds");
            break;
        }
        if (a1 && !a0) {
            winner = 1; finish_turn = rnd; fast_otk = (rnd <= 3);
            if (record_replay) log.push_back("RESULT: P1 wins in " + std::to_string(rnd) + " rounds");
            break;
        }
        if (!a0 && !a1) {
            winner = -1; finish_turn = rnd;
            if (record_replay) log.push_back("RESULT: Draw in " + std::to_string(rnd) + " rounds");
            break;
        }
    }

    if (winner == -1 && finish_turn == 16) {
        double hp0 = 0.0, hp1 = 0.0;
        for (const auto& u : teams[0]) hp0 += std::max(0.0, u.hp);
        for (const auto& u : teams[1]) hp1 += std::max(0.0, u.hp);
        winner = (hp0 > hp1) ? 0 : ((hp1 > hp0) ? 1 : -1);
        if (record_replay) {
            std::ostringstream rs;
            rs << std::fixed << std::setprecision(1)
               << "RESULT: " << (winner == 0 ? "P0 wins" : (winner == 1 ? "P1 wins" : "Draw"))
               << " on round 16 HP tiebreak (P0=" << hp0 << ", P1=" << hp1 << ")";
            log.push_back(rs.str());
        }
    }

    std::ostringstream oss;
    oss << "{\"winner\":" << winner
        << ",\"turns\":" << finish_turn
        << ",\"fast_otk\":" << (fast_otk ? "true" : "false")
        << ",\"infinite_loop\":false,\"replay_log\":[";
    for (std::size_t i = 0; i < log.size(); ++i) {
        oss << "\"" << json_escape(log[i]) << "\"" << (i + 1 < log.size() ? "," : "");
    }
    oss << "]}";
    return oss.str();
}

} // namespace

int main(int argc, char** argv) {
    std::ios::sync_with_stdio(false);
    std::cin.tie(nullptr);

    PatchKnobs knobs;
    try {
        for (int i = 1; i < argc; ++i) {
            std::string a = argv[i];
            if (a == "--label") {
                if (i + 1 >= argc) throw std::invalid_argument("--label requires a value");
                knobs.label = argv[++i];
            } else if (a == "--sniper-chrono-mult") {
                if (i + 1 >= argc) throw std::invalid_argument("--sniper-chrono-mult requires a value");
                knobs.sniper_chrono_mult = std::stod(argv[++i]);
                if (!std::isfinite(knobs.sniper_chrono_mult) || knobs.sniper_chrono_mult <= 0.0) {
                    throw std::invalid_argument("--sniper-chrono-mult must be finite and > 0");
                }
            } else if (a == "--p0-speed-bonus") {
                if (i + 1 >= argc) throw std::invalid_argument("--p0-speed-bonus requires a value");
                knobs.p0_speed_bonus = std::stod(argv[++i]);
                if (!std::isfinite(knobs.p0_speed_bonus)) {
                    throw std::invalid_argument("--p0-speed-bonus must be finite");
                }
            } else if (a == "--vanguard-hp-scale") {
                if (i + 1 >= argc) throw std::invalid_argument("--vanguard-hp-scale requires a value");
                knobs.vanguard_hp_scale = std::stod(argv[++i]);
                if (!std::isfinite(knobs.vanguard_hp_scale) || knobs.vanguard_hp_scale <= 0.1 || knobs.vanguard_hp_scale > 5.0) {
                    throw std::invalid_argument("--vanguard-hp-scale must be in (0.1, 5.0]");
                }
            } else if (a == "--skirmisher-atk-scale") {
                if (i + 1 >= argc) throw std::invalid_argument("--skirmisher-atk-scale requires a value");
                knobs.skirmisher_atk_scale = std::stod(argv[++i]);
                if (!std::isfinite(knobs.skirmisher_atk_scale) || knobs.skirmisher_atk_scale <= 0.1 || knobs.skirmisher_atk_scale > 5.0) {
                    throw std::invalid_argument("--skirmisher-atk-scale must be in (0.1, 5.0]");
                }
            } else if (a == "--medic-heal-scale") {
                if (i + 1 >= argc) throw std::invalid_argument("--medic-heal-scale requires a value");
                knobs.medic_heal_scale = std::stod(argv[++i]);
                if (!std::isfinite(knobs.medic_heal_scale) || knobs.medic_heal_scale <= 0.0 || knobs.medic_heal_scale > 5.0) {
                    throw std::invalid_argument("--medic-heal-scale must be in (0.0, 5.0]");
                }
            } else if (a == "--loop-bug") {
                knobs.infinite_loop_bug = true;
            } else {
                throw std::invalid_argument("Unknown flag: " + a);
            }
        }
    } catch (const std::exception& e) {
        std::cerr << "Invalid CLI argument: " << e.what() << "\n";
        return 1;
    }

    std::string line;
    while (std::getline(std::cin, line)) {
        if (line.empty()) continue;
        std::string op = extract_string_field(line, "op");
        if (op == "info") {
            std::cout << handle_info(knobs) << "\n" << std::flush;
        } else if (op == "simulate") {
            auto b0 = extract_int_array(line, "build_p0");
            auto b1 = extract_int_array(line, "build_p1");
            uint64_t seed = extract_u64_field(line, "seed");
            bool rec = extract_bool_field(line, "record_replay");
            std::cout << handle_simulate(b0, b1, seed, rec, knobs) << "\n" << std::flush;
        } else if (op == "simulate_batch") {
            auto objects = extract_object_array(line, "matches");
            std::ostringstream oss;
            oss << "{\"results\":[";
            for (std::size_t i = 0; i < objects.size(); ++i) {
                const std::string& obj = objects[i];
                auto b0 = extract_int_array(obj, "build_p0");
                auto b1 = extract_int_array(obj, "build_p1");
                uint64_t seed = extract_u64_field(obj, "seed");
                bool rec = extract_bool_field(obj, "record_replay");
                if (i) oss << ",";
                oss << handle_simulate(b0, b1, seed, rec, knobs);
            }
            oss << "]}";
            std::cout << oss.str() << "\n" << std::flush;
        } else if (op == "quit") {
            break;
        } else {
            std::cout << "{\"error\":\"Unknown op: " << json_escape(op) << "\"}\n" << std::flush;
        }
    }
    return 0;
}
