// VeriDeck v6.0.0 Polyglot SDK Template — Zero-Crate Rust JSON-Stdio Combat Server (`verideck.sim.v1`)
// Compile: rustc -O examples/sdk_templates/rust_stdio_server.rs -o rust_arena
// Run    : python python/verideck_cli.py gate \
//            --base-cmd "./rust_arena --synergy-mult 1.05" \
//            --patched-cmd "./rust_arena --synergy-mult 2.35" --workers 4

use std::env;
use std::io::{self, BufRead, Write};

fn splitmix64(state: &mut u64) -> u64 {
    *state = state.wrapping_add(0x9E37_79B9_7F4A_7C15);
    let mut z = *state;
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    z ^ (z >> 31)
}

fn extract_u64(line: &str, key: &str) -> u64 {
    let pat = format!("\"{}\":", key);
    line.find(&pat)
        .and_then(|pos| {
            let rest = line[pos + pat.len()..].trim_start();
            let digits: String = rest.chars().take_while(|c| c.is_ascii_digit()).collect();
            digits.parse::<u64>().ok()
        })
        .unwrap_or(0)
}

fn extract_ids(line: &str, key: &str) -> Vec<usize> {
    let pat = format!("\"{}\":", key);
    if let Some(pos) = line.find(&pat) {
        if let Some(lb) = line[pos..].find('[') {
            let start = pos + lb + 1;
            if let Some(rb) = line[start..].find(']') {
                return line[start..start + rb]
                    .split(',')
                    .filter_map(|s| s.trim().parse::<usize>().ok())
                    .collect();
            }
        }
    }
    Vec::new()
}

fn main() {
    let args: Vec<String> = env::args().collect();
    let mut synergy_mult: f64 = 1.05;
    let mut i = 1;
    while i + 1 < args.len() {
        if args[i] == "--synergy-mult" {
            synergy_mult = args[i + 1].parse().unwrap_or(1.05);
            i += 2;
        } else {
            i += 1;
        }
    }

    let stdin = io::stdin();
    let stdout = io::stdout();
    let mut out = io::BufWriter::new(stdout.lock());

    for line_res in stdin.lock().lines() {
        let line = match line_res { Ok(l) => l, Err(_) => break };
        if line.trim().is_empty() { continue; }

        if line.contains("\"op\":\"info\"") || line.contains("\"op\": \"info\"") {
            let info = r#"{"protocol_version":"verideck.sim.v1","name":"RustArena_v1.0","build_size":3,"allow_duplicates":false,"max_copies":1,"catalog":[{"id":0,"name":"Bastion","cost":3,"role":"tank","axes":[3,0]},{"id":1,"name":"Sentinel","cost":2,"role":"tank","axes":[2,0]},{"id":2,"name":"Railgun","cost":3,"role":"dps","axes":[3,1]},{"id":3,"name":"Ranger","cost":2,"role":"dps","axes":[2,1]},{"id":4,"name":"Chrono","cost":4,"role":"mage","axes":[4,1]},{"id":5,"name":"Cleric","cost":3,"role":"heal","axes":[3,0]}]}"#;
            let _ = writeln!(out, "{}", info);
            let _ = out.flush();
        } else if line.contains("\"op\":\"simulate\"") || line.contains("\"op\": \"simulate\"") {
            let b0 = extract_ids(&line, "build_p0");
            let b1 = extract_ids(&line, "build_p1");
            let mut rng = extract_u64(&line, "seed");
            let score = |b: &[usize], st: &mut u64| -> f64 {
                let combo = b.contains(&2) && b.contains(&4);
                let base: f64 = b.iter().map(|&id| {
                    let atk = match id { 2 => 31.0, 3 => 28.0, 4 => 25.0, _ => 18.0 };
                    if combo && (id == 2 || id == 4) { atk * synergy_mult } else { atk }
                }).sum();
                let jitter = ((splitmix64(st) >> 11) as f64 / 9007199254740992.0) * 14.0;
                base + jitter
            };
            let s0 = score(&b0, &mut rng);
            let s1 = score(&b1, &mut rng);
            let winner = if s0 > s1 { 0 } else if s1 > s0 { 1 } else { -1 };
            let _ = writeln!(out, "{{\"winner\":{},\"turns\":6,\"fast_otk\":false,\"infinite_loop\":false,\"replay_log\":[]}}", winner);
            let _ = out.flush();
        } else if line.contains("\"op\":\"quit\"") || line.contains("\"op\": \"quit\"") {
            break;
        } else if line.trim_start().starts_with('{') && line.contains("\"op\"") {
            // Unknown op: answer with a graceful error frame and stay responsive.
            let _ = writeln!(out, "{{\"error\":\"Unknown op\"}}");
            let _ = out.flush();
        } else {
            // Malformed JSON: answer with a graceful error frame and stay responsive.
            let _ = writeln!(out, "{{\"error\":\"Invalid JSON\"}}");
            let _ = out.flush();
        }
    }
}
