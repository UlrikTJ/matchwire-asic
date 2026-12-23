# SPDX-FileCopyrightText: © 2026 Ulrik
# SPDX-License-Identifier: Apache-2.0
"""Whole 10BASE-T Ethernet frames, sent by eth_10baset_frame_tx (E0) and eth_10baset_frame_clock (E2).

The engines are set up by setup_eth_frame_tx() from the bring-up script, so its register values are tested too.
Everything is checked from the TD+/TD- waveform alone: preamble, start-of-frame delimiter, data, padding, FCS (against
zlib), the end-of-frame pulse, the gap between frames and the link pulses. Gate-level runs use fewer cases, because
Tiny Tapeout's gl_test job runs every test in a row.

cocotbext-spi pauses between bytes, which is too slow for a 10 Mbit/s wire, so frames go in through a small
write-only SPI master with its own timing. Two tests run the settings for both clocks and count cycles, whatever
CLK_MHZ is. The others use the settings for CLK_MHZ.
"""
import os
import random
import struct
import zlib

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge, Timer

import test as mw
from host.matchwire_sdk import MatchWireHost, load_bitstream_bundle
from host.tt_rp2040_bringup import setup_eth_frame_tx

BUNDLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "host", "verified_bitstreams.json")
CLOCKS = {50: (2, 3), 60: (3, 3)}  # MHz -> cycles in the first and second half of a bit
FCS_AND_PREAMBLE = 12


def byte_cycles(mhz):
    return 8 * sum(CLOCKS[mhz])


async def setup_tx(dut, spi, mhz, wdog=0xFFFF):
    """Replay the SPI transactions of setup_eth_frame_tx() through the simulated host port."""
    transactions = []
    host = MatchWireHost(lambda tx: transactions.append(list(tx)) or [0] * len(tx))
    setup_eth_frame_tx(host, load_bitstream_bundle(BUNDLE), clock_hz=mhz * 1_000_000, wdog_limit=wdog)
    for tx in transactions:
        await mw.spi_xfer(spi, tx)


async def push_frame(dut, data, byte_period, half=2.0, phase=0.0, pause=0.0):
    """Push a frame in one SPI burst. Times are in system clocks: SCLK half period, time per byte, start phase, and
    one extra pause after the 4th byte (which lets the TX FIFO sit half full for the rest of the frame)."""
    async def wait(cycles):
        await Timer(max(1, round(cycles * mw.CYCLE_PS)), unit="ps")

    await wait(1 + phase)
    dut.host_cs_n.value = 0
    await wait(4)
    for i, byte in enumerate([mw.CMD_PUSH_TX, 0x00] + list(data)):
        for bit in range(7, -1, -1):
            dut.host_mosi.value = (byte >> bit) & 1
            await wait(half)
            dut.host_sclk.value = 1
            await wait(half)
            dut.host_sclk.value = 0
        if byte_period > 16 * half:
            await wait(byte_period - 16 * half)
        if i == 5 and pause:
            await wait(pause)
    await wait(4)
    dut.host_cs_n.value = 1
    await wait(8)


async def record_td(dut, trace):
    while True:
        await RisingEdge(dut.clk)
        uo = int(dut.uo_out.value)
        trace.append(((uo >> 2) & 1, (uo >> 3) & 1))


def decode_frames(trace, mhz):
    """[(wire bytes, leftover bits, TP_IDL cycles, silent cycles after)] from (TD+, TD-) per clock.
    Every bit must have exactly the right number of cycles in each half."""
    h1, h2 = CLOCKS[mhz]
    frames, i, n = [], 0, len(trace)
    while True:
        while i < n and trace[i] == (0, 0):
            i += 1
        if i == n:
            return frames
        bits, first = [], i
        while i + h1 + h2 <= n:
            a, b = trace[i], trace[i + h1]
            if a[0] == a[1] or b != (a[1], a[0]) or trace[i:i + h1 + h2] != [a] * h1 + [b] * h2:
                break
            bits.append(b[0])
            i += h1 + h2
        end = i
        while i < n and trace[i] == (1, 0):
            i += 1
        assert i > first, f"TD+/TD- = {trace[i]} at cycle {i} is neither a bit, TP_IDL nor silence"
        idle = i
        while i < n and trace[i] == (0, 0):
            i += 1
        whole = len(bits) // 8
        data = bytes(sum(bits[8 * k + j] << j for j in range(8)) for k in range(whole))
        frames.append((data, bits[8 * whole:], idle - end, i - idle))


def wire_bytes(frame):
    """What IEEE 802.3 puts on the wire for `frame` (destination address up to the end of the data)."""
    padded = bytes(frame).ljust(60, b"\0")
    return b"\x55" * 7 + b"\xd5" + padded + struct.pack("<I", zlib.crc32(padded))


def fcs_ok(wire):
    return len(wire) > FCS_AND_PREAMBLE and struct.pack("<I", zlib.crc32(wire[8:-4])) == wire[-4:]


async def wait_irq(dut, limit=80_000):
    for _ in range(limit):
        if int(dut.host_irq.value):
            return
        await RisingEdge(dut.clk)
    raise AssertionError("no host IRQ")


async def send_and_check(dut, spi, trace, frame, mhz, **host_timing):
    """Send one frame, wait for the IRQ and compare the whole wire with the standard."""
    del trace[:]
    await push_frame(dut, frame, **host_timing)
    await wait_irq(dut)
    info = f"{len(frame)} bytes at {mhz} MHz, {host_timing}"
    assert await mw.read_status(spi, mw.STAT_RUN_WDOG) == 0x05, info
    assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0, info
    await mw.write_cfg(spi, mw.CFG_CLEAR_IRQ, 0x01)
    got = decode_frames(trace, mhz)
    assert len(got) == 1, f"{info}: {len(got)} bursts on the wire"
    wire, rest, tp_idl, silence = got[0]
    assert wire == wire_bytes(frame) and not rest, f"{info}: got {wire.hex()} + {rest}"
    assert tp_idl * 1000 >= 250 * mhz, f"{info}: TP_IDL is {tp_idl} cycles, under 250 ns"
    assert tp_idl + silence >= 12 * byte_cycles(mhz), f"{info}: IRQ came before the 96-bit gap was over"
    return wire


def ipv4_checksum(header):
    total = sum(struct.unpack(f">{len(header) // 2}H", header))
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return ~total & 0xFFFF


def udp_broadcast(text):
    """A UDP/IPv4 broadcast packet, as a PC on the same network would receive it."""
    udp = struct.pack(">HHHH", 4660, 4660, 8 + len(text), 0) + text
    ip = struct.pack(">BBHHHBBH4s4s", 0x45, 0, 20 + len(udp), 1, 0, 64, 17, 0,
                     bytes([192, 168, 1, 50]), bytes([255] * 4))
    ip = ip[:10] + struct.pack(">H", ipv4_checksum(ip)) + ip[12:]
    return b"\xff" * 6 + bytes.fromhex("024d57000001") + b"\x08\x00" + ip + udp


@cocotb.test()
async def ethernet_udp_broadcast(dut):
    """A UDP broadcast, at the 50 MHz and the 60 MHz settings, taken apart again from the wire."""
    spi = await mw.setup_dut(dut)
    trace = []
    cocotb.start_soon(record_td(dut, trace))
    text = b"MatchWire"
    for mhz in (50, 60):
        await setup_tx(dut, spi, mhz)
        period = byte_cycles(mhz)
        wire = await send_and_check(dut, spi, trace, udp_broadcast(text), mhz, byte_period=period, pause=4 * period)
        assert len(wire) == 8 + 64, "minimum-size frame"
        eth = wire[8:-4]
        assert eth[:6] == b"\xff" * 6 and eth[12:14] == b"\x08\x00"
        assert ipv4_checksum(eth[14:34]) == 0
        udp_len = struct.unpack(">H", eth[38:40])[0]
        assert eth[42:34 + udp_len] == text


@cocotb.test()
async def ethernet_frame_sizes(dut):
    """Around the 60-byte minimum, and the 1514-byte maximum. At 60 MHz the 16-bit watchdog covers frames of up to
    1340 bytes, so it's off for the longest one."""
    rng = random.Random(802)
    spi = await mw.setup_dut(dut)
    trace = []
    cocotb.start_soon(record_td(dut, trace))
    await setup_tx(dut, spi, mw.CLK_MHZ)
    period = byte_cycles(mw.CLK_MHZ)
    for size in (1, 61) if mw.IS_GLS else (1, 14, 59, 60, 61, 1340, 1514):
        if size == 1514 and mw.CLK_MHZ == 60:
            await setup_tx(dut, spi, 60, wdog=0)
        frame = bytes(rng.randrange(256) for _ in range(size))
        await send_and_check(dut, spi, trace, frame, mw.CLK_MHZ, byte_period=period, pause=4 * period)


@cocotb.test()
async def ethernet_slow_host(dut):
    """A host that can't keep up must not put wrong data on the network unnoticed: one frame at most reaches the wire,
    then the line stays silent until the watchdog fault is raised, and setting up again recovers."""
    spi = await mw.setup_dut(dut)
    trace = []
    cocotb.start_soon(record_td(dut, trace))
    byte = byte_cycles(mw.CLK_MHZ)
    cases = ((40, 2 * byte, 4000, True), (24, 1.65 * byte, 4000, True), (100, 1.1 * byte, 6000, False))
    for size, period, wdog, late_in_padding in cases[::2] if mw.IS_GLS else cases:
        await setup_tx(dut, spi, mw.CLK_MHZ, wdog=wdog * mw.CLK_MHZ // 50)
        frame = bytes((7 * k + size) & 0xFF for k in range(size))
        del trace[:]
        await push_frame(dut, frame, period)
        await wait_irq(dut)
        assert await mw.read_status(spi, mw.STAT_RUN_WDOG) == 0x15, "watchdog fault on E0"
        await ClockCycles(dut.clk, 1000)
        got = decode_frames(trace, mw.CLK_MHZ)
        assert len(got) == 1, f"{size} bytes, one every {period} clocks: {len(got)} bursts"
        wire = got[0][0]
        if late_in_padding:
            assert not fcs_ok(wire), "a frame with a hole in it got a valid FCS"
        else:  # ran dry past the 60-byte minimum: that is how a frame ends, so it's cut short but intact
            assert fcs_ok(wire) and 60 <= len(wire) - FCS_AND_PREAMBLE < size
            assert wire[8:-4] == frame[:len(wire) - FCS_AND_PREAMBLE]
    await setup_tx(dut, spi, mw.CLK_MHZ)
    await send_and_check(dut, spi, trace, frame[:20], mw.CLK_MHZ, byte_period=byte, pause=4 * byte)


@cocotb.test()
async def ethernet_link_pulses(dut):
    """100 ns link pulses on TD+ while idle. E2's T0 is shortened here, so 7 x 4 x 13 x (T0 + 1) cycles go by between
    pulses instead of 19.8 ms. A frame sent in between must still be intact."""
    t0 = 4
    interval = 7 * 4 * 13 * (t0 + 1)
    spi = await mw.setup_dut(dut)
    trace = []
    cocotb.start_soon(record_td(dut, trace))
    await setup_tx(dut, spi, mw.CLK_MHZ)
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x10)
    await mw.write_cfg(spi, 0x60, t0, 0)
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x15)
    del trace[:]
    await ClockCycles(dut.clk, 3 * interval + 200)
    assert all(td in ((0, 0), (1, 0)) for td in trace)
    rises = [i for i in range(1, len(trace)) if trace[i][0] and not trace[i - 1][0]]
    falls = [i for i in range(1, len(trace)) if trace[i - 1][0] and not trace[i][0]]
    assert len(rises) == 3 and [f - r for r, f in zip(rises, falls)] == [mw.CLK_MHZ // 10] * 3, "three 100 ns pulses"
    assert [b - a for a, b in zip(rises, rises[1:])] == [interval] * 2
    full = 7 * 4 * 13 * (68 * byte_cycles(mw.CLK_MHZ) - 5 + 1) * mw.CYCLE_NS * 1e-6
    assert 8 <= full <= 24, f"{full:.1f} ms between pulses at the real T0"
