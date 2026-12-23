# SPDX-FileCopyrightText: © 2026 Ulrik
# SPDX-License-Identifier: Apache-2.0

import json
import os
import pytest

from host.matchwire_sdk import (
    CfgAddr,
    CntOp,
    FifoOp,
    MatchWireHost,
    OutOp,
    SpiCmd,
    SrOp,
    StatusIdx,
    TimerOp,
    WHOAMI_MAGIC,
    decode_rule_hex,
    extract_protocol_rules,
    i2c_master_bidir_1x48_rules,
    load_bitstream_bundle,
    pack_key,
    pack_rule,
    spi_mode0_rules,
    uart_tx_rules,
)
from host.tt_rp2040_bringup import (
    MachineSpiTransport,
    bringup_check,
    demo_eth_fcs32_tx,
    demo_i2c_bidir_read,
    demo_i2c_target_slave,
    demo_photonic_coincidence,
    demo_spi_snoop_fault,
    demo_uart_tx,
    setup_eth_frame_tx,
)


def test_pack_rule_matches_scala_dsl():
    # Rule(Key(state=3, inA=1), Act(nextState=7, outA=Drive1)):
    # kv = 3 | (1 << 5) = 0x23, km = 0x1F | (1 << 5) = 0x3F
    # act = 7 | (2 << 5) = 0x47
    # packed = 0x23 | (0x3F << 20) | (1 << 40) | (0x47 << 41) = 0x008E_0000_0100_03F0_0023 (9 bytes)
    kv, km = pack_key(state=3, in_a=1)
    assert kv == 0x23
    assert km == 0x3F
    kv_m, km_m = pack_key(state=5, state_mask=0x1C, in_a=1)
    assert kv_m == (4 | 0x20)
    assert km_m == (0x1C | 0x20)
    raw = pack_rule(kv, km, valid=True, next_state=7, out_a=OutOp.DRIVE_1)
    assert len(raw) == 9
    reconstructed = 0
    for b in raw:
        reconstructed = (reconstructed << 8) | b
    expected = 0x23 | (0x3F << 20) | (1 << 40) | ((7 | (2 << 5)) << 41)
    assert reconstructed == expected


def test_builtin_python_rule_tables():
    uart = uart_tx_rules()
    assert len(uart) == 7
    spi0 = spi_mode0_rules()
    assert len(spi0) == 7
    # Verify UART TX rule 0 encodes LoadTx + PopTx + LoadNCfg + Drive0 + LoadT0
    r0 = 0
    for b in uart[0]:
        r0 = (r0 << 8) | b
    act0 = (r0 >> 41) & 0xFFFFFFF
    assert (act0 & 0x1F) == 1
    assert ((act0 >> 5) & 0x7) == OutOp.DRIVE_0
    assert ((act0 >> 13) & 0x3) == TimerOp.LOAD_T0
    assert ((act0 >> 15) & 0x3) == CntOp.LOAD_N_CFG
    assert ((act0 >> 17) & 0x7) == SrOp.LOAD_TX
    assert ((act0 >> 20) & 0x3) == FifoOp.POP_TX


def test_read_timestamp_reads_lo_before_hi_for_hw_latch():
    # Verifies SDK call order (TIMESTAMP_LO before TIMESTAMP_HI) against a model of
    # hardware spiTsHiLatch. Actual RTL rollover atomicity is verified in MatchWireProtocolSpec & test.py.
    read_order = []
    live_ts = 0x00FF
    spi_ts_hi_latch = 0x00

    def fake_xfer(data):
        nonlocal live_ts, spi_ts_hi_latch
        if data[0] == SpiCmd.READ_STATUS:
            idx = data[1]
            read_order.append(idx)
            if idx == StatusIdx.TIMESTAMP_LO:
                spi_ts_hi_latch = (live_ts >> 8) & 0xFF
                val = live_ts & 0xFF
                live_ts = 0x0100  # Roll over immediately after TIMESTAMP_LO read!
                return [0, 0, val]
            if idx == StatusIdx.TIMESTAMP_HI:
                return [0, 0, spi_ts_hi_latch]
        return [0] * len(data)

    ts = MatchWireHost(fake_xfer).read_timestamp()
    assert read_order == [StatusIdx.TIMESTAMP_LO, StatusIdx.TIMESTAMP_HI]
    assert ts == 0x00FF  # Without spiTsHiLatch this would have returned torn 0x01FF!


def test_host_spi_command_serialization():
    frames = []

    def fake_xfer(data):
        frames.append(list(data))
        if data[0] == SpiCmd.READ_STATUS and data[1] == StatusIdx.WHOAMI:
            return [0, 0, WHOAMI_MAGIC]
        if data[0] == SpiCmd.READ_STATUS and data[1] == StatusIdx.TIMESTAMP_LO:
            return [0, 0, 0xFE]
        if data[0] == SpiCmd.READ_STATUS and data[1] == StatusIdx.TIMESTAMP_HI:
            return [0, 0, 0x12]
        if data[0] == SpiCmd.POP_RX:
            return [0, 0] + [0x5A] * max(1, len(data) - 2)
        return [0] * len(data)

    host = MatchWireHost(fake_xfer)
    assert host.whoami() == WHOAMI_MAGIC
    assert host.read_timestamp() == 0x12FE

    host.write_cfg(CfgAddr.eng(2, CfgAddr.OFF_T0_LO), 15, 0)
    assert frames[-1] == [SpiCmd.WRITE_CFG, 0x60, 15, 0]

    host.set_run_merge(run_mask=0x05, merge_01=True)
    assert frames[-1] == [SpiCmd.WRITE_CFG, CfgAddr.RUN_MERGE, 0x15]

    # merge_all must imply merge_01 + merge_23 (hardware gAll = mergeAll && merge01 && merge23)
    host.set_run_merge(run_mask=0x01, merge_all=True)
    assert frames[-1] == [SpiCmd.WRITE_CFG, CfgAddr.RUN_MERGE, 0x71]

    host.push_tx(1, [0xAA, 0x55])
    assert frames[-1] == [SpiCmd.PUSH_TX, 0x01, 0xAA, 0x55]

    assert host.pop_rx(3) == 0x5A
    assert frames[-1] == [SpiCmd.POP_RX, 0x03, 0x00]

    burst_rx = host.pop_rx_burst(2, 4)
    assert frames[-1] == [SpiCmd.POP_RX, 0x02, 0x01, 0x01, 0x01, 0x00]
    assert len(burst_rx) == 4


def test_ganged_load_program_4x12_bank_mapping():
    committed_indices = []

    def fake_xfer(data):
        if data[0] == SpiCmd.COMMIT_RULE:
            committed_indices.append(data[1])
        return [0] * len(data)

    host = MatchWireHost(fake_xfer)
    sample_rules = [pack_rule(valid=True, next_state=i % 4) for i in range(15)]
    host.load_program(0, sample_rules, rules_per_bank=12)

    # Bank 0 uses 0..11, Bank 1 uses 16..27 (cleared tail 19..27); slots 12..15 never touched!
    assert committed_indices == list(range(0, 12)) + list(range(16, 28))


def test_i2c_bidir_1x48_sdk_rules_and_4bank_loading():
    rules = i2c_master_bidir_1x48_rules()
    assert len(rules) == 44

    committed_indices = []

    def fake_xfer(data):
        if data[0] == SpiCmd.COMMIT_RULE:
            committed_indices.append(data[1])
        return [0] * len(data)

    host = MatchWireHost(fake_xfer)
    host.load_program(0, rules, rules_per_bank=12)

    expected = (
        list(range(0, 12))
        + list(range(16, 28))
        + list(range(32, 44))
        + list(range(48, 60))
    )
    assert committed_indices == expected


def test_bitstream_loader_and_alignment_checks(tmp_path):
    r0 = pack_rule(*pack_key(state=0, tx_valid=1), next_state=1, out_a=OutOp.DRIVE_0)
    r1 = pack_rule(*pack_key(state=1, timer_zero=1), next_state=0, out_a=OutOp.DRIVE_1)
    sample_bundle = {
        "schema_version": 1,
        "rules_per_bank": 12,
        "protocols": {
            "tiny_1x12": {
                "name": "Tiny 1x12",
                "banks_required": 1,
                "bank_capacity": 12,
                "rule_count": 2,
                "verified_strict": True,
                "rules_hex": ["".join(f"{b:02X}" for b in r) for r in (r0, r1)],
            },
            "gang_2x24": {
                "name": "Gang 2x24",
                "banks_required": 2,
                "bank_capacity": 24,
                "rule_count": 1,
                "verified_strict": True,
                "rules_hex": ["".join(f"{b:02X}" for b in r0)],
            },
            "gang_1x48": {
                "name": "Gang 1x48",
                "banks_required": 4,
                "bank_capacity": 48,
                "rule_count": 1,
                "verified_strict": True,
                "rules_hex": ["".join(f"{b:02X}" for b in r0)],
            },
            "unverified_proto": {
                "name": "Bad Proto",
                "banks_required": 1,
                "bank_capacity": 12,
                "rule_count": 1,
                "verified_strict": False,
                "rules_hex": ["".join(f"{b:02X}" for b in r0)],
            },
        },
    }
    bundle_path = tmp_path / "bitstreams.json"
    bundle_path.write_text(json.dumps(sample_bundle))
    loaded = load_bitstream_bundle(str(bundle_path))

    assert decode_rule_hex(sample_bundle["protocols"]["tiny_1x12"]["rules_hex"][0]) == r0
    with pytest.raises(ValueError):
        decode_rule_hex("ABCD")
    with pytest.raises(ValueError):
        extract_protocol_rules(loaded, "unverified_proto")

    rules, _ = extract_protocol_rules(loaded, "unverified_proto", allow_unverified=True)
    assert rules == [r0]

    frames = []
    host = MatchWireHost(lambda data: frames.append(list(data)) or [0] * len(data))

    with pytest.raises(ValueError):
        host.load_verified_protocol(1, loaded, "gang_2x24")
    with pytest.raises(ValueError):
        host.load_verified_protocol(2, loaded, "gang_1x48")

    host.load_verified_protocol(3, loaded, "tiny_1x12")
    committed = [f[1] for f in frames if f[0] == SpiCmd.COMMIT_RULE]
    assert committed == list(range(48, 60))

    frames.clear()
    host.configure_engine(
        2,
        t0=0x1234,
        t1=0x5678,
        n_cfg=7,
        aux_cfg=3,
        const_cfg=0xA1,
        in_a_sel=0,
        in_b_sel=9,
        ev_in0=2,
        ev_in1=5,
        ts_capture=True,
        msb_first=True,
        wdog_limit=0x0400,
    )
    host.set_match_mode(2, sr_eq_mode=True, sr_eq_7bit=True, nrzi_rx_mode=False)
    host.route_uio_out(0, 1)
    host.route_uo_out(0, 2)
    host.set_open_drain_mask(0x03)
    host.set_crc(poly=0xA001, init_ones=True, xorout=True, reflect=True, crc32_mode=True)
    host.clear_sticky()

    assert frames[0] == [
        SpiCmd.WRITE_CFG,
        CfgAddr.eng(2, CfgAddr.OFF_T0_LO),
        0x34, 0x12, 0x78, 0x56,
        0x37, 0xA1, 0x90, 0xEA, 0x00, 0x04,
    ]
    assert frames[1] == [SpiCmd.WRITE_CFG, CfgAddr.eng(2, CfgAddr.OFF_MATCH_MODE), 0x03]
    assert frames[2] == [SpiCmd.WRITE_CFG, CfgAddr.UIO_OUT_SEL0, 1]
    assert frames[3] == [SpiCmd.WRITE_CFG, CfgAddr.UO_OUT_SEL0, 2]
    assert frames[4] == [SpiCmd.WRITE_CFG, CfgAddr.OD_MASK, 0x03]
    assert frames[5] == [SpiCmd.WRITE_CFG, CfgAddr.CRC_POLY_LO, 0x01, 0xA0, 0x0F]
    assert frames[6] == [SpiCmd.WRITE_CFG, CfgAddr.CLEAR_STICKY, 1]


def test_ci_emitted_verified_bitstreams_bit_exact():
    bundle_path = os.path.join(os.path.dirname(__file__), "verified_bitstreams.json")
    if not os.path.exists(bundle_path):
        if os.environ.get("CI"):
            pytest.fail(f"Expected {bundle_path} to be emitted in CI before pytest")
        pytest.skip("host/verified_bitstreams.json not emitted locally (emitted by sbt in CI)")

    bundle = load_bitstream_bundle(bundle_path)
    assert bundle["rules_per_bank"] == 12

    expected_counts = {
        "uart_tx": 7,
        "uart_rx": 8,
        "spi_master_mode0": 7,
        "spi_master_mode1": 7,
        "spi_master_mode2": 7,
        "spi_master_mode3": 7,
        "i2c_master_tx": 24,
        "photonic_coincidence": 8,
        "ws2812b_tx": 12,
        "manchester_tx": 6,
        "onewire_master_tx": 12,
        "ps2_rx": 12,
        "usb_nrzi_stuff_tx": 16,
        "photonic_timestamp": 11,
        "framed_crc16_tx": 19,
        "i2c_master_bidir_1x48": 44,
        "i2s_stereo_tx": 10,
        "i2s_stereo_rx": 8,
        "spi_slave_mode0": 7,
        "spi_slave_cs_mode0": 12,
        "dmx512_tx": 11,
        "nec_ir_rx": 21,
        "event_spi_dac_tx": 7,
        "i2c_target_slave": 24,
        "spi_snoop_trigger": 10,
        "fault_injector": 4,
        "manchester_rx": 8,
        "usb_nrzi_unstuff_rx": 16,
        "usb_ls_dpll_rx": 24,
        "usb_ls_diff_tx": 18,
        "eth_10baset_tx": 8,
        "eth_10baset_nlp": 4,
        "eth_10baset_sfd_rx": 12,
        "can_20a_tx_arb": 37,
        "jtag_tap_master": 16,
        "eth_10baset_fcs32_tx": 15,
        "eth_10baset_frame_tx": 24,
        "eth_10baset_frame_clock": 10,
        "modbus_crc16_tx": 12,
        "usb_ls_data_crc16_tx": 24,
        "swd_master_1x48": 48,
        "photonic_dt_primary": 11,
        "photonic_dt_secondary": 2,
    }
    assert set(bundle["protocols"].keys()) == set(expected_counts.keys())

    for pid, expected_len in expected_counts.items():
        rules, meta = extract_protocol_rules(bundle, pid)
        assert meta["verified_strict"] is True
        assert meta["rule_count"] == expected_len
        assert len(rules) == expected_len
        for key in (
            "bidir_pin_a",
            "bidir_pin_b",
            "open_drain_a",
            "open_drain_b",
            "od_mask_enabled",
            "wdog_limit",
            "t0",
            "t1",
            "sr_eq_mode",
            "sr_eq_7bit",
            "nrzi_rx_mode",
            "phase_key_mode",
            "setup",
        ):
            assert key in meta
        assert set(meta["setup"].keys()) == {
            "n_cfg", "aux_cfg", "msb_first", "const_cfg", "crc_poly", "crc_ctrl", "ts_capture", "notes",
        }

    # Cross-language bit-exact check across 58 rules shared with Python SDK
    assert extract_protocol_rules(bundle, "uart_tx")[0] == uart_tx_rules()
    assert extract_protocol_rules(bundle, "spi_master_mode0")[0] == spi_mode0_rules()
    assert extract_protocol_rules(bundle, "i2c_master_bidir_1x48")[0] == i2c_master_bidir_1x48_rules()
    # USB RX programs must enable sr_eq_mode (SYNC == 0x80 check) alongside nrzi_rx_mode
    for pid in ("usb_nrzi_unstuff_rx", "usb_ls_dpll_rx"):
        assert bundle["protocols"][pid]["sr_eq_mode"] is True
        assert bundle["protocols"][pid]["nrzi_rx_mode"] is True
    assert bundle["protocols"]["photonic_dt_primary"]["rule_count"] == 11


def _bundle_or_skip():
    bundle_path = os.path.join(os.path.dirname(__file__), "verified_bitstreams.json")
    if not os.path.exists(bundle_path):
        pytest.skip("host/verified_bitstreams.json not present")
    return load_bitstream_bundle(bundle_path)


def test_bundle_setup_matches_tested_engine_config():
    """The "setup" block must agree with the register values the cocotb and Scala tests use."""
    protocols = _bundle_or_skip()["protocols"]

    def cnt_aux(pid):
        s = protocols[pid]["setup"]
        return ((s["aux_cfg"] or 0) << 4) | (s["n_cfg"] or 0)

    # (CntAux byte, msb_first) as written by the simulation tests
    tested = {
        "uart_tx": (0x07, False),
        "spi_master_mode0": (0x07, True),
        "i2s_stereo_rx": (0x06, True),
        "onewire_master_tx": (0x67, False),
        "usb_nrzi_unstuff_rx": (0x57, False),
        "dmx512_tx": (0xB7, False),   # test_review.review_dmx512_real_timing
        "can_20a_tx_arb": (0x37, True),
        "swd_master_1x48": (0x37, False),
        "eth_10baset_fcs32_tx": (0x37, False),
        "eth_10baset_frame_tx": (0x67, False),
        "eth_10baset_frame_clock": (0x3C, None),
        "modbus_crc16_tx": (0x17, False),
        "usb_ls_data_crc16_tx": (0x57, False),
        "framed_crc16_tx": (0x17, True),
    }
    for pid, (cnt_aux_byte, msb) in tested.items():
        assert cnt_aux(pid) == cnt_aux_byte, pid
        assert protocols[pid]["setup"]["msb_first"] is msb, pid

    crc = {pid: (p["setup"]["crc_poly"], p["setup"]["crc_ctrl"]) for pid, p in protocols.items()
           if p["setup"]["crc_poly"] is not None or p["setup"]["crc_ctrl"] is not None}
    assert crc == {
        "framed_crc16_tx": (0x1021, 0x01),
        "swd_master_1x48": (0x0001, 0x04),
        "eth_10baset_fcs32_tx": (None, 0x0B),
        "eth_10baset_frame_tx": (None, 0x0B),
        "modbus_crc16_tx": (0xA001, 0x05),
        "usb_ls_data_crc16_tx": (0xA001, 0x07),
    }
    assert {pid for pid, p in protocols.items() if p["setup"]["ts_capture"]} == {
        "photonic_timestamp", "photonic_dt_primary", "photonic_dt_secondary",
    }
    for pid, p in protocols.items():
        s = p["setup"]
        assert s["notes"] == s["notes"].strip(), pid
        if s["n_cfg"] is not None:
            assert 0 <= s["n_cfg"] <= 15, pid
        if s["aux_cfg"] is not None:
            assert 0 <= s["aux_cfg"] <= 15, pid


def test_apply_verified_setup_writes_engine_match_mode_and_crc():
    protocols = _bundle_or_skip()["protocols"]
    frames = []
    host = MatchWireHost(lambda frame: frames.append(list(frame)) or [0] * len(frame))

    # SWD: lsb first, CntAux 0x37, phase-key MATCH_MODE 0x08, CRC poly 0x0001 / ctrl 0x04, T0 = 4 from the bundle
    host.apply_verified_setup(0, protocols["swd_master_1x48"], in_a_sel=0)
    assert frames[0] == [SpiCmd.WRITE_CFG, CfgAddr.eng(0, CfgAddr.OFF_T0_LO),
                         4, 0, 0, 0, 0x37, 0x00, 0xD0, 0x00, 0, 0]
    assert frames[1] == [SpiCmd.WRITE_CFG, CfgAddr.eng(0, CfgAddr.OFF_MATCH_MODE), 0x08]
    assert frames[2] == [SpiCmd.WRITE_CFG, CfgAddr.CRC_POLY_LO, 0x01, 0x00, 0x04]
    assert len(frames) == 3

    # FCS-32: only CRC_CTRL is written, so the shared CRC-16 polynomial survives
    frames.clear()
    host.apply_verified_setup(0, protocols["eth_10baset_fcs32_tx"], t0=1, t1=2)
    assert frames[0][6:8] == [0x37, 0xD5]
    assert frames[2] == [SpiCmd.WRITE_CFG, CfgAddr.CRC_CTRL, 0x0B]

    # I2C target: user-chosen address overrides const_cfg; sr_eq + 7-bit MATCH_MODE; no CRC write
    frames.clear()
    host.apply_verified_setup(1, protocols["i2c_target_slave"], const_cfg=0x42 << 1, write_crc=False)
    assert frames[0][1] == CfgAddr.eng(1, CfgAddr.OFF_T0_LO)
    assert frames[0][2:4] == [4, 0]
    assert frames[0][6:8] == [0x07, 0x84]
    assert frames[0][9] == 0x80
    assert frames[1] == [SpiCmd.WRITE_CFG, CfgAddr.eng(1, CfgAddr.OFF_MATCH_MODE), 0x03]
    assert len(frames) == 2

    # Timestamp capture sets CtrlEv[6]
    frames.clear()
    host.apply_verified_setup(2, protocols["photonic_dt_primary"], t0=20, t1=4)
    assert frames[0][9] == 0x40

    # a program that reloads a timer the bundle leaves open needs an explicit value
    with pytest.raises(ValueError, match="T0"):
        host.apply_verified_setup(2, protocols["photonic_dt_primary"])
    with pytest.raises(ValueError, match="T1"):
        host.apply_verified_setup(0, protocols["dmx512_tx"], t0=199)

    with pytest.raises(ValueError):
        host.apply_verified_setup(0, {"rules_hex": []})


def test_setup_eth_frame_tx_register_values():
    bundle = {"schema_version": 1, "protocols": _bundle_or_skip()["protocols"]}
    frames = []
    host = MatchWireHost(lambda frame: frames.append(list(frame)) or [0] * len(frame))
    for clock_hz, e0, e2 in (
        (50_000_000, [1, 0, 2, 0], [0x9B, 0x0A, 39, 0]),   # 2 + 3 cycles per bit, 2715
        (60_000_000, [2, 0, 2, 0], [0xBB, 0x0C, 47, 0]),   # 3 + 3 cycles per bit, 3259
    ):
        frames.clear()
        setup_eth_frame_tx(host, bundle, clock_hz=clock_hz)
        assert [SpiCmd.WRITE_CFG, CfgAddr.eng(0, CfgAddr.OFF_T0_LO)] + e0 + [0x67, 0xD5, 0xDD, 0x2C, 0xFF, 0xFF] in frames
        assert [SpiCmd.WRITE_CFG, CfgAddr.eng(2, CfgAddr.OFF_T0_LO)] + e2 + [0x3C, 0x00, 0xDD, 0x00, 0x00, 0x00] in frames
        assert [SpiCmd.WRITE_CFG, CfgAddr.eng(0, CfgAddr.OFF_MATCH_MODE), 0x08] in frames
        assert [SpiCmd.WRITE_CFG, CfgAddr.CRC_CTRL, 0x0B] in frames
        assert frames[0] == [SpiCmd.WRITE_CFG, CfgAddr.RUN_MERGE, 0x00]
        assert frames[-1] == [SpiCmd.WRITE_CFG, CfgAddr.RUN_MERGE, 0x15]
        committed = {tx[1] for tx in frames if tx[0] == SpiCmd.COMMIT_RULE}
        assert committed == {(bank << 4) | slot for bank in (0, 1, 2) for slot in range(12)}
    with pytest.raises(ValueError):
        setup_eth_frame_tx(host, bundle, clock_hz=10_000_000)


def test_rp2040_demoboard_spi_transport_and_bringup():
    class _PinVal:
        def __init__(self, initial=0, on_write=None):
            self._v = initial
            self._on_write = on_write

        @property
        def value(self):
            return self._v

        @value.setter
        def value(self, val):
            self._v = val & 0xFF
            if self._on_write is not None:
                self._on_write(self._v)

        def __int__(self):
            return self._v

    class _MockProject:
        def __init__(self):
            self.enabled = False

        def enable(self):
            self.enabled = True

    class _MockShuttle:
        def __init__(self):
            self.tt_um_matchwire = _MockProject()

    class _MockDemoBoard:
        def __init__(self):
            self.shuttle = _MockShuttle()
            self.clock_hz = 0
            self.resets = []
            self.upper_history = []
            self.transactions = []

            self._prev_sclk = 0
            self._prev_cs_n = 1
            self._tx_bits = []
            self._rx_queue = []
            self._resp_bytes = []
            self._bit_pos = 0
            self._cur_miso = 0
            self._miso_reg = 0
            self._miso_hold = False

            self.uo_out = _PinVal(0)
            self.ui_in = _PinVal(0xA8 | 0x02, on_write=self._on_ui_in)

        def clock_project_PWM(self, hz):
            self.clock_hz = hz

        def reset_project(self, asserted):
            self.resets.append(asserted)

        def _on_ui_in(self, val):
            self.upper_history.append(val & 0xF8)
            sclk = val & 1
            cs_n = (val >> 1) & 1
            mosi = (val >> 2) & 1

            if cs_n == 1:
                if self._prev_cs_n == 0 and self._tx_bits:
                    frame = []
                    for i in range(0, len(self._tx_bits), 8):
                        b = 0
                        for bit in self._tx_bits[i : i + 8]:
                            b = (b << 1) | bit
                        frame.append(b)
                    self.transactions.append(frame)
                self._tx_bits = []
                self._bit_pos = 0
                self._cur_miso = 0
                self._miso_reg = 0
                self._miso_hold = False
                self.uo_out.value = 0
            else:
                if self._prev_cs_n == 1:
                    self._tx_bits = []
                    self._bit_pos = 0
                    self._resp_bytes = []
                # MISO the way HostSpiSlave drives it: a response byte is loaded on the rising edge
                # that completes the address / engine byte (and each POP_RX continue byte whose
                # last bit is 1), shows its MSB at once, is held through the next falling edge,
                # and then shifts out on falling edges.
                if sclk == 1 and self._prev_sclk == 0:
                    self._tx_bits.append(mosi)
                    n = len(self._tx_bits)
                    load = None
                    if n % 8 == 0 and n >= 16:
                        cmd = 0
                        for bit in self._tx_bits[0:8]:
                            cmd = (cmd << 1) | bit
                        addr = 0
                        for bit in self._tx_bits[8:16]:
                            addr = (addr << 1) | bit
                        if n == 16 and cmd == SpiCmd.READ_STATUS:
                            if addr == StatusIdx.WHOAMI:
                                load = WHOAMI_MAGIC
                            elif addr == StatusIdx.VERSION:
                                load = 0x14
                            elif addr == StatusIdx.TIMESTAMP_LO:
                                load = 0x10 + len(self.transactions)
                            elif addr == StatusIdx.FIFO_FLAGS:
                                load = 0x11  # rx_valid[0]=1, tx_ready[0]=1
                            else:
                                load = 0x00
                        elif cmd == SpiCmd.POP_RX and (n == 16 or mosi == 1):
                            load = self._rx_queue.pop(0) if self._rx_queue else 0x5A
                    if load is not None:
                        self._miso_reg = load
                        self._miso_hold = True
                elif sclk == 0 and self._prev_sclk == 1:
                    if self._miso_hold:
                        self._miso_hold = False
                    else:
                        self._miso_reg = (self._miso_reg << 1) & 0xFF
                self._cur_miso = (self._miso_reg >> 7) & 1
                self.uo_out.value = self._cur_miso

            self._prev_sclk = sclk
            self._prev_cs_n = cs_n

    tt = _MockDemoBoard()
    host, transport = bringup_check(tt, clock_hz=10_000_000)
    assert tt.shuttle.tt_um_matchwire.enabled is True
    assert tt.clock_hz == 10_000_000
    assert tt.resets == [True, False]
    assert transport.read_irq() == 0

    demo_uart_tx(host, message=b"OK", baud=1_000_000, clock_hz=10_000_000)
    # One byte per tx_ready poll (never overflow the 8-deep E0 TX FIFO)
    assert [SpiCmd.PUSH_TX, 0x00, ord("O")] in tt.transactions
    assert [SpiCmd.PUSH_TX, 0x00, ord("K")] in tt.transactions

    # burst pops: each byte arrives during the next SPI byte, so MISO must be sampled before SCLK rises
    tt._rx_queue = [0x01, 0x00, 0xFE, 0x80]
    assert host.pop_rx_burst(0, 4) == [0x01, 0x00, 0xFE, 0x80]

    tt._rx_queue = [0xDE, 0xAD]
    got = demo_i2c_bidir_read(host, dev_addr_7bit=0x50, reg_addr=0x0A, read_len=2, clock_hz=10_000_000)
    assert got == [0xDE, 0xAD]
    assert [SpiCmd.WRITE_CFG, CfgAddr.OD_MASK, 0x03] in tt.transactions
    assert [SpiCmd.WRITE_CFG, CfgAddr.eng(0, CfgAddr.OFF_MATCH_MODE), 0x08] in tt.transactions
    assert [SpiCmd.WRITE_CFG, CfgAddr.RUN_MERGE, 0x71] in tt.transactions
    assert [SpiCmd.PUSH_TX, 0x00, 0xA0, 0x0A] in tt.transactions
    # the register pointer must be queued before the engine starts (it decides at the address ACK)
    assert tt.transactions.index([SpiCmd.PUSH_TX, 0x00, 0xA0, 0x0A]) < tt.transactions.index(
        [SpiCmd.WRITE_CFG, CfgAddr.RUN_MERGE, 0x71])
    assert len(set(tt.upper_history)) == 1 and tt.upper_history[0] == 0xA8

    # Also test DemoBoardSpiTransport on photonic_coincidence with minimal bundle
    bundle = {
        "schema_version": 1,
        "protocols": {
            "photonic_coincidence": {
                "name": "Photonic Coincidence Strobe",
                "banks_required": 1,
                "bank_capacity": 12,
                "rule_count": 1,
                "verified_strict": True,
                "rules_hex": ["".join(f"{b:02X}" for b in pack_rule(valid=True, next_state=0))],
            },
            "i2c_target_slave": {
                "name": "I2C Target Slave",
                "banks_required": 2,
                "bank_capacity": 24,
                "rule_count": 1,
                "verified_strict": True,
                "rules_hex": ["".join(f"{b:02X}" for b in pack_rule(valid=True, next_state=0))],
            },
            "spi_snoop_trigger": {
                "name": "SPI Snoop",
                "banks_required": 1,
                "bank_capacity": 12,
                "rule_count": 1,
                "verified_strict": True,
                "rules_hex": ["".join(f"{b:02X}" for b in pack_rule(valid=True, next_state=0))],
            },
            "fault_injector": {
                "name": "Fault Injector",
                "banks_required": 1,
                "bank_capacity": 12,
                "rule_count": 1,
                "verified_strict": True,
                "rules_hex": ["".join(f"{b:02X}" for b in pack_rule(valid=True, next_state=0))],
            },
            "eth_10baset_fcs32_tx": {
                "name": "10BASE-T FCS32",
                "banks_required": 2,
                "bank_capacity": 24,
                "rule_count": 1,
                "verified_strict": True,
                "rules_hex": ["".join(f"{b:02X}" for b in pack_rule(valid=True, next_state=0))],
            },
        },
    }
    demo_photonic_coincidence(host, bundle)
    assert [SpiCmd.WRITE_CFG, CfgAddr.UO_OUT_SEL0, 0x00] in tt.transactions
    assert [
        SpiCmd.WRITE_CFG,
        CfgAddr.eng(0, CfgAddr.OFF_T0_LO),
        10, 0, 6, 0, 0x07, 0x00, 0x98, 0x00, 0x00, 0x00,
    ] in tt.transactions

    demo_i2c_target_slave(host, bundle, dev_addr_7bit=0x42)
    assert [SpiCmd.WRITE_CFG, CfgAddr.eng(0, CfgAddr.OFF_MATCH_MODE), 0x03] in tt.transactions

    demo_spi_snoop_fault(
        host, bundle, target_opcode=0xA5, trigger_cycles=3, glitch_cycles=5, snoop_timeout=80, glitch_pin=2, trigger_uo_pin=1
    )
    assert [SpiCmd.WRITE_CFG, CfgAddr.OD_MASK, 0x04] in tt.transactions
    assert [SpiCmd.WRITE_CFG, CfgAddr.UO_OUT_SEL0 + 1, 0x04] in tt.transactions
    assert [
        SpiCmd.WRITE_CFG,
        CfgAddr.eng(0, CfgAddr.OFF_T0_LO),
        80, 0, 0, 0, 0x07, 0xA5, 0x10, 0x80, 0x00, 0x00,
    ] in tt.transactions
    assert [
        SpiCmd.WRITE_CFG,
        CfgAddr.eng(1, CfgAddr.OFF_T0_LO),
        3, 0, 5, 0, 0x07, 0x00, 0xDD, 0x08, 0x00, 0x00,
    ] in tt.transactions
    assert [SpiCmd.WRITE_CFG, CfgAddr.RUN_MERGE, 0x03] in tt.transactions

    # High i2c_hz uses UM10204 fast-plus timing with T0 >= 3 for 2-FF self-readback
    tt.transactions.clear()
    tt._rx_queue = [0x12]
    got_fast = demo_i2c_bidir_read(
        host, dev_addr_7bit=0x50, reg_addr=0x00, read_len=1, clock_hz=10_000_000, i2c_hz=1_000_000
    )
    assert got_fast == [0x12]
    assert [
        SpiCmd.WRITE_CFG,
        CfgAddr.eng(0, CfgAddr.OFF_T0_LO),
        3, 0, 4, 0, 0x17, 0xA1, 0x10, 0x80, 0x00, 0x00,
    ] in tt.transactions

    # 50 MHz / 400 kHz must pick UM10204-compliant T0=32, T1=25 (tLOW=1.32 us >= 1.30 us), not 30
    tt.transactions.clear()
    tt._rx_queue = [0x34]
    assert demo_i2c_bidir_read(
        host, dev_addr_7bit=0x50, reg_addr=0x00, read_len=1, clock_hz=50_000_000, i2c_hz=400_000
    ) == [0x34]
    assert [
        SpiCmd.WRITE_CFG,
        CfgAddr.eng(0, CfgAddr.OFF_T0_LO),
        32, 0, 25, 0, 0x17, 0xA1, 0x10, 0x80, 0x00, 0x00,
    ] in tt.transactions

    demo_eth_fcs32_tx(host, bundle, payload=b"AB")
    assert [SpiCmd.WRITE_CFG, CfgAddr.FLUSH_FIFO, 0x11] in tt.transactions
    assert [SpiCmd.WRITE_CFG, CfgAddr.UIO_OUT_SEL0, 14] in tt.transactions
    assert [SpiCmd.WRITE_CFG, CfgAddr.eng(0, CfgAddr.OFF_MATCH_MODE), 0x00] in tt.transactions
    assert [SpiCmd.WRITE_CFG, CfgAddr.CRC_CTRL, 0x0B] in tt.transactions
    assert all(tx[1] != CfgAddr.CRC_POLY_LO for tx in tt.transactions if tx[0] == SpiCmd.WRITE_CFG)
    assert [SpiCmd.PUSH_TX, 0x00, ord("A"), ord("B")] in tt.transactions
    assert [SpiCmd.WRITE_CFG, CfgAddr.RUN_MERGE, 0x11] in tt.transactions

    # Sequential demo transition: demo_spi_snoop_fault must release uio[0..1] BEFORE clearing OD_MASK
    # and restore E1 OFF_EV_PIN_SEL to (13, 13) so evBus[0] is selected.
    tt.transactions.clear()
    demo_spi_snoop_fault(host, bundle, glitch_pin=2)
    rel_idx = tt.transactions.index([SpiCmd.WRITE_CFG, CfgAddr.UIO_OUT_SEL0, 14])
    od_idx = tt.transactions.index([SpiCmd.WRITE_CFG, CfgAddr.OD_MASK, 0x04])
    assert rel_idx < od_idx
    assert [SpiCmd.WRITE_CFG, CfgAddr.eng(1, CfgAddr.OFF_EV_PIN_SEL), 0xDD] in tt.transactions

    # Upper-bank blanking: loading a 1-rule 2-bank protocol must blank bank 1 (slots 16..27) too
    tt.transactions.clear()
    host.load_verified_protocol(0, bundle, "i2c_target_slave")
    commits = [tx[1] for tx in tt.transactions if tx[0] == SpiCmd.COMMIT_RULE]
    assert (1 << 4) in commits and ((1 << 4) | 11) in commits

    # Validation guards in SDK
    from host.matchwire_sdk import decode_rule_hex
    with pytest.raises(ValueError):
        decode_rule_hex("-1" + "0" * 16)
    with pytest.raises(ValueError):
        host.apply_verified_setup(1, {"setup": {"crc_ctrl": 0x0B}})

    # Invalid read_len outside 4-bit aux_cfg (1..15) must fail fast instead of wrapping/hanging
    with pytest.raises(ValueError):
        demo_i2c_bidir_read(host, 0x50, 0x00, read_len=0)
    with pytest.raises(ValueError):
        demo_i2c_bidir_read(host, 0x50, 0x00, read_len=16)

    # Direct load_program must enforce bank alignment and capacity limits
    bad_prog_20 = [pack_rule(valid=True, next_state=0) for _ in range(20)]
    bad_prog_49 = [pack_rule(valid=True, next_state=0) for _ in range(49)]
    with pytest.raises(ValueError):
        host.load_program(3, bad_prog_20)
    with pytest.raises(ValueError):
        host.load_program(1, bad_prog_20)
    with pytest.raises(ValueError):
        host.load_program(2, [pack_rule(valid=True, next_state=0) for _ in range(30)])
    with pytest.raises(ValueError):
        host.load_program(0, bad_prog_49)

    # v1.4 SDK command serialization (version, W1C IRQ, FIFO flush, UioIn, ev pin sel, EvCnt)
    v14_frames = []

    def v14_xfer(data):
        v14_frames.append(list(data))
        if data[0] == SpiCmd.READ_STATUS:
            if data[1] == StatusIdx.VERSION:
                return [0, 0, 0x14]
            if data[1] == StatusIdx.IRQ_STICKY:
                return [0, 0, 0x03]
            if data[1] == StatusIdx.UIO_IN:
                return [0, 0, 0xA5]
            if data[1] == StatusIdx.EV_CNT_LO:
                return [0, 0, 0x34]
            if data[1] == StatusIdx.EV_CNT_HI:
                return [0, 0, 0x12]
        return [0] * len(data)

    v14 = MatchWireHost(v14_xfer)
    assert v14.version() == 0x14
    assert v14.read_irq_sticky() == 0x03
    assert v14.read_uio_in() == 0xA5
    assert v14.read_ev_count() == 0x1234
    v14.clear_irq(0x05)
    assert v14_frames[-1] == [SpiCmd.WRITE_CFG, CfgAddr.CLEAR_IRQ, 0x05]
    v14.flush_fifo(tx_mask=0x03, rx_mask=0x04)
    assert v14_frames[-1] == [SpiCmd.WRITE_CFG, CfgAddr.FLUSH_FIFO, 0x43]
    v14.set_ev_pin_sel(2, ev0_pin=5, ev1_pin=9)
    assert v14_frames[-1] == [SpiCmd.WRITE_CFG, CfgAddr.eng(2, CfgAddr.OFF_EV_PIN_SEL), 0x95]
    v14.configure_ev_counter(ev_ch=3, enable=True, clear=True)
    assert v14_frames[-1] == [SpiCmd.WRITE_CFG, CfgAddr.EV_CNT_CTRL, 0x8B]


def test_machine_spi_transport_and_bringup_error_paths():
    class _CsPin:
        def __init__(self):
            self.history = []

        def value(self, v):
            self.history.append(v)

    class _MockSpi:
        def __init__(self, fail=False):
            self.fail = fail
            self.seen_tx = []

        def write_readinto(self, tx, rx):
            self.seen_tx.append(list(tx))
            if self.fail:
                raise OSError("SPI bus fault")
            for i in range(len(rx)):
                rx[i] = (tx[i] ^ 0xFF) & 0xFF

    cs = _CsPin()
    spi_ok = _MockSpi(fail=False)
    tr = MachineSpiTransport(spi_ok, cs)
    assert tr([0x04, 0x04, 0x00]) == [0xFB, 0xFB, 0xFF]
    assert spi_ok.seen_tx == [[0x04, 0x04, 0x00]]
    assert cs.history == [1, 0, 1]

    spi_bad = _MockSpi(fail=True)
    tr_bad = MachineSpiTransport(spi_bad, cs)
    with pytest.raises(OSError):
        tr_bad([0x01])
    assert cs.history[-2:] == [0, 1]

    # Polling retry & timeout paths for demo_uart_tx and demo_i2c_bidir_read
    fifo_seq = iter([0x00, 0x00, 0x01, 0x00, 0x01])
    pushed = []

    def uart_xfer(data):
        if data[0] == SpiCmd.READ_STATUS and data[1] == StatusIdx.FIFO_FLAGS:
            return [0, 0, next(fifo_seq, 0x00)]
        if data[0] == SpiCmd.PUSH_TX:
            pushed.append(list(data))
        return [0] * len(data)

    demo_uart_tx(MatchWireHost(uart_xfer), message=b"AB", baud=1_000_000, clock_hz=10_000_000, max_polls=5)
    assert pushed == [[SpiCmd.PUSH_TX, 0x00, ord("A")], [SpiCmd.PUSH_TX, 0x00, ord("B")]]

    with pytest.raises(RuntimeError):
        demo_uart_tx(
            MatchWireHost(lambda data: [0] * len(data)),
            message=b"X",
            baud=1_000_000,
            clock_hz=10_000_000,
            max_polls=3,
        )

    rx_seq = iter([0x00, 0x10, 0x00, 0x10])
    pop_vals = iter([0xAA, 0x55])

    def i2c_xfer(data):
        if data[0] == SpiCmd.READ_STATUS and data[1] == StatusIdx.FIFO_FLAGS:
            return [0, 0, next(rx_seq, 0x00)]
        if data[0] == SpiCmd.POP_RX:
            return [0, 0, next(pop_vals)]
        return [0] * len(data)

    assert demo_i2c_bidir_read(MatchWireHost(i2c_xfer), 0x50, 0x10, read_len=2, max_polls=5) == [0xAA, 0x55]
    with pytest.raises(RuntimeError):
        demo_i2c_bidir_read(
            MatchWireHost(lambda data: [0] * len(data)), 0x50, 0x10, read_len=1, max_polls=3
        )

    # bringup_check error paths: wrong WHOAMI, wrong VERSION, STICKY_ERR != 0, RUN_WDOG != 0, stalled timestamp
    class _StubBoard:
        def __init__(self, whoami=WHOAMI_MAGIC, version=0x14, sticky=0, wdog=0, stall_ts=False):
            self._whoami = whoami
            self._version = version
            self._sticky = sticky
            self._wdog = wdog
            self._stall_ts = stall_ts
            self._ts_calls = 0

            class _Pin:
                def __init__(self, v=0):
                    self.value = v

            self.ui_in = _Pin(0x02)
            self.uo_out = _Pin(0x00)
            self._tx_bits = []
            self._resp = []
            self._bit_pos = 0
            self._prev_sclk = 0
            self._prev_cs = 1

        def _drive(self):
            v = self.ui_in.value
            sclk, cs_n, mosi = v & 1, (v >> 1) & 1, (v >> 2) & 1
            if cs_n:
                self._tx_bits = []
                self._bit_pos = 0
                self.uo_out.value = 0
            else:
                if self._prev_cs == 1:
                    self._tx_bits = []
                    self._bit_pos = 0
                    self._resp = []
                if sclk == 1 and self._prev_sclk == 0:
                    self._tx_bits.append(mosi)
                    if len(self._tx_bits) == 16:
                        cmd = int("".join(str(b) for b in self._tx_bits[:8]), 2)
                        addr = int("".join(str(b) for b in self._tx_bits[8:16]), 2)
                        resp = 0
                        if cmd == SpiCmd.READ_STATUS:
                            if addr == StatusIdx.WHOAMI:
                                resp = self._whoami
                            elif addr == StatusIdx.VERSION:
                                resp = self._version
                            elif addr == StatusIdx.STICKY_ERR:
                                resp = self._sticky
                            elif addr == StatusIdx.RUN_WDOG:
                                resp = self._wdog
                            elif addr == StatusIdx.TIMESTAMP_LO:
                                self._ts_calls += 1
                                resp = 0x10 if self._stall_ts else (0x10 + self._ts_calls)
                        self._resp = [0, 0, resp]
                if sclk == 0 and self._prev_sclk == 1:
                    self._bit_pos += 1
                bi, bti = self._bit_pos // 8, 7 - (self._bit_pos % 8)
                self.uo_out.value = ((self._resp[bi] >> bti) & 1) if bi < len(self._resp) else 0
            self._prev_sclk = sclk
            self._prev_cs = cs_n

    def _run_bringup_with(board):
        orig_ui = board.ui_in

        class _HookPin:
            @property
            def value(self):
                return orig_ui.value

            @value.setter
            def value(self, x):
                orig_ui.value = x
                board._drive()

        board.ui_in = _HookPin()
        return bringup_check(board, clock_hz=10_000_000)

    with pytest.raises(RuntimeError):
        _run_bringup_with(_StubBoard(whoami=0x00))
    with pytest.raises(RuntimeError):
        _run_bringup_with(_StubBoard(version=0x00))
    with pytest.raises(RuntimeError):
        _run_bringup_with(_StubBoard(sticky=0x01))
    with pytest.raises(RuntimeError):
        _run_bringup_with(_StubBoard(wdog=0x10))
    with pytest.raises(RuntimeError):
        _run_bringup_with(_StubBoard(stall_ts=True))


def test_timing_helpers_match_measured_formulas():
    from host import matchwire_timing as mt

    u = mt.uart(50e6, 115200)
    assert (u["T0"], u["T1"]) == (433, 216) and abs(u["error_ppm"]) < 100
    assert mt.uart(50e6, 3_125_000)["T0"] == 15
    with pytest.raises(ValueError):
        mt.uart(50e6, 20e6)

    s = mt.spi_master(50e6, 6e6)
    assert s["T0"] == 4 and s["sclk_hz"] == 5e6 and s["miso_ok"]
    assert mt.spi_master(50e6, 25e6, full_duplex=False)["T0"] == 0
    assert mt.spi_master(50e6, 25e6)["T0"] == 3        # MISO needs a 4-cycle half period

    f = mt.i2c_master(50e6, "fast")
    assert (f["T0"], f["T1"]) == (32, 25) and abs(f["scl_hz"] - 400e3) < 1
    assert f["tlow_s"] >= 1.3e-6 and f["thigh_stretched_s"] >= 0.6e-6
    sm = mt.i2c_master(50e6, "standard")
    assert sm["thigh_stretched_s"] >= 4.0e-6 and sm["scl_hz"] < 100e3
    assert abs(mt.i2c_master(50e6, "standard", stretching=False)["scl_hz"] - 100e3) < 1

    w = mt.ws2812b(50e6)
    assert (w["T0"], w["T1"]) == (39, 19) and w["ok"]
    assert mt.ws2812b(1e6)["T1"] >= 0 and not mt.ws2812b(1e6)["ok"]
    assert not mt.ws2812b(3e6)["ok"]  # T0L = 0.667 us < 0.70 us

    # Exact integer ns math avoids IEEE 754 rejection of optimal T0 at 20 MHz / 40 MHz
    assert mt.i2c_master(20e6, "fast")["T0"] == 12
    assert mt.i2c_master(40e6, "fast")["T0"] == 25

    # Custom max_scl_hz cap (used by _pick_i2c_timers)
    assert mt.i2c_master(50e6, "fast", max_scl_hz=200e3)["scl_hz"] <= 200e3 + 1e-6
    assert mt.i2c_master(50e6, "standard", max_scl_hz=50e3)["scl_hz"] <= 50e3 + 1e-6
    import host.tt_rp2040_bringup as br
    t0_200, t1_200 = br._pick_i2c_timers(50_000_000, 200_000)
    assert 50_000_000 / (3 * (t0_200 + 1) + (t1_200 + 1)) <= 200_000 + 1e-6
    t0_50, t1_50 = br._pick_i2c_timers(50_000_000, 50_000)
    assert 50_000_000 / (3 * (t0_50 + 1) + (t1_50 + 1)) <= 50_000 + 1e-6
    orig = br._i2c_master_timing
    try:
        br._i2c_master_timing = None
        assert br._pick_i2c_timers(50_000_000, 200_000) == (t0_200, t1_200)
        assert br._pick_i2c_timers(50_000_000, 50_000) == (t0_50, t1_50)
    finally:
        br._i2c_master_timing = orig

    # 16-bit timer overflow and non-positive input guards
    for fn in (
        lambda: mt.uart(50e6, 300),
        lambda: mt.spi_master(50e6, 100),
        lambda: mt.spi_master(50e6, -1e6),
        lambda: mt.i2c_master(0, "fast"),
        lambda: mt.i2c_master(30e9, "standard"),  # T0 > 65535
        lambda: mt.ws2812b(0),
    ):
        with pytest.raises(ValueError):
            fn()
