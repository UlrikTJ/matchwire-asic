# SPDX-FileCopyrightText: © 2026 Ulrik
# SPDX-License-Identifier: Apache-2.0
"""End-to-end cocotb test running host/tt_rp2040_bringup.py directly against MatchWireTop.

The bring-up helpers are synchronous (MicroPython-compatible for the Tiny Tapeout DemoBoard),
so each helper runs in a worker thread whose pin-write callback (`settle_fn`) hands off to a
cocotb coroutine that advances `dut.clk` by 3 cycles per SPI write edge (clk/9 per full bit) and samples
`dut.uo_out`. Zero mocks: every SPI bit traverses the real HostSpiSlave and MatchWireTop.
"""
import os
import queue
import threading
import zlib

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge
from cocotbext.i2c import I2cMemory

import test as mw
from host.matchwire_sdk import load_bitstream_bundle
from host.tt_rp2040_bringup import (
    bringup_check,
    demo_eth_fcs32_tx,
    demo_i2c_bidir_read,
    demo_spi_snoop_fault,
    demo_uart_tx,
)

BUNDLE_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "host", "verified_bitstreams.json")
)


class _PinProxy:
    def __init__(self, initial=0):
        self.value = initial


class _CocotbDemoBoard:
    def __init__(self, ui_in_init=0x02):
        self.ui_in = _PinProxy(ui_in_init)
        self.uo_out = _PinProxy(0)
        self._req_q = queue.Queue()
        self._resp_q = queue.Queue()

    def settle(self):
        self._req_q.put(("PIN", self.ui_in.value))
        val = self._resp_q.get()
        if val is None:
            raise RuntimeError("simulation aborted")
        self.uo_out.value = val


async def _run_sync(dut, board, fn, half_cycles=3):
    """Run synchronous `fn()` in a thread while servicing its pin transitions on `dut`."""
    def worker():
        try:
            board._req_q.put(("DONE", fn()))
        except BaseException as e:  # pragma: no cover
            board._req_q.put(("ERR", e))

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    finished = False
    try:
        while True:
            kind, payload = board._req_q.get(timeout=10.0)
            if kind == "DONE":
                finished = True
                return payload
            if kind == "ERR":
                finished = True
                raise payload
            dut.host_sclk.value = payload & 1
            dut.host_cs_n.value = (payload >> 1) & 1
            dut.host_mosi.value = (payload >> 2) & 1
            await ClockCycles(dut.clk, half_cycles)
            board._resp_q.put(int(dut.uo_out.value))
    finally:
        if not finished:
            board._resp_q.put(None)
        t.join(timeout=2.0)
        while not board._req_q.empty():
            try:
                board._req_q.get_nowait()
            except queue.Empty:
                break


async def _reset_and_board(dut):
    cocotb.start_soon(mw.Clock(dut.clk, mw.CYCLE_PS, unit="ps").start())
    dut.ena.value = 1
    dut.rst_n.value = 0
    dut.host_sclk.value = 0
    dut.host_cs_n.value = 1
    dut.host_mosi.value = 0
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
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 10)
    board = _CocotbDemoBoard(ui_in_init=0x0A)  # ui_in[3]=1 (uart_rx idle), cs_n=1
    return board


@cocotb.test()
async def bringup_end_to_end_checks_and_demos(dut):
    bundle = load_bitstream_bundle(BUNDLE_PATH)
    board = await _reset_and_board(dut)

    # 1. bringup_check verifies WHOAMI (0xA5), VERSION (0x14), sticky/wdog==0, advancing timestamp
    host, transport = await _run_sync(dut, board, lambda: bringup_check(board, clock_hz=mw.CLK_HZ, settle_fn=board.settle))
    assert transport.read_irq() == 0

    # 2. demo_uart_tx: attach UART monitor before pushing message so demo_uart_tx's own streaming
    #    loop is verified byte-for-byte on the wire (after the pin is routed and idling high).
    msg = b"Hi"
    bit_cycles = mw.CLK_MHZ // 5                 # 5 Mbaud
    decoded = []
    done = False

    async def uart_rx_mon():
        # Wait until uart_tx_pin actually idles high before decoding (avoid reroute glitch / reset BREAK)
        while not done and int(dut.uart_tx_pin.value) == 0:
            await RisingEdge(dut.clk)
        while not done and len(decoded) < len(msg):
            await RisingEdge(dut.clk)
            if int(dut.uart_tx_pin.value) != 0:
                continue
            await ClockCycles(dut.clk, bit_cycles // 2)
            assert int(dut.uart_tx_pin.value) == 0, "false start bit"
            byte = 0
            for k in range(8):
                await ClockCycles(dut.clk, bit_cycles)
                byte |= int(dut.uart_tx_pin.value) << k
            await ClockCycles(dut.clk, bit_cycles)
            assert int(dut.uart_tx_pin.value) == 1, "bad stop bit"
            decoded.append(byte)

    done_mon = cocotb.start_soon(uart_rx_mon())
    await _run_sync(
        dut, board,
        lambda: demo_uart_tx(host, message=msg, baud=5_000_000, clock_hz=mw.CLK_HZ, bundle=bundle),
    )
    for _ in range(100):
        if len(decoded) == len(msg):
            break
        await ClockCycles(dut.clk, bit_cycles)
    done = True
    await done_mon
    assert bytes(decoded) == msg, f"demo_uart_tx decoded {decoded!r}, expected {msg!r}"
    assert (board.ui_in.value & 0xF8) == 0x08, f"ui_in[7:3] clobbered: 0x{board.ui_in.value:02x}"

    # 3. demo_spi_snoop_fault: open-drain glitch on matching opcode (0xA5), silent on 0x3C
    await _run_sync(
        dut, board,
        lambda: demo_spi_snoop_fault(
            host, bundle, target_opcode=0xA5, trigger_cycles=2, glitch_cycles=4, snoop_timeout=80, glitch_pin=2
        ),
    )
    glitches = []
    watching = True

    async def glitch_watch():
        while watching:
            await RisingEdge(dut.clk)
            oe, out = int(dut.uio_oe.value), int(dut.uio_out.value)
            assert not (oe & out & 0x04), "open-drain violation on glitch pin"
            glitches.append(1 if (oe & 0x04) and not (out & 0x04) else 0)

    gw = cocotb.start_soon(glitch_watch())

    async def send_spi_byte(b):
        for k in range(7, -1, -1):
            m = (b >> k) & 1
            dut.uio_in.value = m
            await ClockCycles(dut.clk, 6)
            dut.uio_in.value = 0x02 | m
            await ClockCycles(dut.clk, 6)
            dut.uio_in.value = m
            await ClockCycles(dut.clk, 6)

    await send_spi_byte(0x3C)
    await ClockCycles(dut.clk, 30)
    assert sum(glitches) == 0, "glitch fired on non-matching byte"
    await send_spi_byte(0xA5)
    await ClockCycles(dut.clk, 30)
    watching = False
    await gw
    g_edges = [i for i, v in enumerate(glitches) if v == 1]
    assert g_edges == list(range(g_edges[0], g_edges[0] + 5)) and glitches[-1] == 0, (
        f"expected single 5-cycle glitch pulse (glitch_cycles=4), got indices {g_edges}"
    )
    dut.uio_in.value = 0

    # 4. demo_i2c_bidir_read: talk to cocotbext I2cMemory at fast sim clock (1 MHz -> fast-plus T0=3, T1=4)
    dut.i2c_bus_en.value = 1
    mem = I2cMemory(
        sda=dut.i2c_sda_bus,
        sda_o=dut.i2c_sda_slave_o,
        scl=dut.i2c_scl_bus,
        scl_o=dut.i2c_scl_slave_o,
        addr=0x50,
        size=256,
    )
    mem.write_mem(0x04, bytes([0xCA, 0xFE]))
    got_i2c = await _run_sync(
        dut, board,
        lambda: demo_i2c_bidir_read(
            host, dev_addr_7bit=0x50, reg_addr=0x04, read_len=2,
            clock_hz=10_000_000, i2c_hz=1_000_000, bundle=bundle,
        ),
    )
    assert got_i2c == [0xCA, 0xFE], f"demo_i2c_bidir_read got {got_i2c!r}"
    dut.i2c_bus_en.value = 0
    await _run_sync(dut, board, lambda: host.set_run_merge(run_mask=0))

    # 5. demo_eth_fcs32_tx: verify exact Manchester SFD + payload + hardware CRC-32 FCS + TP_IDL
    #    (let demo_eth_fcs32_tx itself perform all pin routing, cleanup, and FIFO flushing)
    payload = b"MW"
    await _run_sync(dut, board, lambda: host.set_open_drain_mask(0x00))
    wire = [0xD5] + list(payload) + list(zlib.crc32(payload).to_bytes(4, "little"))
    pairs = []
    rec = True

    async def eth_sample():
        while rec:
            await ClockCycles(dut.clk, 1)
            uo = int(dut.uo_out.value)
            pairs.append(((uo >> 2) & 1, (uo >> 3) & 1))

    eth_task = cocotb.start_soon(eth_sample())
    await _run_sync(dut, board, lambda: demo_eth_fcs32_tx(host, bundle, payload=payload, clock_hz=mw.CLK_HZ))
    await ClockCycles(dut.clk, len(wire) * 8 * mw.ETH_BIT + 80)
    rec = False
    await eth_task
    assert all(p != (1, 1) for p in pairs), "TD+ and TD- both high"
    start = next((i for i, p in enumerate(pairs) if p != (0, 0)), None)
    assert start is not None, "demo_eth_fcs32_tx produced no frame"
    for bi, byte_val in enumerate(wire):
        for k in range(8):
            b = (byte_val >> k) & 1
            off = start + (bi * 8 + k) * mw.ETH_BIT
            assert pairs[off:off + mw.ETH_BIT] == mw.eth_cell(b), (
                f"demo_eth_fcs32_tx: byte {bi} bit {k} mismatch at sample {off}"
            )
    tp = start + len(wire) * 8 * mw.ETH_BIT
    assert pairs[tp:tp + 12] == [(1, 0)] * 12 and all(p == (0, 0) for p in pairs[tp + 12:]), "TP_IDL missing"
    assert (board.ui_in.value & 0xF8) == 0x08, f"ui_in[7:3] clobbered: 0x{board.ui_in.value:02x}"
    sticky = await _run_sync(dut, board, lambda: host.read_sticky_err())
    assert sticky == 0, f"unexpected sticky error 0x{sticky:02x}"
