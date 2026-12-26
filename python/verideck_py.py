#!/usr/bin/env python3
"""
VeriDeck v4.1.0 Zero-Dependency Python C-ABI Binding (ctypes).

Wraps `libverideck_capi.so` / `verideck_capi.dll` / `libverideck_capi.dylib`
directly without pybind11 or Cython, exposing deterministic engine stepping,
ISMCTS search, heuristic evaluation, and CI patch verification from Python.
"""
from __future__ import annotations

import argparse
import ctypes
import os
import platform
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, List, Optional, Tuple

_DLL_DIR_HANDLES: List[Any] = []


class _CAction(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_uint8),
        ("src_idx", ctypes.c_uint8),
        ("dst_idx", ctypes.c_uint8),
        ("card_id", ctypes.c_uint16),
    ]


class _CPatchSummary(ctypes.Structure):
    _fields_ = [
        ("gate_passed", ctypes.c_int32),
        ("base_first_player_wr", ctypes.c_double),
        ("patched_first_player_wr", ctypes.c_double),
        ("base_skill_wr", ctypes.c_double),
        ("patched_skill_wr", ctypes.c_double),
        ("base_exploitability", ctypes.c_double),
        ("patched_exploitability", ctypes.c_double),
        ("base_loss", ctypes.c_double),
        ("patched_loss", ctypes.c_double),
        ("red_team_status", ctypes.c_char * 64),
    ]


ACTION_TYPE_NAMES = {
    0: "EndTurn",
    1: "PlayCard",
    2: "AttackMinion",
    3: "AttackHero",
    4: "UseBonusMana",
    5: "DiscardForMana",
    6: "EvolveMinion",
    7: "UseHeroPower",
}


@dataclass(frozen=True)
class Action:
    type: int
    src_idx: int
    dst_idx: int
    card_id: int

    @property
    def type_name(self) -> str:
        return ACTION_TYPE_NAMES.get(self.type, f"Unknown({self.type})")

    def _to_c(self) -> _CAction:
        return _CAction(self.type, self.src_idx, self.dst_idx, self.card_id)

    @classmethod
    def _from_c(cls, ca: _CAction) -> "Action":
        return cls(int(ca.type), int(ca.src_idx), int(ca.dst_idx), int(ca.card_id))


@dataclass(frozen=True)
class PatchSummary:
    gate_passed: bool
    base_first_player_wr: float
    patched_first_player_wr: float
    base_skill_wr: float
    patched_skill_wr: float
    base_exploitability: float
    patched_exploitability: float
    base_loss: float
    patched_loss: float
    red_team_status: str


def _discover_library(lib_path: Optional[str] = None) -> Path:
    if lib_path:
        p = Path(lib_path)
        if p.exists():
            return p.resolve()
        raise FileNotFoundError(f"VeriDeck C ABI library not found at {p}")

    env_path = os.environ.get("VERIDECK_CAPI_LIB")
    if env_path and Path(env_path).exists():
        return Path(env_path).resolve()

    sys_name = platform.system()
    if sys_name == "Windows":
        names = ["verideck_capi.dll", "libverideck_capi.dll"]
    elif sys_name == "Darwin":
        names = ["libverideck_capi.dylib"]
    else:
        names = ["libverideck_capi.so"]

    repo_root = Path(__file__).resolve().parent.parent
    search_dirs = [
        repo_root / "build",
        repo_root / "build" / "Release",
        repo_root / "cpp" / "build",
        repo_root / "cpp" / "build" / "Release",
        Path.cwd() / "build",
        Path.cwd(),
    ]
    for d in search_dirs:
        for n in names:
            cand = d / n
            if cand.exists():
                return cand.resolve()
    raise FileNotFoundError(
        f"Could not locate VeriDeck C ABI shared library ({', '.join(names)}). "
        "Build `verideck_capi` or set VERIDECK_CAPI_LIB."
    )


def _load_cdll_compat(lib_file: Path) -> ctypes.CDLL:
    if platform.system() == "Windows":
        if hasattr(os, "add_dll_directory"):
            try:
                _DLL_DIR_HANDLES.append(os.add_dll_directory(str(lib_file.parent)))
            except OSError:
                pass
        try:
            return ctypes.CDLL(str(lib_file))
        except OSError:
            return ctypes.CDLL(str(lib_file), winmode=0)
    return ctypes.CDLL(str(lib_file))


def _load_capi(lib_path: Optional[str] = None) -> ctypes.CDLL:
    lib_file = _discover_library(lib_path)
    lib = _load_cdll_compat(lib_file)
    vp = ctypes.c_void_p

    lib.vd_version.argtypes = []
    lib.vd_version.restype = ctypes.c_char_p
    lib.vd_last_error.argtypes = []
    lib.vd_last_error.restype = ctypes.c_char_p

    lib.vd_engine_create_from_file.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
    lib.vd_engine_create_from_file.restype = vp
    lib.vd_engine_create_from_dsl.argtypes = [ctypes.c_char_p]
    lib.vd_engine_create_from_dsl.restype = vp
    lib.vd_engine_create_from_dsl_with_weights.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
    lib.vd_engine_create_from_dsl_with_weights.restype = vp
    lib.vd_engine_destroy.argtypes = [vp]
    lib.vd_engine_destroy.restype = None

    lib.vd_engine_card_count.argtypes = [vp]
    lib.vd_engine_card_count.restype = ctypes.c_uint32
    lib.vd_engine_card_name.argtypes = [vp, ctypes.c_uint16]
    lib.vd_engine_card_name.restype = ctypes.c_char_p

    lib.vd_engine_init_match.argtypes = [
        vp, ctypes.POINTER(ctypes.c_uint16), ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint16), ctypes.c_uint32, ctypes.c_uint64,
    ]
    lib.vd_engine_init_match.restype = vp
    lib.vd_engine_init_random_match.argtypes = [vp, ctypes.c_uint32, ctypes.c_uint64]
    lib.vd_engine_init_random_match.restype = vp
    lib.vd_state_clone.argtypes = [vp]
    lib.vd_state_clone.restype = vp
    lib.vd_state_destroy.argtypes = [vp]
    lib.vd_state_destroy.restype = None

    lib.vd_state_is_over.argtypes = [vp]
    lib.vd_state_is_over.restype = ctypes.c_int32
    lib.vd_state_winner.argtypes = [vp]
    lib.vd_state_winner.restype = ctypes.c_int32
    lib.vd_state_current_player.argtypes = [vp]
    lib.vd_state_current_player.restype = ctypes.c_int32
    lib.vd_state_turn.argtypes = [vp]
    lib.vd_state_turn.restype = ctypes.c_uint32
    lib.vd_state_hero_hp.argtypes = [vp, ctypes.c_int32]
    lib.vd_state_hero_hp.restype = ctypes.c_int32
    lib.vd_state_mana.argtypes = [vp, ctypes.c_int32]
    lib.vd_state_mana.restype = ctypes.c_int32
    lib.vd_state_hand_size.argtypes = [vp, ctypes.c_int32]
    lib.vd_state_hand_size.restype = ctypes.c_uint32
    lib.vd_state_board_size.argtypes = [vp, ctypes.c_int32]
    lib.vd_state_board_size.restype = ctypes.c_uint32

    lib.vd_engine_get_legal_actions.argtypes = [vp, vp, ctypes.POINTER(_CAction), ctypes.c_uint32]
    lib.vd_engine_get_legal_actions.restype = ctypes.c_int32
    lib.vd_engine_apply_action.argtypes = [vp, vp, _CAction]
    lib.vd_engine_apply_action.restype = ctypes.c_int32
    lib.vd_engine_eval_heuristic.argtypes = [vp, vp, ctypes.c_int32]
    lib.vd_engine_eval_heuristic.restype = ctypes.c_double

    lib.vd_agent_create_ismcts.argtypes = [
        ctypes.c_uint32, ctypes.c_double, ctypes.c_uint32,
        ctypes.c_int32, ctypes.c_int32, ctypes.c_int32, ctypes.c_int32,
    ]
    lib.vd_agent_create_ismcts.restype = vp
    lib.vd_agent_destroy.argtypes = [vp]
    lib.vd_agent_destroy.restype = None
    lib.vd_agent_reset.argtypes = [vp]
    lib.vd_agent_reset.restype = None
    lib.vd_agent_choose_action.argtypes = [vp, vp, vp, ctypes.c_uint64, ctypes.POINTER(_CAction)]
    lib.vd_agent_choose_action.restype = ctypes.c_int32
    lib.vd_agent_stats.argtypes = [
        vp, ctypes.POINTER(ctypes.c_uint64), ctypes.POINTER(ctypes.c_uint64), ctypes.POINTER(ctypes.c_uint64),
    ]
    lib.vd_agent_stats.restype = None

    lib.vd_verify_patch_file.argtypes = [
        ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32, ctypes.c_uint32,
        ctypes.c_uint32, ctypes.c_uint64, ctypes.c_int32, ctypes.POINTER(_CPatchSummary),
    ]
    lib.vd_verify_patch_file.restype = ctypes.c_int32
    return lib


class VeriDeckError(RuntimeError):
    pass


class VeriDeckState:
    def __init__(self, lib: ctypes.CDLL, handle: int):
        self._lib: Optional[ctypes.CDLL] = lib
        self._h: int = handle

    def close(self) -> None:
        if getattr(self, "_h", 0) and getattr(self, "_lib", None) is not None:
            self._lib.vd_state_destroy(self._h)  # type: ignore[union-attr]
            self._h = 0

    def __del__(self) -> None:
        self.close()

    def __enter__(self) -> "VeriDeckState":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def clone(self) -> "VeriDeckState":
        assert self._lib is not None
        h = self._lib.vd_state_clone(self._h)
        if not h:
            raise VeriDeckError(self._lib.vd_last_error().decode("utf-8", errors="replace"))
        return VeriDeckState(self._lib, h)

    @property
    def is_over(self) -> bool:
        assert self._lib is not None
        return bool(self._lib.vd_state_is_over(self._h))

    @property
    def winner(self) -> int:
        assert self._lib is not None
        return int(self._lib.vd_state_winner(self._h))

    @property
    def current_player(self) -> int:
        assert self._lib is not None
        return int(self._lib.vd_state_current_player(self._h))

    @property
    def turn(self) -> int:
        assert self._lib is not None
        return int(self._lib.vd_state_turn(self._h))

    def hero_hp(self, player: int) -> int:
        assert self._lib is not None
        return int(self._lib.vd_state_hero_hp(self._h, player))

    def mana(self, player: int) -> int:
        assert self._lib is not None
        return int(self._lib.vd_state_mana(self._h, player))

    def hand_size(self, player: int) -> int:
        assert self._lib is not None
        return int(self._lib.vd_state_hand_size(self._h, player))

    def board_size(self, player: int) -> int:
        assert self._lib is not None
        return int(self._lib.vd_state_board_size(self._h, player))


class ISMCTSAgent:
    def __init__(
        self,
        lib: ctypes.CDLL,
        iterations: int = 40,
        exploration_c: float = 1.414,
        max_rollout_steps: int = 30,
        reuse_subtree: bool = True,
        use_tactical_rollout: bool = True,
        use_rave: bool = True,
        use_belief_determinization: bool = True,
    ):
        self._lib: Optional[ctypes.CDLL] = lib
        self._h: int = 0
        self._h = lib.vd_agent_create_ismcts(
            iterations,
            exploration_c,
            max_rollout_steps,
            1 if reuse_subtree else 0,
            1 if use_tactical_rollout else 0,
            1 if use_rave else 0,
            1 if use_belief_determinization else 0,
        )
        if not self._h:
            raise VeriDeckError(lib.vd_last_error().decode("utf-8", errors="replace"))

    def close(self) -> None:
        if getattr(self, "_h", 0) and getattr(self, "_lib", None) is not None:
            self._lib.vd_agent_destroy(self._h)  # type: ignore[union-attr]
            self._h = 0

    def __del__(self) -> None:
        self.close()

    def __enter__(self) -> "ISMCTSAgent":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def reset(self) -> None:
        assert self._lib is not None
        self._lib.vd_agent_reset(self._h)

    def choose_action(self, engine: "VeriDeckEngine", state: VeriDeckState, rng_seed: int) -> Action:
        assert self._lib is not None
        out = _CAction()
        rc = self._lib.vd_agent_choose_action(self._h, engine._h, state._h, rng_seed, ctypes.byref(out))
        if rc != 0:
            raise VeriDeckError(self._lib.vd_last_error().decode("utf-8", errors="replace"))
        return Action._from_c(out)

    def stats(self) -> Tuple[int, int, int]:
        assert self._lib is not None
        s, h, rv = ctypes.c_uint64(0), ctypes.c_uint64(0), ctypes.c_uint64(0)
        self._lib.vd_agent_stats(self._h, ctypes.byref(s), ctypes.byref(h), ctypes.byref(rv))
        return int(s.value), int(h.value), int(rv.value)


class VeriDeckEngine:
    def __init__(
        self,
        rules_path: Optional[str] = None,
        dsl_text: Optional[str] = None,
        weights_json_path: Optional[str] = None,
        lib_path: Optional[str] = None,
    ):
        self._lib: Optional[ctypes.CDLL] = None
        self._h: int = 0
        self._lib = _load_capi(lib_path)
        w = weights_json_path.encode("utf-8") if weights_json_path else None
        if rules_path:
            self._h = self._lib.vd_engine_create_from_file(rules_path.encode("utf-8"), w)
        elif dsl_text is not None:
            if w is not None:
                self._h = self._lib.vd_engine_create_from_dsl_with_weights(dsl_text.encode("utf-8"), w)
            else:
                self._h = self._lib.vd_engine_create_from_dsl(dsl_text.encode("utf-8"))
        else:
            raise ValueError("Specify either rules_path or dsl_text")
        if not self._h:
            raise VeriDeckError(self._lib.vd_last_error().decode("utf-8", errors="replace"))

    def close(self) -> None:
        if getattr(self, "_h", 0) and getattr(self, "_lib", None) is not None:
            self._lib.vd_engine_destroy(self._h)  # type: ignore[union-attr]
            self._h = 0

    def __del__(self) -> None:
        self.close()

    def __enter__(self) -> "VeriDeckEngine":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    @property
    def version(self) -> str:
        assert self._lib is not None
        return self._lib.vd_version().decode("utf-8")

    @property
    def card_count(self) -> int:
        assert self._lib is not None
        return int(self._lib.vd_engine_card_count(self._h))

    def card_name(self, card_id: int) -> str:
        assert self._lib is not None
        return self._lib.vd_engine_card_name(self._h, card_id).decode("utf-8")

    def init_random_match(self, deck_size: int = 20, seed: int = 42) -> VeriDeckState:
        assert self._lib is not None
        h = self._lib.vd_engine_init_random_match(self._h, deck_size, seed)
        if not h:
            raise VeriDeckError(self._lib.vd_last_error().decode("utf-8", errors="replace"))
        return VeriDeckState(self._lib, h)

    def init_match(self, deck0: List[int], deck1: List[int], seed: int = 42) -> VeriDeckState:
        assert self._lib is not None
        arr0 = (ctypes.c_uint16 * len(deck0))(*deck0)
        arr1 = (ctypes.c_uint16 * len(deck1))(*deck1)
        h = self._lib.vd_engine_init_match(self._h, arr0, len(deck0), arr1, len(deck1), seed)
        if not h:
            raise VeriDeckError(self._lib.vd_last_error().decode("utf-8", errors="replace"))
        return VeriDeckState(self._lib, h)

    def get_legal_actions(self, state: VeriDeckState) -> List[Action]:
        assert self._lib is not None
        buf = (_CAction * 128)()
        n = self._lib.vd_engine_get_legal_actions(self._h, state._h, buf, 128)
        if n < 0:
            raise VeriDeckError(self._lib.vd_last_error().decode("utf-8", errors="replace"))
        if n > 128:
            buf = (_CAction * n)()
            n = self._lib.vd_engine_get_legal_actions(self._h, state._h, buf, n)
        return [Action._from_c(buf[i]) for i in range(n)]

    def apply_action(self, state: VeriDeckState, action: Action) -> None:
        assert self._lib is not None
        rc = self._lib.vd_engine_apply_action(self._h, state._h, action._to_c())
        if rc != 0:
            raise VeriDeckError(self._lib.vd_last_error().decode("utf-8", errors="replace"))

    def evaluate_heuristic(self, state: VeriDeckState, perspective: int) -> float:
        assert self._lib is not None
        return float(self._lib.vd_engine_eval_heuristic(self._h, state._h, perspective))

    def create_ismcts(self, **kwargs: object) -> ISMCTSAgent:
        assert self._lib is not None
        return ISMCTSAgent(self._lib, **kwargs)  # type: ignore[arg-type]

    @staticmethod
    def verify_patch(
        rules_path: str,
        patch_json_path: str,
        games: int = 40,
        iters: int = 20,
        threads: int = 2,
        seed: int = 202630,
        run_red_team: bool = False,
        lib_path: Optional[str] = None,
    ) -> Tuple[int, PatchSummary]:
        lib = _load_capi(lib_path)
        s = _CPatchSummary()
        rc = lib.vd_verify_patch_file(
            rules_path.encode("utf-8"),
            patch_json_path.encode("utf-8"),
            games,
            iters,
            threads,
            seed,
            1 if run_red_team else 0,
            ctypes.byref(s),
        )
        if rc < 0:
            raise VeriDeckError(lib.vd_last_error().decode("utf-8", errors="replace"))
        return int(rc), PatchSummary(
            gate_passed=bool(s.gate_passed),
            base_first_player_wr=float(s.base_first_player_wr),
            patched_first_player_wr=float(s.patched_first_player_wr),
            base_skill_wr=float(s.base_skill_wr),
            patched_skill_wr=float(s.patched_skill_wr),
            base_exploitability=float(s.base_exploitability),
            patched_exploitability=float(s.patched_exploitability),
            base_loss=float(s.base_loss),
            patched_loss=float(s.patched_loss),
            red_team_status=s.red_team_status.decode("utf-8", errors="replace"),
        )


def _run_self_test(rules_path: str, lib_path: Optional[str]) -> int:
    with VeriDeckEngine(rules_path=rules_path, lib_path=lib_path) as eng:
        assert eng.version == "4.1.0", f"Unexpected version: {eng.version}"
        assert eng.card_count > 0
        with eng.init_random_match(deck_size=20, seed=30301) as st, \
             eng.create_ismcts(iterations=64, reuse_subtree=True) as a0, \
             eng.create_ismcts(iterations=64, reuse_subtree=True) as a1:
            steps = 0
            while not st.is_over and steps < 250:
                legal = eng.get_legal_actions(st)
                assert len(legal) > 0
                cur = a0 if st.current_player == 0 else a1
                act = cur.choose_action(eng, st, 30301 + steps * 19)
                eng.apply_action(st, act)
                steps += 1
            s0, h0, rv0 = a0.stats()
            s1, h1, rv1 = a1.stats()
            print(
                f"[PASS] verideck_py C-ABI self-test (v{eng.version}) | "
                f"cards={eng.card_count} | winner=P{st.winner} in {st.turn} turns ({steps} actions) | "
                f"subtree_hits={h0 + h1}/{s0 + s1} (reused_visits={rv0 + rv1})"
            )
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="VeriDeck v4.1.0 Python ctypes C-ABI binding")
    ap.add_argument("--self-test", action="store_true", help="Run C-ABI end-to-end self-test")
    ap.add_argument("--rules", default="rules/core_duel.card", help="Ruleset path for self-test")
    ap.add_argument("--lib", default=None, help="Explicit path to libverideck_capi shared library")
    args = ap.parse_args()
    if args.self_test:
        return _run_self_test(args.rules, args.lib)
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
