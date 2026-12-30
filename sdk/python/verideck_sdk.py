#!/usr/bin/env python3
"""
VeriDeck v6.2.0 Turnkey Python SDK for External Simulators (`verideck.sim.v1`).

Zero third-party dependencies. Wrap any Python game/combat simulator in ~20 lines:

    from verideck_sdk import CatalogItem, MatchResult, VeriDeckServer

    class MyGameServer(VeriDeckServer):
        name = "MyGame_v1.0"
        build_size = 4

        def catalog(self):
            return [
                CatalogItem(id=0, name="Knight", ax0=0.0, ax1=3.0),
                CatalogItem(id=1, name="Mage",   ax0=1.0, ax1=4.0),
                ...
            ]

        def simulate(self, build_p0, build_p1, seed, record_replay=False):
            # Must be 100% deterministic given (build_p0, build_p1, seed)!
            return MatchResult(winner=0, turns=7, replay_log=["R1: ..."] if record_replay else [])

    if __name__ == "__main__":
        MyGameServer().serve_stdio()

Safety guarantees:
  - Redirects global `sys.stdout` to `sys.stderr` while serving, writing JSON-Lines frames
    exclusively to the original stdout descriptor -> accidental `print()` statements in user
    code or third-party libraries NEVER corrupt the JSON-Lines RPC stream (and remain thread-safe).
  - Strictly emits `"protocol_version": "verideck.sim.v1"` plus synchronized `ax0`/`ax1` and `axes`.
  - Validates `catalog`, `build_size`, and `MatchResult` before emitting responses.

Usage:
  python sdk/python/verideck_sdk.py --demo
  python sdk/python/verideck_sdk.py --self-test
"""
from __future__ import annotations

import json
import math
import os
import random
import sys
import traceback
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

SDK_VERSION = "6.2.0"
PROTOCOL_VERSION = "verideck.sim.v1"


@dataclass(frozen=True)
class CatalogItem:
    id: int
    name: str
    ax0: float = 0.0
    ax1: float = 0.0
    cost: float = 1.0
    role: str = ""
    extra: Dict[str, Any] = field(default_factory=dict)

    def to_wire_dict(self) -> Dict[str, Any]:
        if not isinstance(self.id, int) or isinstance(self.id, bool) or self.id < 0:
            raise ValueError(f"CatalogItem.id must be int >= 0, got {self.id!r}")
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError(f"CatalogItem.name must be non-empty string, got {self.name!r}")
        ax0_f = float(self.ax0)
        ax1_f = float(self.ax1)
        cost_f = float(self.cost)
        if not (math.isfinite(ax0_f) and math.isfinite(ax1_f) and math.isfinite(cost_f)):
            raise ValueError(f"CatalogItem '{self.name}' axes and cost must be finite numbers")
        d: Dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "cost": cost_f,
            "role": str(self.role),
            "ax0": ax0_f,
            "ax1": ax1_f,
            "axes": [ax0_f, ax1_f],
        }
        if self.extra:
            for k, v in self.extra.items():
                if k not in d:
                    d[k] = v
        return d


@dataclass
class MatchResult:
    """Deterministic match outcome returned by `VeriDeckServer.simulate`.

    Wire contract (`verideck.sim.v1` `SimulateResponse`):
      - `winner`: int in {-1, 0, 1} (0=P0 win, 1=P1 win, -1=draw); bool is rejected.
      - `turns`: int >= 1; bool is rejected.
      - `fast_otk` / `infinite_loop`: strict bool (omitted -> defaults to False on dataclass).
      - `replay_log`: list[str] (non-string elements are rejected, not coerced).
    """

    winner: int  # 0 = P0 win, 1 = P1 win, -1 = draw
    turns: int = 1
    fast_otk: bool = False
    infinite_loop: bool = False
    replay_log: List[str] = field(default_factory=list)

    def to_wire_dict(self) -> Dict[str, Any]:
        if isinstance(self.winner, bool) or not isinstance(self.winner, int):
            raise ValueError(f"MatchResult.winner must be int in {{-1, 0, 1}}, got {self.winner!r}")
        if isinstance(self.turns, bool) or not isinstance(self.turns, int):
            raise ValueError(f"MatchResult.turns must be int >= 1, got {self.turns!r}")
        w = int(self.winner)
        if w not in (-1, 0, 1):
            raise ValueError(f"MatchResult.winner must be in {{-1, 0, 1}}, got {w!r}")
        t = int(self.turns)
        if t < 1:
            raise ValueError(f"MatchResult.turns must be >= 1, got {t!r}")
        if not isinstance(self.fast_otk, bool) or not isinstance(self.infinite_loop, bool):
            raise ValueError("MatchResult.fast_otk and infinite_loop must be bool")
        if not isinstance(self.replay_log, list) or any(not isinstance(x, str) for x in self.replay_log):
            raise ValueError("MatchResult.replay_log must be a list of str")
        return {
            "winner": w,
            "turns": t,
            "fast_otk": self.fast_otk,
            "infinite_loop": self.infinite_loop,
            "replay_log": list(self.replay_log),
        }


class VeriDeckServer(ABC):
    """Subclass this to expose any Python simulator over `verideck.sim.v1` JSON-Stdio."""

    name: str = "CustomGame"
    build_size: int = 4
    allow_duplicates: bool = False
    max_copies: int = 1
    axis_names: Optional[Sequence[str]] = None

    @abstractmethod
    def catalog(self) -> Sequence[CatalogItem]:
        """Return the legal catalog of units/cards/loadout pieces."""

    @abstractmethod
    def simulate(
        self,
        build_p0: Sequence[int],
        build_p1: Sequence[int],
        seed: int,
        record_replay: bool = False,
    ) -> MatchResult:
        """Deterministically simulate one match given `(build_p0, build_p1, seed)`."""

    def build_info_payload(self) -> Dict[str, Any]:
        items = [it.to_wire_dict() for it in self.catalog()]
        if len(items) < 2:
            raise ValueError("VeriDeckServer.catalog() must return at least 2 items")
        ids = [it["id"] for it in items]
        if len(set(ids)) != len(ids):
            raise ValueError("VeriDeckServer.catalog() contains duplicate item IDs")
        eff_max_copies = max(1, int(self.max_copies)) if self.allow_duplicates else 1
        cap = len(items) * eff_max_copies
        if int(self.build_size) < 1 or int(self.build_size) > cap:
            raise ValueError(f"build_size={self.build_size} exceeds catalog capacity {cap}")
        payload: Dict[str, Any] = {
            "protocol_version": PROTOCOL_VERSION,
            "capabilities": ["simulate_batch"],
            "name": str(self.name),
            "build_size": int(self.build_size),
            "allow_duplicates": bool(self.allow_duplicates),
            "max_copies": eff_max_copies,
            "catalog": items,
        }
        if self.axis_names and len(self.axis_names) == 2:
            payload["axis_names"] = [str(self.axis_names[0]), str(self.axis_names[1])]
        return payload

    def serve_stdio(self) -> int:
        """Run the persistent JSON-Lines RPC loop with OS fd-level stdout->stderr isolation."""
        orig_stdout = sys.stdout
        dup_fd: Optional[int] = None
        proto_out = sys.stdout
        try:
            # Duplicate OS fd=1 for protocol frames and redirect fd=1 -> stderr so even C/native prints never corrupt stdout
            dup_fd = os.dup(1)
            os.dup2(sys.stderr.fileno(), 1)
            proto_out = os.fdopen(dup_fd, "w", encoding="utf-8", buffering=1)
        except Exception:
            if dup_fd is not None:
                try:
                    os.close(dup_fd)
                except OSError:
                    pass
            dup_fd = None
            proto_out = orig_stdout
        sys.stdout = sys.stderr
        try:
            info_payload = self.build_info_payload()
            for raw_line in sys.stdin:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    req = json.loads(line)
                    op = req.get("op")
                    if op == "info":
                        resp: Dict[str, Any] = info_payload
                    elif op == "simulate":
                        seed_val = int(req["seed_str"]) if "seed_str" in req and req["seed_str"] is not None else int(req["seed"])
                        res = self.simulate(
                            [int(x) for x in req["build_p0"]],
                            [int(x) for x in req["build_p1"]],
                            seed_val,
                            bool(req.get("record_replay", False)),
                        )
                        resp = res.to_wire_dict()
                    elif op == "simulate_batch":
                        out_list = []
                        for m in req.get("matches", []):
                            m_seed = int(m["seed_str"]) if "seed_str" in m and m["seed_str"] is not None else int(m["seed"])
                            r = self.simulate(
                                [int(x) for x in m["build_p0"]],
                                [int(x) for x in m["build_p1"]],
                                m_seed,
                                bool(m.get("record_replay", False)),
                            )
                            out_list.append(r.to_wire_dict())
                        resp = {"results": out_list}
                    elif op == "quit":
                        proto_out.write(json.dumps({"ok": True}, allow_nan=False) + "\n")
                        proto_out.flush()
                        return 0
                    else:
                        resp = {"error": f"Unknown op: {op!r}"}
                except Exception as exc:
                    sys.stderr.write(f"[verideck_sdk] error handling op: {exc}\n{traceback.format_exc()}")
                    sys.stderr.flush()
                    resp = {"error": f"{type(exc).__name__}: {exc}"}
                proto_out.write(json.dumps(resp, allow_nan=False) + "\n")
                proto_out.flush()
            return 0
        finally:
            sys.stdout = orig_stdout
            if dup_fd is not None and proto_out is not orig_stdout:
                try:
                    proto_out.flush()
                    proto_out.close()
                except Exception:
                    pass


def serve_functional(
    *,
    name: str,
    build_size: int,
    catalog: Sequence[CatalogItem],
    simulate_fn: Callable[[Sequence[int], Sequence[int], int, bool], MatchResult],
    allow_duplicates: bool = False,
    max_copies: int = 1,
) -> int:
    """Functional convenience wrapper around `VeriDeckServer`."""
    _name, _bs, _cat, _fn, _dup, _mc = name, build_size, list(catalog), simulate_fn, allow_duplicates, max_copies

    class _FuncServer(VeriDeckServer):
        name = _name
        build_size = _bs
        allow_duplicates = _dup
        max_copies = _mc

        def catalog(self) -> Sequence[CatalogItem]:
            return _cat

        def simulate(self, build_p0: Sequence[int], build_p1: Sequence[int], seed: int, record_replay: bool = False) -> MatchResult:
            return _fn(build_p0, build_p1, seed, record_replay)

    return _FuncServer().serve_stdio()


class _DemoSdkServer(VeriDeckServer):
    """Minimal runnable demo server that intentionally prints noisy debug output to prove stdout isolation."""

    name = "PythonSDK_Demo_v1"
    build_size = 3
    allow_duplicates = False
    max_copies = 1
    axis_names = ("Role", "Power")

    def catalog(self) -> Sequence[CatalogItem]:
        return [
            CatalogItem(id=0, name="Guardian", ax0=0.0, ax1=2.0, cost=2, role="tank"),
            CatalogItem(id=1, name="Sentinel", ax0=0.0, ax1=3.0, cost=3, role="tank"),
            CatalogItem(id=2, name="Striker", ax0=1.0, ax1=3.0, cost=3, role="dps"),
            CatalogItem(id=3, name="Lancer", ax0=1.0, ax1=2.0, cost=2, role="dps"),
            CatalogItem(id=4, name="Mystic", ax0=2.0, ax1=3.0, cost=3, role="support"),
            CatalogItem(id=5, name="Oracle", ax0=2.0, ax1=2.0, cost=2, role="support"),
        ]

    def simulate(
        self, build_p0: Sequence[int], build_p1: Sequence[int], seed: int, record_replay: bool = False
    ) -> MatchResult:
        # Intentional noisy print: MUST be redirected to stderr and never corrupt JSON-Lines!
        print(f"[demo noisy stdout] seed={seed}")
        rng = random.Random(int(seed) ^ 0x517CC1B727220A95)
        s0 = sum((i % 3) + 1 for i in build_p0) + rng.uniform(-1.5, 1.5)
        s1 = sum((i % 3) + 1 for i in build_p1) + rng.uniform(-1.5, 1.5)
        turns = 5 + (int(seed) % 4)
        winner = 0 if s0 >= s1 else 1
        log = [f"R1..R{turns}: P0={s0:.2f} vs P1={s1:.2f} -> P{winner}"] if record_replay else []
        return MatchResult(winner=winner, turns=turns, fast_otk=False, infinite_loop=False, replay_log=log)


def _run_self_test() -> int:
    # 0) In-process wire-schema negative checks (keep Python/Node validation parity)
    neg_cases = [
        lambda: MatchResult(winner=2, turns=1).to_wire_dict(),
        lambda: MatchResult(winner=0, turns=0).to_wire_dict(),
        lambda: MatchResult(winner=0, turns=1, fast_otk=1).to_wire_dict(),  # type: ignore[arg-type]
        lambda: MatchResult(winner=0, turns=1, infinite_loop=None).to_wire_dict(),  # type: ignore[arg-type]
        lambda: MatchResult(winner=0, turns=1, replay_log="not-a-list").to_wire_dict(),  # type: ignore[arg-type]
        lambda: MatchResult(winner=0, turns=1, replay_log=["ok", 7]).to_wire_dict(),  # type: ignore[list-item]
        lambda: CatalogItem(id=-1, name="Bad").to_wire_dict(),
        lambda: CatalogItem(id=0, name="  ").to_wire_dict(),
        lambda: CatalogItem(id=0, name="NaN", ax0=float("nan")).to_wire_dict(),
    ]
    for idx, fn in enumerate(neg_cases):
        try:
            fn()
        except ValueError:
            continue
        raise AssertionError(f"Python SDK validation negative case #{idx} was not rejected")
    ok = MatchResult(winner=-1, turns=3, fast_otk=True, infinite_loop=False, replay_log=["R1"]).to_wire_dict()
    assert ok == {"winner": -1, "turns": 3, "fast_otk": True, "infinite_loop": False, "replay_log": ["R1"]}

    repo_root = Path(__file__).resolve().parent.parent.parent
    sys.path.insert(0, str(repo_root / "python"))
    import sim_protocol as sp_doc

    cmd = [sys.executable, str(Path(__file__).resolve()), "--demo"]
    rep = sp_doc.diagnose_simulator(cmd, bench_matches=30)
    assert rep["passed"], f"Python SDK demo failed sim_protocol doctor: {rep}"
    assert not rep["warnings"], f"Expected 0 protocol warnings, got: {rep['warnings']}"
    print(
        f"[PASS] Python SDK self-test (v{SDK_VERSION}, {PROTOCOL_VERSION}) | "
        f"stdout_isolation=OK | warnings=0 | validation_neg={len(neg_cases)}/{len(neg_cases)} | "
        f"throughput={rep['checks']['throughput_probe']['matches_per_sec']} m/s"
    )
    return 0


if __name__ == "__main__":
    if "--demo" in sys.argv:
        sys.exit(_DemoSdkServer().serve_stdio())
    if "--self-test" in sys.argv:
        sys.exit(_run_self_test())
    print(f"VeriDeck Python SDK v{SDK_VERSION} ({PROTOCOL_VERSION}). Run with --demo or --self-test.")
