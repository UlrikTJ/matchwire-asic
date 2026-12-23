# SPDX-FileCopyrightText: © 2026 Ulrik
# SPDX-License-Identifier: Apache-2.0

import os
import random
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge, Timer, with_timeout
from cocotbext.i2c import I2cMaster, I2cMemory
from cocotbext.spi import SpiBus, SpiConfig, SpiMaster
from cocotbext.uart import UartSink, UartSource

IS_GLS = os.environ.get("GATES", "").lower() == "yes"

# Project clock of the simulated chip: CLK_MHZ=60 runs every test at 60 MHz. Tests with real-time limits
# derive their timer values and limits from it; the others count clock cycles.
CLK_MHZ = int(os.environ.get("CLK_MHZ", "50"))
assert CLK_MHZ in (50, 60), "the timer values below are for 50 and 60 MHz"
CLK_HZ = CLK_MHZ * 1_000_000
CYCLE_PS = 2 * round(500_000 / CLK_MHZ)          # 20.000 or 16.666 ns
CYCLE_NS = CYCLE_PS / 1000
USB_BIT = round(CLK_HZ / 1.5e6)                  # low-speed USB: 33 or 40 cycles per bit
ETH_T0, ETH_T1 = {50: (1, 2), 60: (2, 2)}[CLK_MHZ]          # 10BASE-T half bits: 2 + 3 or 3 + 3 cycles
ETH_RX_T0, ETH_RX_T1 = {50: (2, 4), 60: (3, 5)}[CLK_MHZ]    # eth_10baset_sfd_rx: lockout after an edge, end of frame
ETH_BIT = ETH_T0 + ETH_T1 + 2
I2C_FAST_T0, I2C_FAST_T1 = {50: (32, 29), 60: (38, 32)}[CLK_MHZ]


def ns(cycles):
    """Duration at the exact clock. The simulated 60 MHz period is rounded down to 16.666 ns."""
    return cycles * 1000 / CLK_MHZ


def eth_cell(bit):
    """One 10BASE-T bit as (TD+, TD-) per clock cycle."""
    return [(1 - bit, bit)] * (ETH_T0 + 1) + [(bit, 1 - bit)] * (ETH_T1 + 1)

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
CFG_CRC_POLY_LO   = 0x02
CFG_CRC_POLY_HI   = 0x03
CFG_CRC_CTRL      = 0x04
CFG_IRQ_EN        = 0x05
CFG_CLEAR_STICKY  = 0x06
CFG_CLEAR_IRQ     = 0x07
CFG_FLUSH_FIFO    = 0x08
CFG_EV_CNT_CTRL   = 0x09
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
CFG_ENG0_EV_PIN_SEL = 0x4B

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
STAT_IRQ_STICKY = 0x0A
STAT_VERSION    = 0x0B
STAT_UIO_IN     = 0x0C
STAT_EV_CNT_LO  = 0x0D
STAT_EV_CNT_HI  = 0x0E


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


async def read_timestamp(spi):
    """Hardware-atomic 16-bit host SPI timestamp read via v1.2 spiTsHiLatch."""
    lo = await read_status(spi, STAT_TS_LO)
    hi = await read_status(spi, STAT_TS_HI)
    return (hi << 8) | lo


async def commit_rule(spi, rule_idx, rule_bytes):
    await spi_xfer(spi, [CMD_WRITE_STAGING] + rule_bytes)
    await spi_xfer(spi, [CMD_COMMIT_RULE, rule_idx])


async def pop_rx_burst(spi, eng, count):
    if count <= 0:
        return []
    if count == 1:
        return [(await spi_xfer(spi, [CMD_POP_RX, eng & 0x03, 0x00]))[-1]]
    resp = await spi_xfer(spi, [CMD_POP_RX, eng & 0x03] + [0x01] * (count - 1) + [0x00])
    return list(resp[2:])


async def load_program(spi, rules, rules_per_bank=12, bank=0):
    for i, r in enumerate(rules):
        rule_idx = ((bank + (i // rules_per_bank)) << 4) | (i % rules_per_bank)
        await commit_rule(spi, rule_idx, r)
    blank = pack_rule(valid=False)
    raw_banks = (max(1, len(rules)) + rules_per_bank - 1) // rules_per_bank
    num_banks = 4 if raw_banks == 3 else raw_banks
    for i in range(len(rules), num_banks * rules_per_bank):
        rule_idx = ((bank + (i // rules_per_bank)) << 4) | (i % rules_per_bank)
        await commit_rule(spi, rule_idx, blank)


async def setup_dut(dut):
    clock = Clock(dut.clk, CYCLE_PS, unit="ps")
    cocotb.start_soon(clock.start())

    dut.ena.value = 1
    dut.uart_rx_pin.value = 1
    dut.proto_in_hi.value = 0
    dut.uio_in.value = 0
    dut.i2c_bus_en.value = 0
    dut.i2c_sda_slave_o.value = 1
    dut.i2c_scl_slave_o.value = 1
    dut.spi_proto_en.value = 0
    dut.pspi_sclk.value = 0
    dut.pspi_cs_n.value = 1
    dut.pspi_mosi.value = 0
    dut.rst_n.value = 0

    spi_bus = SpiBus.from_prefix(dut, "host", cs_name="cs_n")
    spi_cfg = SpiConfig(
        word_width=8,
        sclk_freq=1e9 / (10 * CYCLE_NS),         # clk/10
        cpol=False,
        cpha=False,
        msb_first=True,
        cs_active_low=True,
        frame_spacing_ns=round(5 * CYCLE_NS),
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

    # Enable open-drain on uio[0], route E0.outA -> uio[0], test Drive0 & Drive1 LIVE before watchdog
    # Rule 0: state=0, txValid=0 -> state=0, Drive0 (uio_oe[0]=1, uio_out[0]=0)
    # Rule 1: state=0, txValid=1 -> state=1, Drive1 (masked to Hi-Z: uio_oe[0]=0, uio_out[0]=0)
    await write_cfg(spi, CFG_OD_MASK, 0x01)
    await write_cfg(spi, CFG_UIO_OUT_SEL0, 0x00)
    await commit_rule(spi, 0, pack_rule(*make_key(state=0, tx_valid=0), True, next_state=0, out_a=1))
    await commit_rule(spi, 1, pack_rule(*make_key(state=0, tx_valid=1), True, next_state=1, out_a=2, fifo=1))
    await commit_rule(spi, 2, pack_rule(*make_key(state=1), True, next_state=1, out_a=2))
    await write_cfg(spi, CFG_RUN_MERGE, 0x01)
    await ClockCycles(dut.clk, 2)
    assert (int(dut.uio_oe.value) & 0x01) == 1 and (int(dut.uio_out.value) & 0x01) == 0

    # Trigger Rule 1 (Drive1) while running and check open-drain mask while ENG0_STATE == 1
    await spi_xfer(spi, [CMD_PUSH_TX, 0x00, 0x11])
    assert await read_status(spi, STAT_ENG0_STATE) == 1
    assert (int(dut.uio_oe.value) & 0x01) == 0 and (int(dut.uio_out.value) & 0x01) == 0

    # Verify write lock rejects rule commit while running, and CFG_CLEAR_STICKY clears it
    await commit_rule(spi, 3, pack_rule(0, 0, True, next_state=0))
    sticky = await read_status(spi, STAT_STICKY_ERR)
    assert (sticky & 0x80) == 0x80, f"Expected write_locked_err bit, got {hex(sticky)}"
    await write_cfg(spi, CFG_CLEAR_STICKY, 0x01)
    assert await read_status(spi, STAT_STICKY_ERR) == 0

    # Out-of-range slot index (12 >= 12) sets write_locked_err even on halted Bank 1
    await commit_rule(spi, (1 << 4) | 12, pack_rule(0, 0, True, next_state=0))
    assert (await read_status(spi, STAT_STICKY_ERR) & 0x80) == 0x80
    await write_cfg(spi, CFG_CLEAR_STICKY, 0x01)
    assert await read_status(spi, STAT_STICKY_ERR) == 0

    # Arm watchdog=12 while already in state 1 -> forces safe idle + wdog_fault + host_irq
    await write_cfg(spi, CFG_ENG0_WDOG_LO, 12, 0)
    await ClockCycles(dut.clk, 25)
    run_wdog = await read_status(spi, STAT_RUN_WDOG)
    assert (run_wdog & 0x10) == 0x10, f"Expected wdog_fault, got {hex(run_wdog)}"
    assert await read_status(spi, STAT_ENG0_STATE) == 0
    assert int(dut.host_irq.value) == 1

    # Verify CFG_IRQ_EN masks and re-enables host_irq cleanly
    await write_cfg(spi, CFG_IRQ_EN, 0x00)
    await ClockCycles(dut.clk, 2)
    assert int(dut.host_irq.value) == 0
    await write_cfg(spi, CFG_IRQ_EN, 0x04)
    await ClockCycles(dut.clk, 2)
    assert int(dut.host_irq.value) == 1
    await write_cfg(spi, CFG_IRQ_EN, 0x07)

    # ClearSticky recovers from wdog_fault and lets E0 resume Rule 0 (Drive0)
    await write_cfg(spi, CFG_ENG0_WDOG_LO, 0, 0)
    await write_cfg(spi, CFG_CLEAR_STICKY, 0x01)
    await ClockCycles(dut.clk, 3)
    assert (await read_status(spi, STAT_RUN_WDOG) & 0x10) == 0
    assert int(dut.host_irq.value) == 0
    assert (int(dut.uio_oe.value) & 0x01) == 1

    # FIFO TX overflow (E1) + RX underflow (E2) sticky flags & ClearSticky
    await spi_xfer(spi, [CMD_PUSH_TX, 0x01, 1, 2, 3, 4, 5])
    assert (await read_status(spi, STAT_STICKY_ERR) & 0x02) == 0x02
    _ = await spi_xfer(spi, [CMD_POP_RX, 0x02, 0x00])
    assert (await read_status(spi, STAT_STICKY_ERR) & 0x04) == 0x04
    await write_cfg(spi, CFG_CLEAR_STICKY, 0x01)
    assert await read_status(spi, STAT_STICKY_ERR) == 0

    # Partial merge_all (0x41/0x51/0x61) must NOT merge Bank 2 into E0; 0x71 MUST
    await write_cfg(spi, CFG_RUN_MERGE, 0x00)
    for i in range(12):
        await commit_rule(spi, i, pack_rule(valid=False))
    await commit_rule(spi, (2 << 4) | 0, pack_rule(*make_key(state=0), True, next_state=3))
    await commit_rule(spi, (2 << 4) | 1, pack_rule(*make_key(state=3), True, next_state=3))
    for partial in (0x41, 0x51, 0x61):
        await write_cfg(spi, CFG_RUN_MERGE, 0x00)
        await write_cfg(spi, CFG_RUN_MERGE, partial)
        await ClockCycles(dut.clk, 3)
        assert await read_status(spi, STAT_ENG0_STATE) == 0
    await write_cfg(spi, CFG_RUN_MERGE, 0x00)
    await write_cfg(spi, CFG_RUN_MERGE, 0x71)
    await ClockCycles(dut.clk, 3)
    assert await read_status(spi, STAT_ENG0_STATE) == 3
    assert await read_status(spi, STAT_ENG3_STATE) == 0


@cocotb.test()
async def test_uart_tx_with_cocotbext(dut):
    spi = await setup_dut(dut)

    # 16 cycles/bit (T0 = 15): 3.125 Mbaud at 50 MHz, 3.75 Mbaud at 60 MHz
    baud = CLK_HZ // 16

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
    # Attach the sink only once the line idles high: rerouting uo_out[2] (UoOutSel 14 -> 0) can produce a
    # zero-width delta glitch in zero-delay gate-level sim, which UartSink (FallingEdge, no mid-bit start
    # check) would decode as a 0x00 byte.
    uart_sink = UartSink(dut.uart_tx_pin, baud=baud, bits=8, stop_bits=1)

    payload = b"MW7!"
    await spi_xfer(spi, [CMD_PUSH_TX, 0x00] + list(payload))

    rx = bytearray()
    while len(rx) < len(payload):
        rx.extend(await with_timeout(uart_sink.read(), 200, "us"))
    assert bytes(rx) == payload, f"Expected {payload!r}, got {bytes(rx)!r}"
    assert await read_status(spi, STAT_STICKY_ERR) == 0


@cocotb.test()
async def test_uart_rx_with_baud_drift(dut):
    spi = await setup_dut(dut)

    # Nominal 16 cycles/bit (T0=15, T1=7); drive with +2.5% and -2.5% baud drift from independent UartSource
    uart_source_fast = UartSource(dut.uart_rx_pin, baud=round(CLK_HZ / 16 * 1.025), bits=8, stop_bits=1)
    uart_source_slow = UartSource(dut.uart_rx_pin, baud=round(CLK_HZ / 16 * 0.975), bits=8, stop_bits=1)

    await write_cfg(spi, CFG_ENG0_T0_LO, 15, 0)
    await write_cfg(spi, CFG_ENG0_T1_LO, 7, 0)
    await write_cfg(spi, CFG_ENG0_CNT_AUX, 0x07)  # N_cfg = 7
    await write_cfg(spi, CFG_ENG0_IN_MUX, 0x08)   # inA = ui_in[3] (uart_rx_pin)
    await write_cfg(spi, CFG_ENG0_CTRL_EV, 0x00)  # LSB-first

    await load_program(spi, load_verified_rules("uart_rx"))
    await write_cfg(spi, CFG_RUN_MERGE, 0x01)
    await ClockCycles(dut.clk, 5)

    # Inject 3-cycle false-start glitch -> must be rejected!
    dut.uart_rx_pin.value = 0
    await ClockCycles(dut.clk, 3)
    dut.uart_rx_pin.value = 1
    await ClockCycles(dut.clk, 30)
    assert (await read_status(spi, STAT_FIFO_FLAGS) & 0x10) == 0

    msg_fast = b"Hi!"
    await uart_source_fast.write(msg_fast)
    await uart_source_fast.wait()
    await uart_source_slow.write(b"Z")
    await uart_source_slow.wait()
    await ClockCycles(dut.clk, 60)

    msg = msg_fast + b"Z"
    received = bytearray()
    for _ in range(len(msg)):
        flags = await read_status(spi, STAT_FIFO_FLAGS)
        assert (flags & 0x10) == 0x10, f"Expected rx_valid=1, got {hex(flags)}"
        rx = await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00])
        received.append(rx[-1])

    assert bytes(received) == msg, f"Expected {msg!r}, got {bytes(received)!r}"

    # Verify stop-bit framing error rejects corrupt byte (zero RX push), sets IrqSticky[0], and recovers cleanly
    await write_cfg(spi, CFG_CLEAR_IRQ, 0x01)
    dut.uart_rx_pin.value = 0  # start bit (16 cycles/bit for T0=15)
    await ClockCycles(dut.clk, 16)
    for bit in range(8):
        dut.uart_rx_pin.value = (0xA5 >> bit) & 1
        await ClockCycles(dut.clk, 16)
    dut.uart_rx_pin.value = 0  # invalid stop bit (0 -> BREAK_WAIT)
    await ClockCycles(dut.clk, 20)
    dut.uart_rx_pin.value = 1  # release line to IDLE
    await ClockCycles(dut.clk, 16)

    assert (await read_status(spi, STAT_FIFO_FLAGS) & 0x10) == 0, "Bad stop bit must not push to RX FIFO"
    assert (await read_status(spi, STAT_IRQ_STICKY) & 0x01) == 0x01, "Bad stop bit must latch IrqSticky[0]"
    await write_cfg(spi, CFG_CLEAR_IRQ, 0x01)

    await uart_source_fast.write(b"\x5A")
    await uart_source_fast.wait()
    for _ in range(40):
        if await read_status(spi, STAT_FIFO_FLAGS) & 0x10:
            break
        await ClockCycles(dut.clk, 16)
    assert (await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00]))[-1] == 0x5A
    assert await read_status(spi, STAT_STICKY_ERR) == 0


@cocotb.test()
async def test_multi_engine_and_ganging(dut):
    spi = await setup_dut(dut)

    # 1. Verify 16-bit free-running timestamp advances cleanly and spiTsHiLatch is tear-free across page rollover
    t0 = await read_timestamp(spi)
    await ClockCycles(dut.clk, 300)
    t1 = await read_timestamp(spi)
    delta = (t1 - t0) & 0xFFFF
    assert 300 <= delta <= 1200, f"Unexpected timestamp delta: t0={t0}, t1={t1}, delta={delta}"

    # Align near page boundary so TIMESTAMP_HI rolls over while waiting, confirming spiTsHiLatch holds original epoch
    while True:
        lo_align = await read_status(spi, STAT_TS_LO)
        if 0xB0 <= lo_align <= 0xEF:
            break
        await ClockCycles(dut.clk, 16)
    hi_before = await read_status(spi, STAT_TS_HI)
    await ClockCycles(dut.clk, 120)
    assert await read_status(spi, STAT_TS_HI) == hi_before
    _ = await read_status(spi, STAT_TS_LO)
    assert await read_status(spi, STAT_TS_HI) != hi_before

    # 2. Test 2x24 Bank 0+1 ganging (rule in Bank 1 index 16 drives E0!) + Bank 1 write-lock + concurrent E2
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

    # Bank 1 must be write-locked when merge01=1 & run_en[0]=1 even though run_en[1]=0
    await commit_rule(spi, 18, pack_rule(*make_key(state=0), True, next_state=0))
    assert (await read_status(spi, STAT_STICKY_ERR) & 0x80) == 0x80
    await write_cfg(spi, CFG_CLEAR_STICKY, 0x01)
    assert await read_status(spi, STAT_STICKY_ERR) == 0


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

        async def _send_byte_ack(self, b):
            await self._send_byte(b)
            ack = await self._recv_bit()
            # cocotbext-i2c 0.1.2 returns from _recv_bit() on RisingEdge(scl);
            # per NXP UM10204 s3.1.9, wait for SCL to fall before clock-stretching
            # SCL low for the next handle_read() byte.
            if not ack and int(self.scl.value):
                await FallingEdge(self.scl)
            return ack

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
    await write_cfg(spi, CFG_ENG0_MATCH_MODE, 0x08) # phase_key_mode=1 (Key[16]=outC)

    rules = load_verified_rules("i2c_master_bidir_1x48")
    assert len(rules) == 44  # 34 + NACK drain (2) + two-period START/STOP timing (8)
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

    od_active = True

    async def monitor_open_drain():
        while od_active:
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
        assert await read_status(spi, STAT_STICKY_ERR) == 0
    finally:
        od_active = False
        await od_guard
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

    async def run_spi_slave(responses, cpol=False, cpha=False):
        """One CS frame carrying all the bytes: the master keeps CS_N low while bytes are queued."""
        captured = []
        dut.uio_in.value = 0
        rx_byte = bit_cnt = 0
        resp_idx, tx_idx = 0, 7
        prev_csn = 1
        prev_sclk = 1 if cpol else 0
        in_frame = False
        for _ in range(4000):
            await ClockCycles(dut.clk, 1)
            uo = int(dut.uo_out.value)
            mosi = (uo >> 2) & 1
            sclk = (uo >> 3) & 1
            csn = (uo >> 4) & 1
            resp = responses[resp_idx] if resp_idx < len(responses) else 0

            if prev_csn == 1 and csn == 0:
                in_frame = True
                if not cpha:
                    dut.uio_in.value = (resp >> tx_idx) & 1
            elif in_frame and csn == 0:
                lead_edge = (prev_sclk == 1 and sclk == 0) if cpol else (prev_sclk == 0 and sclk == 1)
                trail_edge = (prev_sclk == 0 and sclk == 1) if cpol else (prev_sclk == 1 and sclk == 0)
                if not cpha:
                    if lead_edge:
                        rx_byte = ((rx_byte << 1) | mosi) & 0xFF
                        bit_cnt += 1
                    elif trail_edge:
                        if tx_idx > 0:
                            tx_idx -= 1
                        else:                       # byte done: the next one's MSB goes out now
                            resp_idx, tx_idx = resp_idx + 1, 7
                        nxt = responses[resp_idx] if resp_idx < len(responses) else 0
                        dut.uio_in.value = (nxt >> tx_idx) & 1
                else:
                    if lead_edge:
                        dut.uio_in.value = (resp >> tx_idx) & 1
                    elif trail_edge:
                        rx_byte = ((rx_byte << 1) | mosi) & 0xFF
                        bit_cnt += 1
                        if tx_idx > 0:
                            tx_idx -= 1
                        else:
                            resp_idx, tx_idx = resp_idx + 1, 7
                if bit_cnt == 8:
                    captured.append(rx_byte)
                    rx_byte = bit_cnt = 0
            elif in_frame and csn == 1:
                dut.uio_in.value = 0
                assert bit_cnt == 0, f"CS_N rose {bit_cnt} bits into a byte"
                return captured

            prev_csn = csn
            prev_sclk = sclk
        raise AssertionError(f"Timed out waiting for SPI frame (cpol={cpol}, cpha={cpha})")

    # Verify all 4 SPI modes (CPOL, CPHA) from verified bitstream bundle
    mode_cases = [
        ("spi_master_mode0", False, False, [0xA5, 0x3C], [0x5A, 0xC3]),
        ("spi_master_mode1", False, True,  [0x3C, 0x81], [0xA5, 0x7E]),
        ("spi_master_mode2", True,  False, [0x55],       [0xAA]),
        ("spi_master_mode3", True,  True,  [0x96, 0x0F], [0x69, 0xF0]),
    ]
    for proto_id, cpol, cpha, master_tx, slave_tx in mode_cases:
        await write_cfg(spi, CFG_RUN_MERGE, 0x00)
        await load_program(spi, load_verified_rules(proto_id), rules_per_bank=12)
        await write_cfg(spi, CFG_RUN_MERGE, 0x01)
        await ClockCycles(dut.clk, 5)
        uo_idle = int(dut.uo_out.value)
        assert ((uo_idle >> 3) & 1) == (1 if cpol else 0) and ((uo_idle >> 4) & 1) == 1

        slave_task = cocotb.start_soon(run_spi_slave(slave_tx, cpol=cpol, cpha=cpha))
        await spi_xfer(spi, [CMD_PUSH_TX, 0x00] + master_tx)
        slave_got = await with_timeout(slave_task, 200, "us")
        assert slave_got == master_tx, f"{proto_id} slave got {slave_got}"

        flags = await read_status(spi, STAT_FIFO_FLAGS)
        assert (flags & 0x10) == 0x10, f"Expected RX valid after {proto_id}, flags={hex(flags)}"
        master_got = await pop_rx_burst(spi, 0, len(slave_tx))
        assert master_got == slave_tx, f"{proto_id} master got {[hex(x) for x in master_got]}"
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
    assert strobe_trace[first_hi : first_hi + 7] == [1] * 7, f"Expected exact 7-cycle strobe, trace={strobe_trace}"
    assert all(v == 0 for v in strobe_trace[first_hi + 7 :]), f"Expected strobe to return low cleanly, trace={strobe_trace}"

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
    assert any(((v >> 2) & 1) == 1 for v in uo_trace), "Expected E0 coincidence strobe on uo_out[2]"

    dac_word = 0
    dac_bits = 0
    prev_sclk = 0
    for v in uo_trace:
        mosi, sclk, csn = (v >> 3) & 1, (v >> 4) & 1, (v >> 5) & 1
        if csn == 0 and prev_sclk == 0 and sclk == 1:
            dac_word = ((dac_word << 1) | mosi) & 0xFF
            dac_bits += 1
        prev_sclk = sclk
    assert dac_bits == 8, f"Expected 8 SPI DAC bits, got {dac_bits}"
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

    od_active = True

    async def monitor_open_drain():
        while od_active:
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
        await i2c_master.send_start()          # byte by byte: cocotbext's write() only logs a NACK
        acks = [await i2c_master.send_byte(0x42 << 1)] + [await i2c_master.send_byte(x) for x in b"\xde\xad"]
        await i2c_master.send_stop()
        assert not any(acks), f"target NACKed its own address or data: {acks}"
        await ClockCycles(dut.clk, 20)

        await i2c_master.send_start()
        assert not await i2c_master.send_byte((0x42 << 1) | 1), "target NACKed its read address"
        got = bytes([await i2c_master.recv_byte(False), await i2c_master.recv_byte(True)])
        await i2c_master.send_stop()
        assert bytes(got) == b"\xca\xfe", f"Expected I2C Target TX [0xCA, 0xFE], got {got!r}"

        b0 = (await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00]))[-1]
        b1 = (await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00]))[-1]
        assert [b0, b1] == [0xDE, 0xAD]
        assert await read_status(spi, STAT_STICKY_ERR) == 0
    finally:
        od_active = False
        await od_guard
        dut.i2c_bus_en.value = 0


@cocotb.test()
async def test_bus_snoop_fault_inject_and_live_hotswap(dut):
    """Exercise SPI Snoop -> Fault Injector (uio[2] OD glitch + 120 ns latency) & Bank 2 hot-swap."""
    spi = await setup_dut(dut)

    # E0: SPI Snoop matching 0x03 (inA=uio[0]=MOSI, inB=uio[1]=SCLK)
    # E1: Fault Injector (outA=uio[2] true open-drain glitch via odMask[2]=1, outB=uo_out[3] scope trigger)
    await write_cfg(spi, CFG_OD_MASK, 0x04)
    await write_cfg(spi, CFG_UIO_OUT_SEL0 + 2, 0x03)
    await write_cfg(spi, CFG_UO_OUT_SEL0 + 1, 0x04)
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

    trig_log = []
    glitch_log = []
    sclk_log = []
    mon_active = True

    async def monitor_trigger_and_glitch():
        while mon_active:
            await ClockCycles(dut.clk, 1)
            uio_oe = int(dut.uio_oe.value)
            uio_out = int(dut.uio_out.value)
            assert (uio_oe & uio_out & 0x04) == 0, "Open-drain invariant violated on glitch pin uio[2]"
            glitch_log.append(1 if ((uio_oe & 0x04) != 0 and (uio_out & 0x04) == 0) else 0)
            trig_log.append((int(dut.uo_out.value) >> 3) & 1)
            sclk_log.append((int(dut.uio_in.value) >> 1) & 1)

    trig_task = cocotb.start_soon(monitor_trigger_and_glitch())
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
        assert sum(trig_log) == 0 and sum(glitch_log) == 0
        await drive_spi_byte(0x03)
        await ClockCycles(dut.clk, 30)
        await drive_spi_byte(0x55)
        await ClockCycles(dut.clk, 10)
    finally:
        mon_active = False
        await trig_task

    assert sum(trig_log) == 2
    assert sum(glitch_log) == 6
    sclk_rises = [i for i in range(1, len(sclk_log)) if sclk_log[i] == 1 and sclk_log[i - 1] == 0]
    eighth_rise_idx = sclk_rises[15]
    first_trig = trig_log.index(1)
    first_glitch = glitch_log.index(1)
    assert trig_log[first_trig : first_trig + 2] == [1, 1]
    assert first_glitch == first_trig + 2
    assert glitch_log[first_glitch : first_glitch + 6] == [1] * 6
    assert (first_trig - eighth_rise_idx) == 6, f"Expected exact 6-edge (120 ns) latency, got {first_trig - eighth_rise_idx}"

    assert [(await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00]))[-1] for _ in range(3)] == [0xAA, 0x03, 0x55]
    assert await read_status(spi, STAT_STICKY_ERR) == 0

    # Part B: Reconfigure E0 as running UART TX while loading Bank 2 SPI Master
    await write_cfg(spi, CFG_RUN_MERGE, 0x00)
    await write_cfg(spi, CFG_OD_MASK, 0x00)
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

    # Hot-swap halted Bank 2 (rule writes overlap E0 UART TX; E2 starts afterwards)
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
    assert uart_bits[0] == 1
    idx = uart_bits.index(0)
    chars = []
    for ch_val in (ord("O"), ord("K")):
        assert idx > 0
        assert all(b == 0 for b in uart_bits[idx : idx + 32]), "Glitch inside UART start bit during hot-swap"
        for bit in range(8):
            exp_bit = (ch_val >> bit) & 1
            sl = uart_bits[idx + 32 * (bit + 1) : idx + 32 * (bit + 2)]
            assert all(b == exp_bit for b in sl), f"Glitch inside UART bit {bit} of {chr(ch_val)!r}"
        assert all(b == 1 for b in uart_bits[idx + 32 * 9 : idx + 32 * 10]), "Glitch inside UART stop bit"
        chars.append(ch_val)
        if len(chars) < 2:
            idx = next((i for i in range(idx + 320 - 2, len(uart_bits)) if uart_bits[i] == 0), -1)

    spi_rx = 0
    spi_bits = 0
    prev_sclk = 0
    for v in uo_trace:
        mosi, sclk, csn = (v >> 3) & 1, (v >> 4) & 1, (v >> 5) & 1
        if csn == 0 and prev_sclk == 0 and sclk == 1:
            spi_rx = ((spi_rx << 1) | mosi) & 0xFF
            spi_bits += 1
        prev_sclk = sclk
    assert spi_bits == 8
    assert spi_rx == 0xA5
    assert await read_status(spi, STAT_STICKY_ERR) == 0


@cocotb.test()
async def test_10baset_and_jtag_stretch_goals(dut):
    """Exercise 3-engine 10BASE-T Ethernet (2+3 TX, 0xD5 SFD RX, NLP) and IEEE 1149.1 JTAG TAP Master."""
    spi = await setup_dut(dut)

    # Part A: 3-Engine 10BASE-T Ethernet (E0=TX, E1=SFD RX, E2=NLP)
    await write_cfg(spi, CFG_UO_OUT_SEL0, 0x00, 0x01, 0x06, 0x07)
    await write_cfg(spi, CFG_ENG0_T0_LO, ETH_T0, 0)
    await write_cfg(spi, CFG_ENG0_T1_LO, ETH_T1, 0)
    await write_cfg(spi, CFG_ENG0_CNT_AUX, 0x37)
    await write_cfg(spi, CFG_ENG0_CTRL_EV, 0x00)
    await load_program(spi, load_verified_rules("eth_10baset_tx"), bank=0)

    b1 = 0x50
    await write_cfg(spi, b1 + 0x00, ETH_RX_T0, 0)
    await write_cfg(spi, b1 + 0x02, ETH_RX_T1, 0)
    await write_cfg(spi, b1 + 0x04, 0x07)
    await write_cfg(spi, b1 + 0x05, 0xD5)
    await write_cfg(spi, b1 + 0x06, 0x00)
    await write_cfg(spi, b1 + 0x07, 0x00)
    await write_cfg(spi, b1 + 0x0A, 0x01)
    await load_program(spi, load_verified_rules("eth_10baset_sfd_rx"), bank=1)

    b2 = 0x60
    await write_cfg(spi, b2 + 0x00, 15, 0)
    await write_cfg(spi, b2 + 0x02, CLK_MHZ // 10 - 1, 0)      # 100 ns link pulses
    await write_cfg(spi, b2 + 0x04, 0x20)
    await load_program(spi, load_verified_rules("eth_10baset_nlp"), bank=2)

    await spi_xfer(spi, [CMD_PUSH_TX, 0x00, 0x55, 0xD5, 0xAB, 0x42])
    dut.uio_in.value = 0

    td_pairs = []
    nlp_starts = []
    nlp_widths = []
    cur_nlp = 0
    prev_nlp_p = 0
    nlp_minus_high = False
    diff_invalid = False
    running = True

    async def loop_eth():
        nonlocal cur_nlp, prev_nlp_p, nlp_minus_high, diff_invalid
        cyc_idx = 0
        while running:
            await ClockCycles(dut.clk, 1)
            uo = int(dut.uo_out.value)
            td_p = (uo >> 2) & 1
            td_m = (uo >> 3) & 1
            if td_p == 1 and td_m == 1:
                diff_invalid = True
            td_pairs.append((td_p, td_m))
            nlp_p = (uo >> 4) & 1
            nlp_m = (uo >> 5) & 1
            if nlp_m != 0:
                nlp_minus_high = True
            if nlp_p == 1:
                if prev_nlp_p == 0:
                    nlp_starts.append(cyc_idx)
                cur_nlp += 1
            elif cur_nlp > 0:
                nlp_widths.append(cur_nlp)
                cur_nlp = 0
            prev_nlp_p = nlp_p
            cyc_idx += 1
            dut.uio_in.value = td_p

    eth_task = cocotb.start_soon(loop_eth())
    try:
        await write_cfg(spi, CFG_RUN_MERGE, 0x07)
        await ClockCycles(dut.clk, 280 * CLK_MHZ // 50)
    finally:
        running = False
        await eth_task

    assert not diff_invalid, "10BASE-T differential pair must never drive (1, 1)"
    assert not nlp_minus_high, "NLP- must remain 0 during positive NLP pulses"
    eth_start = next(i for i, p in enumerate(td_pairs) if p != (0, 0))
    exp_tx = [0x55, 0xD5, 0xAB, 0x42]
    for bi, byte_val in enumerate(exp_tx):
        for k in range(8):
            bit_val = (byte_val >> k) & 1
            b_off = eth_start + (bi * 8 + k) * ETH_BIT
            assert td_pairs[b_off : b_off + ETH_BIT] == eth_cell(bit_val)
    tp_start = eth_start + 32 * ETH_BIT
    assert td_pairs[tp_start : tp_start + 12] == [(1, 0)] * 12
    assert all(p == (0, 0) for p in td_pairs[tp_start + 12 :])

    assert len(nlp_widths) >= 2 and all(w == CLK_MHZ // 10 for w in nlp_widths), f"Expected 100 ns NLP pulses, got {nlp_widths} cycles"
    for i in range(1, len(nlp_widths)):
        assert (nlp_starts[i] - nlp_starts[i - 1]) == 49 + CLK_MHZ // 10
    b_ab = (await spi_xfer(spi, [CMD_POP_RX, 0x01, 0x00]))[-1]
    b_42 = (await spi_xfer(spi, [CMD_POP_RX, 0x01, 0x00]))[-1]
    assert [b_ab, b_42] == [0xAB, 0x42], f"Expected 10BASE-T RX [0xAB, 0x42], got {[hex(b_ab), hex(b_42)]}"
    assert await read_status(spi, STAT_STICKY_ERR) == 0

    # Part B: IEEE 1149.1 JTAG TAP Master (E0+E1 2x24) scanning IR=0x0E and 32-bit IDCODE=0x1BA00477
    await write_cfg(spi, CFG_RUN_MERGE, 0x00)
    await write_cfg(spi, CFG_UO_OUT_SEL0, 0x00, 0x01, 0x02)  # TMS, TDI, TCK
    await write_cfg(spi, CFG_ENG0_T0_LO, 3, 0)
    await write_cfg(spi, CFG_ENG0_T1_LO, 1, 0)
    await write_cfg(spi, CFG_ENG0_IN_MUX, 0x00)
    await write_cfg(spi, CFG_ENG0_CTRL_EV, 0x00)
    await write_cfg(spi, CFG_ENG0_MATCH_MODE, 0x00)
    await load_program(spi, load_verified_rules("jtag_tap_master"), bank=0)

    tap_state = 1  # Start in RTI
    ir_reg = 0x0F
    sh_reg = 0
    tdo_bit = 0
    prev_tck = 0
    tap_active = True

    def step_tap(tck, tms, tdi):
        nonlocal tap_state, ir_reg, sh_reg, tdo_bit, prev_tck
        if prev_tck == 0 and tck == 1:
            if tap_state == 0:
                tap_state = 1 if tms == 0 else 0
            elif tap_state == 1:
                tap_state = 2 if tms else 1
            elif tap_state == 2:
                tap_state = 9 if tms else 3
            elif tap_state == 3:
                sh_reg = 0x1BA00477 if ir_reg == 0x0E else 0xDEADBEEF
                tap_state = 5 if tms else 4
            elif tap_state == 4:
                sh_reg = ((tdi & 1) << 31) | (sh_reg >> 1)
                tap_state = 5 if tms else 4
            elif tap_state == 5:
                tap_state = 8 if tms else 6
            elif tap_state == 6:
                tap_state = 7 if tms else 6
            elif tap_state == 7:
                tap_state = 8 if tms else 4
            elif tap_state == 8:
                tap_state = 2 if tms else 1
            elif tap_state == 9:
                tap_state = 0 if tms else 10
            elif tap_state == 10:
                sh_reg = 0x01
                tap_state = 12 if tms else 11
            elif tap_state == 11:
                sh_reg = ((tdi & 1) << 3) | (sh_reg >> 1)  # 4-bit ARM IR
                tap_state = 12 if tms else 11
            elif tap_state == 12:
                tap_state = 15 if tms else 13
            elif tap_state == 13:
                tap_state = 14 if tms else 13
            elif tap_state == 14:
                tap_state = 15 if tms else 11
            elif tap_state == 15:
                ir_reg = sh_reg & 0x0F
                tap_state = 2 if tms else 1
        elif prev_tck == 1 and tck == 0:
            tdo_bit = sh_reg & 1
        prev_tck = tck
        return tdo_bit

    async def run_tap():
        while tap_active:
            await ClockCycles(dut.clk, 1)
            uo = int(dut.uo_out.value)
            dut.uio_in.value = step_tap((uo >> 4) & 1, (uo >> 2) & 1, (uo >> 3) & 1)

    await write_cfg(spi, CFG_ENG0_CNT_AUX, 0x33)  # auxCfg=3 (4 TMS nav bits), nCfg=3 (4-bit IR!)
    await write_cfg(spi, CFG_ENG0_CONST_CFG, 0x03)
    await spi_xfer(spi, [CMD_PUSH_TX, 0x00, 0x0E])

    tap_task = cocotb.start_soon(run_tap())
    try:
        await write_cfg(spi, CFG_RUN_MERGE, 0x11)
        await ClockCycles(dut.clk, 220)
        assert ir_reg == 0x0E and tap_state == 1
        ir_rx = (await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00]))[-1]
        assert ((ir_rx >> 4) & 0x0F) == 0x01, f"Expected 4-bit IR capture 0x01 in upper nibble, got {hex(ir_rx)}"

        await write_cfg(spi, CFG_RUN_MERGE, 0x10)
        await write_cfg(spi, CFG_ENG0_CNT_AUX, 0x27)
        await write_cfg(spi, CFG_ENG0_CONST_CFG, 0x01)
        await spi_xfer(spi, [CMD_PUSH_TX, 0x00, 0x00, 0x00, 0x00, 0x00])
        await write_cfg(spi, CFG_RUN_MERGE, 0x11)
        await ClockCycles(dut.clk, 500)
        assert tap_state == 1
    finally:
        tap_active = False
        await tap_task

    idcode = [(await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00]))[-1] for _ in range(4)]
    assert idcode == [0x77, 0x04, 0xA0, 0x1B], f"Expected ARM IDCODE bytes, got {[hex(x) for x in idcode]}"
    assert await read_status(spi, STAT_STICKY_ERR) == 0


@cocotb.test()
async def test_usb_dpll_turnaround_and_can_arb(dut):
    """Exercise 4-bank USB-LS fractional DPLL RX->ACK turnaround and CAN 2.0A open-drain stuffing + arb loss."""
    spi = await setup_dut(dut)

    # Part A: 4-Bank USB-LS Differential DPLL RX (E0+E1) -> evBus -> Differential ACK TX (E2+E3)
    await write_cfg(spi, CFG_ENG0_T0_LO, USB_BIT - 1, 0)
    await write_cfg(spi, CFG_ENG0_T1_LO, (USB_BIT - 1) // 2 - 1, 0)
    await write_cfg(spi, CFG_ENG0_CNT_AUX, 0x57)
    await write_cfg(spi, CFG_ENG0_CONST_CFG, 0x80)
    await write_cfg(spi, CFG_ENG0_IN_MUX, 0x10)
    await write_cfg(spi, CFG_ENG0_CTRL_EV, 0x00)
    await write_cfg(spi, CFG_ENG0_MATCH_MODE, 0x05)
    await load_program(spi, load_verified_rules("usb_ls_dpll_rx"), bank=0)

    await write_cfg(spi, CFG_UO_OUT_SEL0, 0x06, 0x07)
    b2 = 0x60
    await write_cfg(spi, b2 + 0x00, USB_BIT - 2, 0)
    await write_cfg(spi, b2 + 0x02, 2 * USB_BIT - 1, 0)
    await write_cfg(spi, b2 + 0x04, 0x57)
    await write_cfg(spi, b2 + 0x07, 0x08)
    await load_program(spi, load_verified_rules("usb_ls_diff_tx"), bank=2)
    await spi_xfer(spi, [CMD_PUSH_TX, 0x02, 0x80, 0xD2])

    dut.uio_in.value = 0x01  # Idle J (D-=1, D+=0)
    await write_cfg(spi, CFG_RUN_MERGE, 0x35)
    await ClockCycles(dut.clk, 8)

    raw_bits = [(b >> i) & 1 for b in (0x80, 0xE1, 0xFF, 0x55) for i in range(8)]
    stuffed = []
    ones = 0
    for b in raw_bits:
        stuffed.append(b)
        if b == 1:
            ones += 1
            if ones == 6:
                stuffed.append(0)
                ones = 0
        else:
            ones = 0
    cur_j = True
    syms = []
    for b in stuffed:
        if b == 0:
            cur_j = not cur_j
        syms.append((1, 0) if cur_j else (0, 1))
    syms.extend([(0, 0), (0, 0), (1, 0), (1, 0)])

    tx_pairs = []
    rx_dm_log = []
    rec = True

    async def sample_usb():
        while rec:
            await ClockCycles(dut.clk, 1)
            uo = int(dut.uo_out.value)
            tx_pairs.append(((uo >> 2) & 1, (uo >> 3) & 1))
            rx_dm_log.append(int(dut.uio_in.value) & 0x03)

    samp_task = cocotb.start_soon(sample_usb())
    try:
        for sym_idx, (dm, dp) in enumerate(syms):
            dut.uio_in.value = (dp << 1) | dm
            # 1.5 Mbit/s is 33.33 cycles at 50 MHz and exactly 40 at 60 MHz
            await ClockCycles(dut.clk, USB_BIT + (CLK_MHZ == 50 and sym_idx % 3 == 2))
        dut.uio_in.value = 0x01
        await ClockCycles(dut.clk, 750 * CLK_MHZ // 50)
    finally:
        rec = False
        await samp_task

    se0_to_j_idx = next(
        i for i in range(1, len(rx_dm_log)) if rx_dm_log[i - 1] == 0x00 and rx_dm_log[i] == 0x01
    )
    rx_usb = [(await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00]))[-1] for _ in range(3)]
    assert rx_usb == [0xE1, 0xFF, 0x55], f"USB DPLL RX mismatch: {[hex(x) for x in rx_usb]}"
    assert (1, 1) not in tx_pairs
    first_k = tx_pairs.index((0, 1))
    # USB inter-packet delay: at least 2 bit times (66.7 cycles at 50 MHz) after the host's EOP, at most 6.5
    assert 2 * CLK_HZ / 1.5e6 <= (first_k - se0_to_j_idx) <= 6.5 * CLK_HZ / 1.5e6, f"Bad USB turnaround: {first_k - se0_to_j_idx}"
    assert all(p == (0, 0) for p in tx_pairs[se0_to_j_idx:first_k - 1]), "TX drove the lines during the turnaround"
    dec_bits = []
    pos = first_k + 16
    prev = (1, 0)
    while pos < len(tx_pairs) and tx_pairs[pos] != (0, 0):
        sym = tx_pairs[pos]
        dec_bits.append(1 if sym == prev else 0)
        prev = sym
        pos += USB_BIT
    ack = [sum(dec_bits[bi * 8 + k] << k for k in range(8)) for bi in range(len(dec_bits) // 8)]
    assert ack == [0x80, 0xD2], f"USB Diff ACK mismatch: {[hex(x) for x in ack]}"
    se0_start = tx_pairs.index((0, 0), first_k)
    se0_end = next(i for i in range(se0_start, len(tx_pairs)) if tx_pairs[i] != (0, 0))
    assert (se0_end - se0_start) == 2 * USB_BIT
    assert tx_pairs[se0_end] == (1, 0)
    j_end = next(i for i in range(se0_end, len(tx_pairs)) if tx_pairs[i] != (1, 0))
    assert USB_BIT - 1 <= j_end - se0_end <= USB_BIT + 1, f"J after EOP lasted {j_end - se0_end} cycles"
    assert all(p == (0, 0) for p in tx_pairs[j_end:]), "TX didn't release the lines after the packet"

    # Part B: CAN 2.0A Open-Drain TX (1x48) + 12-bit bus-idle + 5-Same-Bit Stuffing + Multi-Byte Arb Drain
    await write_cfg(spi, CFG_RUN_MERGE, 0x00)
    await write_cfg(spi, CFG_RUN_MERGE, 0x70)
    await write_cfg(spi, CFG_OD_MASK, 0x01)
    await write_cfg(spi, CFG_UIO_OUT_SEL0, 0x00)
    await write_cfg(spi, CFG_ENG0_T0_LO, 7, 0)
    await write_cfg(spi, CFG_ENG0_T1_LO, 3, 0)
    await write_cfg(spi, CFG_ENG0_CNT_AUX, 0x37)
    await write_cfg(spi, CFG_ENG0_IN_MUX, 0x00)
    await write_cfg(spi, CFG_ENG0_CTRL_EV, 0x80)
    await write_cfg(spi, CFG_ENG0_MATCH_MODE, 0x04)
    await load_program(spi, load_verified_rules("can_20a_tx_arb"), bank=0)

    await spi_xfer(spi, [CMD_PUSH_TX, 0x00, 0x00, 0xFF, 0x5A])
    dut.i2c_sda_slave_o.value = 0  # hold dominant busy across write_cfg and 12 cycles after
    dut.i2c_scl_slave_o.value = 1
    dut.i2c_bus_en.value = 1
    await ClockCycles(dut.clk, 6)

    bus_log = []
    can_rec = True

    async def monitor_can():
        cyc = 0
        while can_rec:
            await ClockCycles(dut.clk, 1)
            cyc += 1
            if cyc == 12:
                dut.i2c_sda_slave_o.value = 1
            assert (int(dut.uio_oe.value) & int(dut.uio_out.value) & 0x01) == 0
            bus_log.append(int(dut.i2c_sda_bus.value))

    await write_cfg(spi, CFG_RUN_MERGE, 0x71)
    can_task = cocotb.start_soon(monitor_can())
    try:
        await ClockCycles(dut.clk, 770)
    finally:
        can_rec = False
        await can_task
        dut.i2c_sda_slave_o.value = 1

    sof = bus_log.index(0, 12)
    assert sof - 12 >= 144, f"CAN SOF violated 12-bit bus-idle wait: sof={sof}"
    raw_can = []
    pos = sof
    while pos < len(bus_log):
        cur = bus_log[pos]
        end = pos
        while end < len(bus_log) and bus_log[end] == cur:
            end += 1
        if end == len(bus_log):
            break
        run_len = end - pos
        assert (run_len % 12) == 0, f"CAN bit run {run_len} cycles is not an exact multiple of 12"
        raw_can.extend([cur] * (run_len // 12))
        pos = end
    assert raw_can[0] == 0
    unstuffed = []
    prev_b, same_cnt, skip = 0, 1, False
    for b in raw_can[1:]:
        if skip:
            assert b != prev_b
            prev_b, same_cnt, skip = b, 1, False
            continue
        unstuffed.append(b)
        if b == prev_b:
            same_cnt += 1
            if same_cnt == 5:
                skip = True
        else:
            prev_b, same_cnt = b, 1
        if len(unstuffed) == 24:
            break
    can_bytes = [sum(unstuffed[i * 8 + (7 - k)] << k for k in range(8)) for i in range(3)]
    assert can_bytes == [0x00, 0xFF, 0x5A], f"CAN decoded bytes mismatch: {[hex(x) for x in can_bytes]}"

    # Arbitration loss test: hold bus dominant 24 cycles first to prove real 12-bit bus-idle wait,
    # then drive a 3-byte frame [0x55, 0xAA, 0x0F] vs a 40-bit competing node frame.
    await write_cfg(spi, CFG_RUN_MERGE, 0x70)
    await write_cfg(spi, CFG_CLEAR_IRQ, 0x0F)
    await spi_xfer(spi, [CMD_PUSH_TX, 0x00, 0x55, 0xAA, 0x0F])
    dut.i2c_sda_slave_o.value = 0  # bus initially busy (dominant)
    await ClockCycles(dut.clk, 6)

    winner_bits = [0] + [1, 0, 1, 1, 0, 1, 0, 0, 1, 1] * 4
    arb_cycle = 0
    idle_release_cycle = 24
    first_oe_cycle = None
    since_sof = -1
    arb_released = True
    saw_late_drive = False
    arb_active = True

    async def inject_arb_loss():
        nonlocal arb_cycle, first_oe_cycle, since_sof, arb_released, saw_late_drive
        while arb_active:
            await ClockCycles(dut.clk, 1)
            arb_cycle += 1
            oe_now = int(dut.uio_oe.value) & 0x01
            if arb_cycle < idle_release_cycle:
                dut.i2c_sda_slave_o.value = 0
                assert oe_now == 0, "CAN drove bus while dominant busy before idle release"
                continue
            if arb_cycle == idle_release_cycle:
                dut.i2c_sda_slave_o.value = 1
            if first_oe_cycle is None and oe_now != 0:
                first_oe_cycle = arb_cycle
                since_sof = 0
            elif since_sof >= 0:
                since_sof += 1
            bit_slot = since_sof // 12 if since_sof >= 0 else -1
            if 2 <= bit_slot < len(winner_bits):
                dut.i2c_sda_slave_o.value = winner_bits[bit_slot]
            else:
                dut.i2c_sda_slave_o.value = 1
            if since_sof >= 36 and oe_now != 0:
                arb_released = False
                saw_late_drive = True

    await write_cfg(spi, CFG_RUN_MERGE, 0x71)
    arb_task = cocotb.start_soon(inject_arb_loss())
    try:
        await ClockCycles(dut.clk, 950)
    finally:
        arb_active = False
        await arb_task
        dut.i2c_sda_slave_o.value = 1
        dut.i2c_bus_en.value = 0

    assert first_oe_cycle is not None, "CAN never transmitted SOF after bus became idle"
    assert (first_oe_cycle - idle_release_cycle) >= 144, (
        f"CAN violated 12-bit continuous recessive idle wait: {first_oe_cycle - idle_release_cycle} cycles"
    )
    assert since_sof >= len(winner_bits) * 12 + 200, "Did not observe >=200 idle cycles after winning frame"
    assert arb_released and not saw_late_drive, "Expected permanent open-drain release & TX drain on CAN arb loss"
    assert (await read_status(spi, STAT_IRQ_STICKY) & 0x01) == 0x01
    assert await read_status(spi, STAT_ENG0_STATE) == 0
    assert await read_status(spi, STAT_STICKY_ERR) == 0
    # Verify E0's 8-deep TX FIFO is truly empty (0 leftover bytes): 7 pushes leave txReady=1, 8th fills it (txReady=0).
    await write_cfg(spi, CFG_RUN_MERGE, 0x70)
    await spi_xfer(spi, [CMD_PUSH_TX, 0x00] + [0x10 + i for i in range(7)])
    assert (await read_status(spi, STAT_FIFO_FLAGS) & 0x01) == 0x01, "Expected 1 free slot after 7 pushes into drained E0 TX FIFO"
    await spi_xfer(spi, [CMD_PUSH_TX, 0x00, 0x77])
    assert (await read_status(spi, STAT_FIFO_FLAGS) & 0x01) == 0x00, "Expected E0 TX FIFO full after 8th push"
    assert await read_status(spi, STAT_STICKY_ERR) == 0


@cocotb.test()
async def test_v13_hardware_crc_stretch_goals(dut):
    """Exercise v1.3 E0 hardware Ethernet FCS-32 (10BASE-T TX) and reflected Modbus RTU CRC-16 TX."""
    import zlib
    spi = await setup_dut(dut)

    # Part A: 10BASE-T Ethernet + Hardware E0 FCS-32 TX (2x24) sending b"Hi"
    await write_cfg(spi, CFG_UO_OUT_SEL0, 0x00, 0x01)
    await write_cfg(spi, CFG_CRC_CTRL, 0x0B)  # crcInitOnes=1, crcXorout=1, crc32Mode=1
    await write_cfg(spi, CFG_ENG0_T0_LO, ETH_T0, 0)
    await write_cfg(spi, CFG_ENG0_T1_LO, ETH_T1, 0)
    await write_cfg(spi, CFG_ENG0_CNT_AUX, 0x37)
    await write_cfg(spi, CFG_ENG0_CONST_CFG, 0xD5)
    await write_cfg(spi, CFG_ENG0_CTRL_EV, 0x00)
    await load_program(spi, load_verified_rules("eth_10baset_fcs32_tx"), bank=0)

    # Pre-load payload while halted (40 cyc/byte < 80 cyc/byte Host SPI)
    await spi_xfer(spi, [CMD_PUSH_TX, 0x00, 0x48, 0x69])
    td_pairs = []
    rec = True

    async def sample_td():
        while rec:
            await ClockCycles(dut.clk, 1)
            uo = int(dut.uo_out.value)
            td_p = (uo >> 2) & 1
            td_m = (uo >> 3) & 1
            assert not (td_p == 1 and td_m == 1)
            td_pairs.append((td_p, td_m))

    td_task = cocotb.start_soon(sample_td())
    try:
        await write_cfg(spi, CFG_RUN_MERGE, 0x11)
        await ClockCycles(dut.clk, 360 * CLK_MHZ // 50)
    finally:
        rec = False
        await td_task

    exp_fcs = list(zlib.crc32(b"Hi").to_bytes(4, "little"))
    exp_wire = [0xD5, 0x48, 0x69] + exp_fcs
    eth_start = next(i for i, p in enumerate(td_pairs) if p != (0, 0))
    for bi, byte_val in enumerate(exp_wire):
        for k in range(8):
            bit_val = (byte_val >> k) & 1
            b_off = eth_start + (bi * 8 + k) * ETH_BIT
            assert td_pairs[b_off : b_off + ETH_BIT] == eth_cell(bit_val)
    tp_start = eth_start + 56 * ETH_BIT
    assert td_pairs[tp_start : tp_start + 12] == [(1, 0)] * 12
    assert all(p == (0, 0) for p in td_pairs[tp_start + 12 :])
    assert await read_status(spi, STAT_STICKY_ERR) == 0

    # Part B: Modbus RTU 8N2 UART + Hardware Reflected CRC-16 TX (1x12)
    await write_cfg(spi, CFG_RUN_MERGE, 0x00)
    await write_cfg(spi, CFG_UO_OUT_SEL0, 0x00)
    await write_cfg(spi, CFG_CRC_POLY_LO, 0x01, 0xA0, 0x05)  # poly=0xA001, init_ones=1, reflect=1
    await write_cfg(spi, CFG_ENG0_T0_LO, 15, 0, 31, 0)        # 16 cycles/bit, two stop bits
    await write_cfg(spi, CFG_ENG0_CNT_AUX, 0x17)              # auxCfg=1 (2 CRC bytes), nCfg=7
    await write_cfg(spi, CFG_ENG0_CTRL_EV, 0x00)
    await load_program(spi, load_verified_rules("modbus_crc16_tx"), bank=0)

    await write_cfg(spi, CFG_RUN_MERGE, 0x01)
    await ClockCycles(dut.clk, 10)
    assert int(dut.uart_tx_pin.value) == 1
    uart_sink = UartSink(dut.uart_tx_pin, baud=CLK_HZ // 16, bits=8, stop_bits=2)  # attach after the line idles high

    await spi_xfer(spi, [CMD_PUSH_TX, 0x00, 0x01, 0x03, 0x00, 0x00])
    rx = bytearray()
    while len(rx) < 6:
        rx.extend(await with_timeout(uart_sink.read(), 200, "us"))
    assert list(rx) == [0x01, 0x03, 0x00, 0x00, 0xF1, 0xD8], f"Modbus RTU mismatch: {[hex(x) for x in rx]}"
    assert await read_status(spi, STAT_STICKY_ERR) == 0


@cocotb.test()
async def test_streaming_burst_spi_and_e0_8deep_fifo(dut):
    spi = await setup_dut(dut)

    # 1. Verify E0 8-deep TX FIFO vs E1 4-deep TX FIFO and burst 8 BCLK-locked I2S bytes
    await write_cfg(spi, CFG_UO_OUT_SEL0, 0x00, 0x01, 0x02)  # SD=uo[2], BCLK=uo[3], LRCLK=uo[4]
    await write_cfg(spi, CFG_ENG0_T0_LO, 1, 0)               # 2 cyc/half-bit (4 cyc/bit)
    await write_cfg(spi, CFG_ENG0_CNT_AUX, 0x07)
    await write_cfg(spi, CFG_ENG0_CTRL_EV, 0x80)             # msb_first=1
    await load_program(spi, load_verified_rules("i2s_stereo_tx"), bank=0)

    burst = [0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77, 0x88]
    await spi_xfer(spi, [CMD_PUSH_TX, 0x00] + burst[:4])
    assert (await read_status(spi, STAT_FIFO_FLAGS) & 0x01) == 0x01  # E0 still has 4 free slots
    await spi_xfer(spi, [CMD_PUSH_TX, 0x01, 0xAA, 0xBB, 0xCC, 0xDD])
    assert (await read_status(spi, STAT_FIFO_FLAGS) & 0x02) == 0x00  # E1 full at 4 bytes
    await spi_xfer(spi, [CMD_PUSH_TX, 0x00] + burst[4:])
    assert (await read_status(spi, STAT_FIFO_FLAGS) & 0x01) == 0x00  # E0 full at 8 bytes
    assert await read_status(spi, STAT_STICKY_ERR) == 0

    i2s_bits = []
    i2s_lr = []
    rec_i2s = True

    async def sample_i2s():
        prev_bclk = 0
        while rec_i2s:
            await ClockCycles(dut.clk, 1)
            uo = int(dut.uo_out.value)
            sd = (uo >> 2) & 1
            bclk = (uo >> 3) & 1
            lrclk = (uo >> 4) & 1
            if prev_bclk == 0 and bclk == 1:
                i2s_bits.append(sd)
                i2s_lr.append(lrclk)
            prev_bclk = bclk

    i2s_task = cocotb.start_soon(sample_i2s())
    try:
        await write_cfg(spi, CFG_RUN_MERGE, 0x01)
        await ClockCycles(dut.clk, 360)
    finally:
        rec_i2s = False
        await i2s_task

    assert len(i2s_bits) == 64, f"Expected 64 I2S bits, got {len(i2s_bits)}"
    for bi in range(8):
        assert i2s_lr[bi * 8 : (bi + 1) * 8] == [bi & 1] * 8
    got_i2s = [
        sum(i2s_bits[bi * 8 + k] << (7 - k) for k in range(8))
        for bi in range(8)
    ]
    assert got_i2s == burst, f"8-byte I2S burst mismatch: {[hex(b) for b in got_i2s]}"
    assert await read_status(spi, STAT_STICKY_ERR) == 0

    # 2. Verify streaming single-transaction CMD_POP_RX (4 bytes in one CS_N low pulse)
    await write_cfg(spi, CFG_RUN_MERGE, 0x00)
    await write_cfg(spi, CFG_UO_OUT_SEL0, 0x00, 0x01, 0x02)
    await write_cfg(spi, CFG_ENG0_T0_LO, 5, 0)
    await write_cfg(spi, CFG_ENG0_CNT_AUX, 0x07)
    await write_cfg(spi, CFG_ENG0_IN_MUX, 0x00)
    await write_cfg(spi, CFG_ENG0_CTRL_EV, 0x80)
    await load_program(spi, load_verified_rules("spi_master_mode0"), bank=0)

    loop_bytes = [0xC1, 0xC2, 0xC3, 0xC4]
    loop_on = True

    async def spi_loopback():
        while loop_on:
            await ClockCycles(dut.clk, 1)
            dut.uio_in.value = (int(dut.uo_out.value) >> 2) & 1

    loop_task = cocotb.start_soon(spi_loopback())
    try:
        await spi_xfer(spi, [CMD_PUSH_TX, 0x00] + loop_bytes)
        await write_cfg(spi, CFG_RUN_MERGE, 0x01)
        await ClockCycles(dut.clk, 650)
    finally:
        loop_on = False
        await loop_task

    assert (await read_status(spi, STAT_FIFO_FLAGS) & 0x10) == 0x10
    got_burst = await pop_rx_burst(spi, 0, 4)
    assert got_burst == loop_bytes, f"pop_rx_burst mismatch: {[hex(b) for b in got_burst]}"
    assert (await read_status(spi, STAT_FIFO_FLAGS) & 0x10) == 0x00
    assert await read_status(spi, STAT_STICKY_ERR) == 0


@cocotb.test()
async def test_usb_ls_full_transaction_with_hardware_crc16(dut):
    """4-bank USB-LS DATA0 + hardware reflected CRC-16/USB TX (E0+E1) -> DPLL RX (E2+E3)."""
    spi = await setup_dut(dut)

    await write_cfg(spi, CFG_UO_OUT_SEL0, 0x00, 0x01)
    await write_cfg(spi, CFG_CRC_POLY_LO, 0x01, 0xA0, 0x07)  # poly=0xA001, initOnes=1, xorout=1, reflect=1
    await write_cfg(spi, CFG_ENG0_T0_LO, USB_BIT - 2, 0)     # every bit is T0 + 2 = T1 + 1 cycles
    await write_cfg(spi, CFG_ENG0_T1_LO, USB_BIT - 1, 0)
    await write_cfg(spi, CFG_ENG0_CNT_AUX, 0x57)
    await write_cfg(spi, CFG_ENG0_CONST_CFG, 0xC3)           # USB DATA0 PID
    await write_cfg(spi, CFG_ENG0_CTRL_EV, 0x00)
    await write_cfg(spi, CFG_ENG0_MATCH_MODE, 0x08)          # phase_key_mode=1
    await load_program(spi, load_verified_rules("usb_ls_data_crc16_tx"), bank=0)

    b2 = 0x60
    await write_cfg(spi, b2 + 0x00, USB_BIT - 1, 0)
    await write_cfg(spi, b2 + 0x02, (USB_BIT - 1) // 2 - 1, 0)
    await write_cfg(spi, b2 + 0x04, 0x57)
    await write_cfg(spi, b2 + 0x05, 0x80)
    await write_cfg(spi, b2 + 0x06, 0x10)
    await write_cfg(spi, b2 + 0x07, 0x00)
    await write_cfg(spi, b2 + 0x0A, 0x05)                    # sr_eq_mode=1, nrzi_rx_mode=1
    await load_program(spi, load_verified_rules("usb_ls_dpll_rx"), bank=2)

    loop_on = True
    diff_log = []

    async def diff_loopback():
        while loop_on:
            await ClockCycles(dut.clk, 1)
            pair = (int(dut.uo_out.value) >> 2) & 0x03
            dut.uio_in.value = pair
            diff_log.append((pair & 1, (pair >> 1) & 1))

    loop_task = cocotb.start_soon(diff_loopback())
    try:
        await write_cfg(spi, CFG_RUN_MERGE, 0x35)            # E0+E1 TX, E2+E3 RX
        await ClockCycles(dut.clk, 20)
        # Non-palindromic 2-byte payload [0x37, 0xFF] exercises udtx_data_next_byte + cross-boundary stuffing;
        # CRC-16/USB([0x37, 0xFF]) = 0x3FA8 -> Lo=0xA8, Hi=0x3F
        await spi_xfer(spi, [CMD_PUSH_TX, 0x00, 0x37, 0xFF])
        await ClockCycles(dut.clk, 700 * CLK_MHZ // 50)
        assert (await read_status(spi, STAT_FIFO_FLAGS) & 0x40) == 0x40
        pid = (await pop_rx_burst(spi, 2, 1))[0]
        assert pid == 0xC3, f"Expected DATA0 PID 0xC3, got {hex(pid)}"
        await ClockCycles(dut.clk, 1100 * CLK_MHZ // 50)
    finally:
        loop_on = False
        await loop_task

    active_start = diff_log.index((1, 0))
    assert (1, 1) not in diff_log[active_start:]
    se0_start = diff_log.index((0, 0), active_start)
    se0_end = next(i for i in range(se0_start, len(diff_log)) if diff_log[i] != (0, 0))
    assert (se0_end - se0_start) == 2 * USB_BIT
    assert diff_log[se0_end] == (1, 0)
    # SYNC, PID, payload and CRC bits all last USB_BIT cycles: every run of one symbol is a whole number of bits
    first_k = diff_log.index((0, 1), active_start)
    runs, cur, n = [], diff_log[first_k], 0
    for p in diff_log[first_k:se0_start]:
        if p == cur:
            n += 1
        else:
            runs.append(n)
            cur, n = p, 1
    runs.append(n)
    runs[-1] += 1                       # the last CRC bit is one cycle short: SE0 starts on its timer
    assert all(r % USB_BIT == 0 for r in runs), f"bit cells not {USB_BIT} cycles: runs {runs}"

    assert (await read_status(spi, STAT_FIFO_FLAGS) & 0x40) == 0x40
    pkt = await pop_rx_burst(spi, 2, 4)
    assert pkt == [0x37, 0xFF, 0xA8, 0x3F], f"USB DATA0+CRC16 mismatch: {[hex(x) for x in pkt]}"
    assert (await read_status(spi, STAT_FIFO_FLAGS) & 0x40) == 0x00
    assert await read_status(spi, STAT_STICKY_ERR) == 0


@cocotb.test()
async def test_v14_hw_upgrades(dut):
    """Verify v1.4 RTL upgrades: Version ID, merge write-lock, W1C IrqSticky, FlushFifo, UioIn, OffEvPinSel, EvCnt."""
    from host.matchwire_sdk import pack_key, pack_rule, EvOutOp, FifoOp, SrOp

    spi = await setup_dut(dut)

    # 1. Read-only Version + live 2-FF UioIn pin readback
    assert await read_status(spi, STAT_VERSION) == 0x14
    dut.uio_in.value = 0xA5
    await ClockCycles(dut.clk, 3)
    assert await read_status(spi, STAT_UIO_IN) == 0xA5
    dut.uio_in.value = 0x00

    # 2. Unbypassable RUN_MERGE write-lock
    await load_program(spi, [pack_rule(*pack_key(state=0), next_state=0)], bank=0)
    await write_cfg(spi, CFG_RUN_MERGE, 0x11)
    await ClockCycles(dut.clk, 2)
    assert await read_status(spi, STAT_RUN_WDOG) == 0x01

    await write_cfg(spi, CFG_RUN_MERGE, 0x01)  # illegal live un-merge
    assert (await read_status(spi, STAT_STICKY_ERR) & 0x80) == 0x80
    assert await read_status(spi, STAT_RUN_WDOG) == 0x01
    await write_cfg(spi, CFG_CLEAR_STICKY, 0x01)

    await write_cfg(spi, CFG_RUN_MERGE, 0x00)  # legal atomic halt + un-merge
    assert (await read_status(spi, STAT_STICKY_ERR) & 0x80) == 0x00
    await write_cfg(spi, CFG_RUN_MERGE, 0x02)  # E1 running alone
    await write_cfg(spi, CFG_RUN_MERGE, 0x11)  # illegal steal of running E1 bank
    assert (await read_status(spi, STAT_STICKY_ERR) & 0x80) == 0x80
    await write_cfg(spi, CFG_CLEAR_STICKY, 0x01)
    await write_cfg(spi, CFG_RUN_MERGE, 0x00)

    # 3. Explicit FlushFifo (TX + RX) + W1C IrqSticky + OffEvPinSel (4-input engine) + EvCnt
    await write_cfg(spi, CFG_ENG0_CONST_CFG, 0x5C)
    await write_cfg(spi, CFG_ENG0_IN_MUX, 0x10)      # inA=uio[0], inB=uio[1]
    await write_cfg(spi, CFG_ENG0_EV_PIN_SEL, 0x32)  # ev_in0=uio[2], ev_in1=uio[3]
    await write_cfg(spi, CFG_ENG0_CTRL_EV, 0x00)
    await load_program(
        spi,
        [
            pack_rule(
                *pack_key(state=0, in_a=1, in_b=0, ev_in=2),
                next_state=1,
                sr=SrOp.LOAD_CONST,
                fifo=FifoOp.PUSH_RX,
                ev_out=EvOutOp.FIRE_EV0,
            ),
            pack_rule(*pack_key(state=1, tx_valid=1), next_state=1, fifo=FifoOp.POP_TX, ev_out=EvOutOp.FIRE_EV0),
            pack_rule(*pack_key(state=1, tx_valid=0), next_state=2, ev_out=EvOutOp.FIRE_HOST_IRQ),
            pack_rule(*pack_key(state=2), next_state=2),
        ],
        bank=0,
    )

    await spi_xfer(spi, [CMD_PUSH_TX, 0x00, 1, 2, 3, 4, 5, 6, 7, 8])
    assert (await read_status(spi, STAT_FIFO_FLAGS) & 0x01) == 0x00
    await write_cfg(spi, CFG_FLUSH_FIFO, 0x01)
    assert (await read_status(spi, STAT_FIFO_FLAGS) & 0x01) == 0x01
    assert await read_status(spi, STAT_STICKY_ERR) == 0x00

    await write_cfg(spi, CFG_EV_CNT_CTRL, 0x88)
    await write_cfg(spi, CFG_EV_CNT_CTRL, 0x08)
    await spi_xfer(spi, [CMD_PUSH_TX, 0x00, 0xAA, 0xBB])
    await write_cfg(spi, CFG_RUN_MERGE, 0x01)
    await ClockCycles(dut.clk, 3)
    assert await read_status(spi, STAT_ENG0_STATE) == 0

    dut.uio_in.value = 0x09  # uio[3:0]=1001 => inA=1, inB=0, ev_in=2'b10
    await ClockCycles(dut.clk, 12)
    assert await read_status(spi, STAT_ENG0_STATE) == 2
    assert await read_status(spi, STAT_EV_CNT_LO) == 3
    assert await read_status(spi, STAT_EV_CNT_HI) == 0

    assert await read_status(spi, STAT_IRQ_STICKY) == 0x01
    assert int(dut.host_irq.value) == 1
    await write_cfg(spi, CFG_CLEAR_STICKY, 0x01)
    assert await read_status(spi, STAT_IRQ_STICKY) == 0x01
    await write_cfg(spi, CFG_CLEAR_IRQ, 0x02)
    assert await read_status(spi, STAT_IRQ_STICKY) == 0x01
    await write_cfg(spi, CFG_CLEAR_IRQ, 0x01)
    assert await read_status(spi, STAT_IRQ_STICKY) == 0x00

    assert (await read_status(spi, STAT_FIFO_FLAGS) & 0x10) == 0x10
    assert int(dut.host_irq.value) == 1
    await write_cfg(spi, CFG_FLUSH_FIFO, 0x10)
    assert (await read_status(spi, STAT_FIFO_FLAGS) & 0x10) == 0x00
    assert int(dut.host_irq.value) == 0
    assert await read_status(spi, STAT_STICKY_ERR) == 0x00


@cocotb.test()
async def test_spi_slave_cs_with_cocotbext(dut):
    """Exercise v1.4 OffEvPinSel CS_N-gated SPI Slave Mode 0 against 3rd-party cocotbext-spi SpiMaster."""
    spi = await setup_dut(dut)
    await write_cfg(spi, CFG_OD_MASK, 0x00)
    await write_cfg(spi, CFG_UIO_OUT_SEL0, 0x00)        # uio[0] = E0.outA (MISO, push-pull w/ Hi-Z on CS_N=1)
    await write_cfg(spi, CFG_ENG0_IN_MUX, 0x21)         # inA = pin1 (uio[1]=MOSI), inB = pin2 (uio[2]=SCLK)
    await write_cfg(spi, CFG_ENG0_EV_PIN_SEL, 0xD3)     # ev0 = pin3 (uio[3]=CS_N), ev1 = evBus
    await write_cfg(spi, CFG_ENG0_CNT_AUX, 0x07)        # 8 bits
    await write_cfg(spi, CFG_ENG0_CONST_CFG, 0x55)      # idle fallback MISO byte
    await write_cfg(spi, CFG_ENG0_CTRL_EV, 0x80)        # MSB-first
    await load_program(spi, load_verified_rules("spi_slave_cs_mode0"), rules_per_bank=12)

    dut.spi_proto_en.value = 1
    try:
        pspi_bus = SpiBus.from_prefix(dut, "pspi", cs_name="cs_n")
        pspi = SpiMaster(
            pspi_bus,
            SpiConfig(
                word_width=8,
                sclk_freq=2.5e6,
                cpol=False,
                cpha=False,
                msb_first=True,
                cs_active_low=True,
                frame_spacing_ns=100,
            ),
        )
        await write_cfg(spi, CFG_RUN_MERGE, 0x01)
        await ClockCycles(dut.clk, 6)
        assert (int(dut.uio_oe.value) & 0x01) == 0, "MISO must be Hi-Z while CS_N=1"

        # Deterministic 2-byte full-duplex burst with CS_N held low across both bytes
        await spi_xfer(spi, [CMD_PUSH_TX, 0x00, 0x3C, 0x95])
        pspi.write_nowait([0xA7], burst=True)
        await pspi.write([0x5B], burst=False)
        miso_got = list(await pspi.read())
        await ClockCycles(dut.clk, 6)

        assert miso_got == [0x3C, 0x95], f"Expected MISO [0x3C, 0x95], got {[hex(x) for x in miso_got]}"
        assert (int(dut.uio_oe.value) & 0x01) == 0, "MISO must return Hi-Z after CS_N deassert"
        assert await pop_rx_burst(spi, 0, 2) == [0xA7, 0x5B]
        assert (await read_status(spi, STAT_IRQ_STICKY) & 0x01) == 0x01
        await write_cfg(spi, CFG_CLEAR_IRQ, 0x01)

        # Randomized 4-byte full-duplex burst
        rng = random.Random(0x5A1E)
        tx_rand = [rng.randrange(256) for _ in range(4)]
        mosi_rand = [rng.randrange(256) for _ in range(4)]
        await spi_xfer(spi, [CMD_PUSH_TX, 0x00] + tx_rand)
        pspi.write_nowait(mosi_rand[:-1], burst=True)
        await pspi.write(mosi_rand[-1:], burst=False)
        miso_rand = list(await pspi.read())
        await ClockCycles(dut.clk, 6)

        assert miso_rand == tx_rand
        assert (int(dut.uio_oe.value) & 0x01) == 0
        assert await pop_rx_burst(spi, 0, 4) == mosi_rand

        # Separate 1-byte-per-CS frames: preloaded TX replies must NOT be dropped across CS_N deassertion
        await spi_xfer(spi, [CMD_PUSH_TX, 0x00, 0xA1, 0xB2])
        await pspi.write([0x11], burst=False)
        r1 = list(await pspi.read())
        await ClockCycles(dut.clk, 40)
        await pspi.write([0x22], burst=False)
        r2 = list(await pspi.read())
        assert r1 == [0xA1] and r2 == [0xB2], f"Queued reply byte lost across CS frames: r1={r1}, r2={r2}"
        await ClockCycles(dut.clk, 40)
        await pspi.write([0x33], burst=False)
        r3 = list(await pspi.read())
        assert r3 == [0x55], f"Expected constCfg fallback 0x55, got {r3}"
        await spi_xfer(spi, [CMD_PUSH_TX, 0x00, 0xC3])
        await pspi.write([0x44], burst=False)
        r4 = list(await pspi.read())
        assert r4 == [0xC3], f"Expected newly pushed 0xC3, got {r4}"
        assert await pop_rx_burst(spi, 0, 4) == [0x11, 0x22, 0x33, 0x44]
        assert await read_status(spi, STAT_STICKY_ERR) == 0
    finally:
        dut.spi_proto_en.value = 0


@cocotb.test()
async def test_i2s_rx_and_swd_master(dut):
    """Verify v1.4 OffEvPinSel Left-Justified I2S Stereo RX and 1x48 ARM SWD Master with HW parity."""
    spi = await setup_dut(dut)

    # Part A: E1 I2S Stereo TX -> E0 I2S Stereo RX (SD/BCLK/LRCLK looped back onto uio_in[2:0])
    b1 = 0x50
    await write_cfg(spi, CFG_UO_OUT_SEL0, 0x03, 0x04, 0x05)  # uo_out[2..4] = E1.{outA(SD),outB(BCLK),outC(LRCLK)}
    await write_cfg(spi, b1 + 0x00, 5, 0)
    await write_cfg(spi, b1 + 0x04, 0x07)
    await write_cfg(spi, b1 + 0x07, 0x80)
    await load_program(spi, load_verified_rules("i2s_stereo_tx"), rules_per_bank=12, bank=1)

    await write_cfg(spi, CFG_ENG0_IN_MUX, 0x10)      # inA=pin0(SD), inB=pin1(BCLK)
    await write_cfg(spi, CFG_ENG0_EV_PIN_SEL, 0xD2)  # ev0=pin2(LRCLK), ev1=evBus
    await write_cfg(spi, CFG_ENG0_CNT_AUX, 0x06)     # nCfg=6
    await write_cfg(spi, CFG_ENG0_CTRL_EV, 0x80)     # MSB-first
    await load_program(spi, load_verified_rules("i2s_stereo_rx"), rules_per_bank=12, bank=0)

    samples = [0xA5, 0x3C, 0xF0, 0x0F]
    await spi_xfer(spi, [CMD_PUSH_TX, 0x01] + samples)
    loop_active = True

    async def i2s_loopback():
        while loop_active:
            await RisingEdge(dut.clk)
            dut.uio_in.value = (int(dut.uo_out.value) >> 2) & 0x07

    loop_task = cocotb.start_soon(i2s_loopback())
    try:
        await write_cfg(spi, CFG_RUN_MERGE, 0x03)
        await ClockCycles(dut.clk, 550)
    finally:
        loop_active = False
        await loop_task

    assert await pop_rx_burst(spi, 0, 4) == samples
    assert (await read_status(spi, STAT_IRQ_STICKY) & 0x01) == 0x01
    assert await read_status(spi, STAT_STICKY_ERR) == 0

    # Part B: 1x48 ARM ADIv5 SWD Master (ADIv5 rising-edge target, ACK/WAIT/FAULT, RnW latch, aux count, line reset)
    await write_cfg(spi, CFG_RUN_MERGE, 0x00)
    await write_cfg(spi, CFG_RUN_MERGE, 0x70)
    await write_cfg(spi, CFG_FLUSH_FIFO, 0xFF)
    await write_cfg(spi, CFG_CLEAR_IRQ, 0x0F)
    await write_cfg(spi, CFG_OD_MASK, 0x00)
    await write_cfg(spi, CFG_UIO_OUT_SEL0, 0x00, 0x01)  # uio[0]=SWDIO, uio[1]=SWCLK
    await write_cfg(spi, CFG_ENG0_IN_MUX, 0x00)
    await write_cfg(spi, CFG_ENG0_CTRL_EV, 0x00)        # LSB-first
    await write_cfg(spi, CFG_ENG0_MATCH_MODE, 0x08)     # phaseKeyMode=1 (latches RnW & line-reset phase)
    await write_cfg(spi, CFG_ENG0_T0_LO, 4, 0)          # 5 cycles/half-bit
    await write_cfg(spi, CFG_ENG0_CNT_AUX, 0x37)        # auxCfg=3 (4 bytes/4-bit slices), nCfg=7
    await write_cfg(spi, CFG_CRC_POLY_LO, 0x01, 0x00, 0x04)  # poly=0x0001, crcReflect=1
    await load_program(spi, load_verified_rules("swd_master_1x48"), rules_per_bank=12, bank=0)

    async def run_swd_ops(tx_bytes, resps, run_cycles):
        phase = "WAIT_START"
        op_idx = 0
        bit_idx = 0
        hdr = 0
        wr_word = 0
        wr_par = -1
        prev_swclk = 0
        ones_run = 0
        lows_run = 0
        lrst_high = 0
        lrst_low = 0
        bad_drive = False
        contention = False
        obs_ops = []
        swd_active = True

        async def swd_target():
            nonlocal phase, op_idx, bit_idx, hdr, wr_word, wr_par, prev_swclk
            nonlocal ones_run, lows_run, lrst_high, lrst_low, bad_drive, contention
            dut.uio_in.value = 0x01
            while swd_active:
                await RisingEdge(dut.clk)
                uio_o = int(dut.uio_out.value)
                uio_e = int(dut.uio_oe.value)
                swclk = (uio_o >> 1) & 1
                swdio_o = uio_o & 1
                swdio_e = uio_e & 1
                rise = prev_swclk == 0 and swclk == 1
                prev_swclk = swclk
                if not rise:
                    continue
                if phase == "WAIT_START":
                    if swdio_e == 1 and swdio_o == 1:
                        if ones_run >= 50 or (op_idx < len(resps) and resps[op_idx][0] == "LRST"):
                            ones_run += 1
                        else:
                            phase = "HDR"
                            hdr = 1
                            bit_idx = 1
                    elif swdio_e == 1 and swdio_o == 0:
                        if ones_run >= 50:
                            lows_run += 1
                            if lows_run == 8:
                                lrst_high, lrst_low = ones_run, lows_run
                                obs_ops.append(("LRST", 0, 0, 0))
                                op_idx += 1
                                ones_run = 0
                                lows_run = 0
                        else:
                            ones_run = 0
                    else:
                        ones_run = 0
                elif phase == "HDR":
                    assert swdio_e == 1
                    hdr |= swdio_o << bit_idx
                    bit_idx += 1
                    if bit_idx == 8:
                        phase = "TRN1"
                        bit_idx = 0
                elif phase == "TRN1":
                    assert swdio_e == 0, "SWDIO must be Hi-Z on TRN1"
                    ack = resps[op_idx][1]
                    dut.uio_in.value = ack & 1  # ADIv5: target drives on SWCLK rise
                    phase = "ACK"
                    bit_idx = 0
                elif phase == "ACK":
                    assert swdio_e == 0
                    resp = resps[op_idx]
                    bit_idx += 1
                    if bit_idx < 3:
                        dut.uio_in.value = (resp[1] >> bit_idx) & 1
                    else:
                        is_read = bool((hdr >> 2) & 1)
                        if resp[1] != 1:
                            dut.uio_in.value = 1
                            obs_ops.append(("BAD_ACK", hdr, resp[1], 0))
                            op_idx += 1
                            phase = "BAD_END"
                        elif is_read:
                            dut.uio_in.value = resp[2] & 1
                            phase = "RD"
                            bit_idx = 0
                        else:
                            dut.uio_in.value = 1
                            phase = "TRN2"
                            bit_idx = 0
                            wr_word = 0
                elif phase == "BAD_END":
                    if swdio_e == 1:
                        bad_drive = True
                    phase = "WAIT_START"
                elif phase == "RD":
                    if swdio_e == 1:
                        contention = True
                    resp = resps[op_idx]
                    bit_idx += 1
                    if bit_idx < 32:
                        dut.uio_in.value = (resp[2] >> bit_idx) & 1
                    else:
                        par = (bin(resp[2] & 0xFFFFFFFF).count("1") & 1) ^ (1 if resp[3] else 0)
                        dut.uio_in.value = par
                        phase = "RDPAR"
                elif phase == "RDPAR":
                    if swdio_e == 1:
                        contention = True
                    dut.uio_in.value = 1
                    obs_ops.append(("RD", hdr, 0, 0))
                    op_idx += 1
                    phase = "END"
                elif phase == "TRN2":
                    assert swdio_e == 0, "SWDIO must be Hi-Z on TRN2"
                    phase = "WR"
                    bit_idx = 0
                elif phase == "WR":
                    assert swdio_e == 1
                    wr_word |= swdio_o << bit_idx
                    bit_idx += 1
                    if bit_idx == 32:
                        phase = "WRPAR"
                elif phase == "WRPAR":
                    assert swdio_e == 1
                    wr_par = swdio_o
                    obs_ops.append(("WR", hdr, wr_word, wr_par))
                    op_idx += 1
                    phase = "END_WR"
                elif phase == "END":
                    assert swdio_e == 0
                    phase = "WAIT_START"
                elif phase == "END_WR":
                    # no turnaround after a write: this edge is an idle cycle and must read 0,
                    # or the target takes it as the start bit of the next packet
                    assert swdio_e == 1 and swdio_o == 0, "SWDIO not driven low on the idle cycle after a write"
                    phase = "WAIT_START"

        t = cocotb.start_soon(swd_target())
        try:
            await spi_xfer(spi, [CMD_PUSH_TX, 0x00] + tx_bytes)
            await write_cfg(spi, CFG_RUN_MERGE, 0x71)
            await ClockCycles(dut.clk, run_cycles)
        finally:
            swd_active = False
            await t
            await write_cfg(spi, CFG_RUN_MERGE, 0x70)
        return obs_ops, lrst_high, lrst_low, bad_drive, contention

    dpidr = 0x2BA01477
    ops1, _, _, _, cont1 = await run_swd_ops([0xA5], [("RD", 1, dpidr, False)], 600)
    assert ops1 == [("RD", 0xA5, 0, 0)] and not cont1
    assert await pop_rx_burst(spi, 0, 4) == [0x77, 0x14, 0xA0, 0x2B]
    assert (await read_status(spi, STAT_IRQ_STICKY) & 0x01) == 0x00

    ops2, _, _, _, _ = await run_swd_ops([0xA5], [("RD", 1, dpidr, True)], 600)
    assert ops2 == [("RD", 0xA5, 0, 0)]
    assert await pop_rx_burst(spi, 0, 4) == [0x77, 0x14, 0xA0, 0x2B]
    assert (await read_status(spi, STAT_IRQ_STICKY) & 0x01) == 0x01
    await write_cfg(spi, CFG_CLEAR_IRQ, 0x01)

    wr_data = 0x5A3CC3A4
    wr_bytes = [0x81, 0xA4, 0xC3, 0x3C, 0x5A]
    ops3, _, _, _, _ = await run_swd_ops(wr_bytes, [("WR", 1, 0, False)], 600)
    assert ops3 == [("WR", 0x81, wr_data, bin(wr_data).count("1") & 1)]
    assert (await read_status(spi, STAT_FIFO_FLAGS) & 0x10) == 0x00, "An OK write must not push anything to RX"
    assert (await read_status(spi, STAT_IRQ_STICKY) & 0x01) == 0x00

    # Write with ACK=WAIT (0b010): no WDATA driven, its 4 data bytes are drained, the ACK byte is pushed and the
    # IRQ fires. The host then pops the ACK, clears the IRQ and retries with a read, as real software would.
    ops4, _, _, bad4, cont4 = await run_swd_ops(wr_bytes, [("WR", 2, 0, False)], 600)
    assert not bad4 and not cont4 and ops4 == [("BAD_ACK", 0x81, 2, 0)]
    assert (await read_status(spi, STAT_IRQ_STICKY) & 0x01) == 0x01
    assert (((await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00]))[-1]) >> 5) & 0x07 == 0x02
    await write_cfg(spi, CFG_CLEAR_IRQ, 0x01)
    ops4r, _, _, _, cont4r = await run_swd_ops([0xA5], [("RD", 1, 0x12345678, False)], 600)
    assert not cont4r and ops4r == [("RD", 0xA5, 0, 0)]
    assert await pop_rx_burst(spi, 0, 4) == [0x78, 0x56, 0x34, 0x12]
    assert await read_status(spi, STAT_STICKY_ERR) == 0

    # Read with ACK=FAULT (0b100): stops immediately, pushes ACK + IRQ
    ops4b, _, _, bad4b, cont4b = await run_swd_ops([0xA5], [("RD", 4, 0, False)], 500)
    assert not bad4b and not cont4b and ops4b == [("BAD_ACK", 0xA5, 4, 0)]
    assert (await read_status(spi, STAT_IRQ_STICKY) & 0x01) == 0x01
    assert (((await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00]))[-1]) >> 5) & 0x07 == 0x04
    await write_cfg(spi, CFG_CLEAR_IRQ, 0x01)

    # Two back-to-back queued reads: no bus contention. Eight RDATA bytes don't fit E0's 4-deep RX FIFO, so the
    # second word overflows and StickyErr[0] says so. The host has to pop each word before the next read ends.
    await write_cfg(spi, CFG_FLUSH_FIFO, 0xFF)
    ops5, _, _, _, cont5 = await run_swd_ops([0xA5, 0xA5], [("RD", 1, dpidr, False), ("RD", 1, 0xDEADBEEF, False)], 1250)
    assert not cont5 and ops5 == [("RD", 0xA5, 0, 0), ("RD", 0xA5, 0, 0)]
    assert (await read_status(spi, STAT_IRQ_STICKY) & 0x01) == 0x00
    assert (await read_status(spi, STAT_STICKY_ERR) & 0x01) == 0x01, "Expected the second queued read to overflow RX"
    assert await pop_rx_burst(spi, 0, 4) == [0x77, 0x14, 0xA0, 0x2B]
    await write_cfg(spi, CFG_CLEAR_STICKY, 0x00)

    # Write then read with no popping in between: the OK write leaves RX empty, so all 4 RDATA bytes fit
    await write_cfg(spi, CFG_FLUSH_FIFO, 0xFF)
    await write_cfg(spi, CFG_CLEAR_IRQ, 0x0F)
    await run_swd_ops(wr_bytes, [("WR", 1, 0, False)], 600)
    ops6, _, _, _, cont6 = await run_swd_ops([0xA5], [("RD", 1, dpidr, False)], 600)
    assert not cont6 and ops6 == [("RD", 0xA5, 0, 0)]
    assert await pop_rx_burst(spi, 0, 4) == [0x77, 0x14, 0xA0, 0x2B]
    assert (await read_status(spi, STAT_IRQ_STICKY) & 0x01) == 0x00
    assert await read_status(spi, STAT_STICKY_ERR) == 0

    # ADIv5 Line Reset (0x00) immediately followed by DPIDR Read (0xA5)
    await write_cfg(spi, CFG_FLUSH_FIFO, 0xFF)
    await write_cfg(spi, CFG_CLEAR_IRQ, 0x0F)
    ops7, lh7, ll7, _, cont7 = await run_swd_ops([0x00, 0xA5], [("LRST", 0, 0, False), ("RD", 1, dpidr, False)], 2000)
    assert not cont7 and ops7 == [("LRST", 0, 0, 0), ("RD", 0xA5, 0, 0)]
    assert lh7 >= 50 and ll7 >= 2
    assert await pop_rx_burst(spi, 0, 4) == [0x77, 0x14, 0xA0, 0x2B]
    assert (await read_status(spi, STAT_IRQ_STICKY) & 0x01) == 0x00
    assert await read_status(spi, STAT_STICKY_ERR) == 0


@cocotb.test()
async def test_swd_jtag_to_swd_switch_via_program_swap(dut):
    """SWJ-DP targets start in JTAG mode and ignore SWD until they see the JTAG-to-SWD select sequence
    (>= 50 ones, then 0xE79E LSB first) followed by a line reset. swd_master_1x48 has no room for the select
    sequence, so the host sends it with spi_master_mode0 (LSB first) on the same two pins, then swaps the SWD
    program back in. Without the sequence, a line reset plus DPIDR read gets no answer (ACK reads 0b111)."""
    spi = await setup_dut(dut)
    dpidr = 0x2BA01477
    tgt = {"mode": "JTAG", "ones": 0, "cand": None, "cand_n": 0, "active": True, "reads": 0}

    async def swj_dp_target():
        # SWDIO on uio[0] (host drives via E0.outA), SWCLK on uio[1]; the target samples and drives on SWCLK rise.
        prev = 0
        n = 0
        hdr = 0
        dut.uio_in.value = 0x01
        while tgt["active"]:
            await RisingEdge(dut.clk)
            uo, oe = int(dut.uio_out.value), int(dut.uio_oe.value)
            clk = (uo >> 1) & 1
            rise = prev == 0 and clk == 1
            prev = clk
            if not rise:
                continue
            drv, bit = oe & 1, uo & 1
            if tgt["mode"] in ("JTAG", "SELECTED") and n == 0:
                if not drv:
                    continue
                if tgt["mode"] == "JTAG":
                    if tgt["cand"] is not None:
                        tgt["cand"] |= bit << tgt["cand_n"]
                        tgt["cand_n"] += 1
                        if tgt["cand_n"] == 16:
                            tgt["mode"] = "SELECTED" if tgt["cand"] == 0xE79E else "JTAG"
                            tgt["cand"], tgt["ones"] = None, 0
                    elif bit:
                        tgt["ones"] += 1
                    else:
                        if tgt["ones"] >= 50:
                            tgt["cand"], tgt["cand_n"] = 0, 1  # this 0 is bit 0 of the candidate
                        tgt["ones"] = 0
                else:  # SELECTED: wait for a line reset (>= 50 ones, then >= 2 idle zeros)
                    if bit:
                        tgt["ones"] += 1
                        tgt["zeros"] = 0
                    else:
                        tgt["zeros"] = tgt.get("zeros", 0) + 1 if tgt["ones"] >= 50 else 0
                        if tgt["zeros"] >= 2:
                            tgt["mode"], tgt["ones"] = "SWD", 0
                        elif tgt["ones"] < 50:
                            tgt["ones"] = 0
                continue
            if tgt["mode"] != "SWD":
                continue
            # SWD mode: answer DP reads of DPIDR (0xA5); ignore idle low cycles before the start bit
            if n == 0:
                if drv and bit:
                    n, hdr = 1, 1
                continue
            n += 1
            if n <= 8:
                hdr |= bit << (n - 1)
                continue
            if 9 <= n <= 11:
                assert not drv, f"SWD target contention on ACK cycle n={n}"
                dut.uio_in.value = (0b001 >> (n - 9)) & 1 if hdr == 0xA5 else 1
                continue
            if hdr != 0xA5:
                n = 0
                continue
            if 12 <= n <= 43:
                assert not drv, f"SWD target contention on RDATA cycle n={n}"
                dut.uio_in.value = (dpidr >> (n - 12)) & 1
            elif n == 44:
                assert not drv, "SWD target contention on RDPAR"
                dut.uio_in.value = bin(dpidr).count("1") & 1
            elif n == 45:
                assert not drv, "SWD target contention on post-read turnaround"
                dut.uio_in.value = 1
                tgt["reads"] += 1
                n = 0

    async def load_swd():
        await write_cfg(spi, CFG_RUN_MERGE, 0x00)
        await write_cfg(spi, CFG_RUN_MERGE, 0x70)
        await write_cfg(spi, CFG_ENG0_CTRL_EV, 0x00)        # LSB first
        await write_cfg(spi, CFG_ENG0_MATCH_MODE, 0x08)     # phase flag holds RnW
        await write_cfg(spi, CFG_ENG0_T0_LO, 4, 0)
        await write_cfg(spi, CFG_ENG0_CNT_AUX, 0x37)
        await write_cfg(spi, CFG_CRC_POLY_LO, 0x01, 0x00, 0x04)
        await load_program(spi, load_verified_rules("swd_master_1x48"), rules_per_bank=12, bank=0)

    await write_cfg(spi, CFG_OD_MASK, 0x00)
    await write_cfg(spi, CFG_UIO_OUT_SEL0, 0x00, 0x01)      # uio[0] = SWDIO (E0.outA), uio[1] = SWCLK (E0.outB)
    await write_cfg(spi, CFG_ENG0_IN_MUX, 0x00)
    t = cocotb.start_soon(swj_dp_target())
    try:
        # 1. Line reset + DPIDR read straight away: the target is still in JTAG mode, so the ACK reads 0b111
        await load_swd()
        await spi_xfer(spi, [CMD_PUSH_TX, 0x00, 0x00, 0xA5])
        await write_cfg(spi, CFG_RUN_MERGE, 0x71)
        await ClockCycles(dut.clk, 2000)
        await write_cfg(spi, CFG_RUN_MERGE, 0x70)
        assert tgt["mode"] == "JTAG" and tgt["reads"] == 0
        assert (await read_status(spi, STAT_IRQ_STICKY) & 0x01) == 0x01
        assert (((await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00]))[-1]) >> 5) & 0x07 == 0x07
        await write_cfg(spi, CFG_CLEAR_IRQ, 0x0F)
        await write_cfg(spi, CFG_FLUSH_FIFO, 0xFF)

        # 2. Swap in spi_master_mode0 (4x12, bank 0 only) and send 56 ones then 0xE79E, LSB first
        await write_cfg(spi, CFG_RUN_MERGE, 0x00)
        spi_rules = load_verified_rules("spi_master_mode0")
        await load_program(spi, spi_rules + [[0] * 9] * (12 - len(spi_rules)), rules_per_bank=12, bank=0)
        await write_cfg(spi, CFG_ENG0_MATCH_MODE, 0x00)
        await write_cfg(spi, CFG_ENG0_CNT_AUX, 0x07)
        await spi_xfer(spi, [CMD_PUSH_TX, 0x00] + [0xFF] * 7 + [0x9E])
        await write_cfg(spi, CFG_RUN_MERGE, 0x01)
        await spi_xfer(spi, [CMD_PUSH_TX, 0x00, 0xE7])     # 9th byte once the 8-deep TX FIFO has room
        for _ in range(40):
            await ClockCycles(dut.clk, 100)
            if tgt["mode"] == "SELECTED":
                break
        assert tgt["mode"] == "SELECTED", f"Target never saw the JTAG-to-SWD sequence (mode={tgt['mode']})"
        # spi_master also pushes one (meaningless) MISO byte per byte sent; 9 of them overflow the 4-deep RX FIFO
        await write_cfg(spi, CFG_CLEAR_STICKY, 0x00)

        # 3. Swap swd_master_1x48 back in: line reset (0x00), then the DPIDR read now gets an answer
        await load_swd()
        await write_cfg(spi, CFG_FLUSH_FIFO, 0xFF)
        await spi_xfer(spi, [CMD_PUSH_TX, 0x00, 0x00, 0xA5])
        await write_cfg(spi, CFG_RUN_MERGE, 0x71)
        await ClockCycles(dut.clk, 2000)
        await write_cfg(spi, CFG_RUN_MERGE, 0x70)
        assert tgt["mode"] == "SWD" and tgt["reads"] == 1
        assert await pop_rx_burst(spi, 0, 4) == [0x77, 0x14, 0xA0, 0x2B]
        assert (await read_status(spi, STAT_IRQ_STICKY) & 0x01) == 0x00
        assert await read_status(spi, STAT_STICKY_ERR) == 0
    finally:
        tgt["active"] = False
        await t


@cocotb.test()
async def test_review_probes_and_hw_rollover(dut):
    """Regression probes: photonic small-dT floor + 2-engine zero-deadtime, live timestamp rollover, SPI phase sweep."""
    spi = await setup_dut(dut)

    # Part A1: Single-engine photonic_timestamp small-dT curve {0:2, 1:2, 2:2, 3:3, 7:7}
    await load_program(spi, load_verified_rules("photonic_timestamp"), rules_per_bank=12)
    await write_cfg(spi, CFG_UO_OUT_SEL0, 0x00)
    await write_cfg(spi, CFG_ENG0_T0_LO, 20, 0)
    await write_cfg(spi, CFG_ENG0_T1_LO, 6, 0)
    await write_cfg(spi, CFG_ENG0_IN_MUX, 0xA9)    # inA=pin9(proto_in_hi[0]), inB=pin10(proto_in_hi[1])
    await write_cfg(spi, CFG_ENG0_CTRL_EV, 0x40)   # tsCaptureMode=1
    await write_cfg(spi, CFG_RUN_MERGE, 0x01)
    await ClockCycles(dut.clk, 5)

    for true_gap, expected_dt in ((0, 2), (1, 2), (2, 2), (3, 3), (7, 7)):
        if true_gap == 0:
            dut.proto_in_hi.value = 0x03
            await ClockCycles(dut.clk, 1)
            dut.proto_in_hi.value = 0x00
        else:
            dut.proto_in_hi.value = 0x01
            await ClockCycles(dut.clk, 1)
            dut.proto_in_hi.value = 0x00
            if true_gap > 1:
                await ClockCycles(dut.clk, true_gap - 1)
            dut.proto_in_hi.value = 0x02
            await ClockCycles(dut.clk, 1)
            dut.proto_in_hi.value = 0x00
        await ClockCycles(dut.clk, 20)
        b = await pop_rx_burst(spi, 0, 4)
        ta = b[0] | (b[1] << 8)
        tb = b[2] | (b[3] << 8)
        assert ((tb - ta) & 0xFFFF) == expected_dt

    # Part A2: 2-engine zero-deadtime E0+E1 tagger (loaded from verified catalog) across {-3, -1, 0, 1, 2, 3, 7}
    await write_cfg(spi, CFG_RUN_MERGE, 0x00)
    b1 = 0x50
    await write_cfg(spi, b1 + 0x06, 0x0A)  # E1 inA = pin10 (proto_in_hi[1])
    await write_cfg(spi, b1 + 0x07, 0x40)  # E1 tsCaptureMode=1
    await load_program(spi, load_verified_rules("photonic_dt_primary"), rules_per_bank=12, bank=0)
    await load_program(spi, load_verified_rules("photonic_dt_secondary"), rules_per_bank=12, bank=1)
    await write_cfg(spi, CFG_FLUSH_FIFO, 0x30)
    await write_cfg(spi, CFG_RUN_MERGE, 0x03)
    await ClockCycles(dut.clk, 5)

    for gap in (-3, -1, 0, 1, 2, 3, 7):
        saw_strobe = False
        st_rec = True

        async def _watch_strobe():
            nonlocal saw_strobe
            while st_rec:
                await RisingEdge(dut.clk)
                if ((int(dut.uo_out.value) >> 2) & 1) == 1:
                    saw_strobe = True

        wt = cocotb.start_soon(_watch_strobe())
        if gap == 0:
            dut.proto_in_hi.value = 0x03
            await ClockCycles(dut.clk, 1)
            dut.proto_in_hi.value = 0x00
        elif gap > 0:
            dut.proto_in_hi.value = 0x01
            await ClockCycles(dut.clk, 1)
            dut.proto_in_hi.value = 0x00
            if gap > 1:
                await ClockCycles(dut.clk, gap - 1)
            dut.proto_in_hi.value = 0x02
            await ClockCycles(dut.clk, 1)
            dut.proto_in_hi.value = 0x00
        else:
            dut.proto_in_hi.value = 0x02
            await ClockCycles(dut.clk, 1)
            dut.proto_in_hi.value = 0x00
            if -gap > 1:
                await ClockCycles(dut.clk, -gap - 1)
            dut.proto_in_hi.value = 0x01
            await ClockCycles(dut.clk, 1)
            dut.proto_in_hi.value = 0x00
        await ClockCycles(dut.clk, 20)
        st_rec = False
        await wt
        ba = await pop_rx_burst(spi, 0, 2)
        bb = await pop_rx_burst(spi, 1, 2)
        ta = ba[0] | (ba[1] << 8)
        tb = bb[0] | (bb[1] << 8)
        signed_diff = ((tb - ta + 0x8000) & 0xFFFF) - 0x8000
        assert signed_diff == gap, f"2-engine photonic dT mismatch for gap={gap}: got {signed_diff}"
        assert saw_strobe, f"2-engine photonic strobe missed for in-window gap={gap}"

    # Out-of-window pairs (+25, -25 > T0=20) must NOT fire the coincidence strobe
    for gap in (25, -25):
        saw_strobe = False
        st_rec = True

        async def _watch_strobe_oow():
            nonlocal saw_strobe
            while st_rec:
                await RisingEdge(dut.clk)
                if ((int(dut.uo_out.value) >> 2) & 1) == 1:
                    saw_strobe = True

        wt = cocotb.start_soon(_watch_strobe_oow())
        if gap > 0:
            dut.proto_in_hi.value = 0x01
            await ClockCycles(dut.clk, 1)
            dut.proto_in_hi.value = 0x00
            await ClockCycles(dut.clk, gap - 1)
            dut.proto_in_hi.value = 0x02
            await ClockCycles(dut.clk, 1)
            dut.proto_in_hi.value = 0x00
        else:
            dut.proto_in_hi.value = 0x02
            await ClockCycles(dut.clk, 1)
            dut.proto_in_hi.value = 0x00
            await ClockCycles(dut.clk, -gap - 1)
            dut.proto_in_hi.value = 0x01
            await ClockCycles(dut.clk, 1)
            dut.proto_in_hi.value = 0x00
        await ClockCycles(dut.clk, 20)
        st_rec = False
        await wt
        assert not saw_strobe, f"2-engine photonic strobe falsely fired for out-of-window gap={gap}"
        await write_cfg(spi, CFG_FLUSH_FIFO, 0x30)

    # Part B: Live hardware spiTsHiLatch rollover test across 0x..FF -> 0x..00
    lo1 = 0
    for _ in range(8):
        lo1 = await read_status(spi, STAT_TS_LO)
        if lo1 >= 0x80:
            break
        await ClockCycles(dut.clk, 128)
    assert lo1 >= 0x80
    hi1 = await read_status(spi, STAT_TS_HI)  # live timestamp rolls across 256-cycle boundary before this completes!
    ts1 = (hi1 << 8) | lo1
    ts2 = await read_timestamp(spi)
    dt = (ts2 - ts1) & 0xFFFF
    assert 400 <= dt <= 650, f"Hardware spiTsHiLatch tore across rollover: ts1={hex(ts1)}, ts2={hex(ts2)}, dt={dt}"

    # Part C: Manual Host SPI clk/8 & clk/10 phase-offset sweep
    async def phase_read_status(idx, half_ps, offset_ps):
        await RisingEdge(dut.clk)
        if offset_ps > 0:
            await Timer(offset_ps, unit="ps")
        dut.host_cs_n.value = 0
        dut.host_sclk.value = 0
        await Timer(half_ps, unit="ps")
        rx_b = 0
        for tx_b in (CMD_READ_STATUS, idx, 0x00):
            rx_b = 0
            for bit in range(7, -1, -1):
                dut.host_mosi.value = (tx_b >> bit) & 1
                dut.host_sclk.value = 0
                await Timer(half_ps, unit="ps")
                dut.host_sclk.value = 1
                await Timer(half_ps // 2, unit="ps")
                rx_b = (rx_b << 1) | int(dut.host_miso.value)
                await Timer(half_ps - (half_ps // 2), unit="ps")
        dut.host_sclk.value = 0
        await Timer(half_ps, unit="ps")
        dut.host_cs_n.value = 1
        dut.host_mosi.value = 0
        await ClockCycles(dut.clk, 4)
        return rx_b

    offsets = (0, 5, 10, 15) if IS_GLS else range(0, 20)
    for divider in (8, 10):
        half_ps = divider * CYCLE_PS // 2
        for off in offsets:                      # in twentieths of a clock cycle
            assert await phase_read_status(STAT_WHOAMI, half_ps, off * CYCLE_PS // 20) == 0xA5
            assert await phase_read_status(STAT_VERSION, half_ps, off * CYCLE_PS // 20) == 0x14
    assert await read_status(spi, STAT_STICKY_ERR) == 0


@cocotb.test()
async def test_real_rates_and_vip_fuzzing(dut):
    """Exercise true 115200 baud UART, 100/400 kHz I2C, and randomized cocotbext VIP fuzzing."""
    spi = await setup_dut(dut)
    rng = random.Random(0xF0221152)

    # Part A1: True 115200 baud UART TX + RX against cocotbext-uart (4 bytes RTL / 1 byte GLS)
    uart_src = UartSource(dut.uart_rx_pin, baud=115200, bits=8, stop_bits=1)

    await write_cfg(spi, CFG_UO_OUT_SEL0, 0x00)
    bit = round(CLK_HZ / 115200)                 # 434 cycles at 50 MHz (115207 baud), 521 at 60 MHz (115163 baud)
    await write_cfg(spi, CFG_ENG0_T0_LO, (bit - 1) & 0xFF, (bit - 1) >> 8)
    await write_cfg(spi, CFG_ENG0_CNT_AUX, 0x07)
    await write_cfg(spi, CFG_ENG0_CTRL_EV, 0x00)
    await load_program(spi, load_verified_rules("uart_tx"), rules_per_bank=12, bank=0)

    b1 = 0x50
    await write_cfg(spi, b1 + 0x00, (bit - 1) & 0xFF, (bit - 1) >> 8)
    await write_cfg(spi, b1 + 0x02, (bit // 2 - 1) & 0xFF, (bit // 2 - 1) >> 8)  # half a bit into the start bit
    await write_cfg(spi, b1 + 0x04, 0x07)
    await write_cfg(spi, b1 + 0x06, 0x08)                  # E1 inA = ui_in[3] (uart_rx_pin)
    await write_cfg(spi, b1 + 0x07, 0x00)
    await load_program(spi, load_verified_rules("uart_rx"), rules_per_bank=12, bank=1)

    await write_cfg(spi, CFG_RUN_MERGE, 0x03)
    await ClockCycles(dut.clk, 10)
    assert int(dut.uart_tx_pin.value) == 1
    uart_sink = UartSink(dut.uart_tx_pin, baud=115200, bits=8, stop_bits=1)  # attach after the line idles high
    tx_data = bytes(rng.randrange(256) for _ in range(1 if IS_GLS else 4))
    rx_data = bytes(rng.randrange(256) for _ in range(1 if IS_GLS else 4))
    await spi_xfer(spi, [CMD_PUSH_TX, 0x00] + list(tx_data))
    await uart_src.write(rx_data)
    await uart_src.wait()

    got_tx = bytearray()
    while len(got_tx) < len(tx_data):
        got_tx.extend(await with_timeout(uart_sink.read(), 2, "ms"))
    assert bytes(got_tx) == tx_data

    got_rx = []
    for _ in range(250):
        flags = await read_status(spi, STAT_FIFO_FLAGS)
        while flags & 0x20:
            got_rx.append((await spi_xfer(spi, [CMD_POP_RX, 0x01, 0x00]))[-1])
            flags = await read_status(spi, STAT_FIFO_FLAGS)
        if len(got_rx) == len(rx_data):
            break
        await ClockCycles(dut.clk, bit)
    assert bytes(got_rx) == rx_data

    # Part A2: Fast-divider randomized UART RX fuzzing mixing valid frames & bad stop bits
    await write_cfg(spi, CFG_RUN_MERGE, 0x00)
    await write_cfg(spi, CFG_FLUSH_FIFO, 0xFF)
    await write_cfg(spi, CFG_CLEAR_IRQ, 0x0F)
    await write_cfg(spi, CFG_ENG0_IN_MUX, 0x08)
    await write_cfg(spi, CFG_ENG0_T0_LO, 19, 0)  # 20 cycles/bit
    await write_cfg(spi, CFG_ENG0_T1_LO, 9, 0)   # 10 cycles/half-bit
    await write_cfg(spi, CFG_ENG0_CNT_AUX, 0x07)
    await write_cfg(spi, CFG_ENG0_CTRL_EV, 0x00)
    await load_program(spi, load_verified_rules("uart_rx"), rules_per_bank=12, bank=0)
    await write_cfg(spi, CFG_RUN_MERGE, 0x01)
    await ClockCycles(dut.clk, 10)

    uart_fast_src = UartSource(dut.uart_rx_pin, baud=CLK_HZ // 20, bits=8, stop_bits=1)
    n_uart_fuzz = 4 if IS_GLS else 12
    for rnd in range(n_uart_fuzz):
        byte_val = rng.randrange(256)
        if rnd % 4 == 2:
            dut.uart_rx_pin.value = 0
            await ClockCycles(dut.clk, 20)
            for bit in range(8):
                dut.uart_rx_pin.value = (byte_val >> bit) & 1
                await ClockCycles(dut.clk, 20)
            dut.uart_rx_pin.value = 0  # invalid stop bit -> BREAK_WAIT + FireHostIrq
            await ClockCycles(dut.clk, 24)
            dut.uart_rx_pin.value = 1
            await ClockCycles(dut.clk, 20)
            assert (await read_status(spi, STAT_FIFO_FLAGS) & 0x10) == 0
            assert (await read_status(spi, STAT_IRQ_STICKY) & 0x01) == 0x01
            await write_cfg(spi, CFG_CLEAR_IRQ, 0x01)
        else:
            await uart_fast_src.write(bytes([byte_val]))
            await uart_fast_src.wait()
            for _ in range(30):
                if await read_status(spi, STAT_FIFO_FLAGS) & 0x10:
                    break
                await ClockCycles(dut.clk, 20)
            assert (await spi_xfer(spi, [CMD_POP_RX, 0x00, 0x00]))[-1] == byte_val

    # Part B: True 400 kHz & 100 kHz I2C Master (1x48) + randomized I2C stretching VIP fuzzing
    class RandomStretchingI2cMemory(I2cMemory):
        async def handle_write(self, data):
            await Timer(200 if IS_GLS else rng.choice((100, 300, 600)), unit="ns")
            await super().handle_write(data)

        async def handle_read(self):
            await Timer(200 if IS_GLS else rng.choice((100, 300, 600)), unit="ns")
            return await super().handle_read()

        async def _send_byte_ack(self, b):
            await self._send_byte(b)
            ack = await self._recv_bit()
            if not ack and int(self.scl.value):
                await FallingEdge(self.scl)
            return ack

    await write_cfg(spi, CFG_RUN_MERGE, 0x00)
    await write_cfg(spi, CFG_RUN_MERGE, 0x70)
    await write_cfg(spi, CFG_OD_MASK, 0x03)
    await write_cfg(spi, CFG_UIO_OUT_SEL0, 0x00, 0x01)
    await write_cfg(spi, CFG_ENG0_IN_MUX, 0x10)
    await write_cfg(spi, CFG_ENG0_CTRL_EV, 0x80)
    await write_cfg(spi, CFG_ENG0_MATCH_MODE, 0x08)
    await load_program(spi, load_verified_rules("i2c_master_bidir_1x48"), bank=0)

    dut.i2c_sda_slave_o.value = 1
    dut.i2c_scl_slave_o.value = 1
    dut.i2c_bus_en.value = 1
    await ClockCycles(dut.clk, 4)
    i2c_mem = RandomStretchingI2cMemory(
        sda=dut.i2c_sda_bus, sda_o=dut.i2c_sda_slave_o,
        scl=dut.i2c_scl_bus, scl_o=dut.i2c_scl_slave_o,
        addr=0x50, size=256,
    )
    try:
        # 400 kHz mode at 50 MHz: T0=32, T1=29 -> tLOW=1.32 us (>=1.30 us UM10204), tHIGH=1.26 us (>=0.60 us)
        i2c_runs = [(I2C_FAST_T0, I2C_FAST_T1, 0x20, [0x12, 0x34], (1300, 600))]
        if not IS_GLS:
            i2c_runs.append(({50: 197, 60: 237}[CLK_MHZ], 4, 0x30, [0xBE, 0xEF], (4700, 4000)))  # UM10204 standard mode (stretching-safe)
            for k in range(4):
                i2c_runs.append((4, 4, 0x40 + k * 4, [rng.randrange(256), rng.randrange(256)], None))

        for t0_div, t1_div, ptr, payload, limits_ns in i2c_runs:
            q_div = max(t0_div, t1_div)
            lows, highs = [], []
            scl_rec = limits_ns is not None

            async def mon_scl():
                run_len, lvl = 0, 1
                while scl_rec:
                    await RisingEdge(dut.clk)
                    v = int(dut.i2c_scl_bus.value)
                    if v == lvl:
                        run_len += 1
                    else:
                        (lows if lvl == 0 else highs).append(run_len)
                        lvl, run_len = v, 1

            mon_task = cocotb.start_soon(mon_scl()) if scl_rec else None
            try:
                await write_cfg(spi, CFG_RUN_MERGE, 0x70)
                await write_cfg(spi, CFG_FLUSH_FIFO, 0xFF)
                await write_cfg(spi, CFG_ENG0_T0_LO, t0_div, 0)
                await write_cfg(spi, CFG_ENG0_T1_LO, t1_div, 0)
                await write_cfg(spi, CFG_ENG0_CNT_AUX, 0x07)  # write-only: auxCfg=0
                await write_cfg(spi, CFG_ENG0_CONST_CFG, 0xA1)
                await write_cfg(spi, CFG_RUN_MERGE, 0x71)
                await ClockCycles(dut.clk, 6)
                await spi_xfer(spi, [CMD_PUSH_TX, 0x00, 0xA0, ptr] + payload)
                for _ in range(150):
                    if await read_status(spi, STAT_ENG0_STATE) == 0 and i2c_mem.read_mem(ptr, len(payload)) == bytes(payload):
                        break
                    await ClockCycles(dut.clk, max(80, q_div * 16))
                assert i2c_mem.read_mem(ptr, len(payload)) == bytes(payload)

                await write_cfg(spi, CFG_RUN_MERGE, 0x70)
                await write_cfg(spi, CFG_ENG0_CNT_AUX, 0x27)  # repeated-start 2-byte read
                await spi_xfer(spi, [CMD_PUSH_TX, 0x00, 0xA0, ptr])
                await write_cfg(spi, CFG_RUN_MERGE, 0x71)
                for _ in range(150):
                    if (await read_status(spi, STAT_ENG0_STATE) == 0) and ((await read_status(spi, STAT_FIFO_FLAGS) & 0x10) == 0x10):
                        break
                    await ClockCycles(dut.clk, max(80, q_div * 16))
                assert await pop_rx_burst(spi, 0, len(payload)) == payload
            finally:
                if mon_task is not None:
                    scl_rec = False
                    await mon_task

            if limits_ns is not None:
                min_low_ns, min_high_ns = limits_ns
                lows_mid = lows
                highs_mid = highs[1:]
                assert lows_mid and highs_mid
                assert ns(min(lows_mid)) >= min_low_ns, (
                    f"I2C tLOW violated @ T0={t0_div}/T1={t1_div}: {ns(min(lows_mid))} ns < {min_low_ns} ns"
                )
                assert ns(min(highs_mid)) >= min_high_ns, (
                    f"I2C tHIGH violated @ T0={t0_div}/T1={t1_div}: {ns(min(highs_mid))} ns < {min_high_ns} ns"
                )
    finally:
        dut.i2c_sda_slave_o.value = 1
        dut.i2c_scl_slave_o.value = 1
        dut.i2c_bus_en.value = 0

    assert await read_status(spi, STAT_STICKY_ERR) == 0

