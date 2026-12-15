# SPDX-FileCopyrightText: © 2026 Ulrik
# SPDX-License-Identifier: Apache-2.0

import os

from host.matchwire_compiler import (
    ProtocolBuilder,
    VerifyConfig,
    cycles_for_baud,
    cycles_for_ns,
    disassemble_program,
    main as compiler_main,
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
    s.on("CS_HOLD", timer_zero=1).do(out_c=OutCOp.DRIVE_1).goto("IDLE")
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


def test_disassemble_and_verify_all_33_verified_bitstreams(capsys):
    bundle_path = os.path.join("host", "verified_bitstreams.json")
    bundle = load_bitstream_bundle(bundle_path)
    assert len(bundle["protocols"]) == 33

    for pid, meta in bundle["protocols"].items():
        rules, _ = extract_protocol_rules(bundle, pid)
        for rb in rules:
            u = unpack_rule(rb)
            kv, km = pack_key(**{k: v for k, v in u["key_fields"].items()})
            assert kv == u["key_val"] and km == u["key_mask"]
            repacked = pack_rule(kv, km, valid=u["valid"], **u["action_fields"])
            assert repacked == rb
        m_id = dict(meta)
        m_id["_id"] = pid
        rep = verify_rules(rules, _infer_verify_config(m_id))
        assert rep.is_strict_clean, f"{pid} failed strict verification: {rep.errors} {rep.warnings}"

    rc = compiler_main(["disassemble", "--bundle", bundle_path, "--protocol", "i2c_master_bidir_1x48", "--verify", "--mermaid"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "PASS (STRICT)" in out and "rules=33/48" in out and "flowchart TD" in out
