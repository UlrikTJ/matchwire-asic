# SPDX-License-Identifier: Apache-2.0
"""Regression tests for program bugs found in the December 2026 deep review.

Each test reproduces a failure the review found on the taped-out RTL and checks the fixed program:

    review_dmx512_real_timing       break and mark-after-break long enough at real DMX timing
    review_eth_sfd_back_to_back     no false SFD from the previous frame's tail
    review_usb_dpll_skewed_edges    packet received when D+ and D- don't switch in the same cycle
    review_usb_ack_event_routing    the ACK fires whatever event input 1 is routed to
"""
import cocotb
from cocotb.triggers import ClockCycles

import test as mw


async def _sample(dut, state, log, loopback=None):
    """Log uo_out every cycle; optionally feed a function of it back into uio_in."""
    while state["on"]:
        await ClockCycles(dut.clk, 1)
        uo = int(dut.uo_out.value)
        log.append(uo)
        if loopback is not None:
            dut.uio_in.value = loopback(uo)


def _runs(levels):
    out, cur, n = [], levels[0], 0
    for v in levels:
        if v == cur:
            n += 1
        else:
            out.append((cur, n))
            cur, n = v, 1
    out.append((cur, n))
    return out


@cocotb.test()
async def review_dmx512_real_timing(dut):
    """DMX512 at 250 kbaud and 50 MHz: break >= 92 us, MAB >= 12 us (E1.11 transmitter limits)."""
    spi = await mw.setup_dut(dut)
    cell = 200                                   # 4 us at 50 MHz
    await mw.write_cfg(spi, mw.CFG_UO_OUT_SEL0, 0x00)
    t0, t1 = cell - 1, 2 * cell - 1
    await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, t0 & 0xFF, t0 >> 8, t1 & 0xFF, t1 >> 8)
    await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, (11 << 4) | 7)
    await mw.write_cfg(spi, mw.CFG_ENG0_CONST_CFG, 0x00)
    await mw.write_cfg(spi, mw.CFG_ENG0_CTRL_EV, 0x00)
    await mw.load_program(spi, mw.load_verified_rules("dmx512_tx"))
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x01)
    await ClockCycles(dut.clk, 20)
    state, log = {"on": True}, []
    task = cocotb.start_soon(_sample(dut, state, log))
    await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00, 0xFF, 0x42])
    await ClockCycles(dut.clk, 4800 + 600 + 3 * 11 * cell + 500)
    state["on"] = False
    await task
    line = [(u >> 2) & 1 for u in log]
    runs = _runs(line)
    assert runs[0][0] == 1, "line should idle high"
    brk, mab = runs[1], runs[2]
    assert brk[0] == 0 and brk[1] >= 92 * 50, f"break {brk[1] / 50:.1f} us"
    assert mab[0] == 1 and mab[1] >= 12 * 50, f"mark after break {mab[1] / 50:.1f} us"
    t = sum(n for _, n in runs[:3])
    slots = []
    for _ in range(3):
        bits = [line[t + cell * k + cell // 2] for k in range(11)]
        assert bits[0] == 0 and bits[9] == 1 and bits[10] == 1, f"bad 8N2 framing {bits}"
        slots.append(sum(b << i for i, b in enumerate(bits[1:9])))
        t += 11 * cell
    assert slots == [0x00, 0xFF, 0x42], slots
    assert await mw.read_status(spi, mw.STAT_IRQ_STICKY) & 0x01


@cocotb.test()
async def review_eth_sfd_back_to_back(dut):
    """eth_10baset_tx on E0 looped into eth_10baset_sfd_rx on E1. A frame ending in 0xAB used to make
    the next frame's first preamble edge look like an SFD, shifting its payload by a bit."""
    spi = await mw.setup_dut(dut)
    await mw.write_cfg(spi, mw.CFG_UO_OUT_SEL0, 0x00, 0x01)
    await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, 1, 0, 2, 0)
    await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x47)
    await mw.load_program(spi, mw.load_verified_rules("eth_10baset_tx"), bank=0)
    e1 = 0x50
    await mw.write_cfg(spi, e1 + 0x00, 2, 0, 4, 0)
    await mw.write_cfg(spi, e1 + 0x04, 0x07)
    await mw.write_cfg(spi, e1 + 0x05, 0xD5)
    await mw.write_cfg(spi, e1 + 0x06, 0x00)          # inA = uio[0] (looped back from uo_out[2])
    await mw.write_cfg(spi, e1 + 0x0A, 0x01)          # sr_eq mode
    await mw.load_program(spi, mw.load_verified_rules("eth_10baset_sfd_rx"), bank=1)
    dut.uio_in.value = 0
    state, log = {"on": True}, []
    task = cocotb.start_soon(_sample(dut, state, log, lambda uo: (uo >> 2) & 1))
    frames = [[0x55, 0xD5, 0x11, 0x42], [0x55, 0x55, 0xD5, 0x12, 0x34],
              [0x55, 0xD5, 0x11, 0xAB], [0x55, 0x55, 0xD5, 0x12, 0x34],
              [0x55, 0xD5, 0x22, 0xAA], [0x55, 0x55, 0xD5, 0x56, 0x78]]
    got = []
    for frame in frames:
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x02)          # TX halted while queuing, RX keeps running
        await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00] + frame)
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x03)
        await ClockCycles(dut.clk, len(frame) * 40 + 100)
        rx = []
        while (await mw.read_status(spi, mw.STAT_FIFO_FLAGS)) & 0x20:
            rx += await mw.pop_rx_burst(spi, 1, 1)
        got.append(rx)
    state["on"] = False
    await task
    want = [f[f.index(0xD5) + 1:] for f in frames]
    assert got == want, f"received {got}"
    assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0


def _usb_symbols(payload):
    """(D+, D-) as uio_in values for SYNC + payload, NRZI with stuffing, then EOP: J = D- high."""
    bits = [(b >> i) & 1 for b in [0x80] + payload for i in range(8)]
    stuffed, ones = [], 0
    for b in bits:
        stuffed.append(b)
        ones = ones + 1 if b else 0
        if ones == 6:
            stuffed.append(0)
            ones = 0
    j, syms = True, []
    for b in stuffed:
        if b == 0:
            j = not j
        syms.append(0x01 if j else 0x02)           # uio[0] = D-, uio[1] = D+
    return syms + [0x00, 0x00, 0x01]


@cocotb.test()
async def review_usb_dpll_skewed_edges(dut):
    """USB low speed lets both lines sit low for up to 210 ns during a transition. The receiver used
    to need D- and D+ to switch in the same cycle and lost the whole packet otherwise."""
    spi = await mw.setup_dut(dut)
    await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, 32, 0, 15, 0)
    await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x57)
    await mw.write_cfg(spi, mw.CFG_ENG0_CONST_CFG, 0x80)
    await mw.write_cfg(spi, mw.CFG_ENG0_IN_MUX, 0x10)     # inA = D- (uio[0]), inB = D+ (uio[1])
    await mw.write_cfg(spi, mw.CFG_ENG0_MATCH_MODE, 0x05)
    await mw.load_program(spi, mw.load_verified_rules("usb_ls_dpll_rx"))
    cell = 50e6 / 1.5e6
    for skew in (0, 1, 4, 9):
        payload = [0x37, 0xFF, 0x00, 0xA5]           # 4 bytes: fits E0's RX FIFO
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x10)
        await mw.write_cfg(spi, mw.CFG_FLUSH_FIFO, 0xFF)
        dut.uio_in.value = 0x01
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x11)
        await ClockCycles(dut.clk, 40)
        t, prev, got = 0, 0x01, []
        for k, s in enumerate(_usb_symbols(payload)):
            nxt = round((k + 1) * cell)
            n = nxt - t
            if skew and s != prev and s != 0x00 and prev != 0x00:
                dut.uio_in.value = 0x00                 # one line has moved, the other hasn't yet
                await ClockCycles(dut.clk, skew)
                n -= skew
            dut.uio_in.value = s
            await ClockCycles(dut.clk, n)
            t, prev = nxt, s
        dut.uio_in.value = 0x01
        await ClockCycles(dut.clk, 200)
        while (await mw.read_status(spi, mw.STAT_FIFO_FLAGS)) & 0x10:
            got += await mw.pop_rx_burst(spi, 0, 1)
        assert got == payload, f"skew {skew} cycles: got {[hex(x) for x in got]}"


@cocotb.test()
async def review_usb_ack_event_routing(dut):
    """usb_ls_diff_tx answers on event input 0. It used to need event input 1 to be 0 as well, so the
    SDK's default routing (both inputs on channel 0) never sent the ACK."""
    spi = await mw.setup_dut(dut)
    await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, 32, 0, 15, 0)
    await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x57)
    await mw.write_cfg(spi, mw.CFG_ENG0_CONST_CFG, 0x80)
    await mw.write_cfg(spi, mw.CFG_ENG0_IN_MUX, 0x10)
    await mw.write_cfg(spi, mw.CFG_ENG0_MATCH_MODE, 0x05)
    await mw.load_program(spi, mw.load_verified_rules("usb_ls_dpll_rx"), bank=0)
    await mw.write_cfg(spi, mw.CFG_UO_OUT_SEL0, 0x06, 0x07)    # uo_out[2] = E2 outA (D-), [3] = outB (D+)
    e2 = 0x60
    await mw.write_cfg(spi, e2 + 0x00, 31, 0, 65, 0)
    await mw.write_cfg(spi, e2 + 0x04, 0x57)
    await mw.load_program(spi, mw.load_verified_rules("usb_ls_diff_tx"), bank=2)
    for ctrl_ev in (0x08, 0x00):                 # event input 1 on channel 1, or on channel 0 too
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x30)
        await mw.write_cfg(spi, e2 + 0x07, ctrl_ev)
        await mw.write_cfg(spi, mw.CFG_FLUSH_FIFO, 0xFF)
        await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x02, 0x80, 0xD2])
        dut.uio_in.value = 0x01
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x35)
        await ClockCycles(dut.clk, 20)
        state, log = {"on": True}, []
        task = cocotb.start_soon(_sample(dut, state, log))
        for s in _usb_symbols([0x37]):
            dut.uio_in.value = s
            await ClockCycles(dut.clk, 33)
        dut.uio_in.value = 0x01
        await ClockCycles(dut.clk, 700)
        state["on"] = False
        await task
        pairs = {((u >> 2) & 1, (u >> 3) & 1) for u in log}
        assert (0, 1) in pairs, f"CtrlEv {ctrl_ev:#04x}: the handshake never drove K"
