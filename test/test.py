# SPDX-FileCopyrightText: © 2026 Ulrik
# SPDX-License-Identifier: Apache-2.0

import os
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, Timer, with_timeout
from cocotbext.i2c import I2cMaster, I2cMemory
from cocotbext.spi import SpiBus, SpiConfig, SpiMaster
from cocotbext.uart import UartSink, UartSource

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from host.matchwire_sdk import (
    extract_protocol_rules,
    load_bitstream_bundle,
)


def load_verified_rules(protocol_id):
    bundle_path = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "host", "verified_bitstreams.json")
    )
    bundle = load_bitstream_bundle(bundle_path)
    rules, _ = extract_protocol_rules(bundle, protocol_id)
    return rules

# Host SPI opcodes
CMD_WRITE_STAGING = 0x01
CMD_COMMIT_RULE   = 0x02
CMD_WRITE_CFG     = 0x03
CMD_READ_STATUS   = 0x04
CMD_PUSH_TX       = 0x05
CMD_POP_RX        = 0x06

# Config addresses
CFG_RUN_MERGE     = 0x00
CFG_OD_MASK       = 0x01
CFG_CLEAR_STICKY  = 0x06
CFG_UIO_OUT_SEL0  = 0x10
CFG_UO_OUT_SEL0   = 0x18
CFG_ENG0_T0_LO    = 0x40
CFG_ENG0_T1_LO    = 0x42
CFG_ENG0_CNT_AUX  = 0x44
CFG_ENG0_CONST_CFG= 0x45
CFG_ENG0_IN_MUX   = 0x46
CFG_ENG0_CTRL_EV   = 0x47
CFG_ENG0_WDOG_LO   = 0x48
CFG_ENG0_MATCH_MODE = 0x4A

# Status indices
STAT_RUN_WDOG   = 0x00
STAT_FIFO_FLAGS = 0x01
STAT_STICKY_ERR = 0x02
STAT_ENG0_STATE = 0x03
STAT_WHOAMI     = 0x04
STAT_ENG1_STATE = 0x05
STAT_ENG2_STATE = 0x06
STAT_ENG3_STATE = 0x07
STAT_TS_LO      = 0x08
STAT_TS_HI      = 0x09


def pack_rule(key_val=0, key_mask=0, valid=True,
              next_state=0, out_a=0, out_b=0, out_c=0,
              timer=0, cnt=0, sr=0, fifo=0, aux=0, crc=0, ev_out=0):
    act = (
        (next_state & 0x1F)
        | ((out_a & 0x7) << 5)
        | ((out_b & 0x7) << 8)
        | ((out_c & 0x3) << 11)
        | ((timer & 0x3) << 13)
        | ((cnt & 0x3) << 15)
        | ((sr & 0x7) << 17)
        | ((fifo & 0x3) << 20)
        | ((aux & 0x3) << 22)
        | ((crc & 0x3) << 24)
        | ((ev_out & 0x3) << 26)
    )
    packed = (key_val & 0xFFFFF) | ((key_mask & 0xFFFFF) << 20) | ((1 if valid else 0) << 40) | (act << 41)
    return [(packed >> (b * 8)) & 0xFF for b in range(8, -1, -1)]


def make_key(state=None, in_a=None, in_a_fall=None, timer_zero=None, cnt_zero=None, tx_valid=None):
    v = 0
    m = 0
    fields = [
        (0, 5, state),
        (5, 1, in_a),
        (7, 1, in_a_fall),
        (11, 1, timer_zero),
        (12, 1, cnt_zero),
        (13, 1, tx_valid),
    ]
    for shift, width, val in fields:
        if val is not None:
            mask = (1 << width) - 1
            v |= (val & mask) << shift
            m |= mask << shift
    return v, m


async def spi_xfer(spi, data):
    data = list(data)
    if len(data) > 1:
        spi.write_nowait(data[:-1], burst=True)
        await spi.write(data[-1:], burst=False)
    else:
        await spi.write(data, burst=False)
    return await spi.read()


async def write_cfg(spi, addr, *vals):
    await spi_xfer(spi, [CMD_WRITE_CFG, addr] + list(vals))


async def read_status(spi, idx):
    rx = await spi_xfer(spi, [CMD_READ_STATUS, idx, 0x00])
    return rx[-1]


async def read_timestamp(spi, max_retries=4):
    """Tear-free hi -> lo -> hi 16-bit host SPI timestamp read across rollover."""
    hi = await read_status(spi, STAT_TS_HI)
    lo = 0
    for _ in range(max_retries):
        lo = await read_status(spi, STAT_TS_LO)
        hi2 = await read_status(spi, STAT_TS_HI)
        if hi2 == hi:
            break
        hi = hi2
    return (hi << 8) | lo


async def commit_rule(spi, rule_idx, rule_bytes):
    await spi_xfer(spi, [CMD_WRITE_STAGING] + rule_bytes)
    await spi_xfer(spi, [CMD_COMMIT_RULE, rule_idx])


async def load_program(spi, rules, rules_per_bank=12, bank=0):
    for i, r in enumerate(rules):
        rule_idx = ((bank + (i // rules_per_bank)) << 4) | (i % rules_per_bank)
        await commit_rule(spi, rule_idx, r)
    blank = pack_rule(valid=False)
    num_banks = (max(1, len(rules)) + rules_per_bank - 1) // rules_per_bank
    for i in range(len(rules), num_banks * rules_per_bank):
        rule_idx = ((bank + (i // rules_per_bank)) << 4) | (i % rules_per_bank)
        await commit_rule(spi, rule_idx, blank)


async def setup_dut(dut):
    clock = Clock(dut.clk, 20, unit="ns")  # 50 MHz
    cocotb.start_soon(clock.start())

    dut.ena.value = 1
    dut.uart_rx_pin.value = 1
    dut.proto_in_hi.value = 0
    dut.uio_in.value = 0
    dut.i2c_bus_en.value = 0
    dut.i2c_sda_slave_o.value = 1
    dut.i2c_scl_slave_o.value = 1
    dut.rst_n.value = 0

    spi_bus = SpiBus.from_prefix(dut, "host", cs_name="cs_n")
    spi_cfg = SpiConfig(
        word_width=8,
        sclk_freq=5e6,
        cpol=False,
        cpha=False,
        msb_first=True,
        cs_active_low=True,
        frame_spacing_ns=100,
    )
    spi = SpiMaster(spi_bus, spi_cfg)

    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 5)
    return spi


@cocotb.test()
async def test_host_spi_and_safety(dut):
    spi = await setup_dut(dut)

    # Reset safety: no bidirectional pins driven
    assert int(dut.uio_oe.value) == 0

    # Verify Host SPI WHOAMI
    whoami = await read_status(spi, STAT_WHOAMI)
    assert whoami == 0xA5, f"Expected 0xA5, got {hex(whoami)}"

    # Enable open-drain on uio[0], route E0.outA -> uio[0], arm watchdog=20
    # Rule 0: state=0 -> state=1 driving 0 (uio_oe[0]=1, uio_out[0]=0)
    # Rule 1: state=1 -> state=2 driving 1 (masked to Hi-Z: uio_oe[0]=0, uio_out[0]=0)
    await write_cfg(spi, CFG_OD_MASK, 0x01)
    await write_cfg(spi, CFG_UIO_OUT_SEL0, 0x00)
    await commit_rule(spi, 0, pack_rule(*make_key(state=0), True, next_state=1, out_a=1))  # Drive0
    await commit_rule(spi, 1, pack_rule(*make_key(state=1), True, next_state=2, out_a=2))  # Drive1 (masked!)
    await write_cfg(spi, CFG_ENG0_WDOG_LO, 20, 0)
    await write_cfg(spi, CFG_RUN_MERGE, 0x01)

    # Verify write lock rejects rule commit while running
    await commit_rule(spi, 2, pack_rule(0, 0, True, next_state=0))
    sticky = await read_status(spi, STAT_STICKY_ERR)
    assert (sticky & 0x80) == 0x80, f"Expected write_locked_err bit, got {hex(sticky)}"

    # Open-drain invariant: uio_oe[0] and uio_out[0] must never both be 1
    assert ((int(dut.uio_oe.value) & int(dut.uio_out.value)) & 0x01) == 0

    # Wait for watchdog fault -> forces safe idle + raises host_irq
    await ClockCycles(dut.clk, 30)
    run_wdog = await read_status(spi, STAT_RUN_WDOG)
    assert (run_wdog & 0x10) == 0x10, f"Expected wdog_fault, got {hex(run_wdog)}"
    assert int(dut.host_irq.value) == 1


@cocotb.test()
async def test_uart_tx_with_cocotbext(dut):
    spi = await setup_dut(dut)

    # 3.125 Mbaud @ 50 MHz -> 16 cycles/bit (T0 = 15)
    baud = 3_125_000
    uart_sink = UartSink(dut.uart_tx_pin, baud=baud, bits=8, stop_bits=1)

    # Configure UART TX on uo_out[2] (uart_tx_pin)
    await write_cfg(spi, CFG_UO_OUT_SEL0, 0x00)
    await write_cfg(spi, CFG_ENG0_T0_LO, 15, 0)
    await write_cfg(spi, CFG_ENG0_CNT_AUX, 0x07)  # N_cfg = 7
    await write_cfg(spi, CFG_ENG0_CTRL_EV, 0x00)  # LSB-first

    await load_program(spi, load_verified_rules("uart_tx"))

    # Enable engine FIRST so uart_tx_idle_high drives uo_out[2] high before pushing TX bytes,
    # ensuring UartSink observes a clean 1 -> 0 falling edge on byte 0's start bit.
    await write_cfg(spi, CFG_RUN_MERGE, 0x01)
    await ClockCycles(dut.clk, 10)
    assert int(dut.uart_tx_pin.value) == 1

    payload = b"MW7!"
    await spi_xfer(spi, [CMD_PUSH_TX, 0x00] + list(payload))

    rx = bytearray()
    while len(rx) < len(payload):
        rx.extend(await with_timeout(uart_sink.read(), 200, "us"))
    assert bytes(rx) == payload, f"Expected {payload!r}, got {bytes(rx)!r}"


@cocotb.test()
async def test_uart_rx_with_baud_drift(dut):
    spi = await setup_dut(dut)

    # Nominal 3.125 Mbaud (T0=15, T1=7); drive with +2.5% baud drift from independent UartSource
    uart_source = UartSource(dut.uart_rx_pin, baud=3_203_125, bits=8, stop_bits=1)

    await write_cfg(spi, CFG_ENG0_T0_LO, 15, 0)
    await write_cfg(spi, CFG_ENG0_T1_LO, 7, 0)
    await write_cfg(spi, CFG_ENG0_CNT_AUX, 0x07)  # N_cfg = 7
    await write_cfg(spi, CFG_ENG0_IN_MUX, 0x08)   # inA = ui_in[3] (uart_rx_pin)
    await write_cfg(spi, CFG_ENG0_CTRL_EV, 0x00)  # LSB-first

    await load_program(spi, load_verified_rules("uart_rx"))
    await write_cfg(spi, CFG_RUN_MERGE, 0x01)
    await ClockCycles(dut.clk, 5)

    msg = b"Hi!"
    await uart_source.write(msg)
    await uart_source.wait()
    await ClockCycles(dut.clk, 60)

    received = bytearray()
    for _ in range(len(msg)):
        flags = await read_status(spi, STAT_FIFO_FLAGS)
        assert (flags & 0x10) == 0x10, f"Expected rx_valid=1, got {hex(flags)}"
        rx = await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00])
        received.append(rx[-1])

    assert bytes(received) == msg, f"Expected {msg!r}, got {bytes(received)!r}"


@cocotb.test()
async def test_multi_engine_and_ganging(dut):
    spi = await setup_dut(dut)

    # 1. Verify 16-bit free-running timestamp advances cleanly across rollover
    t0 = await read_timestamp(spi)
    await ClockCycles(dut.clk, 300)
    t1 = await read_timestamp(spi)
    assert ((t1 - t0) & 0xFFFF) >= 300, f"Timestamp delta too small: t0={t0}, t1={t1}"

    # 2. Test 2x24 Bank 0+1 ganging (rule in Bank 1 index 16 drives E0!) + concurrent E2
    blank = pack_rule(valid=False)
    for i in range(12):
        await commit_rule(spi, i, blank)
    await commit_rule(spi, 16, pack_rule(*make_key(state=0), True, next_state=2, out_a=2))
    await commit_rule(spi, 17, pack_rule(*make_key(state=2), True, next_state=2, out_a=2))
    await commit_rule(spi, 32, pack_rule(*make_key(state=0), True, next_state=3, out_a=2))
    await commit_rule(spi, 33, pack_rule(*make_key(state=3), True, next_state=3, out_a=2))

    # uo_out[2] (uart_tx_pin) = E0.outA (0x00), uo_out[3] = E2.outA (0x06)
    await write_cfg(spi, CFG_UO_OUT_SEL0, 0x00, 0x06)
    await write_cfg(spi, CFG_RUN_MERGE, 0x15)  # merge01=1, run_en[0]=1, run_en[2]=1
    await ClockCycles(dut.clk, 5)

    assert await read_status(spi, STAT_ENG0_STATE) == 2
    assert await read_status(spi, STAT_ENG1_STATE) == 0  # E1 frozen under merge01
    assert await read_status(spi, STAT_ENG2_STATE) == 3
    assert int(dut.uart_tx_pin.value) == 1
    assert ((int(dut.uo_out.value) >> 3) & 1) == 1


@cocotb.test()
async def test_i2c_bidir_with_cocotbext_memory(dut):
    class StretchingI2cMemory(I2cMemory):
        def __init__(self, *args, **kwargs):
            self.write_stretches = 0
            self.read_stretches = 0
            super().__init__(*args, **kwargs)

        async def handle_write(self, data):
            self.write_stretches += 1
            await Timer(400, unit="ns")
            await super().handle_write(data)

        async def handle_read(self):
            self.read_stretches += 1
            await Timer(400, unit="ns")
            return await super().handle_read()

    spi = await setup_dut(dut)

    # Configure E0 in 1x48 mode (all 4 banks) with true open-drain on SDA=uio[0], SCL=uio[1]
    await write_cfg(spi, CFG_OD_MASK, 0x03)
    await write_cfg(spi, CFG_UIO_OUT_SEL0, 0x00, 0x01)
    await write_cfg(spi, CFG_ENG0_T0_LO, 4, 0)
    await write_cfg(spi, CFG_ENG0_T1_LO, 4, 0)      # >= 4 cycles for 2-FF self-readback
    await write_cfg(spi, CFG_ENG0_CNT_AUX, 0x07)    # auxCfg=0 (write-only), N_cfg=7
    await write_cfg(spi, CFG_ENG0_CONST_CFG, 0xA1)  # Slave 0x50 | R=1 for repeated START
    await write_cfg(spi, CFG_ENG0_IN_MUX, 0x10)     # inA=uio[0], inB=uio[1]
    await write_cfg(spi, CFG_ENG0_CTRL_EV, 0x80)    # msb_first=1

    rules = load_verified_rules("i2c_master_bidir_1x48")
    assert len(rules) == 42
    await load_program(spi, rules, rules_per_bank=12)

    await write_cfg(spi, CFG_RUN_MERGE, 0x71)       # mergeAll=1, merge23=1, merge01=1, run_en[0]=1
    await ClockCycles(dut.clk, 5)
    assert (int(dut.uio_oe.value) & 0x03) == 0

    dut.i2c_bus_en.value = 1
    await ClockCycles(dut.clk, 2)

    i2c_mem = StretchingI2cMemory(
        sda=dut.i2c_sda_bus,
        sda_o=dut.i2c_sda_slave_o,
        scl=dut.i2c_scl_bus,
        scl_o=dut.i2c_scl_slave_o,
        addr=0x50,
        size=256,
    )

    async def monitor_open_drain():
        while True:
            await ClockCycles(dut.clk, 1)
            assert (int(dut.uio_oe.value) & int(dut.uio_out.value) & 0x03) == 0

    od_guard = cocotb.start_soon(monitor_open_drain())

    try:
        # Phase 1: Multi-byte Write [0xA0 (addr+W), 0x10 (ptr), 0x5A, 0xC3]
        await spi_xfer(spi, [CMD_PUSH_TX, 0x00, 0xA0, 0x10, 0x5A, 0xC3])

        for _ in range(80):
            st = await read_status(spi, STAT_ENG0_STATE)
            if st == 0 and i2c_mem.read_mem(0x10, 2) == b"\x5a\xc3":
                break
            await ClockCycles(dut.clk, 100)
        assert i2c_mem.read_mem(0x10, 2) == b"\x5a\xc3"
        assert i2c_mem.write_stretches >= 3

        # Phase 2: Repeated-START Read of 2 bytes starting at ptr 0x10
        await write_cfg(spi, CFG_RUN_MERGE, 0x70)
        await write_cfg(spi, CFG_ENG0_CNT_AUX, 0x27)  # auxCfg=2 bytes to read
        await spi_xfer(spi, [CMD_PUSH_TX, 0x00, 0xA0, 0x10])
        await write_cfg(spi, CFG_RUN_MERGE, 0x71)

        rx_ready = False
        st = -1
        flags = 0
        for _ in range(100):
            st = await read_status(spi, STAT_ENG0_STATE)
            flags = await read_status(spi, STAT_FIFO_FLAGS)
            if st == 0 and (flags & 0x10) == 0x10:
                rx_ready = True
                break
            await ClockCycles(dut.clk, 100)
        sticky = await read_status(spi, STAT_STICKY_ERR)
        assert rx_ready, (
            f"I2C read timed out: st={st}, flags={hex(flags)}, sticky={hex(sticky)}, "
            f"write_stretches={i2c_mem.write_stretches}, read_stretches={i2c_mem.read_stretches}"
        )

        b0 = (await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00]))[-1]
        b1 = (await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00]))[-1]
        assert [b0, b1] == [0x5A, 0xC3], f"Expected [0x5A, 0xC3], got {[hex(b0), hex(b1)]}"
        assert i2c_mem.read_stretches >= 2
    finally:
        od_guard.cancel()
        dut.i2c_bus_en.value = 0


@cocotb.test()
async def test_spi_master_mode0_and_mode3(dut):
    spi = await setup_dut(dut)

    # Route E0.outA -> uo_out[2] (MOSI), E0.outB -> uo_out[3] (SCLK), E0.outC -> uo_out[4] (CS_N)
    await write_cfg(spi, CFG_UO_OUT_SEL0, 0x00, 0x01, 0x02)
    await write_cfg(spi, CFG_ENG0_T0_LO, 7, 0)     # 8-cycle half period (3.125 MHz @ 50 MHz)
    await write_cfg(spi, CFG_ENG0_CNT_AUX, 0x07)   # N_cfg = 7 (8 bits/byte)
    await write_cfg(spi, CFG_ENG0_IN_MUX, 0x00)    # inA = uio_in[0] (MISO)
    await write_cfg(spi, CFG_ENG0_CTRL_EV, 0x80)   # msb_first = 1

    async def run_spi_slave(responses, mode3=False):
        captured = []
        dut.uio_in.value = 0
        for resp in responses:
            rx_byte = 0
            bit_cnt = 0
            tx_idx = 7
            prev_csn = 1
            prev_sclk = 1 if mode3 else 0
            in_frame = False

            for _ in range(1500):
                await ClockCycles(dut.clk, 1)
                uo = int(dut.uo_out.value)
                mosi = (uo >> 2) & 1
                sclk = (uo >> 3) & 1
                csn = (uo >> 4) & 1

                if prev_csn == 1 and csn == 0:
                    in_frame = True
                    if not mode3:
                        dut.uio_in.value = (resp >> tx_idx) & 1
                elif in_frame and csn == 0:
                    if not mode3:
                        if prev_sclk == 0 and sclk == 1:
                            rx_byte = ((rx_byte << 1) | mosi) & 0xFF
                            bit_cnt += 1
                        elif prev_sclk == 1 and sclk == 0 and tx_idx > 0:
                            tx_idx -= 1
                            dut.uio_in.value = (resp >> tx_idx) & 1
                    else:
                        if prev_sclk == 1 and sclk == 0:
                            dut.uio_in.value = (resp >> tx_idx) & 1
                        elif prev_sclk == 0 and sclk == 1:
                            rx_byte = ((rx_byte << 1) | mosi) & 0xFF
                            bit_cnt += 1
                            if tx_idx > 0:
                                tx_idx -= 1
                elif in_frame and csn == 1:
                    captured.append(rx_byte)
                    dut.uio_in.value = 0
                    break

                prev_csn = csn
                prev_sclk = sclk
            else:
                raise AssertionError(f"Timed out waiting for SPI frame (mode3={mode3})")
            assert bit_cnt == 8, f"Expected 8 SPI clock edges, saw {bit_cnt}"
        return captured

    # Phase 1: SPI Mode 0 (CPOL=0, CPHA=0) from verified bitstream bundle
    await load_program(spi, load_verified_rules("spi_master_mode0"), rules_per_bank=12)
    await write_cfg(spi, CFG_RUN_MERGE, 0x01)
    await ClockCycles(dut.clk, 5)
    uo_idle0 = int(dut.uo_out.value)
    assert ((uo_idle0 >> 3) & 1) == 0 and ((uo_idle0 >> 4) & 1) == 1

    slave_task = cocotb.start_soon(run_spi_slave([0x5A, 0xC3], mode3=False))
    await spi_xfer(spi, [CMD_PUSH_TX, 0x00, 0xA5, 0x3C])
    slave_got = await with_timeout(slave_task, 200, "us")
    assert slave_got == [0xA5, 0x3C], f"Mode 0 slave got {slave_got}"

    flags = await read_status(spi, STAT_FIFO_FLAGS)
    assert (flags & 0x10) == 0x10, f"Expected RX valid after Mode 0, flags={hex(flags)}"
    m0 = (await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00]))[-1]
    m1 = (await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00]))[-1]
    assert [m0, m1] == [0x5A, 0xC3], f"Mode 0 master got {[hex(m0), hex(m1)]}"

    # Phase 2: SPI Mode 3 (CPOL=1, CPHA=1) from verified bitstream bundle
    await write_cfg(spi, CFG_RUN_MERGE, 0x00)
    await load_program(spi, load_verified_rules("spi_master_mode3"), rules_per_bank=12)
    await write_cfg(spi, CFG_RUN_MERGE, 0x01)
    await ClockCycles(dut.clk, 5)
    uo_idle3 = int(dut.uo_out.value)
    assert ((uo_idle3 >> 3) & 1) == 1 and ((uo_idle3 >> 4) & 1) == 1

    slave_task3 = cocotb.start_soon(run_spi_slave([0x69], mode3=True))
    await spi_xfer(spi, [CMD_PUSH_TX, 0x00, 0x96])
    slave_got3 = await with_timeout(slave_task3, 200, "us")
    assert slave_got3 == [0x96], f"Mode 3 slave got {slave_got3}"

    m3 = (await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00]))[-1]
    assert m3 == 0x69, f"Mode 3 master got {hex(m3)}"
    assert await read_status(spi, STAT_STICKY_ERR) == 0


@cocotb.test()
async def test_photonic_coincidence_and_timestamp(dut):
    spi = await setup_dut(dut)

    await load_program(spi, load_verified_rules("photonic_timestamp"), rules_per_bank=12)
    await write_cfg(spi, CFG_UO_OUT_SEL0, 0x00)     # uo_out[2] (uart_tx_pin) <- E0.outA strobe
    await write_cfg(spi, CFG_ENG0_T0_LO, 20, 0)     # 20-cycle (400 ns) coincidence window
    await write_cfg(spi, CFG_ENG0_T1_LO, 6, 0)      # 6-cycle (120 ns) trigger strobe
    await write_cfg(spi, CFG_ENG0_IN_MUX, 0xA9)     # inA = ui_in[4] (proto_in_hi[0]), inB = ui_in[5] (proto_in_hi[1])
    await write_cfg(spi, CFG_ENG0_CTRL_EV, 0x40)    # tsCaptureMode = 1
    await write_cfg(spi, CFG_RUN_MERGE, 0x01)
    await ClockCycles(dut.clk, 5)
    assert int(dut.uart_tx_pin.value) == 0

    # Case 1: True coincidence (delta_T = 8 cycles = 160 ns < 400 ns window)
    dut.proto_in_hi.value = 0x01
    await ClockCycles(dut.clk, 1)
    dut.proto_in_hi.value = 0x00
    await ClockCycles(dut.clk, 7)

    dut.proto_in_hi.value = 0x02
    await ClockCycles(dut.clk, 1)
    dut.proto_in_hi.value = 0x00

    strobe_trace = []
    for _ in range(20):
        await ClockCycles(dut.clk, 1)
        strobe_trace.append(int(dut.uart_tx_pin.value))

    assert 1 in strobe_trace[:5], f"Expected low-latency coincidence strobe within 5 cycles, trace={strobe_trace}"
    first_hi = strobe_trace.index(1)
    assert sum(strobe_trace[first_hi:]) >= 5, f"Expected strobe pulse >= 5 cycles, trace={strobe_trace}"
    assert strobe_trace[-1] == 0, f"Expected strobe to return low cleanly, trace={strobe_trace}"

    ta_lo = (await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00]))[-1]
    ta_hi = (await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00]))[-1]
    tb_lo = (await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00]))[-1]
    tb_hi = (await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00]))[-1]
    ta = (ta_hi << 8) | ta_lo
    tb = (tb_hi << 8) | tb_lo
    assert ((tb - ta) & 0xFFFF) == 8, f"Expected exact 8-cycle delta-T, got {(tb - ta) & 0xFFFF} (ta={ta}, tb={tb})"

    # Case 2: Anti-coincidence rejection (delta_T = 30 cycles > T0=20 window)
    dut.proto_in_hi.value = 0x01
    await ClockCycles(dut.clk, 1)
    dut.proto_in_hi.value = 0x00
    for _ in range(29):
        await ClockCycles(dut.clk, 1)
        assert int(dut.uart_tx_pin.value) == 0

    dut.proto_in_hi.value = 0x02
    await ClockCycles(dut.clk, 1)
    dut.proto_in_hi.value = 0x00
    for _ in range(15):
        await ClockCycles(dut.clk, 1)
        assert int(dut.uart_tx_pin.value) == 0, "Strobe must not fire outside coincidence window"

    # Pop Detector A's 2 timestamp bytes and confirm no Detector B timestamp was pushed
    _ = await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00])
    _ = await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00])
    flags = await read_status(spi, STAT_FIFO_FLAGS)
    assert (flags & 0x10) == 0, f"Expected empty RX FIFO after window expiry, flags={hex(flags)}"
    assert await read_status(spi, STAT_STICKY_ERR) == 0


@cocotb.test()
async def test_photonic_router_and_spi_slave(dut):
    """Exercise 3-engine Photonic->SPI DAC + UART router and SPI Mode 0 Slave."""
    spi = await setup_dut(dut)

    # Part A: 3-Engine Photonic Feed-Forward Router (E0 -> evBus[0] -> E1, E2 concurrent UART)
    await load_program(spi, load_verified_rules("photonic_timestamp"), bank=0)
    await load_program(spi, load_verified_rules("event_spi_dac_tx"), bank=1)
    await load_program(spi, load_verified_rules("uart_tx"), bank=2)

    await write_cfg(spi, CFG_UO_OUT_SEL0, 0x00, 0x03, 0x04, 0x05, 0x06)

    # E0: Photonic coincidence + atomic timestamp (ui_in[4]=9, ui_in[5]=10)
    await write_cfg(spi, CFG_ENG0_T0_LO, 18, 0)
    await write_cfg(spi, CFG_ENG0_T1_LO, 5, 0)
    await write_cfg(spi, CFG_ENG0_IN_MUX, 0xA9)
    await write_cfg(spi, CFG_ENG0_CTRL_EV, 0x40)

    # E1: Event-triggered SPI DAC (evIn0Sel=0 -> evBus[0], evIn1Sel=1 -> evBus[1]=0, msbFirst=1)
    b1 = 0x50
    await write_cfg(spi, b1 + 0x00, 1, 0)
    await write_cfg(spi, b1 + 0x04, 0x07)
    await write_cfg(spi, b1 + 0x07, 0x88)
    await spi_xfer(spi, [CMD_PUSH_TX, 0x01, 0xD5])

    # E2: Concurrent UART TX (32 cycles/bit = 320-cycle frame)
    b2 = 0x60
    await write_cfg(spi, b2 + 0x00, 31, 0)
    await write_cfg(spi, b2 + 0x04, 0x07)
    await write_cfg(spi, b2 + 0x07, 0x00)

    await write_cfg(spi, CFG_RUN_MERGE, 0x07)
    await ClockCycles(dut.clk, 5)

    uo_trace = []
    recording = True

    async def sample_uo():
        while recording:
            await ClockCycles(dut.clk, 1)
            uo_trace.append(int(dut.uo_out.value))

    rec_task = cocotb.start_soon(sample_uo())

    await spi_xfer(spi, [CMD_PUSH_TX, 0x02, 0x51])

    dut.proto_in_hi.value = 0x01  # ui_in[4]=1 (Detector A)
    await ClockCycles(dut.clk, 1)
    dut.proto_in_hi.value = 0x00
    await ClockCycles(dut.clk, 6)

    dut.proto_in_hi.value = 0x02  # ui_in[5]=1 (Detector B, delta_T=7)
    await ClockCycles(dut.clk, 1)
    dut.proto_in_hi.value = 0x00
    await ClockCycles(dut.clk, 340)
    recording = False
    await rec_task

    ta = ((await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00]))[-1]) | (
        ((await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00]))[-1]) << 8
    )
    tb = ((await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00]))[-1]) | (
        ((await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00]))[-1]) << 8
    )
    assert ((tb - ta) & 0xFFFF) == 7

    dac_word = 0
    prev_sclk = 0
    for v in uo_trace:
        mosi, sclk, csn = (v >> 3) & 1, (v >> 4) & 1, (v >> 5) & 1
        if csn == 0 and prev_sclk == 0 and sclk == 1:
            dac_word = ((dac_word << 1) | mosi) & 0xFF
        prev_sclk = sclk
    assert dac_word == 0xD5, f"Expected SPI DAC 0xD5, got {hex(dac_word)}"

    uart_bits = [(v >> 6) & 1 for v in uo_trace]
    assert uart_bits[0] == 1, f"Expected UART mark-HIGH at t=0, got {uart_bits[0]}"
    s_idx = uart_bits.index(0)
    assert s_idx > 0
    uart_rx = 0
    for bit in range(8):
        uart_rx |= uart_bits[s_idx + 32 * (bit + 1) + 16] << bit
    assert uart_rx == 0x51, f"Expected UART 0x51, got {hex(uart_rx)}"
    assert uart_bits[s_idx + 32 * 9 + 16] == 1

    first_csn_low = next(i for i, v in enumerate(uo_trace) if ((v >> 5) & 1) == 0)
    assert s_idx < first_csn_low < s_idx + 320

    # Part B: Reconfigure E0 live into SPI Mode 0 Slave
    await write_cfg(spi, CFG_RUN_MERGE, 0x00)
    await write_cfg(spi, CFG_UO_OUT_SEL0, 0x00)
    await write_cfg(spi, CFG_ENG0_IN_MUX, 0x98)  # inA=ui_in[3](MOSI), inB=ui_in[4](SCLK)
    await write_cfg(spi, CFG_ENG0_CNT_AUX, 0x07)
    await write_cfg(spi, CFG_ENG0_CTRL_EV, 0x80)
    await load_program(spi, load_verified_rules("spi_slave_mode0"), bank=0)
    await spi_xfer(spi, [CMD_PUSH_TX, 0x00, 0x5A])
    await write_cfg(spi, CFG_RUN_MERGE, 0x01)
    await ClockCycles(dut.clk, 5)

    rx_miso = 0
    tx_mosi = 0xA5
    for bit in range(7, -1, -1):
        m = (tx_mosi >> bit) & 1
        dut.uart_rx_pin.value = m    # ui_in[3]=MOSI
        dut.proto_in_hi.value = 0x00 # ui_in[4]=SCLK=0
        await ClockCycles(dut.clk, 8)
        rx_miso = (rx_miso << 1) | int(dut.uart_tx_pin.value)
        dut.proto_in_hi.value = 0x01 # ui_in[4]=SCLK=1
        await ClockCycles(dut.clk, 10)
        dut.proto_in_hi.value = 0x00 # ui_in[4]=SCLK=0
        await ClockCycles(dut.clk, 8)

    dut.uart_rx_pin.value = 1

    assert rx_miso == 0x5A, f"Expected SPI Slave MISO 0x5A, got {hex(rx_miso)}"
    slave_rx = (await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00]))[-1]
    assert slave_rx == 0xA5, f"Expected SPI Slave RX 0xA5, got {hex(slave_rx)}"
    assert await read_status(spi, STAT_STICKY_ERR) == 0


@cocotb.test()
async def test_i2c_target_with_cocotbext_master(dut):
    """Exercise 2x24 I2C Target/Slave against cocotbext-i2c I2cMaster with wrong-addr NACK, Write, and Read."""
    spi = await setup_dut(dut)

    await write_cfg(spi, CFG_OD_MASK, 0x01)
    await write_cfg(spi, CFG_UIO_OUT_SEL0, 0x00)
    await write_cfg(spi, CFG_ENG0_T0_LO, 4, 0)
    await write_cfg(spi, CFG_ENG0_CNT_AUX, 0x07)
    await write_cfg(spi, CFG_ENG0_CONST_CFG, 0x42 << 1)
    await write_cfg(spi, CFG_ENG0_IN_MUX, 0x10)
    await write_cfg(spi, CFG_ENG0_CTRL_EV, 0x80)
    await write_cfg(spi, CFG_ENG0_MATCH_MODE, 0x03)

    await load_program(spi, load_verified_rules("i2c_target_slave"), bank=0)
    await spi_xfer(spi, [CMD_PUSH_TX, 0x00, 0xCA, 0xFE])
    await write_cfg(spi, CFG_RUN_MERGE, 0x11)  # merge01=1, run_en[0]=1
    await ClockCycles(dut.clk, 5)

    dut.i2c_sda_slave_o.value = 1
    dut.i2c_scl_slave_o.value = 1
    dut.i2c_bus_en.value = 1
    await ClockCycles(dut.clk, 5)

    i2c_master = I2cMaster(
        sda=dut.i2c_sda_bus,
        sda_o=dut.i2c_sda_slave_o,
        scl=dut.i2c_scl_bus,
        scl_o=dut.i2c_scl_slave_o,
        speed=400e3,
    )

    async def monitor_open_drain():
        while True:
            await ClockCycles(dut.clk, 1)
            assert (int(dut.uio_oe.value) & int(dut.uio_out.value) & 0x01) == 0

    od_guard = cocotb.start_soon(monitor_open_drain())

    try:
        # 1. Wrong 7-bit address 0x33 must NACK (cocotbext-i2c send_byte returns SDA=1 on NACK, 0 on ACK)
        await i2c_master.send_start()
        nack_wrong = await i2c_master.send_byte((0x33 << 1) | 0)
        await i2c_master.send_stop()
        assert nack_wrong, "Expected NACK (True) for non-matching I2C address 0x33"
        assert (await read_status(spi, STAT_FIFO_FLAGS) & 0x10) == 0

        # 2. Matching Write [0xDE, 0xAD], STOP, then Read [0xCA, 0xFE]
        await i2c_master.write(0x42, b"\xde\xad")
        await i2c_master.send_stop()
        await ClockCycles(dut.clk, 20)

        got = await i2c_master.read(0x42, 2)
        await i2c_master.send_stop()
        assert bytes(got) == b"\xca\xfe", f"Expected I2C Target TX [0xCA, 0xFE], got {got!r}"

        b0 = (await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00]))[-1]
        b1 = (await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00]))[-1]
        assert [b0, b1] == [0xDE, 0xAD]
        assert await read_status(spi, STAT_STICKY_ERR) == 0
    finally:
        od_guard.cancel()
        dut.i2c_bus_en.value = 0


@cocotb.test()
async def test_bus_snoop_fault_inject_and_live_hotswap(dut):
    """Exercise SPI Snoop -> Fault Injector via evBus + zero-glitch Bank 2 live hot-swap."""
    spi = await setup_dut(dut)

    # E0: SPI Snoop matching 0x03 (inA=uio[0]=MOSI, inB=uio[1]=SCLK)
    # E1: Fault Injector (outB=uo_out[3] scope trigger, outA=uo_out[2] glitch)
    await write_cfg(spi, CFG_UO_OUT_SEL0, 0x03, 0x04)
    await write_cfg(spi, CFG_ENG0_T0_LO, 80, 0)
    await write_cfg(spi, CFG_ENG0_CNT_AUX, 0x07)
    await write_cfg(spi, CFG_ENG0_CONST_CFG, 0x03)
    await write_cfg(spi, CFG_ENG0_IN_MUX, 0x10)
    await write_cfg(spi, CFG_ENG0_CTRL_EV, 0x80)
    await write_cfg(spi, CFG_ENG0_MATCH_MODE, 0x01)
    await load_program(spi, load_verified_rules("spi_snoop_trigger"), bank=0)

    b1 = 0x50
    await write_cfg(spi, b1 + 0x00, 1, 0)
    await write_cfg(spi, b1 + 0x02, 5, 0)
    await write_cfg(spi, b1 + 0x07, 0x08)
    await load_program(spi, load_verified_rules("fault_injector"), bank=1)

    await write_cfg(spi, CFG_RUN_MERGE, 0x03)
    await ClockCycles(dut.clk, 4)

    trig_pulses = 0

    async def monitor_trigger():
        nonlocal trig_pulses
        while True:
            await ClockCycles(dut.clk, 1)
            if ((int(dut.uo_out.value) >> 3) & 1) == 1:
                trig_pulses += 1

    trig_task = cocotb.start_soon(monitor_trigger())
    try:
        async def drive_spi_byte(byte_val):
            for bit in range(7, -1, -1):
                m = (byte_val >> bit) & 1
                dut.uio_in.value = m
                await ClockCycles(dut.clk, 6)
                dut.uio_in.value = 0x02 | m
                await ClockCycles(dut.clk, 6)
                dut.uio_in.value = m
                await ClockCycles(dut.clk, 6)

        await drive_spi_byte(0xAA)
        assert trig_pulses == 0
        await drive_spi_byte(0x03)
        await ClockCycles(dut.clk, 30)
        assert trig_pulses == 2
        await drive_spi_byte(0x55)
        await ClockCycles(dut.clk, 10)
    finally:
        trig_task.cancel()

    assert [(await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00]))[-1] for _ in range(3)] == [0xAA, 0x03, 0x55]

    # Part B: Reconfigure E0 as running UART TX while live-loading Bank 2 SPI Master mid-stream
    await write_cfg(spi, CFG_RUN_MERGE, 0x00)
    await write_cfg(spi, CFG_ENG0_MATCH_MODE, 0x00)
    await write_cfg(spi, CFG_UO_OUT_SEL0, 0x00, 0x06, 0x07, 0x08)  # uo_out[2]=UART, [3..5]=E2 SPI
    await write_cfg(spi, CFG_ENG0_T0_LO, 31, 0)
    await write_cfg(spi, CFG_ENG0_CNT_AUX, 0x07)
    await write_cfg(spi, CFG_ENG0_CTRL_EV, 0x00)
    await load_program(spi, load_verified_rules("uart_tx"), bank=0)
    await write_cfg(spi, CFG_RUN_MERGE, 0x01)
    await ClockCycles(dut.clk, 5)

    uo_trace = []
    rec = True

    async def sample_uo():
        while rec:
            await ClockCycles(dut.clk, 1)
            uo_trace.append(int(dut.uo_out.value))

    rec_task = cocotb.start_soon(sample_uo())
    await spi_xfer(spi, [CMD_PUSH_TX, 0x00, ord("O"), ord("K")])

    # Hot-swap halted Bank 2 mid-UART-transmission
    b2 = 0x60
    await write_cfg(spi, b2 + 0x00, 3, 0)
    await write_cfg(spi, b2 + 0x04, 0x07)
    await write_cfg(spi, b2 + 0x07, 0x80)
    await load_program(spi, load_verified_rules("spi_master_mode0"), bank=2)
    await spi_xfer(spi, [CMD_PUSH_TX, 0x02, 0xA5])
    await write_cfg(spi, CFG_RUN_MERGE, 0x05)
    await ClockCycles(dut.clk, 750)
    rec = False
    await rec_task

    uart_bits = [(v >> 2) & 1 for v in uo_trace]
    idx = uart_bits.index(0)
    chars = []
    for _ in range(2):
        ch = 0
        for bit in range(8):
            ch |= uart_bits[idx + 32 * (bit + 1) + 16] << bit
        chars.append(ch)
        idx = next((i for i in range(idx + 320 - 2, len(uart_bits)) if uart_bits[i] == 0), -1)
    assert chars == [ord("O"), ord("K")]

    spi_rx = 0
    prev_sclk = 0
    for v in uo_trace:
        mosi, sclk, csn = (v >> 3) & 1, (v >> 4) & 1, (v >> 5) & 1
        if csn == 0 and prev_sclk == 0 and sclk == 1:
            spi_rx = ((spi_rx << 1) | mosi) & 0xFF
        prev_sclk = sclk
    assert spi_rx == 0xA5
    assert await read_status(spi, STAT_STICKY_ERR) == 0
