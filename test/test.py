# SPDX-FileCopyrightText: © 2026 Ulrik
# SPDX-License-Identifier: Apache-2.0

import os
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, Timer, with_timeout
from cocotbext.i2c import I2cMemory
from cocotbext.spi import SpiBus, SpiConfig, SpiMaster
from cocotbext.uart import UartSource, UartSink

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from host.matchwire_sdk import i2c_master_bidir_1x48_rules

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
CFG_ENG0_CTRL_EV  = 0x47
CFG_ENG0_WDOG_LO  = 0x48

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


async def commit_rule(spi, rule_idx, rule_bytes):
    await spi_xfer(spi, [CMD_WRITE_STAGING] + rule_bytes)
    await spi_xfer(spi, [CMD_COMMIT_RULE, rule_idx])


async def load_program(spi, rules, rules_per_bank=12):
    for i, r in enumerate(rules):
        rule_idx = ((i // rules_per_bank) << 4) | (i % rules_per_bank)
        await commit_rule(spi, rule_idx, r)
    blank = pack_rule(valid=False)
    num_banks = (max(1, len(rules)) + rules_per_bank - 1) // rules_per_bank
    for i in range(len(rules), num_banks * rules_per_bank):
        rule_idx = ((i // rules_per_bank) << 4) | (i % rules_per_bank)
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

    # OutOp: 1=Drive0, 2=Drive1, 4=DriveSrBit; TimerOp: 1=LoadT0; CntOp: 1=Dec, 2=LoadNCfg; SrOp: 1=Shift, 2=LoadTx; FifoOp: 1=PopTx
    uart_tx_rules = [
        pack_rule(*make_key(state=0, tx_valid=1), True, next_state=1, out_a=1, timer=1, cnt=2, sr=2, fifo=1),
        pack_rule(*make_key(state=0), True, next_state=0, out_a=2),
        pack_rule(*make_key(state=1, timer_zero=1), True, next_state=2, out_a=4, timer=1),
        pack_rule(*make_key(state=2, timer_zero=1, cnt_zero=0), True, next_state=2, out_a=4, timer=1, cnt=1, sr=1),
        pack_rule(*make_key(state=2, timer_zero=1, cnt_zero=1), True, next_state=3, out_a=2, timer=1),
        pack_rule(*make_key(state=3, timer_zero=1, tx_valid=1), True, next_state=1, out_a=1, timer=1, cnt=2, sr=2, fifo=1),
        pack_rule(*make_key(state=3, timer_zero=1), True, next_state=0, out_a=2),
    ]
    await load_program(spi, uart_tx_rules)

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

    uart_rx_rules = [
        pack_rule(*make_key(state=0, in_a_fall=1), True, next_state=1, timer=2, cnt=2),
        pack_rule(*make_key(state=1, timer_zero=1, in_a=1), True, next_state=0),
        pack_rule(*make_key(state=1, timer_zero=1, in_a=0), True, next_state=2, timer=1),
        pack_rule(*make_key(state=2, timer_zero=1, cnt_zero=0), True, next_state=2, timer=1, cnt=1, sr=1),
        pack_rule(*make_key(state=2, timer_zero=1, cnt_zero=1), True, next_state=3, timer=2, sr=1, fifo=2),
        pack_rule(*make_key(state=3, timer_zero=1), True, next_state=0),
    ]
    await load_program(spi, uart_rx_rules)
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
    t0_lo = await read_status(spi, STAT_TS_LO)
    t0_hi = await read_status(spi, STAT_TS_HI)
    t0 = (t0_hi << 8) | t0_lo
    await ClockCycles(dut.clk, 300)
    t1_lo = await read_status(spi, STAT_TS_LO)
    t1_hi = await read_status(spi, STAT_TS_HI)
    t1 = (t1_hi << 8) | t1_lo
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

        async def _recv_byte(self):
            res = await super()._recv_byte()
            self.log.info("_recv_byte -> %r (ptr=0x%02x)", res, self.ptr)
            return res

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

    rules = i2c_master_bidir_1x48_rules()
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
