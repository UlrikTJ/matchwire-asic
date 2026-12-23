# SPDX-License-Identifier: Apache-2.0
"""Blind challenge: the protocols drawn from a public drand round (challenge/README.md).

Each test loads a program from challenge/programs.py, checks the pins against a model written
from the protocol's spec in this file, and writes a capture for check_sigrok.py, which runs the
matching libsigrokdecode decoder over it.
"""
import os
import sys

import cocotb
from cocotb.triggers import ClockCycles, Edge
from cocotb.utils import get_sim_time

import test as mw

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "challenge"))
import programs as cp  # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sigrok_captures")
CYCLE_NS = mw.CYCLE_NS


def now_cycle():
    return int(round(get_sim_time("ns") / CYCLE_NS))


class EdgeRecorder:
    """Logs (cycle, value) whenever one of the probed signals changes. Event driven, so it costs
    nothing while the pins are idle."""

    def __init__(self, dut, probes):
        self.probes = probes          # name -> (handle, fn(handle) -> 0/1)
        self.log = {k: [(now_cycle(), fn(h))] for k, (h, fn) in probes.items()}
        self.running = True
        handles = {}
        for k, (h, fn) in probes.items():
            handles.setdefault(h._path, (h, []))[1].append(k)
        self._tasks = [cocotb.start_soon(self._watch(h, names)) for h, names in handles.values()]

    async def _watch(self, h, names):
        while self.running:
            await Edge(h)
            if not self.running:
                break
            c = now_cycle()
            for k in names:
                v = self.probes[k][1](h)
                if v != self.log[k][-1][1]:
                    self.log[k].append((c, v))

    def stop(self):
        self.running = False
        end = now_cycle()
        for t in self._tasks:
            t.kill()
        return end

    def durations(self, name, start=0):
        """[(level, cycles)] runs between recorded changes of one signal."""
        ev = [e for e in self.log[name] if e[0] >= start]
        return [(ev[i][1], ev[i + 1][0] - ev[i][0]) for i in range(len(ev) - 1)]


def write_capture(name, rec, end_cycle, decoder, annotations, expected, cycle_ns=CYCLE_NS, ignore=()):
    """VCD from an EdgeRecorder. cycle_ns sets how long one clock cycle is in the file, so a
    program timed for a slower clock is decoded at the speed it would run there."""
    import json
    os.makedirs(OUT, exist_ok=True)
    scale = next(s for s in (100_000_000, 10_000_000, 1_000_000, 100_000, 10_000, 1000, 100, 10, 1)
                 if cycle_ns % s == 0 or s == 1)
    unit = {100_000_000: "100ms", 10_000_000: "10ms", 1_000_000: "1ms", 100_000: "100us",
            10_000: "10us", 1000: "1us", 100: "100ns", 10: "10ns", 1: "1ns"}[scale]
    per = cycle_ns / scale
    names = list(rec.log)
    ids = {n: chr(33 + i) for i, n in enumerate(names)}
    t0 = min(rec.log[n][0][0] for n in names)
    events = sorted((c, n, v) for n in names for c, v in rec.log[n])
    lines = [f"$timescale {unit} $end", "$scope module chip $end"]
    lines += [f"$var wire 1 {ids[n]} {n} $end" for n in names]
    lines += ["$upscope $end", "$enddefinitions $end", "#0"]
    lines += [f"{rec.log[n][0][1]}{ids[n]}" for n in names]
    last = 0
    for c, n, v in events:
        if c > end_cycle:
            continue
        t = round((c - t0) * per)
        if t == 0:
            continue
        if t != last:
            lines.append(f"#{t}")
            last = t
        lines.append(f"{v}{ids[n]}")
    if end_cycle > t0 and round((end_cycle - t0) * per) > last:
        lines.append(f"#{round((end_cycle - t0) * per)}")
    with open(os.path.join(OUT, name + ".vcd"), "w") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(OUT, name + ".json"), "w") as fh:
        json.dump({"decoder": decoder, "annotations": annotations, "expected": expected,
                   "ignore": list(ignore)}, fh, indent=1)


async def load(spi, prog):
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x00)
    await mw.write_cfg(spi, mw.CFG_FLUSH_FIFO, 0xFF)
    for bank, rules in sorted(prog["banks"].items()):
        await mw.load_program(spi, rules, bank=bank)
    for addr, vals in prog["setup"]:
        await mw.write_cfg(spi, addr, *vals)


def uo_bit(dut, k):
    return (dut.uo_out, lambda h, k=k: (int(h.value) >> k) & 1)


async def wait_state(dut, spi, status_idx, poll, limit=400, state=0):
    """Poll an engine's state register until it reads `state`."""
    for _ in range(limit):
        await ClockCycles(dut.clk, poll)
        if await mw.read_status(spi, status_idx) == state:
            return
    raise AssertionError(f"status {status_idx:#x} never reached state {state}")


# --------------------------------------------------------------------------------------------
# Morse
# --------------------------------------------------------------------------------------------

def morse_decode(runs, unit):
    """Text from [(level, cycles)] key runs, by the ITU timing rules (dit 1, dah 3, gaps 1/3/7)."""
    rev = {v: k for k, v in cp.MORSE.items()}
    text, cur = "", ""
    for level, cyc in runs:
        n = cyc / unit
        assert abs(n - round(n)) < 1e-9, f"run of {cyc} cycles is not a whole number of units"
        n = round(n)
        if level == 1:
            assert n in (1, 3), f"key-down of {n} units"
            cur += "." if n == 1 else "-"
        else:
            assert n in (1, 3, 7), f"key-up of {n} units"
            if n >= 3:
                text += rev[cur]
                cur = ""
            if n == 7:
                text += " "
    if cur:
        text += rev[cur]
    return text


@cocotb.test()
async def challenge_morse(dut):
    spi = await mw.setup_dut(dut)
    unit = 400
    msg = "SOS MATCHWIRE 73"
    prog = cp.morse(unit)
    await load(spi, prog)
    data = cp.morse_bytes(msg)
    await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00] + data[:8])
    rec = EdgeRecorder(dut, {"key": uo_bit(dut, 2)})
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, prog["run"])
    rest = data[8:]
    for _ in range(1000):
        if not rest:
            break
        await ClockCycles(dut.clk, 2 * unit)
        if await mw.read_status(spi, mw.STAT_FIFO_FLAGS) & 0x01:
            await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00, rest.pop(0)])
    assert not rest, f"morse TX FIFO timed out with {len(rest)} bytes left"
    await wait_state(dut, spi, mw.STAT_ENG0_STATE, 4 * unit)
    await ClockCycles(dut.clk, 12 * unit)
    end = rec.stop()
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x00)
    assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0, "FIFO error"
    runs = rec.durations("key")
    assert runs[0][0] == 0
    got = morse_decode(runs[1:], unit)
    assert got == msg, f"decoded {got!r}"
    words = msg.lower().split()
    expected = []
    for w in words:
        expected += list(w) + [w]
    write_capture("challenge_morse", rec, end, f"morse:data=key:timeunit={unit * CYCLE_NS * 1e-9:g}",
                  "morse=letter:word", expected)
    # real speed: 20 WPM is a 60 ms unit, which the prescaler splits exactly at 50 and 60 MHz
    real = 60_000 * mw.CLK_MHZ
    t0, a, n = cp.prescaler_split(real)
    assert (t0 + 1) * (a + 1) * (n + 1) == real


# --------------------------------------------------------------------------------------------
# IR RC-6
# --------------------------------------------------------------------------------------------

def rc6_decode(runs, t):
    """Frames from [(level, cycles)] envelope runs (mark = 1), by the RC-6 spec: leader 6t mark +
    2t space, start bit, 3 mode bits, a double-width trailer (toggle) bit, then Manchester data
    bits (1 = mark then space), and at least 6t of space between frames."""
    halves = []
    for k, (level, cyc) in enumerate(runs):
        if level == 0 and (cyc >= 6 * t or k == 0):
            halves += [0] * 6          # silence between frames (its length is up to the host)
            continue
        assert cyc % t == 0, f"run of {cyc} cycles (level {level}) is not a whole number of half bits: {runs[:12]}"
        halves += [level] * (cyc // t)
    halves += [0] * 6                  # the line rests at space after the last recorded edge
    frames, i = [], 0
    while i < len(halves):
        if halves[i] == 0:
            i += 1
            continue
        assert halves[i:i + 8] == [1] * 6 + [0] * 2, f"bad leader at half bit {i}"
        i += 8
        bits = []
        def bit(width):
            nonlocal i
            a, b = halves[i:i + width], halves[i + width:i + 2 * width]
            assert len(set(a)) == 1 and len(set(b)) == 1 and a[0] != b[0], f"not Manchester at {i}"
            i += 2 * width
            return a[0]
        assert bit(1) == 1, "start bit must be 1"
        mode = (bit(1) << 2) | (bit(1) << 1) | bit(1)
        toggle = bit(2)
        while any(halves[i:i + 6]):    # 6 half bits of space end the frame
            bits.append(bit(1))
        frames.append((mode, toggle, bits))
    return frames


@cocotb.test()
async def challenge_ir_rc6(dut):
    spi = await mw.setup_dut(dut)
    t = 444                      # half bit at a 1 MHz clock; 22222 cycles at 50 MHz
    prog = cp.ir_rc6(t, clock_hz=1_000_000)
    await load(spi, prog)
    frames = [(0, 0, 0x12, 0x34, 8), (0, 1, 0x00, 0x0C, 8), (6, 0, 0x26, 0xBEEF, 16)]
    rec = EdgeRecorder(dut, {"ir": uo_bit(dut, 2)})
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, prog["run"])
    for mode, tog, addr, data, nbits in frames:
        await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00] + cp.rc6_bytes(mode, tog, addr, data, nbits))
        await ClockCycles(dut.clk, 40 * t)
        await wait_state(dut, spi, mw.STAT_ENG0_STATE, 4 * t)
    await ClockCycles(dut.clk, 10 * t)
    end = rec.stop()
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x00)
    assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0, "FIFO error"
    got = rc6_decode(rec.durations("ir"), t)
    want = []
    for mode, tog, addr, data, nbits in frames:
        bits = [(addr >> (7 - k)) & 1 for k in range(8)] + [(data >> (nbits - 1 - k)) & 1 for k in range(nbits)]
        want.append((mode, tog, bits))
    assert got == want, f"decoded {got}"
    # The decoder prints address and data only for a well-formed mode 0 (22 bits) or mode 6 frame.
    # Its sync/start/field/toggle row is printed once or twice depending on the edges after the
    # trailer, so it isn't compared; rc6_decode above checks those fields.
    expected = []
    for mode, tog, addr, data, nbits in frames:
        expected += [f"Address: {addr:02X}", f"Data: {data:02X}" if mode == 0 else f"Data: {data:X}"]
    write_capture("challenge_ir_rc6", rec, end, "ir_rc6:ir=ir", "ir_rc6=address:command", expected, cycle_ns=1000)


# --------------------------------------------------------------------------------------------
# SEGA Maple Bus
# --------------------------------------------------------------------------------------------

def maple_decode(rec, a="sdcka", b="sdckb"):
    """Frames from the two lines, by the Maple Bus rules: a start pattern (A low, 4 B pulses,
    A rises), then bits on alternating falls (A falls: data on B; B falls: data on A), MSB first,
    and an end pattern (B low, two A pulses, both high). Checks the XOR checksum and size field."""
    ev = sorted([(c, "A", v) for c, v in rec.log[a][1:]] + [(c, "B", v) for c, v in rec.log[b][1:]])
    lv = {"A": rec.log[a][0][1], "B": rec.log[b][0][1]}
    steps = []
    for c, line, v in ev:
        # two lines changing in the same cycle: apply both before looking at the levels
        if steps and steps[-1][0] == c:
            steps[-1][1].append((line, v))
        else:
            steps.append((c, [(line, v)]))
    seq = []
    for c, changes in steps:
        before = dict(lv)
        for line, v in changes:
            lv[line] = v
        seq.append((before, dict(lv), [ln for ln, v in changes if v == 0]))
    frames, i = [], 0
    while i < len(seq):
        before, after, falls = seq[i]
        if not (falls == ["A"] and after["B"] == 1):
            i += 1
            continue
        i += 1
        pulses = 0
        while i < len(seq) and not (seq[i][1]["A"] == 1):
            assert seq[i][2] in (["B"], []), "only B may fall during the start pattern"
            pulses += seq[i][2] == ["B"]
            i += 1
        assert pulses == 4 and seq[i][1]["B"] == 1, f"start pattern with {pulses} B pulses"
        i += 1
        bits, expect = [], "A"
        while True:
            before, after, falls = seq[i]
            i += 1
            if not falls:
                continue
            if falls == ["B"] and expect == "A" and not bits and after["A"] == 1:
                continue                       # first data bit set up on B right after the start
            assert falls == [expect], f"{falls} fell, expected {expect} (bit {len(bits)})"
            if expect == "A" and len(bits) % 8 == 0:
                k = next(k for k in range(i, len(seq)) if seq[k][2])
                nxt = seq[k]
                if nxt[2] == ["A"]:            # second A fall: end pattern
                    assert after["B"] == 0 and nxt[1]["B"] == 0
                    j = k + 1
                    while not (seq[j][1]["A"] == 1 and seq[j][1]["B"] == 1):
                        assert not seq[j][2], "line fell inside the end pattern"
                        j += 1
                    i = j + 1
                    break
            bits.append(after["B"] if expect == "A" else after["A"])
            expect = "B" if expect == "A" else "A"
        data = [int("".join(map(str, bits[k:k + 8])), 2) for k in range(0, len(bits), 8)]
        ck = 0
        for x in data[:-1]:
            ck ^= x
        assert ck == data[-1], f"checksum {data[-1]:#x}, expected {ck:#x} in {[hex(x) for x in data]}"
        assert len(data) == 4 * (data[0] + 1) + 1, f"size field {data[0]} with {len(data)} bytes"
        frames.append(data)
    return frames


@cocotb.test()
async def challenge_maple_bus(dut):
    spi = await mw.setup_dut(dut)
    dut.i2c_bus_en.value = 1
    prog = cp.maple_bus(slot_cycles={50: 12, 60: 14}[mw.CLK_MHZ])          # 480 or 467 ns per bit
    await load(spi, prog)
    frames = [cp.maple_frame(0x01, 0x20, 0x00, []),                      # device info request
              cp.maple_frame(0x09, 0x20, 0x00, [0x00000001]),            # get condition, controller
              cp.maple_frame(0x08, 0x00, 0x20, [0x00000001, 0xFF00807F])]  # a reply with data
    rec = EdgeRecorder(dut, {"sdcka": (dut.i2c_sda_bus, lambda h: int(h.value)),
                             "sdckb": (dut.i2c_scl_bus, lambda h: int(h.value))})
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, prog["run"])
    await ClockCycles(dut.clk, 200)
    for f in frames:
        # One burst per frame. A host SPI byte takes about 105 cycles here and a Maple byte 192,
        # so the burst stays ahead of the engine, and the FIFO (8 on E0) peaks at 7 bytes for the
        # 13-byte frame. Longer frames need the host to pace its pushes (see challenge/README.md).
        await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00] + f)
        await wait_state(dut, spi, mw.STAT_ENG0_STATE, 200)
        await ClockCycles(dut.clk, 300)
    end = rec.stop()
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x00)
    dut.i2c_bus_en.value = 0
    assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0, "FIFO error"
    got = maple_decode(rec)
    assert got == frames, f"decoded {got}"
    expected = []
    names = ["Size", "SrcAP", "DstAP", "Cmd"]
    for f in frames:
        expected += [f"{names[k]}: {x:02X}" for k, x in enumerate(f[:4])]
        expected += [f"Data: {x:02X}" for x in f[4:-1]] + [f"Cksum: {f[-1]:02X}"]
    write_capture("challenge_maple_bus", rec, end, "maple_bus:sdcka=sdcka:sdckb=sdckb",
                  "maple_bus=size:source:dest:command:data:checksum:frame-error:checksum-error:size-error", expected)


# --------------------------------------------------------------------------------------------
# T55xx reader downlink
# --------------------------------------------------------------------------------------------

def t55xx_decode(rec, fc, half):
    """Commands from the carrier, by the T5577 downlink rules: the carrier keeps a steady half
    period, a gap (no edges for 8+ field clocks) separates bits, and the carrier time between two
    gaps is a 0 for 16-31 field clocks or a 1 for 48-63. 64+ field clocks without a gap end the
    command. Returns (commands, gap lengths in field clocks)."""
    edges = [c for c, v in rec.log["rf"][1:]]
    commands, gaps, bits, run_start = [], [], None, edges[0]
    for prev, cur in zip(edges, edges[1:]):
        d = cur - prev
        if d <= half:
            assert d == half, f"carrier half period {d}, expected {half}"
            if bits is not None and cur - run_start > 64 * fc:
                commands.append(bits)
                bits = None
            continue
        assert d >= 8 * fc, f"{d / fc:.1f} field clocks without carrier: neither carrier nor a gap"
        gaps.append(d / fc)
        if bits is not None:
            on = (prev - run_start) / fc
            assert 16 < on < 31 or 48 < on < 63, f"carrier burst of {on} field clocks"
            bits.append(0 if on < 31 else 1)
        else:
            bits = []                      # start gap
        run_start = cur
    return commands, gaps


@cocotb.test()
async def challenge_t55xx(dut):
    spi = await mw.setup_dut(dut)
    half = 4                         # 6.25 MHz carrier here; 200 cycles (125 kHz) at 50 MHz
    fc = 2 * half
    prog = cp.t55xx(half_period_cycles=half, gap_fc=24)
    await load(spi, prog)
    cmds = [dict(opcode=2, data=0x12345678, addr=1),
            dict(opcode=2, data=0x00148040, addr=0, password=0xDEADBEEF)]
    rec = EdgeRecorder(dut, {"rf": uo_bit(dut, 2)})
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, prog["run"])
    for c in cmds:
        await ClockCycles(dut.clk, 100 * fc)            # reader field on, no command
        data = cp.t55xx_bytes(**c)
        await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00] + data[:8])
        for x in data[8:]:
            for _ in range(1000):
                if await mw.read_status(spi, mw.STAT_FIFO_FLAGS) & 0x01:
                    break
                await ClockCycles(dut.clk, 20 * fc)
            else:
                raise AssertionError("t55xx TX FIFO timed out")
            await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00, x])
        await wait_state(dut, spi, mw.STAT_ENG0_STATE, 40 * fc)
    await ClockCycles(dut.clk, 100 * fc)
    end = rec.stop()
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x00)
    assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0, "FIFO error"
    got, gaps = t55xx_decode(rec, fc, half)
    msb = lambda v, n: [(v >> (n - 1 - i)) & 1 for i in range(n)]
    want = [msb(c["opcode"], 2) + (msb(c["password"], 32) if "password" in c else []) + [0]
            + msb(c["data"], 32) + msb(c["addr"], 3) for c in cmds]
    assert got == want, f"decoded {got}"
    assert all(24 <= g <= 25 for g in gaps), f"gap lengths {sorted(set(gaps))}"
    expected = []
    for c in cmds:
        expected += ["Opcode: 10"] + ([f"Password: {c['password']:X}"] if "password" in c else [])
        expected += ["Lock: 0", f"Data: {c['data']:X}", f"Addr: {c['addr']:X}"]
    write_capture("challenge_t55xx", rec, end, f"t55xx:data=rf:coilfreq={round(1e9 / (fc * CYCLE_NS))}",
                  "t55xx=opcode:password:lock:data:address", expected)


# --------------------------------------------------------------------------------------------
# AM2302 / DHT22: the chip as the sensor, and the chip as the host
# --------------------------------------------------------------------------------------------

AM2302 = {          # datasheet windows in us
    "start": (800, 20000), "go": (20, 200), "rel": (75, 85), "reh": (75, 85),
    "low": (48, 55), "h0": (22, 30), "h1": (68, 75), "end": (45, 55),
}


def am230x_decode(rec, us):
    """Readings from the wire, checked against the AM2302 datasheet timing: host start low, the
    sensor's response low and high, then 40 bits (low, then a short or long high) and the end
    pulse. Returns the 5-byte readings."""
    ev = rec.log["sda"]
    runs = [(ev[i][1], (ev[i + 1][0] - ev[i][0]) / us) for i in range(len(ev) - 1)]
    def within(name, v):
        lo, hi = AM2302[name]
        assert lo <= v <= hi, f"{name} lasted {v:.1f} us, datasheet allows {lo}-{hi}"
    out, i = [], 0
    while i < len(runs):
        level, d = runs[i]
        if level == 1 or d < 500:
            i += 1
            continue
        within("start", d)
        within("go", runs[i + 1][1])
        within("rel", runs[i + 2][1])
        within("reh", runs[i + 3][1])
        i += 4
        bits = []
        for _ in range(40):
            within("low", runs[i][1])
            h = runs[i + 1][1]
            bits.append(1 if h > 50 else 0)
            within("h1" if bits[-1] else "h0", h)
            i += 2
        within("end", runs[i][1])
        i += 1
        data = [int("".join(map(str, bits[k:k + 8])), 2) for k in range(0, 40, 8)]
        assert sum(data[:4]) & 0xFF == data[4], f"checksum in {data}"
        out.append(data)
    return out


def am230x_expected(readings):
    exp = []
    for r in readings:
        h = ((r[0] << 8) | r[1]) / 10
        t = (((r[2] & 0x7F) << 8) | r[3]) / 10 * (-1 if r[2] & 0x80 else 1)
        exp += [f"Humidity: {h:.1f} %", f"Temperature: {t:.1f} °C", "Checksum: OK"]
    return exp


@cocotb.test()
async def challenge_am230x_sensor(dut):
    """The chip is the sensor; this test is the host."""
    spi = await mw.setup_dut(dut)
    dut.i2c_bus_en.value = 1
    us = 5                                   # 5 MHz clock here; the 50 MHz values are 10x
    prog = cp.am230x_sensor(clock_hz=5_000_000)
    await load(spi, prog)
    readings = [cp.am230x_frame(652, 351), cp.am230x_frame(1000, -101)]
    rec = EdgeRecorder(dut, {"sda": (dut.i2c_sda_bus, lambda h: int(h.value))})
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, prog["run"])
    await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00] + readings[0])
    # a 300 us glitch is too short for a start and must not get an answer
    await ClockCycles(dut.clk, 500 * us)
    dut.i2c_sda_slave_o.value = 0
    await ClockCycles(dut.clk, 300 * us)
    dut.i2c_sda_slave_o.value = 1
    for k, r in enumerate(readings):
        if k:
            await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00] + r)
        await ClockCycles(dut.clk, 1000 * us)
        dut.i2c_sda_slave_o.value = 0
        await ClockCycles(dut.clk, 1000 * us)
        dut.i2c_sda_slave_o.value = 1
        await ClockCycles(dut.clk, 5000 * us)
        assert await mw.read_status(spi, mw.STAT_ENG0_STATE) == 0
    end = rec.stop()
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x00)
    dut.i2c_bus_en.value = 0
    assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0, "FIFO error"
    assert am230x_decode(rec, us) == readings
    write_capture("challenge_am230x_sensor", rec, end, "am230x:sda=sda", "am230x=humidity:temperature:checksum",
                  am230x_expected(readings), cycle_ns=200)


async def am2302_model(dut, us, data, go_us=30):
    """A DHT22/AM2302 on the wire: waits for a host start of 800 us or more, then answers with the
    datasheet's typical timing (go_us before answering, 30 us by default and up to 200 us allowed;
    80/80 us response, 50 us lows, 26/70 us highs, 50 us end)."""
    bus = dut.i2c_sda_bus
    while True:
        await Edge(bus)
        if int(bus.value) == 0:
            t = now_cycle()
            await Edge(bus)
            if (now_cycle() - t) >= 800 * us:
                break
    async def drive(level, t_us):
        dut.i2c_sda_slave_o.value = level
        await ClockCycles(dut.clk, int(t_us * us))
    await drive(1, go_us)
    await drive(0, 80)
    await drive(1, 80)
    for byte in data:
        for k in range(7, -1, -1):
            await drive(0, 50)
            await drive(1, 70 if (byte >> k) & 1 else 26)
    await drive(0, 50)
    dut.i2c_sda_slave_o.value = 1


@cocotb.test()
async def challenge_am230x_host(dut):
    """The chip is the host; the model above is the sensor."""
    spi = await mw.setup_dut(dut)
    dut.i2c_bus_en.value = 1
    us = 5
    prog = cp.am230x_host(clock_hz=5_000_000)
    await load(spi, prog)
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, prog["run"])
    # no sensor on the wire: the host gives up after the presence check and raises the IRQ
    await mw.write_cfg(spi, mw.CFG_CLEAR_IRQ, 0x0F)
    await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00, 0x00])
    await ClockCycles(dut.clk, 2200 * us)                     # 1 ms start, then T0 + T1 waiting for an answer
    assert await mw.read_status(spi, mw.STAT_IRQ_STICKY) & 0x01, "no IRQ without a sensor"
    assert not (await mw.read_status(spi, mw.STAT_FIFO_FLAGS)) & 0x10, "bytes without a sensor"
    # (recorded from here: sigrok's decoder loses the next start after a reading with no answer)
    rec = EdgeRecorder(dut, {"sda": (dut.i2c_sda_bus, lambda h: int(h.value))})
    readings = [cp.am230x_frame(652, 351), cp.am230x_frame(1000, -101)]
    got = []
    for r in readings:
        await mw.write_cfg(spi, mw.CFG_CLEAR_IRQ, 0x0F)
        await ClockCycles(dut.clk, 1000 * us)
        model = cocotb.start_soon(am2302_model(dut, us, r))
        await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00, 0x00])
        rx = []
        for _ in range(100):
            await ClockCycles(dut.clk, 400 * us)
            while (await mw.read_status(spi, mw.STAT_FIFO_FLAGS)) & 0x10:
                rx += await mw.pop_rx_burst(spi, 0, 1)
            if await mw.read_status(spi, mw.STAT_ENG0_STATE) == 0:
                break
        await model
        assert await mw.read_status(spi, mw.STAT_IRQ_STICKY) & 0x01, "no IRQ at the end of the reading"
        got.append(rx)
    end = rec.stop()
    # a slow sensor that answers 190 us after the release (the datasheet allows up to 200 us)
    slow = cp.am230x_frame(455, 222)
    await mw.write_cfg(spi, mw.CFG_CLEAR_IRQ, 0x0F)
    await ClockCycles(dut.clk, 1000 * us)
    model = cocotb.start_soon(am2302_model(dut, us, slow, go_us=190))
    await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00, 0x00])
    rx = []
    for _ in range(100):
        await ClockCycles(dut.clk, 400 * us)
        while (await mw.read_status(spi, mw.STAT_FIFO_FLAGS)) & 0x10:
            rx += await mw.pop_rx_burst(spi, 0, 1)
        if await mw.read_status(spi, mw.STAT_ENG0_STATE) == 0:
            break
    await model
    assert rx == slow, f"slow sensor: read {rx}"
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x00)
    dut.i2c_bus_en.value = 0
    assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0, "FIFO error"
    assert got == readings, f"read {got}"
    write_capture("challenge_am230x_host", rec, end, "am230x:sda=sda", "am230x=humidity:temperature:checksum",
                  am230x_expected(readings), cycle_ns=200)
