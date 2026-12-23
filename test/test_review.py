# SPDX-License-Identifier: Apache-2.0
"""Regression tests for program bugs found in the December 2026 deep review.

Each test reproduces a failure the review found on the taped-out RTL and checks the fixed program:

    review_dmx512_real_timing       break and mark-after-break long enough at real DMX timing
    review_eth_sfd_back_to_back     no false SFD from the previous frame's tail
    review_usb_dpll_skewed_edges    packet received when D+ and D- don't switch in the same cycle
    review_usb_ack_event_routing    the ACK fires whatever event input 1 is routed to
    review_can_final_stuff_bit      a stuff bit follows a final run of five equal bits
    review_i2c_master_start_stop_timing  START, repeated START, STOP and bus free times meet UM10204
    review_i2c_master_tx_register_write  a multi-byte write is one transaction; NACK raises the IRQ
    review_usb_nrzi_unstuff_no_extra_byte  no extra byte pushed for the end of packet
    review_onewire_transaction_timing  reset, presence, reads and writes at 1-Wire standard speed
    review_nec_repeat_and_timeouts   repeat codes and cut-off frames don't knock NEC out of step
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
    """DMX512 at 250 kbaud: break >= 92 us, MAB >= 12 us (E1.11 transmitter limits)."""
    spi = await mw.setup_dut(dut)
    cell = 4 * mw.CLK_MHZ                        # 4 us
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
    await ClockCycles(dut.clk, (24 + 3 + 3 * 11) * cell + 500)
    state["on"] = False
    await task
    line = [(u >> 2) & 1 for u in log]
    runs = _runs(line)
    assert runs[0][0] == 1, "line should idle high"
    brk, mab = runs[1], runs[2]
    assert brk[0] == 0 and brk[1] >= 92 * mw.CLK_MHZ, f"break {brk[1] / mw.CLK_MHZ:.1f} us"
    assert mab[0] == 1 and mab[1] >= 12 * mw.CLK_MHZ, f"mark after break {mab[1] / mw.CLK_MHZ:.1f} us"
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
    await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, mw.ETH_T0, 0, mw.ETH_T1, 0)
    await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x47)
    await mw.load_program(spi, mw.load_verified_rules("eth_10baset_tx"), bank=0)
    e1 = 0x50
    await mw.write_cfg(spi, e1 + 0x00, mw.ETH_RX_T0, 0, mw.ETH_RX_T1, 0)
    await mw.write_cfg(spi, e1 + 0x04, 0x07)
    await mw.write_cfg(spi, e1 + 0x05, 0xD5)
    await mw.write_cfg(spi, e1 + 0x06, 0x00)          # inA = uio[0] (looped back from uo_out[2])
    await mw.write_cfg(spi, e1 + 0x0A, 0x01)          # sr_eq mode
    await mw.load_program(spi, mw.load_verified_rules("eth_10baset_sfd_rx"), bank=1)
    dut.uio_in.value = 0
    state = {"on": True}
    task = cocotb.start_soon(_sample(dut, state, [], lambda uo: (uo >> 2) & 1))
    frames = [[0x55, 0xD5, 0x11, 0x42], [0x55, 0x55, 0xD5, 0x12, 0x34],
              [0x55, 0xD5, 0x11, 0xAB], [0x55, 0x55, 0xD5, 0x12, 0x34],
              [0x55, 0xD5, 0x22, 0xAA], [0x55, 0x55, 0xD5, 0x56, 0x78]]
    got = []
    for frame in frames:
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x02)          # TX halted while queuing, RX keeps running
        await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00] + frame)
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x03)
        await ClockCycles(dut.clk, len(frame) * 8 * mw.ETH_BIT + 100)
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
    await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, mw.USB_BIT - 1, 0, (mw.USB_BIT - 1) // 2 - 1, 0)
    await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x57)
    await mw.write_cfg(spi, mw.CFG_ENG0_CONST_CFG, 0x80)
    await mw.write_cfg(spi, mw.CFG_ENG0_IN_MUX, 0x10)     # inA = D- (uio[0]), inB = D+ (uio[1])
    await mw.write_cfg(spi, mw.CFG_ENG0_MATCH_MODE, 0x05)
    await mw.load_program(spi, mw.load_verified_rules("usb_ls_dpll_rx"))
    cell = mw.CLK_HZ / 1.5e6
    for skew in (0, 1, 4, 9 * mw.CLK_MHZ // 50):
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
    await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, mw.USB_BIT - 1, 0, (mw.USB_BIT - 1) // 2 - 1, 0)
    await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x57)
    await mw.write_cfg(spi, mw.CFG_ENG0_CONST_CFG, 0x80)
    await mw.write_cfg(spi, mw.CFG_ENG0_IN_MUX, 0x10)
    await mw.write_cfg(spi, mw.CFG_ENG0_MATCH_MODE, 0x05)
    await mw.load_program(spi, mw.load_verified_rules("usb_ls_dpll_rx"), bank=0)
    await mw.write_cfg(spi, mw.CFG_UO_OUT_SEL0, 0x06, 0x07)    # uo_out[2] = E2 outA (D-), [3] = outB (D+)
    e2 = 0x60
    await mw.write_cfg(spi, e2 + 0x00, mw.USB_BIT - 2, 0, 2 * mw.USB_BIT - 1, 0)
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
            await ClockCycles(dut.clk, mw.USB_BIT)
        dut.uio_in.value = 0x01
        await ClockCycles(dut.clk, 700 * mw.CLK_MHZ // 50)
        state["on"] = False
        await task
        pairs = [((u >> 2) & 1, (u >> 3) & 1) for u in log]
        assert (1, 1) not in pairs, f"CtrlEv {ctrl_ev:#04x}: SE1 driven on differential lines"
        assert (0, 1) in pairs, f"CtrlEv {ctrl_ev:#04x}: the handshake never drove K"
        first_k = pairs.index((0, 1))
        dec_bits, pos, prev = [], first_k + 16, (1, 0)
        while pos < len(pairs) and pairs[pos] != (0, 0):
            sym = pairs[pos]
            dec_bits.append(1 if sym == prev else 0)
            prev = sym
            pos += mw.USB_BIT
        ack = [sum(dec_bits[bi * 8 + k] << k for k in range(8)) for bi in range(len(dec_bits) // 8)]
        assert ack == [0x80, 0xD2], f"CtrlEv {ctrl_ev:#04x}: ACK decoded as {[hex(x) for x in ack]}"
        se0_start = pairs.index((0, 0), first_k)
        se0_end = next(i for i in range(se0_start, len(pairs)) if pairs[i] != (0, 0))
        assert (se0_end - se0_start) == 2 * mw.USB_BIT, f"CtrlEv {ctrl_ev:#04x}: EOP SE0 was {se0_end - se0_start} cycles"
        assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0


def _can_stuff(bits):
    out, prev, run = [], None, 0
    for b in bits:
        out.append(b)
        run = run + 1 if b == prev else 1
        prev = b
        if run == 5:
            out.append(1 - b)
            prev, run = 1 - b, 1
    return out


@cocotb.test()
async def review_can_final_stuff_bit(dut):
    """A frame whose last five bits are equal gets a stuff bit before the node lets go of the bus.
    0x1F ends in five ones (0 follows), 0xE0 ends in five zeros (1 follows), and 0x03 starts with
    SOF + four zeros (ISO 11898-1 stuffs a 1 after the fourth data bit)."""
    spi = await mw.setup_dut(dut)
    await mw.write_cfg(spi, mw.CFG_OD_MASK, 0x01)
    await mw.write_cfg(spi, mw.CFG_UIO_OUT_SEL0, 0x00)
    await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, 7, 0, 3, 0)          # 12 cycles per bit
    await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x37)
    await mw.write_cfg(spi, mw.CFG_ENG0_IN_MUX, 0x00)
    await mw.write_cfg(spi, mw.CFG_ENG0_CTRL_EV, 0x80)
    await mw.write_cfg(spi, mw.CFG_ENG0_MATCH_MODE, 0x04)
    await mw.load_program(spi, mw.load_verified_rules("can_20a_tx_arb"))
    dut.i2c_sda_slave_o.value = 1
    dut.i2c_scl_slave_o.value = 1
    dut.i2c_bus_en.value = 1
    try:
        for payload in ([0xA5, 0x1F], [0x3C, 0xE0], [0x03]):
            await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x70)
            await mw.write_cfg(spi, mw.CFG_CLEAR_IRQ, 0x0F)
            await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00] + payload)
            # ISO 11898-1: SOF (0) is part of the stuffed bit stream (SOF + 0000 in 0x03 gets a 1 stuff bit)
            expected = _can_stuff([0] + [(b >> (7 - k)) & 1 for b in payload for k in range(8)])
            assert len(expected) == (10 if len(payload) == 1 else 18), expected
            log, state = [], {"on": True}

            async def watch():
                while state["on"]:
                    await ClockCycles(dut.clk, 1)
                    log.append((int(dut.i2c_sda_bus.value), int(dut.uio_oe.value) & 1))

            task = cocotb.start_soon(watch())
            await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x71)
            await ClockCycles(dut.clk, 160 + 12 * 24)
            state["on"] = False
            await task
            sof = next(i for i, (bus, _oe) in enumerate(log) if bus == 0)
            wire = [log[sof + 12 * i + 6][0] for i in range(len(expected))]
            assert wire == expected, f"{payload}: wire {wire}, expected {expected}"
            for i in range(len(expected)):
                cell = {bus for bus, _oe in log[sof + 12 * i:sof + 12 * i + 12]}
                assert len(cell) == 1, f"{payload}: bit {i} not a clean 12-cycle cell"
            after = log[sof + 12 * len(expected):]
            assert all(bus == 1 and oe == 0 for bus, oe in after), f"{payload}: bus not released after the stuff bit"
            assert await mw.read_status(spi, mw.STAT_IRQ_STICKY) & 0x01, f"{payload}: no IRQ"
            assert await mw.read_status(spi, mw.STAT_ENG0_STATE) == 0
    finally:
        dut.i2c_sda_slave_o.value = 1
        dut.i2c_bus_en.value = 0


@cocotb.test()
async def review_i2c_master_start_stop_timing(dut):
    """i2c_master_bidir_1x48 at the standard-mode and fast-mode settings from matchwire_timing:
    a write, then a repeated-START read with the next write already queued, against a small
    target model that can stretch every SCL low. Checks the UM10204 minimums for START hold
    (tHD;STA), repeated-START setup (tSU;STA), STOP setup (tSU;STO) and bus free time (tBUF),
    measured on the bus."""
    from host.matchwire_timing import i2c_master, I2C_LIMITS
    spi = await mw.setup_dut(dut)
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x70)
    await mw.write_cfg(spi, mw.CFG_OD_MASK, 0x03)
    await mw.write_cfg(spi, mw.CFG_UIO_OUT_SEL0, 0x00, 0x01)
    await mw.write_cfg(spi, mw.CFG_ENG0_IN_MUX, 0x10)
    await mw.write_cfg(spi, mw.CFG_ENG0_CTRL_EV, 0x80)
    await mw.write_cfg(spi, mw.CFG_ENG0_MATCH_MODE, 0x08)
    await mw.write_cfg(spi, mw.CFG_ENG0_CONST_CFG, 0xA1)
    await mw.load_program(spi, mw.load_verified_rules("i2c_master_bidir_1x48"))
    dut.i2c_sda_slave_o.value = 1
    dut.i2c_scl_slave_o.value = 1
    dut.i2c_bus_en.value = 1
    try:
        for mode, stretch in (("fast", 0), ("fast", 90 * mw.CLK_MHZ // 50), ("standard", 0), ("standard", 10 * mw.CLK_MHZ)):
            timing = i2c_master(mw.CLK_HZ, mode)
            t0, t1 = timing["T0"], timing["T1"]
            lim = I2C_LIMITS[mode]
            await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, t0 & 0xFF, t0 >> 8, t1 & 0xFF, t1 >> 8)
            await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x17)     # read 1 byte after the write
            await mw.write_cfg(spi, mw.CFG_FLUSH_FIFO, 0xFF)
            meas = {"hd_sta": [], "su_sta": [], "su_sto": [], "buf": []}
            st = {"on": True, "cyc": 0}

            async def target():
                """ACKs every byte, answers a read with 0x5A, and optionally holds SCL low for
                `stretch` cycles after every falling edge."""
                pscl = psda = 1
                bits = byte = 0
                ack = reading = False
                rdata, hold = 0, 0
                last_rise = last_stop = start_at = None
                started = False
                while st["on"]:
                    await ClockCycles(dut.clk, 1)
                    st["cyc"] += 1
                    c = st["cyc"]
                    if (int(dut.uio_oe.value) & int(dut.uio_out.value) & 0x03) != 0:
                        raise AssertionError("open-drain violation on I2C pins")
                    scl, sda = int(dut.i2c_scl_bus.value), int(dut.i2c_sda_bus.value)
                    if hold:
                        hold -= 1
                        if hold == 0:
                            dut.i2c_scl_slave_o.value = 1
                    if scl and pscl and sda != psda:
                        if sda == 0:                        # START or repeated START
                            if started and last_rise is not None:
                                meas["su_sta"].append(c - last_rise)
                            elif last_stop is not None:
                                meas["buf"].append(c - last_stop)
                            started, start_at, bits, byte, ack, reading = True, c, 0, 0, False, False
                        else:                               # STOP
                            meas["su_sto"].append(c - last_rise)
                            started, last_stop = False, c
                    if scl and not pscl:
                        last_rise = c
                        if started and not ack and not reading:
                            byte, bits = (byte << 1) | sda, bits + 1
                    if pscl and not scl and started:
                        if start_at is not None:
                            meas["hd_sta"].append(c - start_at)
                            start_at = None
                        if stretch:
                            dut.i2c_scl_slave_o.value = 0
                            hold = stretch
                        if ack:                             # end of our ACK
                            ack = False
                            dut.i2c_sda_slave_o.value = 1
                            if byte & 1 and bits == 8 and rdata == 0:
                                reading, rdata, bits = True, 0x5A, 1
                                dut.i2c_sda_slave_o.value = (rdata >> 7) & 1
                            else:
                                bits, byte = 0, 0
                        elif reading:
                            if bits < 8:
                                dut.i2c_sda_slave_o.value = (rdata >> (7 - bits)) & 1
                                bits += 1
                            else:                           # master's ACK/NACK bit
                                dut.i2c_sda_slave_o.value = 1
                                reading = False
                        elif bits == 8:
                            ack = True
                            dut.i2c_sda_slave_o.value = 0
                    pscl, psda = scl, sda

            task = cocotb.start_soon(target())
            await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00, 0xA0, 0x10])
            await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x71)
            # queue the next write once the read has started, so the next START follows the STOP
            for _ in range(4000):
                if meas["su_sta"]:
                    break
                await ClockCycles(dut.clk, 10)
            assert meas["su_sta"], f"{mode}: repeated START never observed"
            await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x07)
            await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00, 0xA0, 0x20, 0x33])
            for _ in range(400):
                await ClockCycles(dut.clk, 500)
                if len(meas["su_sto"]) >= 2 and await mw.read_status(spi, mw.STAT_ENG0_STATE) == 0:
                    break
            st["on"] = False
            await task
            await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x70)
            ctx = f"{mode} T0={t0} T1={t1} stretch={stretch}"
            dut._log.info(f"{ctx}: shortest cycles " + ", ".join(f"{k} {min(v) if v else '-'}" for k, v in meas.items()))
            assert len(meas["hd_sta"]) == 3 and len(meas["su_sta"]) == 1 and len(meas["su_sto"]) == 2 \
                and len(meas["buf"]) == 1, f"{ctx}: bus conditions seen {meas}"
            assert max(meas["buf"]) < 4 * (t0 + 1) + 10, f"{ctx}: the queued write didn't follow the STOP directly"
            for name, key in (("tHD;STA", "hd_sta"), ("tSU;STA", "su_sta"), ("tSU;STO", "su_sto"), ("tBUF", "buf")):
                shortest = mw.ns(min(meas[key])) * 1e-9
                assert shortest >= lim[key], f"{ctx}: {name} {shortest * 1e9:.0f} ns, minimum {lim[key] * 1e9:.0f} ns"
            assert await mw.pop_rx_burst(spi, 0, 1) == [0x5A], ctx
            assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0, ctx
    finally:
        dut.i2c_sda_slave_o.value = 1
        dut.i2c_scl_slave_o.value = 1
        dut.i2c_bus_en.value = 0


@cocotb.test()
async def review_i2c_master_tx_register_write(dut):
    """i2c_master_tx sends the whole TX FIFO as one transaction (a register write needs the
    address, the register and the data in one), checks every ACK, and on a NACK raises the IRQ,
    drops the rest and sends STOP. SDA must never move on an SCL edge, and SDA may only change
    while SCL is high for the START and the STOP."""
    from cocotb.triggers import RisingEdge
    from cocotbext.i2c import I2cMemory
    from host.matchwire_timing import i2c_master
    spi = await mw.setup_dut(dut)
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x10)
    await mw.write_cfg(spi, mw.CFG_OD_MASK, 0x03)
    await mw.write_cfg(spi, mw.CFG_UIO_OUT_SEL0, 0x00, 0x01)
    await mw.write_cfg(spi, mw.CFG_ENG0_IN_MUX, 0x10)
    await mw.write_cfg(spi, mw.CFG_ENG0_CTRL_EV, 0x80)
    await mw.write_cfg(spi, mw.CFG_ENG0_MATCH_MODE, 0x08)
    await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x07)
    timing = i2c_master(mw.CLK_HZ, "fast")
    t0, t1 = timing["T0"], timing["T1"]
    await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, t0, 0, t1, 0)
    await mw.load_program(spi, mw.load_verified_rules("i2c_master_tx"))
    dut.i2c_sda_slave_o.value = 1
    dut.i2c_scl_slave_o.value = 1
    dut.i2c_bus_en.value = 1
    await ClockCycles(dut.clk, 4)
    mem = I2cMemory(sda=dut.i2c_sda_bus, sda_o=dut.i2c_sda_slave_o,
                    scl=dut.i2c_scl_bus, scl_o=dut.i2c_scl_slave_o, addr=0x50, size=256)
    events, errors, watching = [], [], True

    def master_sda():
        return 0 if (int(dut.uio_oe.value) & 1) and not (int(dut.uio_out.value) & 1) else 1

    async def monitor():
        await RisingEdge(dut.clk)
        pscl, psda, pm = int(dut.i2c_scl_bus.value), int(dut.i2c_sda_bus.value), master_sda()
        while watching:
            await RisingEdge(dut.clk)
            scl, sda, m = int(dut.i2c_scl_bus.value), int(dut.i2c_sda_bus.value), master_sda()
            if m != pm and scl != pscl:
                errors.append(f"master moved SDA on an SCL edge (scl {pscl}->{scl})")
            if sda != psda and scl == 1 and pscl == 1:
                events.append("S" if sda == 0 else "P")
            pscl, psda, pm = scl, sda, m

    async def run_until_idle():
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x11)
        for _ in range(200):
            await ClockCycles(dut.clk, 400)
            if await mw.read_status(spi, mw.STAT_ENG0_STATE) == 0:
                break
        else:
            raise AssertionError("I2C master did not return to idle")
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x10)

    mon = cocotb.start_soon(monitor())
    try:
        await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00, 0xA0, 0x40, 0x11, 0x22, 0x33])
        await run_until_idle()
        assert events == ["S", "P"], f"register write: bus events {events}"
        assert mem.read_mem(0x40, 3) == bytes([0x11, 0x22, 0x33]), f"memory {mem.read_mem(0x40, 3).hex()}"
        assert await mw.read_status(spi, mw.STAT_FIFO_FLAGS) & 0x10 == 0, "something was pushed to RX"
        # absent device: NACK on the address, IRQ, the rest dropped, STOP
        events.clear()
        await mw.write_cfg(spi, mw.CFG_CLEAR_IRQ, 0x0F)
        await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00, 0xA2, 0x40, 0x99])
        await run_until_idle()
        assert events == ["S", "P"], f"NACK: bus events {events}"
        assert await mw.read_status(spi, mw.STAT_IRQ_STICKY) & 0x01, "no IRQ on NACK"
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x10)
        await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00] + [0x10 + i for i in range(7)])
        assert (await mw.read_status(spi, mw.STAT_FIFO_FLAGS) & 0x01) == 0x01, "TX FIFO not drained after NACK"
        await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00, 0x77])
        assert (await mw.read_status(spi, mw.STAT_FIFO_FLAGS) & 0x01) == 0x00, "E0 TX FIFO should be full at 8 bytes"
        await mw.write_cfg(spi, mw.CFG_FLUSH_FIFO, 0x01)
        assert mem.read_mem(0x40, 3) == bytes([0x11, 0x22, 0x33]), "memory changed after a NACK"
        assert not errors, errors[:3]
        assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0
    finally:
        watching = False
        await mon
        dut.i2c_bus_en.value = 0


@cocotb.test()
async def review_usb_nrzi_unstuff_no_extra_byte(dut):
    """usb_nrzi_stuff_tx looped back into usb_nrzi_unstuff_rx: the receiver must push exactly the
    bytes after SYNC and nothing for the end of packet. Payloads include bytes that end on a sixth
    1 (a stuff bit follows) and random ones from a fixed seed."""
    import random
    rng = random.Random(2026)
    spi = await mw.setup_dut(dut)
    await mw.write_cfg(spi, mw.CFG_UO_OUT_SEL0, 0x00)
    await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, 14, 0)             # 16 cycles per bit
    await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x57)
    await mw.write_cfg(spi, mw.CFG_ENG0_CTRL_EV, 0x00)
    await mw.load_program(spi, mw.load_verified_rules("usb_nrzi_stuff_tx"), bank=0)
    b2 = 0x60
    await mw.write_cfg(spi, b2 + 0x00, 15, 0, 7, 0)
    await mw.write_cfg(spi, b2 + 0x04, 0x57)
    await mw.write_cfg(spi, b2 + 0x05, 0x80)
    await mw.write_cfg(spi, b2 + 0x06, 0x00)
    await mw.write_cfg(spi, b2 + 0x07, 0x00)
    await mw.write_cfg(spi, b2 + 0x0A, 0x05)
    await mw.load_program(spi, mw.load_verified_rules("usb_nrzi_unstuff_rx"), bank=2)
    dut.uio_in.value = 1
    state = {"on": True}

    async def loop():
        while state["on"]:
            await ClockCycles(dut.clk, 1)
            dut.uio_in.value = (int(dut.uo_out.value) >> 2) & 1

    task = cocotb.start_soon(loop())
    try:
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x35)
        await ClockCycles(dut.clk, 25)
        cases = [[0xFC], [0x55, 0xFC], [0xFF, 0x7E], [0x3F], [0xFF]]
        cases += [[rng.randrange(256) for _ in range(rng.randrange(1, 4))] for _ in range(10)]
        for payload in cases:
            await mw.write_cfg(spi, mw.CFG_CLEAR_IRQ, 0x0F)
            await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00, 0x80] + payload)
            await ClockCycles(dut.clk, 16 * 10 * (len(payload) + 1) + 400)
            got = []
            while await mw.read_status(spi, mw.STAT_FIFO_FLAGS) & 0x40:
                got += await mw.pop_rx_burst(spi, 2, 1)
            assert got == payload, f"sent {[hex(b) for b in payload]}, received {[hex(b) for b in got]}"
            assert await mw.read_status(spi, mw.STAT_IRQ_STICKY) & 0x04, f"{payload}: no end-of-packet IRQ"
        assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0
    finally:
        state["on"] = False
        await task


@cocotb.test()
async def review_onewire_transaction_timing(dut):
    """onewire_master_tx against a 1-Wire device model on uio[0]: reset and
    presence, Skip ROM + Read Scratchpad with 9 read slots, then a bus with no device (presence
    byte 0x80). The model checks the master's timing against the 1-Wire standard-speed limits (reset low >= 480 us, a
    read or write-1 low 1-15 us, write-0 low 60-120 us, slots >= 60 us with >= 1 us recovery,
    >= 480 us after the reset before the first slot) and samples writes 30 us into the slot. To keep
    the simulation short, time is scaled to 10 cycles per microsecond: T0 = 59, T1 = 699 here are
    T0 = 299, T1 = 3499 at 50 MHz and T0 = 359, T1 = 4199 at 60 MHz."""
    us = 10                                                       # cycles per microsecond
    spi = await mw.setup_dut(dut)
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x10)
    await mw.write_cfg(spi, mw.CFG_OD_MASK, 0x01)
    await mw.write_cfg(spi, mw.CFG_UIO_OUT_SEL0, 0x00)
    await mw.write_cfg(spi, mw.CFG_ENG0_IN_MUX, 0x00)
    await mw.write_cfg(spi, mw.CFG_ENG0_CTRL_EV, 0x00)
    await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x67)
    await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, 59, 0, 699 & 0xFF, 699 >> 8)
    await mw.load_program(spi, mw.load_verified_rules("onewire_master_tx"))
    dut.i2c_sda_slave_o.value = 1
    dut.i2c_scl_slave_o.value = 1
    dut.i2c_bus_en.value = 1
    scratch = [0x50, 0x05, 0x4B, 0x46, 0x7F, 0xFF, 0x0C, 0x10, 0x1C]
    dev = {"present": True, "on": True, "errors": [], "written": [], "resets": 0}

    def master_low():
        return (int(dut.uio_oe.value) & 1) and not (int(dut.uio_out.value) & 1)

    async def device():
        cyc = 0
        low_start = None            # when the master started pulling low
        released = None             # when the master last let go
        after_reset = None          # reset release time, until the first slot
        prev_slot_start = None      # start of previous slot (checks >= 60 us total slot period)
        pull = (0, 0)               # the device holds the bus low for cycles in [start, end)
        sample_at = None
        bits = nbits = 0
        reading = []
        while dev["on"]:
            await ClockCycles(dut.clk, 1)
            cyc += 1
            m = master_low()
            if (int(dut.uio_oe.value) & int(dut.uio_out.value) & 0x01) != 0:
                dev["errors"].append("open-drain violation on 1-Wire pin")
            if m and low_start is None:                         # a slot (or a reset) starts
                if low_start is None and after_reset is None and prev_slot_start is not None:
                    if cyc - prev_slot_start < 60 * us:
                        dev["errors"].append(f"slot lasted {(cyc - prev_slot_start) / us:.1f} us (< 60 us)")
                low_start = cyc
                if after_reset is not None:
                    if cyc - after_reset < 480 * us:
                        dev["errors"].append(f"first slot {(cyc - after_reset) / us:.0f} us after the reset")
                    after_reset = None
                    prev_slot_start = cyc
                else:
                    prev_slot_start = cyc
                if released is not None and cyc - released < 1 * us:
                    dev["errors"].append("slot recovery under 1 us")
                if dev["present"] and reading:
                    bit = (reading[0] >> nbits) & 1
                    nbits += 1
                    if nbits == 8:
                        reading.pop(0)
                        nbits = 0
                    if bit == 0:
                        pull = (cyc, cyc + 15 * us)              # answer 0: valid for standard tRDV <= 15 us
                elif dev["present"]:
                    sample_at = cyc + 30 * us
            elif not m and low_start is not None:               # the master lets go
                low = cyc - low_start
                low_start, released = None, cyc
                if low >= 480 * us:
                    dev["resets"] += 1
                    bits = nbits = 0
                    reading, sample_at, after_reset, prev_slot_start = [], None, cyc, None
                    if dev["present"]:
                        pull = (cyc + 30 * us, cyc + 150 * us)   # presence pulse
                elif not (1 * us <= low <= 15 * us or 60 * us <= low <= 120 * us):
                    dev["errors"].append(f"slot low for {low / us:.1f} us: neither a 1/read nor a 0")
            if sample_at is not None and cyc == sample_at:      # a write slot: read the bus 30 us in
                sample_at = None
                bits |= int(dut.i2c_sda_bus.value) << nbits
                nbits += 1
                if nbits == 8:
                    dev["written"].append(bits)
                    bits = nbits = 0
                    if dev["written"][-2:] == [0xCC, 0xBE]:
                        reading = list(scratch)
            dut.i2c_sda_slave_o.value = 0 if pull[0] <= cyc < pull[1] else 1

    task = cocotb.start_soon(device())
    try:
        await mw.write_cfg(spi, mw.CFG_CLEAR_IRQ, 0x0F)
        await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00, 0xCC, 0xBE] + [0xFF] * 6)
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x11)
        got, pushed = [], 6
        for _ in range(2000):
            await ClockCycles(dut.clk, 400)
            flags = await mw.read_status(spi, mw.STAT_FIFO_FLAGS)
            if flags & 0x10:
                got += await mw.pop_rx_burst(spi, 0, 1)
            if pushed < 9 and flags & 0x01:
                await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00, 0xFF])
                pushed += 1
            if len(got) == 12:
                break
        assert not dev["errors"], dev["errors"][:3]
        assert dev["resets"] == 1, f"{dev['resets']} resets for one batch"
        assert got == [0x00, 0xCC, 0xBE] + scratch, f"RX {[hex(b) for b in got]}"
        assert dev["written"] == [0xCC, 0xBE], f"written {[hex(b) for b in dev['written']]}"
        # nobody on the bus: the presence byte says so. A batch is whatever is queued when the
        # reset starts, so wait for the first one to end before queuing the next.
        for _ in range(200):
            if await mw.read_status(spi, mw.STAT_ENG0_STATE) == 0:
                break
            await ClockCycles(dut.clk, 10 * us)
        else:
            raise AssertionError("1-Wire master did not return to idle after first batch")
        dev["present"] = False
        await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00, 0xCC])
        await ClockCycles(dut.clk, 1300 * us + 8 * 90 * us)
        assert await mw.read_status(spi, mw.STAT_ENG0_STATE) == 0
        assert await mw.pop_rx_burst(spi, 0, 2) == [0x80, 0xCC], "presence byte without a device"
        assert not dev["errors"], dev["errors"][:3]
        assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0
    finally:
        dev["on"] = False
        await task
        dut.i2c_bus_en.value = 0


@cocotb.test()
async def review_nec_repeat_and_timeouts(dut):
    """nec_ir_rx with NEC timing scaled to 1 cycle per microsecond. T0 = 1199 and T1 = 1124 are 1.2 ms and
    1.125 ms, as at 50 MHz. At 60 MHz the 16-bit timer ends at 1.092 ms, so both are 1091 there. A noise
    glitch, a frame, two repeat codes (IRQ, nothing pushed), a frame cut off after 13 bits, then
    another frame, which must come out intact."""
    longest = 65536 // mw.CLK_MHZ                              # microseconds that fit in the timer
    t0, t1 = min(1200, longest) - 1, min(1125, longest) - 1
    spi = await mw.setup_dut(dut)
    dut.uart_rx_pin.value = 1
    await mw.write_cfg(spi, mw.CFG_ENG0_IN_MUX, 0x08)          # inA = ui_in[3]
    await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, t0 & 0xFF, t0 >> 8, t1 & 0xFF, t1 >> 8)
    await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x37)
    await mw.write_cfg(spi, mw.CFG_ENG0_CTRL_EV, 0x00)
    await mw.load_program(spi, mw.load_verified_rules("nec_ir_rx"))
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x11)

    async def level(v, us):
        dut.uart_rx_pin.value = v
        await ClockCycles(dut.clk, us)

    async def frame(data, nbits=32):
        await level(0, 9000)
        await level(1, 4500)
        bits = [(data[i // 8] >> (i % 8)) & 1 for i in range(32)][:nbits]
        for b in bits:
            await level(0, 562)
            await level(1, 1687 if b else 562)
        if nbits == 32:
            await level(0, 562)
        await level(1, 5000)

    async def irq():
        v = await mw.read_status(spi, mw.STAT_IRQ_STICKY) & 0x01
        await mw.write_cfg(spi, mw.CFG_CLEAR_IRQ, 0x01)
        return v

    async def rx():
        out = []
        while await mw.read_status(spi, mw.STAT_FIFO_FLAGS) & 0x10:
            out += await mw.pop_rx_burst(spi, 0, 1)
        return out

    await level(0, 300)                                        # glitch, shorter than T0 + 1
    await level(1, 2000)
    assert not await irq(), "glitch falsely raised IRQ"
    assert await rx() == [], "glitch pushed data"
    a = [0x00, 0xFF, 0x45, 0xBA]
    await frame(a)
    assert await rx() == a, "first frame"
    assert await irq(), "no IRQ after a frame"
    for n in range(2):
        await level(0, 9000)
        await level(1, 2250)
        await level(0, 562)
        await level(1, 20000)
        assert await irq(), f"no IRQ for repeat code {n}"
        assert await rx() == [], f"repeat code {n} pushed data"
    await frame([0x12, 0x34, 0x56, 0x78], nbits=13)            # cut off: only the first byte arrives
    assert await mw.read_status(spi, mw.STAT_ENG0_STATE) == 0, "stuck after a cut-off frame"
    partial = await rx()
    assert partial == [0x12], f"cut-off frame pushed {partial}"
    await irq()
    b = [0x10, 0xEF, 0x07, 0xF8]
    await frame(b)
    assert await rx() == b, "frame after the cut-off one"
    assert await irq(), "no IRQ after the last frame"
    assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0
