// VeriDeck v6.0.0 Polyglot SDK Template — Unity / .NET C# Headless JSON-Stdio Combat Server (`verideck.sim.v1`)
// Zero third-party NuGet dependencies (uses System.Text.Json from .NET 6/8+ or Unity headless batchmode).
//
// Build & Run (.NET 8 console app):
//   dotnet run -- --label UnityArena_v1.0 --synergy-mult 1.05
//   python python/verideck_cli.py gate \
//     --base-cmd "dotnet run --project ./MyBattleSim -- --synergy-mult 1.05" \
//     --patched-cmd "dotnet run --project ./MyBattleSim -- --synergy-mult 2.35" --workers 4

using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;

namespace VeriDeckSdkTemplate
{
    public sealed record HeroDef(int Id, string Name, int Cost, string Role, double Hp, double Atk, double Armor);

    public static class UnityHeadlessServer
    {
        private static readonly HeroDef[] Catalog =
        {
            new(0, "Vanguard Alpha", 3, "tank", 200, 17, 12),
            new(1, "Aegis Warden",   2, "tank", 180, 15, 11),
            new(2, "Shadow Blade",   3, "dps",  115, 31,  3),
            new(3, "Pulse Ranger",   2, "dps",  110, 28,  3),
            new(4, "Chrono Mage",    4, "mage", 120, 25,  5),
            new(5, "Solar Cleric",   3, "heal", 140, 17,  7),
        };

        public static int Main(string[] args)
        {
            string label = "UnityHeadless_v1.0";
            double synergyMult = 1.05;
            for (int i = 0; i < args.Length - 1; i++)
            {
                if (args[i] == "--label") label = args[++i];
                else if (args[i] == "--synergy-mult") synergyMult = double.Parse(args[++i]);
            }

            string? line;
            while ((line = Console.ReadLine()) != null)
            {
                if (string.IsNullOrWhiteSpace(line)) continue;
                JsonDocument doc = null!;
                try
                {
                    doc = JsonDocument.Parse(line);
                }
                catch (JsonException)
                {
                    Console.WriteLine(JsonSerializer.Serialize(new { error = "Invalid JSON" }));
                    Console.Out.Flush();
                    continue;
                }
                using var _docScope = doc;
                var root = doc.RootElement;
                string op = root.TryGetProperty("op", out var opEl) ? (opEl.GetString() ?? "") : "";

                if (op == "info")
                {
                    var items = new List<object>();
                    foreach (var h in Catalog)
                        items.Add(new { id = h.Id, name = h.Name, cost = h.Cost, role = h.Role, axes = new[] { (double)h.Cost, h.Role == "dps" ? 1.0 : 0.0 } });
                    Console.WriteLine(JsonSerializer.Serialize(new { protocol_version = "verideck.sim.v1", name = label, build_size = 3, allow_duplicates = false, max_copies = 1, catalog = items }));
                    Console.Out.Flush();
                }
                else if (op == "simulate")
                {
                    var b0 = JsonSerializer.Deserialize<int[]>(root.GetProperty("build_p0").GetRawText()) ?? Array.Empty<int>();
                    var b1 = JsonSerializer.Deserialize<int[]>(root.GetProperty("build_p1").GetRawText()) ?? Array.Empty<int>();
                    ulong seed = root.GetProperty("seed").GetUInt64();
                    bool rec = root.TryGetProperty("record_replay", out var recEl) && recEl.GetBoolean();
                    // Replace with deterministic call into your Unity/C# combat simulation loop
                    var rng = new Random((int)(seed ^ (seed >> 32)));
                    double Score(int[] b)
                    {
                        bool combo = Array.IndexOf(b, 2) >= 0 && Array.IndexOf(b, 4) >= 0;
                        double s = 0;
                        foreach (int id in b)
                        {
                            var h = Catalog[id % Catalog.Length];
                            s += h.Hp * 0.15 + h.Atk * (combo && (id == 2 || id == 4) ? synergyMult : 1.0);
                        }
                        return s + rng.NextDouble() * 12.0;
                    }
                    double s0 = Score(b0), s1 = Score(b1);
                    int winner = s0 > s1 ? 0 : (s1 > s0 ? 1 : -1);
                    string resLbl = winner == 0 ? "P0 wins" : (winner == 1 ? "P1 wins" : "Draw");
                    var log = rec ? new[] { $"Seed={seed} P0Score={s0:F1} P1Score={s1:F1}", $"RESULT: {resLbl}" } : Array.Empty<string>();
                    Console.WriteLine(JsonSerializer.Serialize(new { winner, turns = 6, fast_otk = false, infinite_loop = false, replay_log = log }));
                    Console.Out.Flush();
                }
                else if (op == "quit") break;
                else
                {
                    Console.WriteLine(JsonSerializer.Serialize(new { error = $"Unknown op: {op}" }));
                    Console.Out.Flush();
                }
            }
            return 0;
        }
    }
}
