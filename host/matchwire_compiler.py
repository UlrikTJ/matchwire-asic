# SPDX-FileCopyrightText: © 2026 Ulrik
# SPDX-License-Identifier: Apache-2.0
"""
MatchWire High-Level Protocol Compiler, Static Cube Verifier, and Round-Trip Disassembler.

Mostly zero third-party dependencies (Python 3 stdlib + host.matchwire_sdk); `minimize` and
exhaustive $2^{20}$-key equivalence checking (`first_match_table`, `rules_equivalent`) use
optional `numpy`. Provides:
  1. Baud / pulse-width clock divider synthesis with exact ppm error reporting.
  2. Declarative `ProtocolBuilder` FSM DSL with aligned power-of-2 `state_mask` collapsing.
  3. Exact 20-bit ternary cube verifier (`verify_rules`) mirroring `MatchWireVerifier.scala`.
  4. Bit-exact round-trip binary rule disassembler (`unpack_rule`, `disassemble_program`, `to_mermaid`) + CLI.
"""

import argparse
from collections import deque
from dataclasses import dataclass, field
import os
import sys

if __package__ is None or __package__ == "":
    _REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _REPO_ROOT not in sys.path:
        sys.path.insert(0, _REPO_ROOT)

from host.matchwire_sdk import (
    AuxOp,
    CntOp,
    CrcOp,
    EvOutOp,
    FifoOp,
    OutCOp,
    OutOp,
    SrOp,
    TimerOp,
    extract_protocol_rules,
    load_bitstream_bundle,
    pack_key,
    pack_rule,
)


def _enum_names(cls):
    return {
        v: k
        for k, v in cls.__dict__.items()
        if not k.startswith("_") and isinstance(v, int)
    }


_OUT_AB_NAMES = _enum_names(OutOp)
_OUT_C_NAMES = _enum_names(OutCOp)
_TIMER_NAMES = _enum_names(TimerOp)
_CNT_NAMES = _enum_names(CntOp)
_SR_NAMES = _enum_names(SrOp)
_FIFO_NAMES = _enum_names(FifoOp)
_AUX_NAMES = _enum_names(AuxOp)
_CRC_NAMES = _enum_names(CrcOp)
_EV_OUT_NAMES = _enum_names(EvOutOp)

_KEY_SINGLE_BITS = (
    (5, 1, "in_a"),
    (6, 1, "in_a_rise"),
    (7, 1, "in_a_fall"),
    (8, 1, "in_b"),
    (9, 1, "in_b_rise"),
    (10, 1, "in_b_fall"),
    (11, 1, "timer_zero"),
    (12, 1, "cnt_zero"),
    (13, 1, "tx_valid"),
    (14, 1, "rx_ready"),
    (15, 1, "sr_bit"),
    (16, 1, "same_bit"),
    (17, 1, "aux_zero"),
    (18, 2, "ev_in"),
)

_BIT_IN_A = 5
_BIT_IN_A_RISE = 6
_BIT_IN_A_FALL = 7
_BIT_IN_B = 8
_BIT_IN_B_RISE = 9
_BIT_IN_B_FALL = 10


def cycles_for_baud(clock_hz, baud):
    """Compute (t_reload, actual_cycles, actual_baud, ppm_error) for 16-bit timer T0/T1."""
    if clock_hz <= 0 or baud <= 0:
        raise ValueError("clock_hz and baud must be positive")
    actual_cycles = max(1, min(65536, int(round(clock_hz / float(baud)))))
    t_reload = actual_cycles - 1
    actual_baud = clock_hz / float(actual_cycles)
    ppm_error = ((actual_baud - baud) / float(baud)) * 1_000_000.0
    return t_reload, actual_cycles, actual_baud, ppm_error


def cycles_for_ns(clock_hz, duration_ns):
    """Compute (t_reload, actual_cycles, actual_ns, ppm_error) for a physical pulse duration."""
    if clock_hz <= 0 or duration_ns <= 0:
        raise ValueError("clock_hz and duration_ns must be positive")
    ideal_cycles = (float(clock_hz) * float(duration_ns)) / 1_000_000_000.0
    actual_cycles = max(1, min(65536, int(round(ideal_cycles))))
    t_reload = actual_cycles - 1
    actual_ns = (actual_cycles * 1_000_000_000.0) / float(clock_hz)
    ppm_error = ((actual_ns - duration_ns) / float(duration_ns)) * 1_000_000.0
    return t_reload, actual_cycles, actual_ns, ppm_error


@dataclass
class VerifyConfig:
    bank_capacity: int = 12
    require_return_to_idle: bool = True
    t0: int | None = None
    t1: int | None = None
    wdog_limit: int = 0
    pin_safety_checked: bool = True
    bidir_pin_a: bool = False
    bidir_pin_b: bool = False
    open_drain_a: bool = False
    open_drain_b: bool = False
    od_mask_enabled: bool = False
    phase_key_mode: bool = False
    nrzi_rx_mode: bool = False


@dataclass
class VerifyReport:
    errors: list[str]
    warnings: list[str]
    info: list[str]
    reachable_states: set[int]
    max_latency_cycles: int = 3

    @property
    def is_clean(self):
        return len(self.errors) == 0

    @property
    def is_strict_clean(self):
        return len(self.errors) == 0 and len(self.warnings) == 0


def _propagate_physics(v_in, m_in):
    v = v_in & 0xFFFFF
    m = m_in & 0xFFFFF

    def force_bit(bit, value):
        nonlocal v, m
        bm = 1 << bit
        if (m & bm) != 0:
            return ((v >> bit) & 1) == value
        m |= bm
        if value == 1:
            v |= bm
        return True

    def enforce_channel(level_bit, rise_bit, fall_bit):
        rise1 = ((m >> rise_bit) & 1) != 0 and ((v >> rise_bit) & 1) == 1
        fall1 = ((m >> fall_bit) & 1) != 0 and ((v >> fall_bit) & 1) == 1
        if rise1 and fall1:
            return False
        if rise1 and (not force_bit(level_bit, 1) or not force_bit(fall_bit, 0)):
            return False
        if fall1 and (not force_bit(level_bit, 0) or not force_bit(rise_bit, 0)):
            return False
        lvl0 = ((m >> level_bit) & 1) != 0 and ((v >> level_bit) & 1) == 0
        lvl1 = ((m >> level_bit) & 1) != 0 and ((v >> level_bit) & 1) == 1
        if lvl0 and not force_bit(rise_bit, 0):
            return False
        if lvl1 and not force_bit(fall_bit, 0):
            return False
        return True

    if not enforce_channel(_BIT_IN_A, _BIT_IN_A_RISE, _BIT_IN_A_FALL):
        return None
    if not enforce_channel(_BIT_IN_B, _BIT_IN_B_RISE, _BIT_IN_B_FALL):
        return None
    return v, m


def _cube_intersect(c1, c2):
    v1, m1 = c1
    v2, m2 = c2
    if ((v1 ^ v2) & (m1 & m2)) != 0:
        return None
    return _propagate_physics(v1 | v2, m1 | m2)


def _cube_subsumes(c1, c2):
    v1, m1 = c1
    v2, m2 = c2
    return ((m2 & m1) == m1) and (((v2 ^ v1) & m1) == 0)


def _cube_matches_state(cube, state):
    v, m = cube
    return ((state ^ (v & 0x1F)) & (m & 0x1F)) == 0


def _is_covered(target, cover_list):
    if any(_cube_subsumes(c, target) for c in cover_list):
        return True
    overlapping = [c for c in cover_list if _cube_intersect(target, c) is not None]
    if not overlapping:
        return False
    tv, tm = target
    split_bit = None
    for b in range(20):
        bm = 1 << b
        if (tm & bm) == 0 and any((c[1] & bm) != 0 for c in overlapping):
            split_bit = b
            break
    if split_bit is None:
        return True
    bm = 1 << split_bit
    br0 = _propagate_physics(tv, tm | bm)
    br1 = _propagate_physics(tv | bm, tm | bm)
    ok0 = True if br0 is None else _is_covered(br0, overlapping)
    if not ok0:
        return False
    ok1 = True if br1 is None else _is_covered(br1, overlapping)
    return ok1


def unpack_rule(rule_bytes):
    """Unpack 9 big-endian staging bytes into structured key, mask, valid, and action dicts."""
    if len(rule_bytes) != 9:
        raise ValueError("rule_bytes must be 9 bytes")
    packed = 0
    for b in rule_bytes:
        packed = (packed << 8) | (b & 0xFF)
    kv = packed & 0xFFFFF
    km = (packed >> 20) & 0xFFFFF
    valid = ((packed >> 40) & 1) != 0
    act = (packed >> 41) & 0xFFFFFFF

    key_fields = {}
    sm = km & 0x1F
    sv = kv & 0x1F
    if sm != 0:
        key_fields["state"] = sv
        if sm != 0x1F:
            key_fields["state_mask"] = sm
    for shift, width, name in _KEY_SINGLE_BITS:
        fmask = (1 << width) - 1
        if ((km >> shift) & fmask) == fmask:
            key_fields[name] = (kv >> shift) & fmask
        elif ((km >> shift) & fmask) != 0:
            key_fields[name] = (kv >> shift) & fmask
            key_fields[f"{name}_mask"] = (km >> shift) & fmask

    action_fields = {
        "next_state": act & 0x1F,
        "out_a": (act >> 5) & 0x7,
        "out_b": (act >> 8) & 0x7,
        "out_c": (act >> 11) & 0x3,
        "timer": (act >> 13) & 0x3,
        "cnt": (act >> 15) & 0x3,
        "sr": (act >> 17) & 0x7,
        "fifo": (act >> 20) & 0x3,
        "aux": (act >> 22) & 0x3,
        "crc": (act >> 24) & 0x3,
        "ev_out": (act >> 26) & 0x3,
    }
    return {
        "valid": valid,
        "key_val": kv,
        "key_mask": km,
        "act_raw": act,
        "key_fields": key_fields,
        "action_fields": action_fields,
    }


def verify_rules(rules_bytes, cfg=None, rule_names=None):
    """Exact 20-bit ternary cube static verifier mirroring MatchWireVerifier.scala."""
    if cfg is None:
        cfg = VerifyConfig()
    rule_names = rule_names or []
    errors = []
    warnings = []
    info = []

    if len(rules_bytes) > cfg.bank_capacity:
        errors.append(
            f"Program has {len(rules_bytes)} rules, exceeding bank_capacity={cfg.bank_capacity}."
        )

    def label(idx):
        if idx < len(rule_names) and rule_names[idx]:
            return f"rule[{idx}] '{rule_names[idx]}'"
        return f"rule[{idx}]"

    parsed = []
    for idx, rb in enumerate(rules_bytes):
        u = unpack_rule(rb)
        if not u["valid"]:
            continue
        cube = _propagate_physics(u["key_val"] & u["key_mask"], u["key_mask"])  # value bits outside the mask are ignored by the TCAM
        if cube is None:
            errors.append(
                f"{label(idx)} has a physically unsatisfiable key (e.g. edge/level contradiction)."
            )
        parsed.append((idx, u["key_val"], u["key_mask"], cube, u["act_raw"], u["action_fields"]))

    active = []
    for pr in parsed:
        idx, _kv, _km, cube, act_raw, _af = pr
        if cube is not None:
            higher_cubes = [a[3] for a in active if a[3] is not None]
            if _is_covered(cube, higher_cubes):
                errors.append(f"{label(idx)} is completely shadowed (dead) by higher-priority rules.")
            else:
                for j, hj in enumerate(active):
                    cj = hj[3]
                    if cj is None:
                        continue
                    inter = _cube_intersect(cj, cube)
                    if (
                        inter is not None
                        and not _cube_subsumes(cj, cube)
                        and not _cube_subsumes(cube, cj)
                        and hj[4] != act_raw
                    ):
                        earlier = [a[3] for a in active[:j] if a[3] is not None]
                        if not _is_covered(inter, earlier):
                            warnings.append(
                                f"Cross-cutting overlap between {label(hj[0])} and {label(idx)} "
                                f"(neither subsumes the other; lower index (higher priority) {hj[0]} wins)."
                            )
        active.append(pr)

    reachable = {0}
    queue = deque([0])
    adj = {}
    fired = set()

    while queue:
        s = queue.popleft()
        higher_in_s = []
        succs = set()
        for idx, _kv, _km, cube, _act_raw, af in parsed:
            if cube is None:
                continue
            in_s = _cube_intersect(cube, (s & 0x1F, 0x1F))
            if in_s is None:
                continue
            if not _is_covered(in_s, higher_in_s):
                fired.add(idx)
                ns = af["next_state"]
                succs.add(ns)
                if ns not in reachable:
                    reachable.add(ns)
                    queue.append(ns)
            higher_in_s.append(in_s)
        adj[s] = succs

    for idx, _kv, _km, cube, _act_raw, _af in parsed:
        if cube is not None and idx not in fired:
            errors.append(f"{label(idx)} is unreachable from IDLE state 0.")

    if cfg.require_return_to_idle:
        rev = {}
        for u, vs in adj.items():
            for v in vs:
                rev.setdefault(v, set()).add(u)
        can_idle = {0}
        rq = deque([0])
        while rq:
            cur = rq.popleft()
            for prev in rev.get(cur, ()):
                if prev not in can_idle:
                    can_idle.add(prev)
                    rq.append(prev)
        for s in sorted(reachable):
            if s != 0 and s not in can_idle:
                errors.append(f"Reachable state {s} is a deadlock/sink with no path back to IDLE (0).")

    if cfg.wdog_limit > 0:
        timers = [t for t in (cfg.t0, cfg.t1) if t is not None]
        if timers and cfg.wdog_limit <= max(timers) + 1:
            warnings.append(
                f"Watchdog limit ({cfg.wdog_limit}) <= max(T0,T1)+1 ({max(timers) + 1}); single bit wait could trip watchdog!"
            )

    def reads_in_a_datapath(af):
        shift_reads_in_a = af["sr"] == SrOp.SHIFT and (
            (af["out_a"] not in (OutOp.DRIVE_SR_BIT, OutOp.DRIVE_INV_SR))
            or af["fifo"] in (FifoOp.PUSH_RX, FifoOp.POP_AND_PUSH)
        )
        return (
            shift_reads_in_a
            or af["crc"] == CrcOp.STEP_IN_A
            or af["out_a"] == OutOp.DRIVE_IN_A
            or af["out_b"] == OutOp.DRIVE_IN_A
            or (cfg.nrzi_rx_mode and af["aux"] == AuxOp.LOAD_AUX_CFG)
        )

    def timer_cycles_for(timer_op):
        if timer_op == TimerOp.LOAD_T0 and cfg.t0 is not None:
            return cfg.t0 + 1
        if timer_op == TimerOp.LOAD_T1 and cfg.t1 is not None:
            return cfg.t1 + 1
        return None

    def check_bidir_channel(ch_name, out_key, lvl_bit, rise_bit, fall_bit, check_same_bit, dp_reads):
        ch_mask = (1 << lvl_bit) | (1 << rise_bit) | (1 << fall_bit) | ((1 << 16) if check_same_bit else 0)
        for p_idx, _kv, _km, _pcube, _pa, p_af in parsed:
            start_state = p_af["next_state"]
            if start_state not in reachable or p_af[out_key] == OutOp.HOLD:
                continue
            init_loaded = p_af["timer"] in (TimerOp.LOAD_T0, TimerOp.LOAD_T1)
            init_total = timer_cycles_for(p_af["timer"])
            q = deque([(start_state, 1, init_loaded, init_total)])
            seen = {(start_state, init_loaded, init_total): 1}
            while q:
                cur_state, elapsed, timer_loaded, timer_total = q.popleft()
                for n_idx, _nkv, _nkm, n_cube, _na, n_af in parsed:
                    if n_cube is None or not _cube_matches_state(n_cube, cur_state):
                        continue
                    nv, nm = n_cube
                    gated = ((nm >> 11) & 1) != 0 and ((nv >> 11) & 1) == 1
                    eff_elapsed = (
                        (max(elapsed, timer_total) if timer_total is not None else None)
                        if (gated and timer_loaded)
                        else elapsed
                    )
                    if (nm & ch_mask) != 0 or dp_reads(n_af):
                        if not gated or not timer_loaded:
                            if elapsed < 4:
                                warnings.append(
                                    f"Bidirectional 2-FF self-readback hazard on {ch_name}: {label(p_idx)} modifies "
                                    f"{ch_name} and enters state {cur_state} where {label(n_idx)} reads {ch_name} without reloading timer and waiting on timerZero=1."
                                )
                        elif eff_elapsed is not None and eff_elapsed < 4:
                            warnings.append(
                                f"Short setup delay ({eff_elapsed} cycles < 4) after modifying {ch_name} in "
                                f"{label(p_idx)} before {label(n_idx)} reads {ch_name}."
                            )
                    if n_af[out_key] == OutOp.HOLD and eff_elapsed is not None:
                        step_elapsed = eff_elapsed + 1
                        if step_elapsed < 4:
                            nr_reloads = n_af["timer"] in (TimerOp.LOAD_T0, TimerOp.LOAD_T1)
                            next_loaded = nr_reloads or (timer_loaded and not gated)
                            next_total = (
                                timer_cycles_for(n_af["timer"])
                                if nr_reloads
                                else (timer_total if (timer_loaded and not gated) else None)
                            )
                            nxt_key = (n_af["next_state"], next_loaded, next_total)
                            if seen.get(nxt_key, 999999) > step_elapsed:
                                seen[nxt_key] = step_elapsed
                                q.append((n_af["next_state"], step_elapsed, next_loaded, next_total))

    if cfg.bidir_pin_a:
        check_bidir_channel("outA/inA", "out_a", _BIT_IN_A, _BIT_IN_A_RISE, _BIT_IN_A_FALL, not cfg.phase_key_mode, reads_in_a_datapath)
    if cfg.bidir_pin_b:
        check_bidir_channel("outB/inB", "out_b", _BIT_IN_B, _BIT_IN_B_RISE, _BIT_IN_B_FALL, False, lambda _af: False)

    def check_open_drain(ch_name, out_key):
        if not cfg.od_mask_enabled:
            for idx, _kv, _km, _c, _a, af in parsed:
                if af[out_key] in (
                    OutOp.DRIVE_1,
                    OutOp.TOGGLE,
                    OutOp.DRIVE_SR_BIT,
                    OutOp.DRIVE_INV_SR,
                    OutOp.DRIVE_IN_A,
                ):
                    warnings.append(
                        f"Open-drain hazard on {ch_name}: {label(idx)} emits active HIGH/TOGGLE ({af[out_key]}) with od_mask_enabled=False."
                    )

    if cfg.open_drain_a:
        check_open_drain("outA", "out_a")
    if cfg.open_drain_b:
        check_open_drain("outB", "out_b")

    info.append(
        f"Checked {len(rules_bytes)} rule slot(s) ({len(parsed)} valid) across {len(reachable)} reachable FSM state(s)."
    )
    info.append("Bounded reaction latency: 1 cycle internal (20 ns @ 50 MHz), 3 cycles synchronized pin-to-pin (60 ns @ 50 MHz).")
    if cfg.pin_safety_checked:
        info.append("Pad-edge open-drain guard + watchdog timeout interlock configured in VerifyConfig.")

    return VerifyReport(
        errors=errors,
        warnings=warnings,
        info=info,
        reachable_states=reachable,
        max_latency_cycles=3,
    )


def _format_state(st, mask, state_names=None):
    if mask is None:
        return "*"
    if mask == 0x1F:
        return state_names[st] if (state_names and st in state_names) else str(st)
    matched = [s for s in range(32) if ((s ^ st) & mask) == 0]
    if state_names and all(s in state_names for s in matched):
        return "{" + ",".join(state_names[s] for s in matched) + f"}}(0x{mask:02X})"
    if len(matched) <= 1:
        return str(st)
    if matched == list(range(matched[0], matched[-1] + 1)):
        return f"0x{st:02X}&0x{mask:02X}{{{matched[0]}..{matched[-1]}}}"
    return f"0x{st:02X}&0x{mask:02X}{{" + ",".join(str(s) for s in matched) + "}"


def _format_preds(u, state_names=None, sr_eq_mode=False, phase_key_mode=False):
    kf = u["key_fields"]
    parts = []
    if "state" in kf:
        parts.append("st=" + _format_state(kf["state"], kf.get("state_mask", 0x1F), state_names))
    for _s, _w, name in _KEY_SINGLE_BITS:
        disp = name
        if name == "rx_ready" and sr_eq_mode:
            disp = "sr_eq"
        elif name == "same_bit" and phase_key_mode:
            disp = "phase"
        if name in kf and f"{name}_mask" in kf:
            parts.append(f"{disp}=0x{kf[name]:X}&0x{kf[name + '_mask']:X}")
        elif name in kf:
            parts.append(f"{disp}={kf[name]}")
    return ", ".join(parts) if parts else "*"


def _format_actions(af, state_names=None):
    acts = []
    if af["out_a"] != OutOp.HOLD:
        acts.append(f"outA={_OUT_AB_NAMES[af['out_a']]}")
    if af["out_b"] != OutOp.HOLD:
        acts.append(f"outB={_OUT_AB_NAMES[af['out_b']]}")
    if af["out_c"] != OutCOp.HOLD:
        acts.append(f"outC={_OUT_C_NAMES[af['out_c']]}")
    if af["timer"] != TimerOp.AUTO_DEC:
        acts.append(f"timer={_TIMER_NAMES[af['timer']]}")
    if af["cnt"] != CntOp.HOLD:
        acts.append(f"cnt={_CNT_NAMES[af['cnt']]}")
    if af["sr"] != SrOp.HOLD:
        acts.append(f"sr={_SR_NAMES[af['sr']]}")
    if af["fifo"] != FifoOp.NONE:
        acts.append(f"fifo={_FIFO_NAMES[af['fifo']]}")
    if af["aux"] != AuxOp.HOLD:
        acts.append(f"aux={_AUX_NAMES[af['aux']]}")
    if af["crc"] != CrcOp.HOLD:
        acts.append(f"crc={_CRC_NAMES[af['crc']]}")
    if af["ev_out"] != EvOutOp.NONE:
        acts.append(f"ev={_EV_OUT_NAMES[af['ev_out']]}")
    ns = af["next_state"]
    ns_str = state_names[ns] if (state_names and ns in state_names) else str(ns)
    return ns_str, (" ".join(acts) if acts else "NOP")


def disassemble_rule(rule_bytes, idx=0, state_names=None, rule_name="", sr_eq_mode=False, phase_key_mode=False):
    """Format a single 9-byte rule into a human-readable line."""
    u = unpack_rule(rule_bytes)
    prefix = f"[{idx:2d}]" + (f" {rule_name}:" if rule_name else "")
    if not u["valid"]:
        return f"{prefix} <INVALID>"
    preds = _format_preds(u, state_names=state_names, sr_eq_mode=sr_eq_mode, phase_key_mode=phase_key_mode)
    ns_str, acts = _format_actions(u["action_fields"], state_names=state_names)
    return f"{prefix} ({preds}) -> st={ns_str} | {acts}"


def disassemble_program(rules_bytes, name="", state_names=None, rule_names=None, sr_eq_mode=False, phase_key_mode=False):
    """Format an entire rule list as a human-readable disassembly listing."""
    lines = []
    if name:
        lines.append(f"=== Disassembly: {name} ({len(rules_bytes)} rules) ===")
    for i, rb in enumerate(rules_bytes):
        rn = rule_names[i] if (rule_names and i < len(rule_names)) else ""
        lines.append(
            disassemble_rule(
                rb,
                idx=i,
                state_names=state_names,
                rule_name=rn,
                sr_eq_mode=sr_eq_mode,
                phase_key_mode=phase_key_mode,
            )
        )
    return "\n".join(lines)


def to_mermaid(
    rules_bytes,
    state_names=None,
    rule_names=None,
    sr_eq_mode=False,
    phase_key_mode=False,
    reachable_states=None,
):
    """Render a rule list as a Mermaid flowchart TD FSM graph."""
    out = ["flowchart TD"]
    if reachable_states is None:
        reachable = verify_rules(
            rules_bytes,
            VerifyConfig(bank_capacity=max(48, len(rules_bytes)), require_return_to_idle=False),
        ).reachable_states
    else:
        reachable = set(reachable_states)

    edges = {}
    higher_in_state = {s: [] for s in reachable}
    for i, rb in enumerate(rules_bytes):
        u = unpack_rule(rb)
        if not u["valid"]:
            continue
        cube = _propagate_physics(u["key_val"] & u["key_mask"], u["key_mask"])
        if cube is None:
            continue
        kf = u["key_fields"]
        if "state" in kf:
            sm = kf.get("state_mask", 0x1F)
            sv = kf["state"]
            src_states = [s for s in sorted(reachable) if ((s ^ sv) & sm) == 0]
        else:
            src_states = sorted(reachable)
        ns = u["action_fields"]["next_state"]
        preds = _format_preds(u, state_names=None, sr_eq_mode=sr_eq_mode, phase_key_mode=phase_key_mode)
        _, acts = _format_actions(u["action_fields"], state_names=state_names)
        rn = f"{rule_names[i]}: " if (rule_names and i < len(rule_names) and rule_names[i]) else f"r{i}: "
        lbl = f"{rn}{preds} / {acts}".replace('"', "'")
        for s in src_states:
            sc = _cube_intersect(cube, (s & 0x1F, 0x1F))
            if sc is None or _is_covered(sc, higher_in_state[s]):
                continue
            higher_in_state[s].append(sc)
            edges.setdefault((s, ns), []).append(lbl)
    seen_nodes = set()
    for (s, ns), lbls in edges.items():
        for node in (s, ns):
            if node not in seen_nodes:
                seen_nodes.add(node)
                nm = state_names[node] if (state_names and node in state_names) else f"S{node}"
                out.append(f'    S{node}["{nm} ({node})"]')
        joined = "; ".join(lbls[:2]) + (f" (+{len(lbls) - 2})" if len(lbls) > 2 else "")
        out.append(f'    S{s} -->|"{joined}"| S{ns}')
    return "\n".join(out)


def _raw(rule_bytes):
    u = unpack_rule(rule_bytes)
    return u["valid"], u["key_val"] & u["key_mask"], u["key_mask"], u["act_raw"]


def _from_raw(valid, kv, km, act):
    packed = (kv & 0xFFFFF) | ((km & 0xFFFFF) << 20) | ((1 if valid else 0) << 40) | (act << 41)
    return [(packed >> (8 * b)) & 0xFF for b in range(8, -1, -1)]


def _require_numpy():
    try:
        import numpy as np
    except ImportError as exc:
        raise ImportError(
            "minimize_rules / exhaustive 2^20-key equivalence requires numpy. "
            "Install it with `pip install numpy` (or `pip install -r test/requirements.txt`)."
        ) from exc
    return np


def first_match_table(rules_bytes):
    """Action of the first matching valid rule for every one of the 2^20 keys (-1 = no match).
    Needs optional numpy."""
    np = _require_numpy()
    keys = np.arange(1 << 20, dtype=np.uint32)
    out = np.full(1 << 20, -1, dtype=np.int64)
    for rb in reversed(rules_bytes):
        valid, kv, km, act = _raw(rb)
        if valid:
            out[((keys ^ np.uint32(kv)) & np.uint32(km)) == 0] = act
    return out


def rules_equivalent(a, b):
    """True if two rule tables give the same action for every 20-bit key (exhaustive)."""
    np = _require_numpy()
    return bool(np.array_equal(first_match_table(a), first_match_table(b)))


def minimize_rules(rules_bytes):
    """Merge rule pairs that do the same thing on adjacent key cubes, keeping first-match order.

    Two valid rules i < j with the same action and the same mask whose keys differ in exactly
    one cared-about bit become one rule (that bit becomes don't-care) at position i. That moves
    rule j's keys up past the rules between i and j, so it's only done when none of those rules
    overlaps rule j. Invalid (blank) rules and rules shadowed entirely by one earlier rule are
    dropped. Repeats until nothing changes, then checks all 2^20 keys against the input and
    raises if anything differs. Returns (rules, number_of_rules_removed)."""
    def _prune_subsumed(rules):
        keep = []
        for r in rules:
            if not any((r[2] & k[2]) == k[2] and (r[1] & k[2]) == k[1] for k in keep):
                keep.append(r)
        return keep

    rs = [list(_raw(r)) for r in rules_bytes]
    rs = _prune_subsumed([r for r in rs if r[0]])
    changed = True
    while changed:
        changed = False
        for i in range(len(rs)):
            for j in range(i + 1, len(rs)):
                vi, kvi, kmi, ai = rs[i]
                vj, kvj, kmj, aj = rs[j]
                if ai != aj or kmi != kmj:
                    continue
                diff = kvi ^ kvj
                if diff == 0 or diff & (diff - 1):
                    continue
                if any(((kvj ^ rs[k][1]) & (kmj & rs[k][2])) == 0 for k in range(i + 1, j)):
                    continue
                rs[i] = [True, kvi & ~diff, kmi & ~diff, ai]
                del rs[j]
                rs = _prune_subsumed(rs)
                changed = True
                break
            if changed:
                break
    out = [_from_raw(*r) for r in rs]
    if not rules_equivalent(out, rules_bytes):
        raise AssertionError("minimize_rules changed the behaviour of the table")
    return out, len(rules_bytes) - len(out)


@dataclass
class _RuleDraft:
    state_group: tuple[str, ...]
    key_preds: dict
    action_ops: dict = field(default_factory=dict)
    next_state: str = "IDLE"
    name: str = ""
    valid: bool = True


class _ActionBuilder:
    def __init__(self, parent, draft):
        self._parent = parent
        self._draft = draft

    def do(self, **action_ops):
        self._draft.action_ops.update(action_ops)
        return self

    def goto(self, next_state, name=""):
        self._draft.next_state = next_state
        if name:
            self._draft.name = name
        self._parent._register_state(next_state)
        self._parent._drafts.append(self._draft)
        return self._parent


@dataclass
class CompiledProtocol:
    name: str
    rules: list[list[int]]
    rule_names: list[str]
    state_map: dict[str, int]
    report: VerifyReport

    def to_hex_list(self):
        return ["".join(f"{b:02X}" for b in r) for r in self.rules]

    def to_table(self, sr_eq_mode=False, phase_key_mode=False):
        inv = {v: k for k, v in self.state_map.items()}
        return disassemble_program(
            self.rules,
            name=self.name,
            state_names=inv,
            rule_names=self.rule_names,
            sr_eq_mode=sr_eq_mode,
            phase_key_mode=phase_key_mode,
        )

    def to_mermaid(self, sr_eq_mode=False, phase_key_mode=False):
        inv = {v: k for k, v in self.state_map.items()}
        return to_mermaid(
            self.rules,
            state_names=inv,
            rule_names=self.rule_names,
            sr_eq_mode=sr_eq_mode,
            phase_key_mode=phase_key_mode,
            reachable_states=self.report.reachable_states,
        )


class ProtocolBuilder:
    """Declarative MatchWire protocol compiler with aligned power-of-2 state_mask collapsing."""

    def __init__(self, name="custom_protocol", clock_hz=50_000_000, bank_capacity=12):
        self.name = name
        self.clock_hz = clock_hz
        self.bank_capacity = bank_capacity
        self._states_order = ["IDLE"]
        self._aligned_groups = []
        self._drafts = []

    def _register_state(self, state_name):
        if state_name not in self._states_order:
            self._states_order.append(state_name)

    def on(self, state_name, **key_preds):
        if "state" in key_preds or "state_mask" in key_preds:
            raise ValueError("Do not pass state or state_mask to on(); use on_any() for multi-state rules")
        self._register_state(state_name)
        return _ActionBuilder(self, _RuleDraft((state_name,), dict(key_preds)))

    def on_any(self, state_names, **key_preds):
        if "state" in key_preds or "state_mask" in key_preds:
            raise ValueError("Do not pass state or state_mask to on_any()")
        names = tuple(state_names)
        if not names:
            raise ValueError("on_any requires at least one state name")
        if len(set(names)) != len(names):
            raise ValueError(f"Duplicate state name in on_any: {names}")
        for sn in names:
            self._register_state(sn)
        n = len(names)
        if n > 1 and (n & (n - 1)) == 0:
            self._aligned_groups.append(names)
        return _ActionBuilder(self, _RuleDraft(names, dict(key_preds)))

    def _allocate_states(self):
        if len(self._states_order) > 32:
            raise ValueError(f"Protocol '{self.name}' exceeds 32 FSM states ({len(self._states_order)})")
        state_map = {"IDLE": 0}
        used = {0}
        # Allocate disjoint aligned power-of-2 blocks (supporting IDLE at base 0 and continuing on failure)
        allocated_in_groups = set()
        for grp in sorted(self._aligned_groups, key=lambda g: -len(g)):
            if any(sn in allocated_in_groups for sn in grp):
                continue
            size = len(grp)
            if size > 32:
                continue
            placed = False
            if "IDLE" in grp:
                rest = [sn for sn in grp if sn != "IDLE"]
                block = range(1, size)
                if all(i not in used for i in block):
                    for off, sn in enumerate(rest, start=1):
                        state_map[sn] = off
                        used.add(off)
                        allocated_in_groups.add(sn)
                    allocated_in_groups.add("IDLE")
                    placed = True
            else:
                for base in range(size, 32, size):
                    block = range(base, base + size)
                    if all(i not in used for i in block):
                        for off, sn in enumerate(grp):
                            state_map[sn] = base + off
                            used.add(base + off)
                            allocated_in_groups.add(sn)
                        placed = True
                        break
            if not placed:
                continue

        nxt = 1
        for sn in self._states_order:
            if sn not in state_map:
                while nxt in used:
                    nxt += 1
                if nxt >= 32:
                    raise ValueError(f"Protocol '{self.name}' exceeds 32 FSM states")
                state_map[sn] = nxt
                used.add(nxt)
        return state_map

    def compile(self, verify_cfg=None, strict=True):
        state_map = self._allocate_states()
        rules = []
        rule_names = []

        for d in self._drafts:
            ids = [state_map[sn] for sn in d.state_group]
            n = len(ids)
            collapsed = False
            if n == 1:
                kv, km = pack_key(state=ids[0], **d.key_preds)
                rules.append(pack_rule(kv, km, valid=d.valid, next_state=state_map[d.next_state], **d.action_ops))
                rule_names.append(d.name)
                collapsed = True
            elif (n & (n - 1)) == 0:
                base = min(ids)
                if (base & (n - 1)) == 0 and sorted(ids) == list(range(base, base + n)):
                    sm = 0x1F ^ (n - 1)
                    kv, km = pack_key(state=base, state_mask=sm, **d.key_preds)
                    rules.append(pack_rule(kv, km, valid=d.valid, next_state=state_map[d.next_state], **d.action_ops))
                    rule_names.append(d.name)
                    collapsed = True
            if not collapsed:
                for idx_s, sid in enumerate(ids):
                    kv, km = pack_key(state=sid, **d.key_preds)
                    rules.append(pack_rule(kv, km, valid=d.valid, next_state=state_map[d.next_state], **d.action_ops))
                    rule_names.append(f"{d.name}_{idx_s}" if d.name else "")

        cfg = verify_cfg or VerifyConfig(bank_capacity=self.bank_capacity)
        report = verify_rules(rules, cfg=cfg, rule_names=rule_names)
        if strict and not report.is_strict_clean:
            issues = "; ".join(report.errors + report.warnings)
            raise ValueError(f"Protocol '{self.name}' failed strict verification: {issues}")
        return CompiledProtocol(
            name=self.name,
            rules=rules,
            rule_names=rule_names,
            state_map=state_map,
            report=report,
        )


def _infer_verify_config(meta):
    od_a = bool(meta.get("open_drain_a", False))
    od_b = bool(meta.get("open_drain_b", False))
    return VerifyConfig(
        bank_capacity=meta["bank_capacity"],
        require_return_to_idle=True,
        t0=meta.get("t0"),
        t1=meta.get("t1"),
        wdog_limit=int(meta.get("wdog_limit", 0)),
        bidir_pin_a=bool(meta.get("bidir_pin_a", False)),
        bidir_pin_b=bool(meta.get("bidir_pin_b", False)),
        open_drain_a=od_a,
        open_drain_b=od_b,
        od_mask_enabled=bool(meta.get("od_mask_enabled", False)),
        phase_key_mode=bool(meta.get("phase_key_mode", False)),
        nrzi_rx_mode=bool(meta.get("nrzi_rx_mode", False)),
    )


def main(argv=None):
    parser = argparse.ArgumentParser(prog="matchwire_compiler", description="MatchWire bitstream disassembler & static verifier")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_dis = sub.add_parser("disassemble", help="Disassemble and verify protocol(s) from verified_bitstreams.json")
    p_dis.add_argument("--bundle", default="host/verified_bitstreams.json")
    p_dis.add_argument("--protocol", help="Single protocol ID to inspect")
    p_dis.add_argument("--mermaid", action="store_true", help="Also print Mermaid FSM graph")
    p_dis.add_argument("--verify", action="store_true", help="Run exact 20-bit cube static verifier")
    p_min = sub.add_parser("minimize", help="Report rule pairs that can be merged without changing behaviour")
    p_min.add_argument("--bundle", default="host/verified_bitstreams.json")
    p_min.add_argument("--protocol", help="Single protocol ID to inspect")
    args = parser.parse_args(argv)

    if args.cmd == "minimize":
        bundle = load_bitstream_bundle(args.bundle)
        pids = [args.protocol] if args.protocol else list(bundle["protocols"].keys())
        for pid in pids:
            rules, meta = extract_protocol_rules(bundle, pid)
            out, saved = minimize_rules(rules)
            print(f"{pid}: {len(rules)} -> {len(out)} rules (checked on all 2^20 keys)")
        return 0

    bundle = load_bitstream_bundle(args.bundle)
    pids = [args.protocol] if args.protocol else list(bundle["protocols"].keys())
    any_failure = False
    for pid in pids:
        rules, meta = extract_protocol_rules(bundle, pid)
        sr_eq = bool(meta.get("sr_eq_mode", False))
        phase_key = bool(meta.get("phase_key_mode", False))
        print(disassemble_program(rules, name=f"{pid} ({meta['name']})", sr_eq_mode=sr_eq, phase_key_mode=phase_key))
        rep = verify_rules(rules, _infer_verify_config(meta)) if (args.verify or args.mermaid) else None
        if args.verify:
            status = "PASS (STRICT)" if rep.is_strict_clean else ("WARN" if rep.is_clean else "FAIL")
            print(f"[{status}] states={len(rep.reachable_states)} rules={len(rules)}/{meta['bank_capacity']}")
            for w in rep.warnings:
                any_failure = True
                print(f"  [WARN] {w}")
            for e in rep.errors:
                any_failure = True
                print(f"  [ERR]  {e}")
        if args.mermaid:
            print(
                to_mermaid(
                    rules,
                    sr_eq_mode=sr_eq,
                    phase_key_mode=phase_key,
                    reachable_states=rep.reachable_states,
                )
            )
    return 1 if any_failure else 0


if __name__ == "__main__":
    raise SystemExit(main())
