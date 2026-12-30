// VeriDeck v6.2.0 Polyglot SDK Template — Stdlib Go JSON-Stdio Combat Server (`verideck.sim.v1`)
// Build: go build -o go_arena examples/sdk_templates/go_stdio_server.go
// Run  : python python/verideck_cli.py gate \
//          --base-cmd "./go_arena -synergy-mult 1.05" \
//          --patched-cmd "./go_arena -synergy-mult 2.35" --workers 4

package main

import (
	"bufio"
	"encoding/json"
	"flag"
	"fmt"
	"math/rand"
	"os"
)

type Req struct {
	Op           string `json:"op"`
	BuildP0      []int  `json:"build_p0"`
	BuildP1      []int  `json:"build_p1"`
	Seed         int64  `json:"seed"`
	RecordReplay bool   `json:"record_replay"`
}

func main() {
	label := flag.String("label", "GoArena_v1.0", "Server label")
	synMult := flag.Float64("synergy-mult", 1.05, "Combo multiplier")
	flag.Parse()

	sc := bufio.NewScanner(os.Stdin)
	bw := bufio.NewWriter(os.Stdout)
	catalog := []map[string]any{
		{"id": 0, "name": "Bastion", "cost": 3, "role": "tank", "axes": []float64{3, 0}},
		{"id": 1, "name": "Sentinel", "cost": 2, "role": "tank", "axes": []float64{2, 0}},
		{"id": 2, "name": "Railgun", "cost": 3, "role": "dps", "axes": []float64{3, 1}},
		{"id": 3, "name": "Ranger", "cost": 2, "role": "dps", "axes": []float64{2, 1}},
		{"id": 4, "name": "Chrono", "cost": 4, "role": "mage", "axes": []float64{4, 1}},
		{"id": 5, "name": "Cleric", "cost": 3, "role": "heal", "axes": []float64{3, 0}},
	}

	for sc.Scan() {
		line := sc.Bytes()
		if len(line) == 0 {
			continue
		}
		var req Req
		if err := json.Unmarshal(line, &req); err != nil {
			resp, _ := json.Marshal(map[string]any{"error": fmt.Sprintf("Invalid JSON: %v", err)})
			bw.Write(resp)
			bw.WriteByte('\n')
			bw.Flush()
			continue
		}
		switch req.Op {
		case "info":
			resp, _ := json.Marshal(map[string]any{
				"protocol_version": "verideck.sim.v1",
				"name": *label, "build_size": 3, "allow_duplicates": false, "max_copies": 1, "catalog": catalog,
			})
			bw.Write(resp)
			bw.WriteByte('\n')
			bw.Flush()
		case "simulate":
			rng := rand.New(rand.NewSource(req.Seed))
			score := func(b []int) float64 {
				has2, has4 := false, false
				for _, id := range b {
					if id == 2 { has2 = true }
					if id == 4 { has4 = true }
				}
				s := 0.0
				for _, id := range b {
					atk := 18.0
					if id == 2 { atk = 31.0 } else if id == 3 { atk = 28.0 } else if id == 4 { atk = 25.0 }
					if has2 && has4 && (id == 2 || id == 4) { atk *= *synMult }
					s += atk
				}
				return s + rng.Float64()*14.0
			}
			s0, s1 := score(req.BuildP0), score(req.BuildP1)
			w := -1
			if s0 > s1 { w = 0 } else if s1 > s0 { w = 1 }
			logLines := []string{}
			if req.RecordReplay {
				resLbl := "Draw"
				if w == 0 { resLbl = "P0 wins" } else if w == 1 { resLbl = "P1 wins" }
				logLines = append(logLines, fmt.Sprintf("P0=%.1f vs P1=%.1f -> RESULT: %s", s0, s1, resLbl))
			}
			resp, _ := json.Marshal(map[string]any{
				"winner": w, "turns": 6, "fast_otk": false, "infinite_loop": false, "replay_log": logLines,
			})
			bw.Write(resp)
			bw.WriteByte('\n')
			bw.Flush()
		case "quit":
			return
		default:
			resp, _ := json.Marshal(map[string]any{"error": fmt.Sprintf("Unknown op: %s", req.Op)})
			bw.Write(resp)
			bw.WriteByte('\n')
			bw.Flush()
		}
	}
}
