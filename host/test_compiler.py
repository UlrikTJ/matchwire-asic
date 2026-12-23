# SPDX-FileCopyrightText: © 2026 Ulrik
# SPDX-License-Identifier: Apache-2.0

import os

from host.matchwire_compiler import (
    ProtocolBuilder,
    VerifyConfig,
    cycles_for_baud,
    cycles_for_ns,
    main as compiler_main,
    to_mermaid,
    unpack_rule,
    verify_rules,
    _infer_verify_config,
)
from host.matchwire_sdk import (
    CntOp,
    FifoOp,
    OutCOp,
    OutOp,
    SrOp,
    TimerOp,
    extract_protocol_rules,
    load_bitstream_bundle,
    pack_key,
    pack_rule,
    spi_mode0_rules,
    uart_tx_rules,
)


def test_baud_and_duration_divider_math():
    t0, cyc, baud_act, ppm = cycles_for_baud(50_000_000, 115_200)
    assert t0 == 433 and cyc == 434
    assert abs(baud_act - (50_000_000 / 434)) < 1e-6
    assert abs(ppm) < 500

    t_eth, cyc_eth, ns_eth, ppm_eth = cycles_for_ns(50_000_000, 100)
    assert (t_eth, cyc_eth, ns_eth, ppm_eth) == (4, 5, 100.0, 0.0)


def test_compiler_emits_bit_exact_uart_tx_and_spi_mode0():
    b = ProtocolBuilder("uart_tx", clock_hz=50_000_000, bank_capacity=12)
    b.on("IDLE", tx_valid=1).do(
        out_a=OutOp.DRIVE_0, timer=TimerOp.LOAD_T0, sr=SrOp.LOAD_TX, fifo=FifoOp.POP_TX, cnt=CntOp.LOAD_N_CFG
    ).goto("START", name="uart_start")
    b.on("IDLE").do(out_a=OutOp.DRIVE_1).goto("IDLE", name="uart_idle")
    b.on("START", timer_zero=1).do(out_a=OutOp.DRIVE_SR_BIT, timer=TimerOp.LOAD_T0).goto("DATA", name="uart_b0")
    b.on("DATA", timer_zero=1, cnt_zero=0).do(
        out_a=OutOp.DRIVE_SR_BIT, timer=TimerOp.LOAD_T0, cnt=CntOp.DEC, sr=SrOp.SHIFT
    ).goto("DATA", name="uart_bit")
    b.on("DATA", timer_zero=1, cnt_zero=1).do(out_a=OutOp.DRIVE_1, timer=TimerOp.LOAD_T0).goto("STOP", name="uart_stop")
    b.on("STOP", timer_zero=1, tx_valid=1).do(
        out_a=OutOp.DRIVE_0, timer=TimerOp.LOAD_T0, sr=SrOp.LOAD_TX, fifo=FifoOp.POP_TX, cnt=CntOp.LOAD_N_CFG
    ).goto("START", name="uart_b2b")
    b.on("STOP", timer_zero=1).do(out_a=OutOp.DRIVE_1).goto("IDLE", name="uart_done")

    compiled = b.compile()
    assert compiled.rules == uart_tx_rules()
    assert compiled.report.is_strict_clean
    assert "START" in compiled.to_table()
    assert "flowchart TD" in compiled.to_mermaid()

    s = ProtocolBuilder("spi_mode0", bank_capacity=12)
    s.on("IDLE", tx_valid=1).do(
        out_a=OutOp.DRIVE_SR_BIT, out_b=OutOp.DRIVE_0, out_c=OutCOp.DRIVE_0,
        timer=TimerOp.LOAD_T0, cnt=CntOp.LOAD_N_CFG, sr=SrOp.LOAD_TX, fifo=FifoOp.POP_TX
    ).goto("SCLK_LO")
    s.on("IDLE").do(out_b=OutOp.DRIVE_0, out_c=OutCOp.DRIVE_1).goto("IDLE")
    s.on("SCLK_LO", timer_zero=1).do(out_b=OutOp.DRIVE_1, timer=TimerOp.LOAD_T0).goto("SCLK_HI")
    s.on("SCLK_HI", timer_zero=1, cnt_zero=0).do(
        out_a=OutOp.DRIVE_SR_BIT, out_b=OutOp.DRIVE_0, timer=TimerOp.LOAD_T0, cnt=CntOp.DEC, sr=SrOp.SHIFT
    ).goto("SCLK_LO")
    s.on("SCLK_HI", timer_zero=1, cnt_zero=1).do(
        out_b=OutOp.DRIVE_0, timer=TimerOp.LOAD_T0, sr=SrOp.SHIFT, fifo=FifoOp.PUSH_RX
    ).goto("CS_HOLD")
    s.on("CS_HOLD", timer_zero=1, tx_valid=1).do(
        out_a=OutOp.DRIVE_SR_BIT, timer=TimerOp.LOAD_T0, cnt=CntOp.LOAD_N_CFG, sr=SrOp.LOAD_TX, fifo=FifoOp.POP_TX
    ).goto("SCLK_LO")
    s.on("CS_HOLD", timer_zero=1, tx_valid=0).do(out_c=OutCOp.DRIVE_1).goto("IDLE")
    assert s.compile().rules == spi_mode0_rules()


def test_on_any_collapses_power_of_2_states_via_state_mask():
    b = ProtocolBuilder("abort_demo", bank_capacity=12)
    b.on("IDLE", tx_valid=1).do(out_a=OutOp.DRIVE_0, timer=TimerOp.LOAD_T0).goto("P0", name="go")
    b.on("IDLE").do(out_a=OutOp.DRIVE_1).goto("IDLE", name="idle")
    b.on_any(["P0", "P1", "P2", "P3"], in_b_fall=1).do(out_a=OutOp.HI_Z).goto("IDLE", name="abort_all")
    b.on("P0", in_b_fall=0, timer_zero=1).do(timer=TimerOp.LOAD_T0).goto("P1")
    b.on("P1", in_b_fall=0, timer_zero=1).do(timer=TimerOp.LOAD_T0).goto("P2")
    b.on("P2", in_b_fall=0, timer_zero=1).do(timer=TimerOp.LOAD_T0).goto("P3")
    b.on("P3", in_b_fall=0, timer_zero=1).do(out_a=OutOp.DRIVE_1).goto("IDLE")

    comp = b.compile()
    assert len(comp.rules) == 7
    assert comp.report.is_strict_clean
    assert comp.report.reachable_states == {0, 4, 5, 6, 7}
    abort_u = unpack_rule(comp.rules[2])
    assert abort_u["key_fields"]["state"] == 4
    assert abort_u["key_fields"]["state_mask"] == 0x1C

    # 1. IDLE in on_any aligns at base=0 (mask=0x1E)
    b_idle = ProtocolBuilder("idle_pair", bank_capacity=12)
    b_idle.on_any(["ARM", "IDLE"], in_b_fall=1).do(out_a=OutOp.HI_Z).goto("IDLE")
    b_idle.on("IDLE", in_b_fall=0, tx_valid=1).do(out_a=OutOp.DRIVE_0, timer=TimerOp.LOAD_T0).goto("ARM")
    b_idle.on("IDLE", in_b_fall=0).do(out_a=OutOp.DRIVE_1).goto("IDLE")
    b_idle.on("ARM", in_b_fall=0, timer_zero=1).do(out_a=OutOp.DRIVE_1).goto("IDLE")
    c_idle = b_idle.compile()
    assert c_idle.state_map["IDLE"] == 0 and c_idle.state_map["ARM"] == 1
    assert unpack_rule(c_idle.rules[0])["key_fields"]["state_mask"] == 0x1E

    # 2. Reordered on_any still collapses (sorted ids) and continues past an unplaceable 32-state group
    b3 = ProtocolBuilder("reordered_and_continue", bank_capacity=24)
    b3._aligned_groups.append(tuple(f"BIG_{i}" for i in range(32)))
    b3.on("IDLE", tx_valid=1).do(timer=TimerOp.LOAD_T0).goto("X0")
    b3.on("IDLE").do(out_a=OutOp.DRIVE_1).goto("IDLE")
    b3.on_any(["X0", "X1", "X2", "X3"], in_b_fall=1).do(out_a=OutOp.HI_Z).goto("IDLE", name="x_abort")
    b3.on_any(["X3", "X1", "X2", "X0"], in_b_fall=0, in_a_rise=1).do(out_a=OutOp.DRIVE_0).goto("IDLE", name="x_reordered")
    b3.on("X0", in_b_fall=0, in_a_rise=0, timer_zero=1).do(timer=TimerOp.LOAD_T0).goto("X1")
    b3.on("X1", in_b_fall=0, in_a_rise=0, timer_zero=1).do(timer=TimerOp.LOAD_T0).goto("X2")
    b3.on("X2", in_b_fall=0, in_a_rise=0, timer_zero=1).do(timer=TimerOp.LOAD_T0).goto("X3")
    b3.on("X3", in_b_fall=0, in_a_rise=0, timer_zero=1).do(out_a=OutOp.DRIVE_1).goto("IDLE")
    c3 = b3.compile()
    assert len(c3.rules) == 8
    assert unpack_rule(c3.rules[2])["key_fields"]["state_mask"] == 0x1C
    assert unpack_rule(c3.rules[3])["key_fields"]["state_mask"] == 0x1C

    # 3. Mermaid filters unreachable state edges & expands state wildcard
    masked_with_gap = [
        pack_rule(*pack_key(state=0, tx_valid=1), next_state=2),
        pack_rule(*pack_key(state=2, state_mask=0x1E, in_b_fall=1), next_state=0),
        pack_rule(*pack_key(state=2, in_b_fall=0, timer_zero=1), next_state=0),
    ]
    mm = to_mermaid(masked_with_gap)
    assert "S3" not in mm and "S2" in mm
    wild_rule = [
        pack_rule(*pack_key(state=0, tx_valid=1), next_state=1),
        pack_rule(*pack_key(in_a_rise=1), next_state=0),
        pack_rule(*pack_key(state=1, in_a_rise=0, timer_zero=1), next_state=0),
    ]
    mm_w = to_mermaid(wild_rule)
    assert 'S1 -->|"r1:' in mm_w


def test_negative_verifier_catches_bugs():
    # 1. Impossible physical edge (rise & fall simultaneous)
    impossible = [pack_rule(*pack_key(state=0, in_a_rise=1, in_a_fall=1), next_state=0)]
    r_phys = verify_rules(impossible, VerifyConfig(12))
    assert not r_phys.is_clean and any("physically unsatisfiable" in e for e in r_phys.errors)

    # 2. Union-shadowed rule
    uart = uart_tx_rules()
    shadowed = [uart[1], uart[0]] + uart[2:]
    r_shad = verify_rules(shadowed, VerifyConfig(12))
    assert not r_shad.is_clean and any("shadowed" in e for e in r_shad.errors)

    # 3. Deadlock sink
    deadlock = [
        pack_rule(*pack_key(state=0, tx_valid=1), next_state=1),
        pack_rule(*pack_key(state=1, timer_zero=1), next_state=1),
    ]
    r_dead = verify_rules(deadlock, VerifyConfig(12))
    assert not r_dead.is_clean and any("deadlock/sink" in e for e in r_dead.errors)

    # 4. Missing 2-FF wait before bidirectional readback
    bidir_bad = [
        pack_rule(*pack_key(state=0, tx_valid=1), next_state=1, out_a=OutOp.HI_Z),
        pack_rule(*pack_key(state=1, in_a=1), next_state=0, out_a=OutOp.DRIVE_0),
    ]
    r_race = verify_rules(bidir_bad, VerifyConfig(12, bidir_pin_a=True))
    assert any("2-FF self-readback" in w for w in r_race.warnings)

    # 5. Bidirectional readback with timer_zero=1 but no timer reload in prior rule
    bidir_no_reload = [
        pack_rule(*pack_key(state=0, tx_valid=1), next_state=1, out_a=OutOp.HI_Z, timer=TimerOp.AUTO_DEC),
        pack_rule(*pack_key(state=1, timer_zero=1, in_a=1), next_state=0, out_a=OutOp.DRIVE_0),
    ]
    r_no_reload = verify_rules(bidir_no_reload, VerifyConfig(12, t0=5, bidir_pin_a=True))
    assert any("2-FF self-readback" in w for w in r_no_reload.warnings)

    # 6. Active-HIGH DriveSrBit on open-drain pin without od_mask_enabled
    od_sr = [
        pack_rule(*pack_key(state=0, tx_valid=1), next_state=1, out_a=OutOp.DRIVE_SR_BIT),
        pack_rule(*pack_key(state=1), next_state=0, out_a=OutOp.DRIVE_0),
    ]
    r_od = verify_rules(od_sr, VerifyConfig(12, open_drain_a=True, od_mask_enabled=False))
    assert any("Open-drain hazard on outA" in w for w in r_od.warnings)


def test_disassemble_and_verify_all_43_verified_bitstreams(capsys, tmp_path):
    bundle_path = os.path.join(os.path.dirname(__file__), "verified_bitstreams.json")
    bundle = load_bitstream_bundle(bundle_path)
    assert len(bundle["protocols"]) == 43

    for pid, meta in bundle["protocols"].items():
        assert "od_mask_enabled" in meta and "wdog_limit" in meta
        rules, _ = extract_protocol_rules(bundle, pid)
        for rb in rules:
            u = unpack_rule(rb)
            kv, km = pack_key(**{k: v for k, v in u["key_fields"].items()})
            assert kv == u["key_val"] and km == u["key_mask"]
            repacked = pack_rule(kv, km, valid=u["valid"], **u["action_fields"])
            assert repacked == rb
        rep = verify_rules(rules, _infer_verify_config(meta))
        assert rep.is_strict_clean, f"{pid} failed strict verification: {rep.errors} {rep.warnings}"

    rc = compiler_main(["disassemble", "--bundle", bundle_path, "--protocol", "i2c_master_bidir_1x48", "--verify", "--mermaid"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "PASS (STRICT)" in out and "rules=44/48" in out and "phase=" in out and "flowchart TD" in out

    rc_tgt = compiler_main(["disassemble", "--bundle", bundle_path, "--protocol", "i2c_target_slave", "--verify"])
    assert rc_tgt == 0
    out_tgt = capsys.readouterr().out
    assert "sr_eq=" in out_tgt and "PASS (STRICT)" in out_tgt

    # Fail-closed open-drain check via _infer_verify_config + CLI (CAN mutation #8: Drive1 without od_mask_enabled)
    import json
    mut_bundle = json.loads(json.dumps(bundle))
    can_meta = mut_bundle["protocols"]["can_20a_tx_arb"]
    can_meta["od_mask_enabled"] = False
    mut_rules, _ = extract_protocol_rules(mut_bundle, "can_20a_tx_arb")
    # Mutate can_drive_rec -> Drive1
    rec_idx = next(i for i, rb in enumerate(mut_rules) if unpack_rule(rb)["action_fields"]["out_a"] == OutOp.HI_Z)
    u_rec = unpack_rule(mut_rules[rec_idx])
    af_rec = dict(u_rec["action_fields"])
    af_rec["out_a"] = OutOp.DRIVE_1
    mut_rules[rec_idx] = pack_rule(u_rec["key_val"], u_rec["key_mask"], valid=True, **af_rec)
    can_meta["rules_hex"] = ["".join(f"{b:02X}" for b in r) for r in mut_rules]

    mut_path = tmp_path / "mutated_can.json"
    mut_path.write_text(json.dumps(mut_bundle))
    rc_bad = compiler_main(["disassemble", "--bundle", str(mut_path), "--protocol", "can_20a_tx_arb", "--verify"])
    assert rc_bad == 1
    out_bad = capsys.readouterr().out
    assert "Open-drain hazard" in out_bad


def test_minimize_rules_merges_adjacent_cubes_and_keeps_behaviour():
    import pytest
    pytest.importorskip("numpy")
    from host.matchwire_compiler import minimize_rules, rules_equivalent
    from host.matchwire_sdk import pack_key, pack_rule

    base = uart_tx_rules()
    # split rule 1 into two rules that differ only in in_a: same behaviour, one more rule
    act_rule = base[1]
    split = list(base)
    packed = int.from_bytes(bytes(act_rule), "big")
    act = (packed >> 41) & 0xFFFFFFF
    nkv0, nkm0 = pack_key(state=packed & 0x1F, in_a=0)
    nkv1, nkm1 = pack_key(state=packed & 0x1F, in_a=1)
    orig_km = (packed >> 20) & 0xFFFFF
    orig_kv = packed & 0xFFFFF
    r0 = pack_rule(orig_kv | nkv0, orig_km | nkm0, next_state=act & 0x1F)
    r1 = pack_rule(orig_kv | nkv1, orig_km | nkm1, next_state=act & 0x1F)
    # rebuild with the original action bits
    def with_act(r):
        p = int.from_bytes(bytes(r), "big")
        p = (p & ((1 << 41) - 1)) | (act << 41)
        return list(p.to_bytes(9, "big"))
    split[1:2] = [with_act(r0), with_act(r1)]
    assert rules_equivalent(split, base)
    out, saved = minimize_rules(split)
    assert saved >= 1 and len(out) <= len(base)
    assert rules_equivalent(out, base)

    # Intervening rule overlaps r2 -> must NOT merge r0 and r2
    r0 = pack_rule(*pack_key(state=0, in_a=0, in_b=0), next_state=1)
    r1 = pack_rule(*pack_key(state=0, in_b=0), next_state=2)
    r2 = pack_rule(*pack_key(state=0, in_a=1, in_b=0), next_state=1)
    m_out, m_saved = minimize_rules([r0, r1, r2])
    assert rules_equivalent(m_out, [r0, r1, r2])
    assert m_saved == 1  # r2 is subsumed by r1, NOT merged with r0
    assert len(m_out) == 2

    # Post-merge subsumption pruning removes newly shadowed rule r2
    p0 = pack_rule(*pack_key(state=0, in_a=0, in_b=0), next_state=1)
    p1 = pack_rule(*pack_key(state=0, in_a=1, in_b=0), next_state=1)
    p2 = pack_rule(*pack_key(state=0, in_b=0), next_state=2)
    p_out, p_saved = minimize_rules([p0, p1, p2])
    assert len(p_out) == 1 and p_saved == 2
    assert rules_equivalent(p_out, [p0, p1, p2])


def test_challenge_programs_verify_and_fit_at_50mhz():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "challenge_programs", os.path.join(os.path.dirname(__file__), "..", "challenge", "programs.py"))
    cp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cp)      # every program is strict-verified as it's built
    for name, prog in cp.catalog().items():
        assert prog["banks"], name
        for bank, rules in prog["banks"].items():
            assert 1 <= len(rules) <= 24 and all(len(r) == 9 for r in rules), name
        for addr, vals in prog["setup"]:   # 16-bit timer values were range-checked when built
            assert 0 <= addr <= 0x7F and all(0 <= v <= 0xFF for v in vals), name
    assert cp.morse_bytes("SOS ") == [0x08, 0x0F, 0x08, 0x01]
    assert cp.prescaler_split(3_000_000) == (12499, 14, 15)


def test_verifier_ignores_value_bits_outside_the_mask_and_pack_action_checks_ranges():
    import pytest
    from host.matchwire_compiler import verify_rules
    from host.matchwire_sdk import OutCOp, OutOp, pack_action, pack_key, pack_rule

    # r0 has a stray in_a_rise value bit outside its mask: the TCAM ignores it, so r1 is dead
    kv0, km0 = pack_key(state=0, in_a=0)
    r0 = pack_rule(kv0 | (1 << 6), km0, next_state=0)
    kv1, km1 = pack_key(state=0, in_a=0, in_a_rise=0)
    r1 = pack_rule(kv1, km1, next_state=0)
    rep = verify_rules([r0, r1])
    assert any("rule[1]" in e and "shadowed" in e for e in rep.errors), rep.errors
    assert not any("rule[0]" in e for e in rep.errors), rep.errors
    with pytest.raises(ValueError):
        pack_action(0, out_c=OutOp.TOGGLE)       # outC is 2 bits: TOGGLE (6) doesn't exist there
    with pytest.raises(ValueError):
        pack_action(0, timer=4)
    assert pack_action(0, out_c=OutCOp.DRIVE_1) == (2 << 11)


def test_matchwire_wave_parses_vcd_and_renders_ascii(tmp_path, capsys):
    import json
    import pytest
    from host.matchwire_wave import format_transitions, main as wave_main, parse_vcd, render_ascii

    vcd_path = tmp_path / "sample.vcd"
    vcd_path.write_text(
        "\n".join([
            "$comment contains $enddefinitions inside comment $end",
            "$timescale 100ps $end",
            "$scope module top $end",
            "$var wire 1 ! tx $end",
            "$var wire 1 \" sclk $end",
            "$var wire 1 \" sclk_alias $end",
            "$var wire 1 # bus [0] $end",
            "$var wire 1 $ bus [1] $end",
            "$upscope $end",
            "$enddefinitions $end",
            "$dumpvars",
            "1!",
            "0\"",
            "0#",
            "1$",
            "$end",
            "#2",
            "0!",
            "#5",
            "1\"",
            "1#",
            "#10",
        ]),
        encoding="utf-8",
    )
    (tmp_path / "sample.json").write_text(
        json.dumps({"decoder": "uart", "expected": ["a", "b"]}),
        encoding="utf-8",
    )
    parsed = parse_vcd(str(vcd_path))
    assert abs(parsed["timescale_ns"] - 0.1) < 1e-12
    assert abs(parsed["end_ns"] - 1.0) < 1e-12
    names = [s["name"] for s in parsed["signals"]]
    assert names == ["top.tx", "top.sclk", "top.sclk_alias", "top.bus[0]", "top.bus[1]"]
    assert any(n == "top.sclk_alias" and v == "1" for _, n, v in parsed["events"])
    ascii_out = render_ascii(parsed, width=40)
    assert "top.tx" in ascii_out and "ps" in ascii_out
    edges = format_transitions(parsed, window=(0.1, 0.9), limit=10)
    assert "top.tx = 0" in edges and "top.sclk = 1" in edges

    with pytest.raises(ValueError):
        render_ascii(parsed, width=0)
    assert wave_main([str(vcd_path), "--ascii", "--width", "20"]) == 0
    assert "Expected lines: 2" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        wave_main([str(vcd_path), "--window", "5:1"])


def test_compiler_guards_formatting_and_bidir_hazards():
    import pytest
    from host.matchwire_compiler import (
        ProtocolBuilder,
        VerifyConfig,
        _format_state,
        to_mermaid,
        verify_rules,
    )
    from host.matchwire_sdk import AuxOp, OutOp, pack_key, pack_rule

    assert _format_state(0, 0x1D) == "0x00&0x1D{0,2}"

    # Shadowed rule must not appear in to_mermaid output
    r0 = pack_rule(*pack_key(state=0), next_state=0)
    r1 = pack_rule(*pack_key(in_a_rise=1), next_state=5)
    mm = to_mermaid([r0, r1], reachable_states={0})
    assert "S5" not in mm

    # Builder rejects duplicate on_any and >32 states
    b_dup = ProtocolBuilder("dup")
    with pytest.raises(ValueError):
        b_dup.on_any(["IDLE", "IDLE"])
    with pytest.raises(ValueError):
        b_dup.on("IDLE", state_mask=0x1E)
    b_big = ProtocolBuilder("big")
    for i in range(33):
        b_big.on(f"S{i}").goto("IDLE")
    with pytest.raises(ValueError):
        b_big.compile(strict=False)

    # Multi-hop, sameBit, and nrziRxMode LoadAuxCfg 2-FF hazard checks
    mh = [
        pack_rule(*pack_key(state=0, tx_valid=1), next_state=1, out_a=OutOp.HI_Z),
        pack_rule(*pack_key(state=1), next_state=2),
        pack_rule(*pack_key(state=2, in_a=1), next_state=0),
    ]
    assert any("2-FF self-readback hazard" in w for w in verify_rules(mh, VerifyConfig(bidir_pin_a=True)).warnings)
    sb = [
        pack_rule(*pack_key(state=0, tx_valid=1), next_state=1, out_a=OutOp.HI_Z),
        pack_rule(*pack_key(state=1, same_bit=1), next_state=0),
    ]
    assert any("2-FF self-readback hazard" in w for w in verify_rules(sb, VerifyConfig(bidir_pin_a=True, phase_key_mode=False)).warnings)
    assert not any("2-FF self-readback hazard" in w for w in verify_rules(sb, VerifyConfig(bidir_pin_a=True, phase_key_mode=True)).warnings)
    nz = [
        pack_rule(*pack_key(state=0, tx_valid=1), next_state=1, out_a=OutOp.HI_Z),
        pack_rule(*pack_key(state=1), next_state=0, aux=AuxOp.LOAD_AUX_CFG),
    ]
    assert any("2-FF self-readback hazard" in w for w in verify_rules(nz, VerifyConfig(bidir_pin_a=True, nrzi_rx_mode=True)).warnings)

