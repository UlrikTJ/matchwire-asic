# SPDX-License-Identifier: Apache-2.0
"""Captures for the third-party decoder check.

Each test runs a program from the bundle, records the chip's output pins cycle by cycle and
writes them to sigrok_captures/<name>.vcd, together with the sigrok-cli decoder to run and the
values that decoder must report (sigrok_captures/<name>.json). check_sigrok.py then runs
sigrok-cli (libsigrokdecode's own decoders, which we didn't write) over every capture.
CI installs sigrok-cli and runs the check after the cocotb suite.
"""
import json
import os
import random

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge

import test as mw
from test_fuzz import _StretchingI2cMemory, can_stuff

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sigrok_captures")


def write_capture(name, signals, decoder, annotations, expected, ignore=()):
    """signals: {channel: [0/1 per clock cycle]}. VCD timescale 10 ns (100 MHz sample rate) at 50 MHz and
    1 ns at 60 MHz, whose cycle isn't a whole number of 10 ns.
    `ignore` lists annotation texts to drop before comparing (labels that only some decoder
    versions print in the selected rows)."""
    os.makedirs(OUT, exist_ok=True)
    names = list(signals)
    ids = {n: chr(33 + i) for i, n in enumerate(names)}
    n = len(signals[names[0]])
    unit = 10 if mw.CYCLE_NS % 10 == 0 else 1
    lines = [f"$timescale {unit}ns $end", "$scope module chip $end"]
    lines += [f"$var wire 1 {ids[k]} {k} $end" for k in names]
    lines += ["$upscope $end", "$enddefinitions $end"]
    prev = {}
    for t in range(n):
        changes = [f"{signals[k][t]}{ids[k]}" for k in names if prev.get(k) != signals[k][t]]
        if changes:
            lines.append(f"#{round(t * mw.CYCLE_NS / unit)}")
            lines += changes
            prev.update({k: signals[k][t] for k in names})
    lines.append(f"#{round(n * mw.CYCLE_NS / unit)}")
    with open(os.path.join(OUT, name + ".vcd"), "w") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(OUT, name + ".json"), "w") as fh:
        json.dump({"decoder": decoder, "annotations": annotations, "expected": expected,
                   "ignore": list(ignore)}, fh, indent=1)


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


def _uart_decode(levels, bit):
    """8N1 bytes from a per-cycle line trace, sampled mid-bit (our own check, next to sigrok's)."""
    out, t = [], 1
    while t < len(levels) - 10 * bit:
        if levels[t - 1] == 1 and levels[t] == 0:
            cells = [levels[t + bit * k + bit // 2] for k in range(10)]
            assert cells[0] == 0 and cells[9] == 1, f"bad UART frame at cycle {t}: {cells}"
            out.append(sum(b << i for i, b in enumerate(cells[1:9])))
            t += 10 * bit - bit // 2
        else:
            t += 1
    return out


def _spi_decode(sig, mode):
    """MOSI bytes (MSB first) sampled on the edge the SPI mode says, while CS is low."""
    cpol, cpha = mode >> 1, mode & 1
    out, cur, n = [], 0, 0
    for t in range(1, len(sig["clk"])):
        if sig["cs"][t]:
            cur = n = 0
            continue
        prev, now = sig["clk"][t - 1], sig["clk"][t]
        leading = prev == cpol and now != cpol
        trailing = prev != cpol and now == cpol
        if (leading and not cpha) or (trailing and cpha):
            cur, n = (cur << 1) | sig["mosi"][t - 1], n + 1
            if n == 8:
                out.append(cur)
                cur = n = 0
    return out


async def record(dut, cycles, probes):
    """Sample callables once per clock for `cycles` cycles."""
    out = {k: [] for k in probes}
    for _ in range(cycles):
        await RisingEdge(dut.clk)
        for k, f in probes.items():
            out[k].append(f())
    return out


@cocotb.test()
async def sigrok_uart_tx(dut):
    rng = random.Random(0x51A1)
    spi = await mw.setup_dut(dut)
    bit = 48
    data = [rng.randrange(256) for _ in range(16)]
    await mw.write_cfg(spi, mw.CFG_UO_OUT_SEL0, 0x00)
    await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, bit - 1, 0)
    await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x07)
    await mw.write_cfg(spi, mw.CFG_ENG0_CTRL_EV, 0x00)
    await mw.load_program(spi, mw.load_verified_rules("uart_tx"))
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x01)
    await ClockCycles(dut.clk, 10)
    rec = cocotb.start_soon(record(dut, 400 + len(data) * 10 * bit + 2000, {"tx": lambda: int(dut.uart_tx_pin.value)}))
    for i in range(0, len(data), 8):
        await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00] + data[i:i + 8])
        await ClockCycles(dut.clk, 8 * 10 * bit)
    sig = await rec
    assert _uart_decode(sig["tx"], bit) == data
    assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0
    write_capture("uart_tx", sig, f"uart:rx=tx:baudrate={round(mw.CLK_HZ / bit)}", "uart=rx-data",
                  [f"{b:02X}" for b in data])


@cocotb.test()
async def sigrok_spi_master(dut):
    rng = random.Random(0x51A2)
    spi = await mw.setup_dut(dut)
    await mw.write_cfg(spi, mw.CFG_UO_OUT_SEL0, 0x00, 0x01, 0x02)
    await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x07)
    await mw.write_cfg(spi, mw.CFG_ENG0_CTRL_EV, 0x80)
    await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, 7, 0)
    for mode in range(4):
        data = [rng.randrange(256) for _ in range(4)]
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x00)
        await mw.write_cfg(spi, mw.CFG_FLUSH_FIFO, 0xFF)
        await mw.load_program(spi, mw.load_verified_rules(f"spi_master_mode{mode}"))
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x01)
        await ClockCycles(dut.clk, 20)
        uo = lambda k: (lambda: (int(dut.uo_out.value) >> k) & 1)
        rec = cocotb.start_soon(record(dut, 3000, {"mosi": uo(2), "clk": uo(3), "cs": uo(4)}))
        await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00] + data)
        sig = await rec
        assert _spi_decode(sig, mode) == data, f"mode {mode}: {_spi_decode(sig, mode)}"
        assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0
        write_capture(f"spi_master_mode{mode}", sig,
                      f"spi:clk=clk:mosi=mosi:cs=cs:cpol={mode >> 1}:cpha={mode & 1}", "spi=mosi-data",
                      [f"{b:02X}" for b in data])


@cocotb.test()
async def sigrok_i2c_master(dut):
    rng = random.Random(0x51A3)
    spi = await mw.setup_dut(dut)
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x70)
    await mw.write_cfg(spi, mw.CFG_OD_MASK, 0x03)
    await mw.write_cfg(spi, mw.CFG_UIO_OUT_SEL0, 0x00, 0x01)
    await mw.write_cfg(spi, mw.CFG_ENG0_IN_MUX, 0x10)
    await mw.write_cfg(spi, mw.CFG_ENG0_CTRL_EV, 0x80)
    await mw.write_cfg(spi, mw.CFG_ENG0_MATCH_MODE, 0x08)
    await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, mw.I2C_FAST_T0, 0, mw.I2C_FAST_T1, 0)      # the 400 kHz setting
    await mw.write_cfg(spi, mw.CFG_ENG0_CONST_CFG, 0xA1)
    await mw.load_program(spi, mw.load_verified_rules("i2c_master_bidir_1x48"))
    dut.i2c_sda_slave_o.value = 1
    dut.i2c_scl_slave_o.value = 1
    dut.i2c_bus_en.value = 1
    _StretchingI2cMemory(rng, sda=dut.i2c_sda_bus, sda_o=dut.i2c_sda_slave_o,
                         scl=dut.i2c_scl_bus, scl_o=dut.i2c_scl_slave_o, addr=0x50, size=256)
    ptr = rng.randrange(256 - 3)
    payload = [rng.randrange(256) for _ in range(3)]
    probes = {"scl": lambda: int(dut.i2c_scl_bus.value), "sda": lambda: int(dut.i2c_sda_bus.value)}
    try:
        await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x07)
        await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00, 0xA0, ptr] + payload)
        rec = cocotb.start_soon(record(dut, 9000 * mw.CLK_MHZ // 50, probes))
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x71)
        w = await rec
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x70)
        await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, (len(payload) << 4) | 0x07)
        await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00, 0xA0, ptr])
        rec = cocotb.start_soon(record(dut, 9000 * mw.CLK_MHZ // 50, probes))
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x71)
        r = await rec
        got = await mw.pop_rx_burst(spi, 0, len(payload))
        assert got == payload, f"read back {got}, wrote {payload}"
        assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0
    finally:
        dut.i2c_bus_en.value = 0
    sig = {k: w[k] + r[k] for k in probes}
    expected = (["Address write: 50", f"Data write: {ptr:02X}"] + [f"Data write: {b:02X}" for b in payload]
                + ["Address write: 50", f"Data write: {ptr:02X}", "Address read: 50"]
                + [f"Data read: {b:02X}" for b in payload])
    # libsigrokdecode 0.5.x also labels the R/W bit "Read"/"Write" in the address rows
    write_capture("i2c_master_bidir", sig, "i2c:scl=scl:sda=sda",
                  "i2c=address-read:address-write:data-read:data-write", expected, ignore=("Read", "Write"))


@cocotb.test()
async def sigrok_ws2812b(dut):
    rng = random.Random(0x51A4)
    spi = await mw.setup_dut(dut)
    leds = [[rng.randrange(256) for _ in range(3)] for _ in range(3)]      # (G, R, B) on the wire
    await mw.write_cfg(spi, mw.CFG_UO_OUT_SEL0, 0x00)
    one, zero = 8 * mw.CLK_MHZ // 10, 4 * mw.CLK_MHZ // 10                 # 0.8 us / 0.4 us
    await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, one - 1, 0, zero - 1, 0)
    await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x07)
    await mw.write_cfg(spi, mw.CFG_ENG0_CTRL_EV, 0x80)
    await mw.load_program(spi, mw.load_verified_rules("ws2812b_tx"))
    data = [b for led in leds for b in led]
    await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00] + data[:8])
    rec = cocotb.start_soon(record(dut, 3000 + len(data) * 8 * (one + zero) + 3000,
                                   {"din": lambda: (int(dut.uo_out.value) >> 2) & 1}))
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x01)
    await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00] + data[8:])
    sig = await rec
    highs = [n for v, n in _runs(sig["din"]) if v == 1]
    assert all(n in (zero, one) for n in highs), sorted(set(highs))
    bits = [1 if n == one else 0 for n in highs]
    assert [int("".join(map(str, bits[k:k + 8])), 2) for k in range(0, len(bits), 8)] == data
    assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0
    write_capture("ws2812b", sig, "rgb_led_ws281x:din=din", "rgb_led_ws281x=rgb",
                  [f"#{r:02x}{g:02x}{b:02x}" for g, r, b in leds])


def _can_frame(ident, data):
    """Bits of a CAN 2.0A data frame from SOF to the last CRC bit, before stuffing."""
    bits = [0] + [(ident >> k) & 1 for k in range(10, -1, -1)] + [0, 0, 0]      # SOF, ID, RTR, IDE, r0
    bits += [(len(data) >> k) & 1 for k in range(3, -1, -1)]
    bits += [(b >> k) & 1 for b in data for k in range(7, -1, -1)]
    crc = 0
    for b in bits:
        top = b ^ (crc >> 14)
        crc = (crc << 1) & 0x7FFF
        if top:
            crc ^= 0x4599
    return bits + [(crc >> k) & 1 for k in range(14, -1, -1)]


@cocotb.test()
async def sigrok_can_frame(dut):
    """Two whole CAN 2.0A frames at 250 kbit/s, one acknowledged by another node and one not.

    The program sends SOF by itself, so the host pushes the bits after it, CRC-15 included. That is
    always 8k + 1 bits, so the last byte carries one bit. The host drops n_cfg to 0 while the byte
    before it is on the wire; otherwise the seven padding ones are sent as frame bits (triggering false
    arbitration loss on ACK or a spurious stuff bit in EOF, and even earlier in the ACK slot when the
    CRC ends in four ones). Both frames here have a CRC that ends in four ones, so they fail without
    that step."""
    BIT = 4 * mw.CLK_MHZ
    spi = await mw.setup_dut(dut)
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x70)
    await mw.write_cfg(spi, mw.CFG_OD_MASK, 0x01)
    await mw.write_cfg(spi, mw.CFG_UIO_OUT_SEL0, 0x00)
    await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, 3 * BIT // 4 - 1, 0, BIT // 4 - 1, 0)      # sampled at 75% of the bit
    await mw.write_cfg(spi, mw.CFG_ENG0_IN_MUX, 0x00)
    await mw.write_cfg(spi, mw.CFG_ENG0_CTRL_EV, 0x80)
    await mw.write_cfg(spi, mw.CFG_ENG0_MATCH_MODE, 0x04)
    await mw.load_program(spi, mw.load_verified_rules("can_20a_tx_arb"))
    dut.i2c_sda_slave_o.value = 1
    dut.i2c_scl_slave_o.value = 1
    dut.i2c_bus_en.value = 1
    trace, expected = [1] * 400, []
    try:
        for ident, data, ack in ((0x5AA, [0x20], True), (0x5E0, [0x9E], False)):
            frame = _can_frame(ident, data)
            wire = can_stuff(frame)
            assert frame[-4:] == [1] * 4
            tail = frame[1:] + [1] * 7
            payload = [int("".join(map(str, tail[k:k + 8])), 2) for k in range(0, len(tail), 8)]
            await mw.write_cfg(spi, mw.CFG_CLEAR_IRQ, 0x0F)
            await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x37)
            await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00] + payload)
            events = await mw.read_status(spi, mw.STAT_EV_CNT_LO)
            log = []

            async def bus():
                sof = None
                while True:
                    await RisingEdge(dut.clk)
                    log.append(int(dut.i2c_sda_bus.value))
                    if sof is None and log[-1] == 0:
                        sof = len(log)
                    # the other node acknowledges in the slot after the CRC delimiter
                    in_ack = sof is not None and (len(log) - sof) // BIT == len(wire) + 1
                    dut.i2c_sda_slave_o.value = 0 if ack and in_ack else 1

            task = cocotb.start_soon(bus())
            await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x71)
            while (await mw.read_status(spi, mw.STAT_ENG0_STATE)) & 0x1F in (0, 12, 13, 14, 15):
                pass                                                # waiting for an idle bus
            # wait until one bit into the second-to-last byte, stuff bits included
            n_before = len(can_stuff(frame[:1 + 8 * (len(payload) - 2) + 1]))
            await ClockCycles(dut.clk, n_before * BIT)
            await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x30)
            await ClockCycles(dut.clk, (len(wire) - n_before + 20) * BIT)
            task.cancel()
            dut.i2c_sda_slave_o.value = 1
            ctx = f"id={ident:#x} data={data} ack={ack}"
            assert await mw.read_status(spi, mw.STAT_IRQ_STICKY) & 1, f"{ctx}: no end-of-frame IRQ"
            assert await mw.read_status(spi, mw.STAT_EV_CNT_LO) == events, f"{ctx}: reported lost arbitration"
            assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0, ctx
            await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x70)
            sof = log.index(0)
            seen = [log[sof + BIT * k + BIT // 2] for k in range(len(wire) + 10)]
            # CRC delimiter, ACK slot, ACK delimiter, seven end-of-frame bits
            assert seen == wire + [1, 0 if ack else 1, 1] + [1] * 7, f"{ctx}: wire {seen}"
            trace += log
            crc = int("".join(map(str, frame[-15:])), 2)
            expected += [f"Identifier: {ident} ({ident:#x})", f"Data length code: {len(data)}"]
            expected += [f"Data byte {k}: {b:#04x}" for k, b in enumerate(data)]
            expected += [f"CRC-15 sequence: {crc:#06x}", f"ACK slot: {'ACK' if ack else 'NACK'}", "End of frame"]
    finally:
        dut.i2c_bus_en.value = 0
    write_capture("can_frame", {"can_rx": trace}, "can:can_rx=can_rx:nominal_bitrate=250000:sample_point=75",
                  "can=id:dlc:data:crc-sequence:ack-slot:eof", expected)


def _crc16_usb(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
    return crc ^ 0xFFFF


@cocotb.test()
async def sigrok_usb_ls_data(dut):
    """A DATA0 and a DATA1 packet with the hardware CRC-16, full of runs that need stuff bits. The
    decoder checks the bit rate, NRZI, stuffing, PID, CRC-16 and end of packet."""
    rng = random.Random(0x51A6)
    spi = await mw.setup_dut(dut)
    await mw.write_cfg(spi, mw.CFG_UO_OUT_SEL0, 0x00, 0x01)                # D- on uo[2], D+ on uo[3]
    await mw.write_cfg(spi, mw.CFG_CRC_POLY_LO, 0x01, 0xA0, 0x07)
    await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, mw.USB_BIT - 2, 0, mw.USB_BIT - 1, 0)
    await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x57)
    await mw.write_cfg(spi, mw.CFG_ENG0_CTRL_EV, 0x00)
    await mw.write_cfg(spi, mw.CFG_ENG0_MATCH_MODE, 0x08)
    await mw.load_program(spi, mw.load_verified_rules("usb_ls_data_crc16_tx"))
    uo = lambda k: (lambda: (int(dut.uo_out.value) >> k) & 1)
    sig, expected = {"dm": [], "dp": []}, []
    for name, pid in (("DATA0", 0xC3), ("DATA1", 0x4B)):
        data = [rng.choice((0x7F, 0xFE, 0xFF, rng.randrange(256))) for _ in range(8)]
        await mw.write_cfg(spi, mw.CFG_ENG0_CONST_CFG, pid)
        await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00] + data)
        rec = cocotb.start_soon(record(dut, mw.USB_BIT * 150, {"dm": uo(2), "dp": uo(3)}))
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x11)
        part = await rec
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x10)
        assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0
        # start each packet from the idle line (J: D- high)
        first = next(t for t in range(len(part["dm"])) if (part["dm"][t], part["dp"][t]) == (0, 1))
        for k in sig:
            sig[k] += [1 if k == "dm" else 0] * 400 + part[k][first:]
        expected += ["SYNC: 00000001", f"PID: {name}"] + [f"Databyte: {b:02X}" for b in data]
        expected += [f"CRC16: 0x{_crc16_usb(data):04X}", f"{name} [ " + " ".join(f"{b:02X}" for b in data) + " ]"]
    write_capture("usb_ls_data", sig,
                  "usb_signalling:dp=dp:dm=dm:signalling=low-speed,usb_packet:signalling=low-speed",
                  "usb_packet=sync-ok:sync-err:pid:data:crc16-ok:crc16-err:packet-data0:packet-data1:packet-invalid",
                  expected)
