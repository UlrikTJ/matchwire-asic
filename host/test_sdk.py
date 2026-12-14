# SPDX-FileCopyrightText: © 2026 Ulrik
# SPDX-License-Identifier: Apache-2.0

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
    i2c_master_bidir_1x48_rules,
    pack_key,
    pack_rule,
    spi_mode0_rules,
    uart_tx_rules,
)


def test_pack_rule_matches_scala_dsl():
    # Rule(Key(state=3, inA=1), Act(nextState=7, outA=Drive1)):
    # kv = 3 | (1 << 5) = 0x23, km = 0x1F | (1 << 5) = 0x3F
    # act = 7 | (2 << 5) = 0x47
    # packed = 0x23 | (0x3F << 20) | (1 << 40) | (0x47 << 41) = 0x00_0000_8F00_03F0_0023? Wait: let's check exact shift!
    kv, km = pack_key(state=3, in_a=1)
    assert kv == 0x23
    assert km == 0x3F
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
    assert len(spi0) == 6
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
            return [0, 0, 0x5A]
        return [0] * len(data)

    host = MatchWireHost(fake_xfer)
    assert host.whoami() == WHOAMI_MAGIC
    assert host.read_timestamp() == 0x12FE

    host.write_cfg(CfgAddr.eng(2, CfgAddr.OFF_T0_LO), 15, 0)
    assert frames[-1] == [SpiCmd.WRITE_CFG, 0x60, 15, 0]

    host.set_run_merge(run_mask=0x05, merge_01=True)
    assert frames[-1] == [SpiCmd.WRITE_CFG, CfgAddr.RUN_MERGE, 0x15]

    host.push_tx(1, [0xAA, 0x55])
    assert frames[-1] == [SpiCmd.PUSH_TX, 0x01, 0xAA, 0x55]

    assert host.pop_rx(3) == 0x5A
    assert frames[-1] == [SpiCmd.POP_RX, 0x03, 0x00]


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
    assert len(rules) == 42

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
