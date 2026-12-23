# SPDX-License-Identifier: Apache-2.0
"""Randomized protocol fuzzing for MatchWire (Phase 3).

Each test drives the chip's pins with its own Python model of the far end (UART line, SPI
slave/master, I2C memory, ...) and checks every byte and every timing rule it can see. The
programs come from host/verified_bitstreams.json, exactly as a user would load them.

Knobs (environment variables):
    FUZZ_SEED   base seed (default 1). Every test derives its own stream from it, so one failing
                test can be re-run alone with the same seed.
    FUZZ_SCALE  multiplies the number of random cases per test (default 1, which keeps CI fast).
                Long campaigns use e.g. FUZZ_SCALE=20 with many seeds; see run_fuzz_campaign.py.

Gate-level runs (GATES=yes) use a quarter of the cases.
"""
import os
import random
import zlib

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge, Timer, with_timeout
from cocotbext.i2c import I2cMemory
from cocotbext.spi import SpiBus, SpiConfig, SpiMaster

import test as mw
import test_ethernet as eth

FUZZ_SEED = int(os.environ.get("FUZZ_SEED", "1"), 0)
FUZZ_SCALE = float(os.environ.get("FUZZ_SCALE", "1"))


def fuzz_rng(dut, name):
    """Per-test random stream: depends on the base seed and the test name only."""
    dut._log.info(f"{name}: FUZZ_SEED={FUZZ_SEED} FUZZ_SCALE={FUZZ_SCALE}")
    return random.Random(f"{FUZZ_SEED}:{name}")


def n_cases(base):
    n = max(1, int(round(base * FUZZ_SCALE)))
    return max(1, n // 4) if mw.IS_GLS else n


async def wait_rx(spi, eng, count, poll_cycles, dut, tries=200):
    """Wait until engine `eng` delivers `count` bytes in its RX FIFO, popping as each arrives."""
    out = []
    for _ in range(tries):
        if await mw.read_status(spi, mw.STAT_FIFO_FLAGS) & (0x10 << eng):
            out += await mw.pop_rx_burst(spi, eng, 1)
            if len(out) >= count:
                return out
            continue
        await ClockCycles(dut.clk, poll_cycles)
    raise AssertionError(f"E{eng} RX FIFO delivered only {len(out)}/{count} bytes")


async def _assert_e0_tx_empty(spi):
    """Prove E0's 8-deep TX FIFO is truly empty (txReady is only count < 8, not count == 0)."""
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x70)
    await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00] + [0x10 + i for i in range(7)])
    assert (await mw.read_status(spi, mw.STAT_FIFO_FLAGS) & 0x01) == 0x01, (
        "Expected 1 free slot after 7 pushes into drained E0 TX FIFO"
    )
    await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00, 0x77])
    assert (await mw.read_status(spi, mw.STAT_FIFO_FLAGS) & 0x01) == 0x00, (
        "Expected E0 TX FIFO full after 8th push"
    )
    assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0
    await mw.write_cfg(spi, mw.CFG_FLUSH_FIFO, 0x01)


async def uart_decoder(dut, bit, decoded, errors, stop_bits=1):
    """Cycle-accurate 8N1 (or 8N2) decoder on uart_tx_pin (uo_out[2]): sample once per clock; on a
    low level read 9 + stop_bits cells of exactly `bit` cycles each and require every cell to be
    constant and every stop cell to be 1."""
    await RisingEdge(dut.clk)
    while True:
        if int(dut.uart_tx_pin.value) == 1:
            await RisingEdge(dut.clk)
            continue
        levels = []
        for _cell in range(9 + stop_bits):
            cell = []
            for _c in range(bit):
                cell.append(int(dut.uart_tx_pin.value))
                await RisingEdge(dut.clk)
            if len(set(cell)) != 1:
                errors.append(f"bit={bit} byte#{len(decoded)}: cell not constant {cell}")
            levels.append(cell[0])
        if levels[0] != 0 or any(v != 1 for v in levels[9:]):
            errors.append(f"bit={bit} byte#{len(decoded)}: framing {levels}")
        decoded.append(sum(levels[1 + k] << k for k in range(8)))


def crc16_reflected(data, poly_reflected, init):
    crc = init
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (poly_reflected if crc & 1 else 0)
    return crc & 0xFFFF


# --------------------------------------------------------------------------------------------
# UART
# --------------------------------------------------------------------------------------------

@cocotb.test()
async def fuzz_uart_rx(dut):
    """uart_rx on E0 against a bit-banged line: random bit rates, baud drift inside the
    sampling window, random idle gaps, bad stop bits and short glitches."""
    rng = fuzz_rng(dut, "fuzz_uart_rx")
    spi = await mw.setup_dut(dut)
    dut.uart_rx_pin.value = 1

    for case in range(n_cases(3)):
        bit = rng.randrange(16, 49)          # cycles per bit
        t0, t1 = bit - 1, bit // 2 - 1
        # Sampling window: the engine sees the start edge 2-4 cycles late (synchronizer + edge
        # detect) and samples T1+1 cycles later, then every `bit` cycles. Keep the 10th sample
        # inside the stop bit with a cycle to spare for any drift we pick.
        h = t1 + 1
        max_drift = min(0.03, (2 + h - 1) / (9.5 * bit), (bit - 4 - h - 1) / (10 * bit))
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x00)
        await mw.write_cfg(spi, mw.CFG_FLUSH_FIFO, 0xFF)
        await mw.write_cfg(spi, mw.CFG_CLEAR_IRQ, 0x0F)
        await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, t0 & 0xFF, t0 >> 8, t1 & 0xFF, t1 >> 8)
        await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x07)
        await mw.write_cfg(spi, mw.CFG_ENG0_IN_MUX, 0x08)       # inA = ui_in[3]
        await mw.write_cfg(spi, mw.CFG_ENG0_CTRL_EV, 0x00)      # LSB first
        if case == 0:
            await mw.load_program(spi, mw.load_verified_rules("uart_rx"))
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x01)
        await ClockCycles(dut.clk, 4 * bit)

        async def send(byte_val, drift, stop_ok=True):
            period = bit * (1.0 + drift)
            levels = [0] + [(byte_val >> k) & 1 for k in range(8)] + [1 if stop_ok else 0]
            t = 0
            for k, lvl in enumerate(levels):
                nxt = round((k + 1) * period)
                dut.uart_rx_pin.value = lvl
                await ClockCycles(dut.clk, nxt - t)
                t = nxt
            if not stop_ok:
                await ClockCycles(dut.clk, bit // 2)    # hold the line low a bit longer (break)
            dut.uart_rx_pin.value = 1

        expected = []
        for _ in range(n_cases(10)):
            kind = rng.random()
            if kind < 0.75:
                b = rng.randrange(256)
                drift = rng.uniform(-max_drift, max_drift)
                await send(b, drift)
                expected.append(b)
                await ClockCycles(dut.clk, rng.randrange(0, 2 * bit))
            elif kind < 0.88:
                # bad stop bit: no byte, IRQ bit 0, then recovery once the line goes high
                await send(rng.randrange(256), 0.0, stop_ok=False)
                await ClockCycles(dut.clk, 2 * bit)
                got = await mw.pop_rx_burst(spi, 0, len(expected)) if expected else []
                assert got == expected, f"bit={bit}: got {got}, expected {expected}"
                expected = []
                assert (await mw.read_status(spi, mw.STAT_FIFO_FLAGS) & 0x10) == 0, \
                    f"bit={bit}: bad stop bit pushed a byte"
                assert await mw.read_status(spi, mw.STAT_IRQ_STICKY) & 0x01, f"bit={bit}: no IRQ on bad stop bit"
                await mw.write_cfg(spi, mw.CFG_CLEAR_IRQ, 0x01)
            else:
                # glitch shorter than the start-bit check: must be ignored
                g = rng.randrange(1, max(2, h - 4))
                dut.uart_rx_pin.value = 0
                await ClockCycles(dut.clk, g)
                dut.uart_rx_pin.value = 1
                await ClockCycles(dut.clk, 2 * bit)
                assert (await mw.read_status(spi, mw.STAT_IRQ_STICKY) & 0x01) == 0, f"bit={bit}: spurious IRQ on glitch"
            if len(expected) >= 3:
                await ClockCycles(dut.clk, bit)
                got = await mw.pop_rx_burst(spi, 0, len(expected))
                assert got == expected, f"bit={bit} max_drift={max_drift:.3f}: got {got}, expected {expected}"
                expected = []
        await ClockCycles(dut.clk, 2 * bit)
        if expected:
            got = await wait_rx(spi, 0, len(expected), bit, dut)
            assert got == expected, f"bit={bit}: got {got}, expected {expected}"
        assert (await mw.read_status(spi, mw.STAT_IRQ_STICKY) & 0x01) == 0, f"bit={bit}: spurious IRQ on valid frames"
        assert (await mw.read_status(spi, mw.STAT_FIFO_FLAGS) & 0x10) == 0, f"bit={bit}: extra RX bytes"
        assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0


@cocotb.test()
async def fuzz_uart_tx(dut):
    """uart_tx on E0 (8-deep TX FIFO): random bit rates and bursts. Every bit cell is checked
    cycle by cycle: exactly T0+1 cycles, start 0, 8 data bits LSB first, stop 1, idle high."""
    rng = fuzz_rng(dut, "fuzz_uart_tx")
    spi = await mw.setup_dut(dut)
    await mw.write_cfg(spi, mw.CFG_UO_OUT_SEL0, 0x00)       # uo_out[2] = E0.outA
    await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x07)
    await mw.write_cfg(spi, mw.CFG_ENG0_CTRL_EV, 0x00)
    await mw.load_program(spi, mw.load_verified_rules("uart_tx"))

    for _ in range(n_cases(4)):
        bit = rng.randrange(3, 41)
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x00)
        await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, (bit - 1) & 0xFF, (bit - 1) >> 8)
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x01)
        await ClockCycles(dut.clk, 4)
        assert int(dut.uart_tx_pin.value) == 1

        sent, decoded, errors = [], [], []

        mon = cocotb.start_soon(uart_decoder(dut, bit, decoded, errors))
        for _ in range(rng.randrange(1, 4)):
            burst = [rng.randrange(256) for _ in range(rng.randrange(1, 9))]
            await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00] + burst)
            sent += burst
            # let the burst drain (the 8-deep FIFO must not overflow), with a random extra idle gap
            for _ in range(2000):
                if len(decoded) >= len(sent):
                    break
                await ClockCycles(dut.clk, bit)
            await ClockCycles(dut.clk, rng.randrange(0, 12 * bit))
        await ClockCycles(dut.clk, 12 * bit)
        mon.kill()
        assert not errors, errors[:3]
        assert decoded == sent, f"bit={bit}: sent {sent}, decoded {decoded}"
        assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0


# --------------------------------------------------------------------------------------------
# SPI master (all four modes)
# --------------------------------------------------------------------------------------------

@cocotb.test()
async def fuzz_spi_master(dut):
    """spi_master_mode0..3 on E0 against a cycle-level SPI slave model: random mode, clock
    divider, burst length and slave data. Checks MOSI bits, MISO capture, CS framing (CS_N stays
    low across queued bytes, and a frame holds whole bytes), SCLK idle level, 8 clock edges per
    byte, and that MOSI never changes on the cycle the slave samples it. The SCLK half period is
    exactly T0+1 cycles, with one extra idle half period between bytes in a frame."""
    rng = fuzz_rng(dut, "fuzz_spi_master")
    spi = await mw.setup_dut(dut)
    await mw.write_cfg(spi, mw.CFG_UO_OUT_SEL0, 0x00, 0x01, 0x02)   # MOSI, SCLK, CS_N on uo_out[4:2]
    await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x07)
    await mw.write_cfg(spi, mw.CFG_ENG0_IN_MUX, 0x00)              # MISO = uio_in[0]
    await mw.write_cfg(spi, mw.CFG_ENG0_CTRL_EV, 0x80)             # MSB first
    loaded = None

    for _ in range(n_cases(8)):
        mode = rng.randrange(4)
        cpol, cpha = bool(mode & 2), bool(mode & 1)
        t0 = rng.randrange(0, 13)
        check_miso = t0 >= 3       # MISO crosses the 2-flop synchronizer: needs a half period >= 4
        master_tx = [rng.randrange(256) for _ in range(rng.randrange(1, 5))]
        slave_tx = [rng.randrange(256) for _ in master_tx]

        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x00)
        await mw.write_cfg(spi, mw.CFG_FLUSH_FIFO, 0xFF)
        if loaded != mode:
            await mw.load_program(spi, mw.load_verified_rules(f"spi_master_mode{mode}"))
            loaded = mode
        await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, t0, 0)
        # Start the engine before queuing data: uo_out pins drive 0 while an engine is halted, so
        # CS_N only idles high once the program runs.
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x01)
        await ClockCycles(dut.clk, 8)

        got_mosi, errors, frame_sizes = [], [], []
        idle_lvl = 1 if cpol else 0

        async def slave():
            prev = None
            frame = None
            state = {"done": False}
            while not state["done"]:
                await RisingEdge(dut.clk)
                uo = int(dut.uo_out.value)
                mosi, sclk, csn = (uo >> 2) & 1, (uo >> 3) & 1, (uo >> 4) & 1
                if prev is None:
                    prev = (mosi, sclk, csn)
                    continue
                pmosi, psclk, pcsn = prev
                if frame is None:
                    if csn == 1 and sclk != idle_lvl:
                        errors.append(f"mode{mode} t0={t0}: SCLK not idle ({sclk}) while CS high")
                    if pcsn == 1 and csn == 0:
                        resp = slave_tx[len(got_mosi)]
                        frame = {"rx": 0, "bits": 0, "bytes": 0, "tx": resp, "txi": 7, "edges": [], "last_edge": None}
                        if not cpha:
                            dut.uio_in.value = (resp >> 7) & 1
                elif csn == 1:
                    if frame["bits"] != 0 or frame["bytes"] == 0:
                        errors.append(f"mode{mode} t0={t0}: CS frame of {frame['bytes']} bytes and {frame['bits']} bits")
                    if sclk != idle_lvl:
                        errors.append(f"mode{mode} t0={t0}: SCLK not idle ({sclk}) when CS rose")
                    exp_edges = 16 * frame["bytes"] - 1
                    if len(frame["edges"]) != exp_edges:
                        errors.append(f"mode{mode} t0={t0}: expected {exp_edges} SCLK intervals, got {len(frame['edges'])}")
                    # T0+1 per half period inside a byte; between bytes in one frame SCLK idles one extra half period
                    gaps = [e for e in frame["edges"] if e != t0 + 1]
                    if any(e != 2 * (t0 + 1) for e in gaps) or len(gaps) != frame["bytes"] - 1:
                        errors.append(f"mode{mode} t0={t0}: SCLK half periods {frame['edges']}")
                    frame_sizes.append(frame["bytes"])
                    frame = None
                    if len(got_mosi) == len(master_tx):
                        state["done"] = True
                elif sclk != psclk:
                    lead = sclk != idle_lvl
                    if frame["last_edge"] is not None:
                        frame["edges"].append(frame["last_edge"])
                    frame["last_edge"] = 0
                    sample = lead != cpha            # CPHA=0 samples on the leading edge
                    if sample:
                        if mosi != pmosi:
                            errors.append(f"mode{mode} t0={t0}: MOSI changed on the sampling edge")
                        frame["rx"] = ((frame["rx"] << 1) | mosi) & 0xFF
                        frame["bits"] += 1
                        if frame["bits"] == 8:       # a byte: the next one's data starts on the next shift edge
                            got_mosi.append(frame["rx"])
                            frame["rx"], frame["bits"], frame["bytes"] = 0, 0, frame["bytes"] + 1
                    else:
                        if cpha or frame["txi"] > 0:
                            if not cpha:
                                frame["txi"] -= 1
                            dut.uio_in.value = (frame["tx"] >> frame["txi"]) & 1
                            if cpha:
                                frame["txi"] -= 1
                        elif len(got_mosi) < len(slave_tx):  # CPHA=0: next byte's MSB after the last trailing edge
                            frame["tx"], frame["txi"] = slave_tx[len(got_mosi)], 7
                            dut.uio_in.value = (frame["tx"] >> 7) & 1
                    if cpha and frame["txi"] < 0 and len(got_mosi) < len(slave_tx) and frame["bits"] == 0:
                        frame["tx"], frame["txi"] = slave_tx[len(got_mosi)], 7
                if frame is not None and frame["last_edge"] is not None:
                    frame["last_edge"] += 1
                prev = (mosi, sclk, csn)

        task = cocotb.start_soon(slave())
        await ClockCycles(dut.clk, 2)
        await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00] + master_tx)
        try:
            await with_timeout(task, 20 * (len(master_tx) * 20 * (t0 + 1) + 3000), "ns")
        except Exception:
            task.kill()
            flags = await mw.read_status(spi, mw.STAT_FIFO_FLAGS)
            st = await mw.read_status(spi, mw.STAT_ENG0_STATE)
            sticky = await mw.read_status(spi, mw.STAT_STICKY_ERR)
            raise AssertionError(f"mode{mode} t0={t0}: slave saw {len(got_mosi)} of {len(master_tx)} bytes "
                                 f"{got_mosi} vs {master_tx}, errors={errors[:3]}, flags={flags:#x} state={st} "
                                 f"sticky={sticky:#x} uo={int(dut.uo_out.value):#x}")
        assert not errors, errors[:3]
        assert got_mosi == master_tx, f"mode{mode} t0={t0}: slave got {got_mosi}, sent {master_tx}"
        await ClockCycles(dut.clk, 4 * (t0 + 1) + 10)
        got_miso = await mw.pop_rx_burst(spi, 0, len(master_tx))
        # A byte takes 17(T0+1) cycles on the wire. From T0 = 8 that's longer than the host SPI needs
        # to deliver the next one (about 110), so the FIFO never runs dry and the burst is one frame.
        if t0 >= 8:
            assert frame_sizes == [len(master_tx)], f"mode{mode} t0={t0}: CS frames of {frame_sizes} bytes"
        if check_miso:
            assert got_miso == slave_tx, f"mode{mode} t0={t0}: master got {got_miso}, slave sent {slave_tx}"
        assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0
        dut.uio_in.value = 0


# --------------------------------------------------------------------------------------------
# SPI slave with chip select
# --------------------------------------------------------------------------------------------

@cocotb.test()
async def fuzz_spi_slave_cs(dut):
    """spi_slave_cs_mode0 on E0 against cocotbext-spi's SpiMaster: random frame lengths (1-3
    bytes per CS frame), random data, random reply queueing between frames and random gaps.
    Model: each byte's reply is the next queued byte, or the 0x55 fallback when none is queued;
    every MOSI byte lands in the RX FIFO in order; MISO is Hi-Z whenever CS_N is high."""
    rng = fuzz_rng(dut, "fuzz_spi_slave_cs")
    spi = await mw.setup_dut(dut)
    await mw.write_cfg(spi, mw.CFG_OD_MASK, 0x00)
    await mw.write_cfg(spi, mw.CFG_UIO_OUT_SEL0, 0x00)       # uio[0] = MISO
    await mw.write_cfg(spi, mw.CFG_ENG0_IN_MUX, 0x21)        # inA = uio[1] MOSI, inB = uio[2] SCLK
    await mw.write_cfg(spi, mw.CFG_ENG0_EV_PIN_SEL, 0xD3)    # ev0 = uio[3] CS_N
    await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x07)
    await mw.write_cfg(spi, mw.CFG_ENG0_CONST_CFG, 0x55)
    await mw.write_cfg(spi, mw.CFG_ENG0_CTRL_EV, 0x80)
    await mw.load_program(spi, mw.load_verified_rules("spi_slave_cs_mode0"))
    dut.spi_proto_en.value = 1
    try:
        pspi = SpiMaster(SpiBus.from_prefix(dut, "pspi", cs_name="cs_n"),
                         SpiConfig(word_width=8, sclk_freq=2.5e6, cpol=False, cpha=False, msb_first=True,
                                   cs_active_low=True, frame_spacing_ns=100))
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x01)
        await ClockCycles(dut.clk, 6)

        hiz_errors = []
        watching = True

        async def hiz_guard():
            while watching:
                await RisingEdge(dut.clk)
                if int(dut.pspi_cs_n.value) == 1 and int(dut.uio_oe.value) & 0x01:
                    # allow the 3-cycle synchronizer delay after CS_N rises
                    for _ in range(4):
                        await RisingEdge(dut.clk)
                    if int(dut.pspi_cs_n.value) == 1 and int(dut.uio_oe.value) & 0x01:
                        hiz_errors.append("MISO driven while CS_N high")

        guard = cocotb.start_soon(hiz_guard())
        queue = []          # replies queued in the TX FIFO (E0 holds up to 8; capped at 4 per burst here)
        rx_expected = []
        for _ in range(n_cases(12)):
            if rng.random() < 0.6 and len(queue) < 4:
                extra = [rng.randrange(256) for _ in range(rng.randrange(1, 5 - len(queue)))]
                await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00] + extra)
                queue += extra
                await ClockCycles(dut.clk, 10)
            mosi = [rng.randrange(256) for _ in range(rng.randrange(1, 4))]
            expected_miso = []
            for _b in mosi:
                expected_miso.append(queue.pop(0) if queue else 0x55)
            if len(mosi) > 1:
                pspi.write_nowait(mosi[:-1], burst=True)
            await pspi.write(mosi[-1:], burst=False)
            got = list(await pspi.read())
            assert got == expected_miso, f"MOSI {mosi}: MISO {got}, expected {expected_miso}"
            rx_expected += mosi
            await ClockCycles(dut.clk, rng.randrange(10, 80))
            if len(rx_expected) >= 2 or rng.random() < 0.3:
                got_rx = await mw.pop_rx_burst(spi, 0, len(rx_expected))
                assert got_rx == rx_expected, f"RX {got_rx}, expected {rx_expected}"
                rx_expected = []
        if rx_expected:
            assert await mw.pop_rx_burst(spi, 0, len(rx_expected)) == rx_expected
        watching = False
        await guard
        assert not hiz_errors, hiz_errors[:2]
        assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0
    finally:
        dut.spi_proto_en.value = 0


# --------------------------------------------------------------------------------------------
# I2C master (write, repeated-start read, NACK) and I2C target
# --------------------------------------------------------------------------------------------

class _StretchingI2cMemory(I2cMemory):
    """cocotbext-i2c memory that stretches SCL by a random time before each data byte."""

    def __init__(self, rng, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._rng = rng

    async def handle_write(self, data):
        await Timer(self._rng.choice((0, 100, 300, 700)) or 1, unit="ns")
        await super().handle_write(data)

    async def handle_read(self):
        await Timer(self._rng.choice((0, 100, 300, 700)) or 1, unit="ns")
        return await super().handle_read()

    async def _send_byte_ack(self, b):
        from cocotb.triggers import FallingEdge
        await self._send_byte(b)
        ack = await self._recv_bit()
        if not ack and int(self.scl.value):
            await FallingEdge(self.scl)
        return ack


@cocotb.test()
async def fuzz_i2c_master(dut):
    """i2c_master_bidir_1x48 against cocotbext-i2c's I2cMemory with random clock stretching.
    Random pointer, payload and divider; writes, repeated-start reads, and writes to an absent
    address (must NACK, raise the IRQ, drop what's left in the TX FIFO and leave memory alone). A bus
    monitor checks that the chip never moves SDA on the same cycle as an SCL edge, that SDA only
    changes while SCL is high for the expected START, repeated START and STOP conditions, and
    the SCL timing: low for 2(T0+1) cycles, high for (T0+1)+(T1+1), or at least T0+3 after a stretch."""
    rng = fuzz_rng(dut, "fuzz_i2c_master")
    spi = await mw.setup_dut(dut)
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x70)
    await mw.write_cfg(spi, mw.CFG_OD_MASK, 0x03)
    await mw.write_cfg(spi, mw.CFG_UIO_OUT_SEL0, 0x00, 0x01)
    await mw.write_cfg(spi, mw.CFG_ENG0_IN_MUX, 0x10)
    await mw.write_cfg(spi, mw.CFG_ENG0_CTRL_EV, 0x80)
    await mw.write_cfg(spi, mw.CFG_ENG0_MATCH_MODE, 0x08)
    await mw.load_program(spi, mw.load_verified_rules("i2c_master_bidir_1x48"))
    dut.i2c_sda_slave_o.value = 1
    dut.i2c_scl_slave_o.value = 1
    dut.i2c_bus_en.value = 1
    await ClockCycles(dut.clk, 4)
    mem = _StretchingI2cMemory(rng, sda=dut.i2c_sda_bus, sda_o=dut.i2c_sda_slave_o,
                               scl=dut.i2c_scl_bus, scl_o=dut.i2c_scl_slave_o, addr=0x50, size=256)
    shadow = bytearray(256)

    events, bus_errors = [], []
    scl_lows, scl_highs = [], []
    watching = True

    def master_sda():
        # what the chip itself does to SDA: 0 = pulling low, 1 = released
        return 0 if (int(dut.uio_oe.value) & 1) and not (int(dut.uio_out.value) & 1) else 1

    async def bus_monitor():
        await RisingEdge(dut.clk)
        pscl, psda, pm = int(dut.i2c_scl_bus.value), int(dut.i2c_sda_bus.value), master_sda()
        run = 1
        while watching:
            await RisingEdge(dut.clk)
            scl, sda, m = int(dut.i2c_scl_bus.value), int(dut.i2c_sda_bus.value), master_sda()
            if m != pm and scl != pscl:
                bus_errors.append(f"master changed SDA on an SCL edge (scl {pscl}->{scl})")
            if (int(dut.uio_oe.value) & int(dut.uio_out.value) & 0x03) != 0:
                bus_errors.append("open-drain violation on I2C pins")
            if sda != psda and scl == 1 and pscl == 1:
                events.append("S" if sda == 0 else "P")
            if scl != pscl:
                (scl_lows if pscl == 0 else scl_highs).append(run)
                run = 0
            run += 1
            pscl, psda, pm = scl, sda, m

    mon = cocotb.start_soon(bus_monitor())

    async def run_until_idle(div):
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x71)
        for _ in range(400):
            await ClockCycles(dut.clk, max(80, div * 16))
            if await mw.read_status(spi, mw.STAT_ENG0_STATE) == 0:
                break
        else:
            raise AssertionError("I2C master did not return to idle")
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x70)

    try:
        for _ in range(n_cases(6)):
            t0 = rng.randrange(4, 9)
            t1 = rng.randrange(4, 9)
            ptr = rng.randrange(0, 250)
            payload = [rng.randrange(256) for _ in range(rng.randrange(1, 5))]
            await mw.write_cfg(spi, mw.CFG_FLUSH_FIFO, 0xFF)
            await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, t0, 0, t1, 0)
            await mw.write_cfg(spi, mw.CFG_ENG0_CONST_CFG, 0xA1)
            kind = rng.random()
            events.clear()
            if kind < 0.2:
                # absent device: NACK on the address byte, STOP, IRQ; memory untouched
                await mw.write_cfg(spi, mw.CFG_CLEAR_IRQ, 0x0F)
                await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x07)
                await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00, 0xA2, ptr] + payload)
                await run_until_idle(max(t0, t1))
                assert await mw.read_status(spi, mw.STAT_IRQ_STICKY) & 0x01, "no IRQ on NACK"
                assert events == ["S", "P"], f"NACK transfer bus events {events}"
                assert mem.read_mem(0, 256) == bytes(shadow), "memory changed after a NACKed address"
                await mw.write_cfg(spi, mw.CFG_CLEAR_IRQ, 0x01)
                continue
            # write
            await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x07)
            await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00, 0xA0, ptr] + payload)
            scl_lows.clear()
            scl_highs.clear()
            await run_until_idle(max(t0, t1))
            # SCL timing (see host/matchwire_timing.py): tLOW = 2(T0+1). tHIGH = (T0+1)+(T1+1) for a
            # bit the device didn't stretch; after a stretch the master waits for SCL to read high
            # through the 2-flop input synchronizer and then holds it for T0+1. Icarus samples that
            # as T0+4 cycles, Verilator as T0+3 (the device's release isn't clock-aligned), so T0+3
            # is the bound we promise.
            assert min(scl_lows) == 2 * (t0 + 1), f"t0={t0} t1={t1}: shortest SCL low {min(scl_lows)}"
            assert min(scl_highs[1:]) >= t0 + 3, f"t0={t0} t1={t1}: shortest SCL high {min(scl_highs[1:])}"
            assert t0 + t1 + 2 in scl_highs, f"t0={t0} t1={t1}: no unstretched SCL high of (T0+1)+(T1+1)"
            shadow[ptr:ptr + len(payload)] = bytes(payload)
            assert mem.read_mem(0, 256) == bytes(shadow), f"t0={t0} t1={t1} ptr={ptr}: memory mismatch"
            assert events == ["S", "P"], f"write bus events {events}"
            assert (await mw.read_status(spi, mw.STAT_IRQ_STICKY) & 0x01) == 0, "spurious IRQ on write"
            # repeated-start read of a random window
            events.clear()
            rptr = rng.randrange(0, 250)
            rlen = rng.randrange(1, 5)
            await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, (rlen << 4) | 0x07)
            await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00, 0xA0, rptr])
            await run_until_idle(max(t0, t1))
            got = await mw.pop_rx_burst(spi, 0, rlen)
            assert got == list(shadow[rptr:rptr + rlen]), f"t0={t0} t1={t1}: read {got} at {rptr}"
            assert events == ["S", "S", "P"], f"read bus events {events}"
            assert (await mw.read_status(spi, mw.STAT_IRQ_STICKY) & 0x01) == 0, "spurious IRQ on read"
        assert not bus_errors, bus_errors[:3]
        assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0
    finally:
        watching = False
        await mon
        dut.i2c_bus_en.value = 0


@cocotb.test()
async def fuzz_i2c_target(dut):
    """i2c_target_slave (2x24, own address in const_cfg) against cocotbext-i2c's I2cMaster at
    400 kHz: random own address, random writes and reads, and traffic to other addresses, which
    must be NACKed and must not touch either FIFO. SDA must never be driven high (open drain)."""
    from cocotbext.i2c import I2cMaster
    rng = fuzz_rng(dut, "fuzz_i2c_target")
    spi = await mw.setup_dut(dut)
    await mw.write_cfg(spi, mw.CFG_OD_MASK, 0x01)
    await mw.write_cfg(spi, mw.CFG_UIO_OUT_SEL0, 0x00)
    await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, 4, 0)
    await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x07)
    await mw.write_cfg(spi, mw.CFG_ENG0_IN_MUX, 0x10)
    await mw.write_cfg(spi, mw.CFG_ENG0_CTRL_EV, 0x80)
    await mw.write_cfg(spi, mw.CFG_ENG0_MATCH_MODE, 0x03)
    await mw.load_program(spi, mw.load_verified_rules("i2c_target_slave"))
    dut.i2c_sda_slave_o.value = 1
    dut.i2c_scl_slave_o.value = 1
    dut.i2c_bus_en.value = 1
    master = I2cMaster(sda=dut.i2c_sda_bus, sda_o=dut.i2c_sda_slave_o,
                       scl=dut.i2c_scl_bus, scl_o=dut.i2c_scl_slave_o, speed=400e3)
    od_errors = []
    watching = True

    async def od_guard():
        while watching:
            await RisingEdge(dut.clk)
            if int(dut.uio_oe.value) & int(dut.uio_out.value) & 0x01:
                od_errors.append("SDA driven high")

    guard = cocotb.start_soon(od_guard())
    try:
        for _ in range(max(1, n_cases(2))):
            own = rng.randrange(0x08, 0x78)
            await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x10)
            await mw.write_cfg(spi, mw.CFG_FLUSH_FIFO, 0xFF)
            await mw.write_cfg(spi, mw.CFG_ENG0_CONST_CFG, own << 1)
            await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x11)
            await ClockCycles(dut.clk, 5)
            for _ in range(n_cases(4)):
                kind = rng.random()
                if kind < 0.25:
                    other = rng.choice([a for a in range(0x08, 0x78) if a != own])
                    await master.send_start()
                    nack = await master.send_byte((other << 1) | rng.randrange(2))
                    await master.send_stop()
                    assert nack, f"own=0x{own:02x}: address 0x{other:02x} was ACKed"
                elif kind < 0.65:
                    data = bytes(rng.randrange(256) for _ in range(rng.randrange(1, 4)))
                    # byte by byte, because cocotbext's write() only logs a NACK
                    await master.send_start()
                    nacks = [await master.send_byte(own << 1)]
                    for byte in data:
                        nacks.append(await master.send_byte(byte))
                    await master.send_stop()
                    assert not any(nacks), f"own=0x{own:02x}: NACK pattern {nacks} on a write of {data.hex()}"
                    await ClockCycles(dut.clk, 20)
                    got = await mw.pop_rx_burst(spi, 0, len(data))
                    assert bytes(got) == data, f"own=0x{own:02x}: wrote {data.hex()}, RX FIFO {bytes(got).hex()}"
                else:
                    reply = [rng.randrange(256) for _ in range(rng.randrange(1, 4))]
                    await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00] + reply)
                    await master.send_start()
                    nack = await master.send_byte((own << 1) | 1)
                    got = [await master.recv_byte(k == len(reply) - 1) for k in range(len(reply))]
                    await master.send_stop()
                    assert not nack, f"own=0x{own:02x}: read address NACKed"
                    assert list(got) == reply, f"own=0x{own:02x}: read {list(got)}, queued {reply}"
                await ClockCycles(dut.clk, rng.randrange(10, 60))
                assert (await mw.read_status(spi, mw.STAT_FIFO_FLAGS) & 0x10) == 0, "unexpected RX bytes"
        assert not od_errors, od_errors[:2]
        assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0
    finally:
        watching = False
        await guard
        dut.i2c_bus_en.value = 0


# --------------------------------------------------------------------------------------------
# Hardware CRC framing: Modbus RTU (CRC-16 reflected), framed packets (CRC-16/CCITT),
# 10BASE-T (CRC-32 on E0)
# --------------------------------------------------------------------------------------------

def crc16_ccitt_false(data):
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else (crc << 1)
            crc &= 0xFFFF
    return crc


@cocotb.test()
async def fuzz_modbus_crc16_tx(dut):
    """modbus_crc16_tx: random frames, bit rates and 8N1 or 8N2 framing (T1 sets the stop bits).
    The wire must carry the payload followed by the CRC-16/MODBUS of the payload (computed here
    independently), low byte first, with exact bit timing."""
    rng = fuzz_rng(dut, "fuzz_modbus_crc16_tx")
    spi = await mw.setup_dut(dut)
    await mw.write_cfg(spi, mw.CFG_UO_OUT_SEL0, 0x00)
    await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x17)
    await mw.write_cfg(spi, mw.CFG_ENG0_CTRL_EV, 0x00)
    await mw.load_program(spi, mw.load_verified_rules("modbus_crc16_tx"))
    for _ in range(n_cases(6)):
        bit = rng.randrange(16, 41)        # >= 160 cycles per byte: host SPI (80/byte) keeps up
        frame = [rng.randrange(256) for _ in range(rng.randrange(1, 7))]
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x00)
        await mw.write_cfg(spi, mw.CFG_CRC_POLY_LO, 0x01, 0xA0, 0x05)
        stop_bits = rng.choice((1, 2))
        await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, bit - 1, 0, stop_bits * bit - 1, 0)
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x01)
        await ClockCycles(dut.clk, 8)
        decoded, errors = [], []
        mon = cocotb.start_soon(uart_decoder(dut, bit, decoded, errors, stop_bits))
        await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00] + frame)
        for _ in range(200):
            if len(decoded) >= len(frame) + 2:
                break
            await ClockCycles(dut.clk, 10 * bit)
        await ClockCycles(dut.clk, 12 * bit)
        mon.kill()
        crc = crc16_reflected(frame, 0xA001, 0xFFFF)
        expected = frame + [crc & 0xFF, crc >> 8]
        assert not errors, errors[:3]
        assert decoded == expected, f"bit={bit}: wire {decoded}, expected {expected}"
        assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0


@cocotb.test()
async def fuzz_framed_crc16_tx(dut):
    """framed_crc16_tx (2x24) over SPI mode 0: random flag byte, payload length (aux_cfg + 1),
    payload and clock divider. Wire must be [flag, payload, CRC-16/CCITT-FALSE hi, lo, flag],
    followed by the host IRQ."""
    rng = fuzz_rng(dut, "fuzz_framed_crc16_tx")
    spi = await mw.setup_dut(dut)
    await mw.write_cfg(spi, mw.CFG_UO_OUT_SEL0, 0x00, 0x01, 0x02)
    await mw.write_cfg(spi, mw.CFG_ENG0_CTRL_EV, 0x80)
    await mw.write_cfg(spi, mw.CFG_IRQ_EN, 0x02)
    await mw.load_program(spi, mw.load_verified_rules("framed_crc16_tx"))
    for _ in range(n_cases(6)):
        flag = rng.randrange(256)
        n = rng.randrange(1, 8)
        t0 = rng.randrange(1, 7)
        payload = [rng.randrange(256) for _ in range(n)]
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x10)
        await mw.write_cfg(spi, mw.CFG_FLUSH_FIFO, 0xFF)
        await mw.write_cfg(spi, mw.CFG_CLEAR_IRQ, 0x0F)
        await mw.write_cfg(spi, mw.CFG_CRC_POLY_LO, 0x21, 0x10, 0x01)
        await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, t0, 0)
        await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, ((n - 1) << 4) | 0x07)
        await mw.write_cfg(spi, mw.CFG_ENG0_CONST_CFG, flag)
        await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00] + payload)     # queue the whole payload first
        got = []

        async def sniff():
            cur = bits = 0
            prev = 0
            while True:
                await RisingEdge(dut.clk)
                uo = int(dut.uo_out.value)
                mosi, sclk, csn = (uo >> 2) & 1, (uo >> 3) & 1, (uo >> 4) & 1
                if csn == 0 and prev == 0 and sclk == 1:
                    cur = ((cur << 1) | mosi) & 0xFF
                    bits += 1
                    if bits == 8:
                        got.append(cur)
                        cur = bits = 0
                prev = sclk

        task = cocotb.start_soon(sniff())
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x11)
        for _ in range(200):
            if len(got) >= n + 4 and int(dut.uo_out.value) & 0x02:
                break
            await ClockCycles(dut.clk, 20 * (t0 + 1))
        await ClockCycles(dut.clk, 20 * (t0 + 1))
        task.kill()
        crc = crc16_ccitt_false(payload)
        expected = [flag] + payload + [crc >> 8, crc & 0xFF, flag]
        assert got == expected, f"t0={t0}: wire {got}, expected {expected}"
        assert await mw.read_status(spi, mw.STAT_IRQ_STICKY) & 0x01, "no IRQ after the end flag"
        assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0


@cocotb.test()
async def fuzz_eth_fcs32_tx(dut):
    """eth_10baset_fcs32_tx (2x24, CRC-32 on E0): random payloads. Every Manchester bit is
    checked at the exact cycle (2 + 3 cycle half-bits at T0=1, T1=2), the FCS must equal
    zlib.crc32 of the payload, and TP_IDL must follow."""
    rng = fuzz_rng(dut, "fuzz_eth_fcs32_tx")
    spi = await mw.setup_dut(dut)
    await mw.write_cfg(spi, mw.CFG_UO_OUT_SEL0, 0x00, 0x01)
    await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, 1, 0, 2, 0)
    await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x37)
    await mw.write_cfg(spi, mw.CFG_ENG0_CONST_CFG, 0xD5)
    await mw.write_cfg(spi, mw.CFG_ENG0_CTRL_EV, 0x00)
    await mw.load_program(spi, mw.load_verified_rules("eth_10baset_fcs32_tx"))
    for _ in range(n_cases(4)):
        payload = bytes(rng.randrange(256) for _ in range(rng.randrange(1, 8)))
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x10)
        await mw.write_cfg(spi, mw.CFG_FLUSH_FIFO, 0xFF)
        await mw.write_cfg(spi, mw.CFG_CRC_CTRL, 0x0B)
        await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00] + list(payload))
        pairs = []
        rec = True

        async def sample():
            while rec:
                await ClockCycles(dut.clk, 1)
                uo = int(dut.uo_out.value)
                pairs.append(((uo >> 2) & 1, (uo >> 3) & 1))

        task = cocotb.start_soon(sample())
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x11)
        wire = [0xD5] + list(payload) + list(zlib.crc32(payload).to_bytes(4, "little"))
        await ClockCycles(dut.clk, len(wire) * 40 + 120)
        rec = False
        await task
        assert all(p != (1, 1) for p in pairs), "TD+ and TD- both high"
        start = next(i for i, p in enumerate(pairs) if p != (0, 0))
        for bi, byte_val in enumerate(wire):
            for k in range(8):
                b = (byte_val >> k) & 1
                off = start + (bi * 8 + k) * 5
                assert pairs[off:off + 2] == [(1 - b, b)] * 2 and pairs[off + 2:off + 5] == [(b, 1 - b)] * 3, \
                    f"payload {payload.hex()}: byte {bi} bit {k} wrong at cycle {off}"
        tp = start + len(wire) * 8 * 5
        assert pairs[tp:tp + 12] == [(1, 0)] * 12 and all(p == (0, 0) for p in pairs[tp + 12:]), "TP_IDL missing"
        assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0


@cocotb.test()
async def fuzz_eth_frame_tx(dut):
    """eth_10baset_frame_tx + eth_10baset_frame_clock: random frames from hosts with random timing. SCLK is
    asynchronous to the chip. The host either paces its bytes at the wire's speed to within 0.3%, or
    starts right away and is up to twice as slow, with a frame short enough for that speed. The whole wire must match
    the standard, FCS included, at the 50 and 60 MHz settings."""
    rng = fuzz_rng(dut, "fuzz_eth_frame_tx")
    spi = await mw.setup_dut(dut)
    trace = []
    cocotb.start_soon(eth.record_td(dut, trace))
    for mhz in (50, 60):
        await eth.setup_tx(dut, spi, mhz)
        wire = eth.byte_cycles(mhz)
        for _ in range(n_cases(4)):
            if rng.random() < 0.5:
                period, pause, longest = wire * rng.uniform(0.997, 1.003), 4 * wire, 250
            else:
                period, pause = rng.uniform(wire + 2, 2 * wire), 0
                longest = min(150, 1 + int(8 * wire / (period - wire)))
            size = longest if rng.random() < 0.2 else rng.randrange(1, longest + 1)
            frame = bytes(rng.randrange(256) for _ in range(size))
            await eth.send_and_check(dut, spi, trace, frame, mhz, byte_period=period, pause=pause,
                                     half=rng.uniform(1.6, min(4.0, period / 16)), phase=rng.random())


# --------------------------------------------------------------------------------------------
# ARM SWD master
# --------------------------------------------------------------------------------------------

def swd_request(ap, rnw, addr):
    a2, a3 = (addr >> 2) & 1, (addr >> 3) & 1
    par = (ap + rnw + a2 + a3) & 1
    return 0x81 | (ap << 1) | (rnw << 2) | (a2 << 3) | (a3 << 4) | (par << 5)


@cocotb.test()
async def fuzz_swd_master(dut):
    """swd_master_1x48 against an ADIv5 SWD target model (target drives on the SWCLK rising
    edge). Random sequence of reads, writes and line resets, each answered with a random ACK
    (OK, WAIT, FAULT) and, for reads, occasional bad parity. Checks the request header, write data
    and parity, that SWDIO is never driven while the target owns it, RX FIFO contents (4 data bytes
    on a read, the ACK byte on WAIT/FAULT, nothing on an OK write) and when the IRQ fires."""
    rng = fuzz_rng(dut, "fuzz_swd_master")
    spi = await mw.setup_dut(dut)
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x70)
    await mw.write_cfg(spi, mw.CFG_OD_MASK, 0x00)
    await mw.write_cfg(spi, mw.CFG_UIO_OUT_SEL0, 0x00, 0x01)    # uio[0] = SWDIO, uio[1] = SWCLK
    await mw.write_cfg(spi, mw.CFG_ENG0_IN_MUX, 0x00)
    await mw.write_cfg(spi, mw.CFG_ENG0_CTRL_EV, 0x00)
    await mw.write_cfg(spi, mw.CFG_ENG0_MATCH_MODE, 0x08)
    await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x37)
    await mw.write_cfg(spi, mw.CFG_CRC_POLY_LO, 0x01, 0x00, 0x04)
    await mw.load_program(spi, mw.load_verified_rules("swd_master_1x48"))

    for _ in range(n_cases(10)):
        t0 = rng.randrange(4, 8)
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x70)
        await mw.write_cfg(spi, mw.CFG_FLUSH_FIFO, 0xFF)
        await mw.write_cfg(spi, mw.CFG_CLEAR_IRQ, 0x0F)
        await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, t0, 0)
        kind = rng.choice(["rd", "rd", "wr", "wr", "lrst"])
        ack = rng.choices([1, 2, 4], weights=[7, 2, 2])[0]
        bad_par = kind == "rd" and ack == 1 and rng.random() < 0.25
        data = rng.getrandbits(32)
        ap, addr = rng.randrange(2), rng.choice([0, 4, 8, 12])
        if kind == "lrst":
            tx = [0x00]
        elif kind == "rd":
            tx = [swd_request(ap, 1, addr)]
        else:
            tx = [swd_request(ap, 0, addr)] + list(data.to_bytes(4, "little"))

        obs = {"hdr": None, "wr": None, "wrpar": None, "wrend": False, "ones": 0, "zeros": 0, "lrst": False}
        errors = []
        active = True

        async def target():
            phase, bit, word, ones = "IDLE", 0, 0, 0
            prev = 0
            dut.uio_in.value = 0x01
            while active:
                await RisingEdge(dut.clk)
                o, e = int(dut.uio_out.value), int(dut.uio_oe.value)
                swclk, swdio, drv = (o >> 1) & 1, o & 1, e & 1
                rise = prev == 0 and swclk == 1
                prev = swclk
                if not rise:
                    continue
                if phase == "IDLE":
                    if kind == "lrst":
                        if drv and swdio:
                            ones += 1
                        elif drv and not swdio and ones >= 50:
                            obs["ones"] = ones
                            obs["zeros"] = 1
                            obs["lrst"] = True
                            phase = "LRST_Z"
                        else:
                            ones = 0
                    elif drv and swdio:
                        phase, bit, word = "HDR", 1, 1
                elif phase == "LRST_Z":
                    if drv and not swdio:
                        obs["zeros"] += 1
                    else:
                        phase = "DONE"
                elif phase == "HDR":
                    if not drv:
                        errors.append("SWDIO released during the request")
                    word |= swdio << bit
                    bit += 1
                    if bit == 8:
                        obs["hdr"] = word
                        phase = "TRN1"
                elif phase == "TRN1":
                    if drv:
                        errors.append("SWDIO driven during turnaround")
                    dut.uio_in.value = ack & 1
                    phase, bit = "ACK", 1
                elif phase == "ACK":
                    if drv:
                        errors.append("SWDIO driven during ACK")
                    if bit < 3:
                        dut.uio_in.value = (ack >> bit) & 1
                        bit += 1
                    elif ack != 1:
                        dut.uio_in.value = 1
                        phase = "DONE"
                    elif kind == "rd":
                        dut.uio_in.value = data & 1
                        phase, bit = "RD", 1
                    else:
                        dut.uio_in.value = 1
                        phase = "TRN2"
                elif phase == "RD":
                    if drv:
                        errors.append("SWDIO driven during read data")
                    if bit < 32:
                        dut.uio_in.value = (data >> bit) & 1
                        bit += 1
                    else:
                        dut.uio_in.value = (bin(data).count("1") & 1) ^ (1 if bad_par else 0)
                        phase = "RDPAR"
                elif phase == "RDPAR":
                    if drv:
                        errors.append("SWDIO driven during read parity")
                    dut.uio_in.value = 1
                    phase = "TRN_RD"
                elif phase == "TRN_RD":
                    if drv:
                        errors.append("SWDIO driven during post-read turnaround")
                    phase = "DONE"
                elif phase == "TRN2":
                    if drv:
                        errors.append("SWDIO driven during write turnaround")
                    phase, bit, word = "WR", 0, 0
                elif phase == "WR":
                    if not drv:
                        errors.append("SWDIO released during write data")
                    word |= swdio << bit
                    bit += 1
                    if bit == 32:
                        obs["wr"] = word
                        phase = "WRPAR"
                elif phase == "WRPAR":
                    if not drv:
                        errors.append("SWDIO released during write parity")
                    obs["wrpar"] = swdio
                    phase = "WREND"
                elif phase == "WREND":
                    if not (drv and swdio == 0):
                        errors.append("SWDIO not driven low on the idle cycle after a write")
                    obs["wrend"] = True
                    phase = "DONE"
                elif phase == "DONE" and ack != 1 and drv:
                    errors.append(f"SWDIO driven ({swdio}) after a WAIT/FAULT ACK")

        task = cocotb.start_soon(target())
        await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00] + tx)
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x71)
        await ClockCycles(dut.clk, (130 if kind == "lrst" else 50) * 2 * (t0 + 1) + 100)
        active = False
        await task
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x70)
        ctx = f"{kind} ack={ack} bad_par={bad_par} t0={t0} tx={[hex(b) for b in tx]}"
        assert not errors, f"{ctx}: {errors[:3]}"
        irq = bool(await mw.read_status(spi, mw.STAT_IRQ_STICKY) & 0x01)
        if kind == "lrst":
            assert obs["lrst"] and obs["ones"] >= 50 and obs["zeros"] >= 2, f"{ctx}: line reset {obs}"
            assert not irq
            assert (await mw.read_status(spi, mw.STAT_FIFO_FLAGS) & 0x10) == 0
        else:
            assert obs["hdr"] == tx[0], f"{ctx}: target saw header {obs['hdr']}"
            if ack != 1:
                assert irq, f"{ctx}: no IRQ on a bad ACK"
                got = await mw.pop_rx_burst(spi, 0, 1)
                assert (got[0] >> 5) & 0x7 == ack, f"{ctx}: ACK byte {got}"
                assert obs["wr"] is None, f"{ctx}: write data sent after a bad ACK"
                await _assert_e0_tx_empty(spi)
            elif kind == "rd":
                got = await mw.pop_rx_burst(spi, 0, 4)
                assert got == list(data.to_bytes(4, "little")), f"{ctx}: read {got}, target sent {data:#010x}"
                assert irq == bad_par, f"{ctx}: IRQ={irq} with bad parity={bad_par}"
            else:
                assert obs["wrend"], f"{ctx}: missing post-write idle-0 cycle"
                assert obs["wr"] == data and obs["wrpar"] == (bin(data).count("1") & 1), f"{ctx}: wrote {obs}"
                assert not irq
            assert (await mw.read_status(spi, mw.STAT_FIFO_FLAGS) & 0x10) == 0, f"{ctx}: extra RX bytes"
        assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0, ctx
    dut.uio_in.value = 0


# --------------------------------------------------------------------------------------------
# Programs with no other cocotb coverage: PS/2 RX, WS2812B TX, Manchester TX -> RX loopback
# --------------------------------------------------------------------------------------------

@cocotb.test()
async def fuzz_ps2_rx(dut):
    """ps2_rx on E0 (DATA on ui_in[3], CLK on ui_in[4]) against a PS/2 device model with an
    irregular clock: random bytes with odd parity, plus frames with a bad stop bit, a bad parity
    bit, or that stop part way (the timeout). None of those may reach the RX FIFO; each must
    raise the IRQ, and the next good frame must still be received."""
    rng = fuzz_rng(dut, "fuzz_ps2_rx")
    spi = await mw.setup_dut(dut)
    dut.uart_rx_pin.value = 1
    dut.proto_in_hi.value = 0x1
    await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x07)
    await mw.write_cfg(spi, mw.CFG_ENG0_IN_MUX, 0x98)       # inA = ui_in[3] DATA, inB = ui_in[4] CLK
    await mw.write_cfg(spi, mw.CFG_ENG0_CTRL_EV, 0x00)
    await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, 100, 0)          # timeout: 101 cycles without a CLK fall
    await mw.write_cfg(spi, mw.CFG_ENG0_MATCH_MODE, 0x08)       # parity kept in outC
    await mw.load_program(spi, mw.load_verified_rules("ps2_rx"))
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x01)
    await ClockCycles(dut.clk, 5)

    async def send_bit(b):
        dut.uart_rx_pin.value = b
        await ClockCycles(dut.clk, rng.randrange(4, 8))      # data set up while CLK is high
        dut.proto_in_hi.value = 0x0                          # CLK falls: host samples
        await ClockCycles(dut.clk, rng.randrange(6, 16))
        dut.proto_in_hi.value = 0x1
        await ClockCycles(dut.clk, rng.randrange(4, 12))

    expected = []
    for _ in range(n_cases(10)):
        b = rng.randrange(256)
        fault = rng.choice([None] * 7 + ["stop", "parity", "cut"])
        parity = 1 ^ (bin(b).count("1") & 1)
        bits = [0] + [(b >> k) & 1 for k in range(8)] + [parity ^ (fault == "parity"), 0 if fault == "stop" else 1]
        if fault == "cut":
            bits = bits[:rng.randrange(1, 10)]
        for x in bits:
            await send_bit(x)
        dut.uart_rx_pin.value = 1
        await ClockCycles(dut.clk, rng.randrange(110, 140) if fault == "cut" else rng.randrange(10, 40))
        if fault is None:
            assert (await mw.read_status(spi, mw.STAT_IRQ_STICKY) & 0x01) == 0, "spurious IRQ on valid PS/2 frame"
            expected.append(b)
        else:
            assert await mw.read_status(spi, mw.STAT_IRQ_STICKY) & 0x01, f"no IRQ on a {fault} fault"
            assert await mw.read_status(spi, mw.STAT_ENG0_STATE) == 0, f"not back to idle after a {fault} fault"
            await mw.write_cfg(spi, mw.CFG_CLEAR_IRQ, 0x01)
        good = fault is None
        if len(expected) >= 3 or not good:
            got = await mw.pop_rx_burst(spi, 0, len(expected)) if expected else []
            assert got == expected, f"RX {got}, expected {expected}"
            expected = []
            assert (await mw.read_status(spi, mw.STAT_FIFO_FLAGS) & 0x10) == 0, "extra RX bytes"
    if expected:
        assert await mw.pop_rx_burst(spi, 0, len(expected)) == expected
    assert (await mw.read_status(spi, mw.STAT_FIFO_FLAGS) & 0x10) == 0, "extra RX bytes"
    assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0


@cocotb.test()
async def fuzz_ws2812b_tx(dut):
    """ws2812b_tx: random T0 > T1 and random bytes. Each bit must be high for exactly T0+1
    cycles (1) or T1+1 cycles (0), and the following low for the other width, with one extra
    low cycle between bytes."""
    rng = fuzz_rng(dut, "fuzz_ws2812b_tx")
    spi = await mw.setup_dut(dut)
    await mw.write_cfg(spi, mw.CFG_UO_OUT_SEL0, 0x00)
    await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x07)
    await mw.write_cfg(spi, mw.CFG_ENG0_CTRL_EV, 0x80)
    await mw.load_program(spi, mw.load_verified_rules("ws2812b_tx"))
    for _ in range(n_cases(4)):
        t1 = rng.randrange(2, 16)
        t0 = rng.randrange(t1 + 2, 40)
        data = [rng.randrange(256) for _ in range(rng.randrange(1, 9))]
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x00)
        await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, t0, 0, t1, 0)
        await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00] + data)   # line is low while halted
        runs = []
        rec = True

        async def sample():
            lvl, n = 0, 0
            while rec:
                await RisingEdge(dut.clk)
                v = (int(dut.uo_out.value) >> 2) & 1
                if v == lvl:
                    n += 1
                else:
                    runs.append((lvl, n))
                    lvl, n = v, 1

        task = cocotb.start_soon(sample())
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x01)
        await ClockCycles(dut.clk, len(data) * 8 * (t0 + t1 + 2) + 100)
        rec = False
        await task
        highs = [n for lvl, n in runs if lvl == 1]
        lows = [n for lvl, n in runs[1:] if lvl == 0]   # skip the idle low before the first bit
        assert len(highs) == 8 * len(data), f"t0={t0} t1={t1}: {len(highs)} pulses for {len(data)} bytes"
        bits = []
        for i, w in enumerate(highs):
            assert w in (t0 + 1, t1 + 1), f"t0={t0} t1={t1}: high pulse {i} is {w} cycles"
            bit = 1 if w == t0 + 1 else 0
            bits.append(bit)
            if i < len(lows):
                extra = 1 if i % 8 == 7 else 0
                exp_low = (t1 + 1 if bit else t0 + 1) + extra
                assert lows[i] == exp_low, f"t0={t0} t1={t1}: low after bit {i} is {lows[i]}, expected {exp_low}"
        got = [sum(bits[8 * k + j] << (7 - j) for j in range(8)) for k in range(len(data))]
        assert got == data, f"t0={t0} t1={t1}: decoded {got}, sent {data}"
        assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0


@cocotb.test()
async def fuzz_manchester_loopback(dut):
    """manchester_tx on E0 looped back into manchester_rx on E1: random half-bit length and
    random bytes (the first with its MSB set, as the receiver needs). The TX waveform is also
    decoded independently here (IEEE 802.3: 1 = low->high at mid-bit), and the receiver must
    deliver the same bytes and raise its end-of-frame IRQ."""
    rng = fuzz_rng(dut, "fuzz_manchester_loopback")
    spi = await mw.setup_dut(dut)
    await mw.write_cfg(spi, mw.CFG_UO_OUT_SEL0, 0x00)
    await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x07)
    await mw.write_cfg(spi, mw.CFG_ENG0_CTRL_EV, 0x80)
    b1 = 0x50
    await mw.write_cfg(spi, b1 + 0x04, 0x07)
    await mw.write_cfg(spi, b1 + 0x06, 0x00)        # E1 inA = uio[0]
    await mw.write_cfg(spi, b1 + 0x07, 0x80)
    await mw.load_program(spi, mw.load_verified_rules("manchester_tx"), bank=0)
    await mw.load_program(spi, mw.load_verified_rules("manchester_rx"), bank=1)
    for _ in range(n_cases(4)):
        h = rng.randrange(6, 17)
        data = [rng.randrange(256) for _ in range(rng.randrange(1, 5))]
        data[0] |= 0x80
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x00)
        await mw.write_cfg(spi, mw.CFG_FLUSH_FIFO, 0xFF)
        await mw.write_cfg(spi, mw.CFG_CLEAR_IRQ, 0x0F)
        await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, h - 1, 0)
        await mw.write_cfg(spi, b1 + 0x00, round(1.5 * h) - 1, 0, int(2.5 * h), 0)
        await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00] + data)
        wave = []
        rec = True

        async def loop():
            while rec:
                await RisingEdge(dut.clk)
                v = (int(dut.uo_out.value) >> 2) & 1
                dut.uio_in.value = v
                wave.append(v)

        task = cocotb.start_soon(loop())
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x03)
        await ClockCycles(dut.clk, len(data) * 16 * h + 6 * h + 60)
        rec = False
        await task
        # independent decode: find the first transition, then read each bit's two half-cells
        first = next(i for i in range(1, len(wave)) if wave[i] != wave[i - 1])
        start = first - h   # first bit's cell starts h before mid-bit
        bits = []
        for k in range(8 * len(data)):
            c = start + 2 * h * k
            lo_half, hi_half = wave[c + 1:c + h - 1], wave[c + h + 1:c + 2 * h - 1]
            assert len(set(lo_half)) == 1 and len(set(hi_half)) == 1 and lo_half[0] != hi_half[0], \
                f"h={h}: bit {k} is not a clean Manchester cell"
            bits.append(hi_half[0])
        decoded = [sum(bits[8 * j + i] << (7 - i) for i in range(8)) for j in range(len(data))]
        assert decoded == data, f"h={h}: wire decodes to {decoded}, sent {data}"
        got = await mw.pop_rx_burst(spi, 1, len(data))
        assert got == data, f"h={h}: E1 received {got}, sent {data}"
        assert await mw.read_status(spi, mw.STAT_IRQ_STICKY) & 0x02, f"h={h}: no end-of-frame IRQ from E1"
        assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0
    dut.uio_in.value = 0


# --------------------------------------------------------------------------------------------
# Control plane, end to end through the real host SPI
# --------------------------------------------------------------------------------------------

class ControlModel:
    """Host-visible control state, modelled on the register docs (ARCHITECTURE.md sections 4 and 7).
    The RunMerge lock rule follows the RTL's expression term for term, so it would agree with a
    mistake there; control.sby checks that rule against principles instead."""
    TX_CAP = [8, 4, 4, 4]

    def __init__(self):
        self.run = [0, 0, 0, 0]
        self.m01 = self.m23 = self.gall = 0
        self.wle = 0
        self.fifo_err = [0, 0, 0, 0]
        self.tx = [0, 0, 0, 0]

    def owner(self, bank):
        if bank == 0:
            return 0
        if bank == 1:
            return 0 if self.m01 else 1
        if bank == 2:
            return 0 if self.gall else 2
        return 0 if self.gall else (2 if self.m23 else 3)

    def run_merge(self, d):
        new_run = [(d >> e) & 1 for e in range(4)]
        n01, n23 = (d >> 4) & 1, (d >> 5) & 1
        nall = (d >> 6) & 1 & n01 & n23
        stay = [self.run[e] and new_run[e] for e in range(4)]
        bad = False
        if n01 != self.m01:      # affects E0 and E1; absorbs E1
            bad |= stay[0] or stay[1] or (n01 and self.run[1])
        if n23 != self.m23:      # affects E2 and E3 (and E0 under merge_all); absorbs E3
            bad |= stay[2] or stay[3] or (n23 and self.run[3]) or ((self.gall or nall) and stay[0])
        if nall != self.gall:    # affects E0, E2 and E3; absorbs E2 and E3
            bad |= stay[0] or stay[2] or stay[3] or (nall and (self.run[2] or self.run[3]))
        if bad:
            self.wle = 1
        else:
            self.run, self.m01, self.m23, self.gall = new_run, n01, n23, nall
        return not bad

    def commit(self, idx):
        bank, slot = idx >> 4, idx & 0xF
        if slot > 11 or self.run[self.owner(bank)]:
            self.wle = 1
            return False
        return True


@cocotb.test()
async def fuzz_control_plane(dut):
    """Random host traffic over the real SPI pins: RunMerge writes (merges, starts, halts),
    rule commits to random banks and slots, TX pushes past full, RX pops from empty FIFOs,
    flushes, sticky and IRQ clears, IRQ enables. After every operation the run bits, FIFO flags,
    sticky errors, IRQ bits and the host IRQ pin must match a model written from the register
    documentation. Rules committed here are never valid, so the engines stay idle; that also
    means no interrupt source is ever active, so the IRQ checks only cover the idle case
    (control.sby and test_v14_hw_upgrades cover masking and clearing)."""
    rng = fuzz_rng(dut, "fuzz_control_plane")
    spi = await mw.setup_dut(dut)
    m = ControlModel()
    irq_en = 0x7
    accepted = rejected = 0
    for step in range(n_cases(60)):
        op = rng.random()
        if op < 0.30:
            d = rng.randrange(128)
            if rng.random() < 0.3:
                d &= 0x70           # halt everything, random merges
            ok = m.run_merge(d)
            accepted += ok
            rejected += not ok
            await mw.write_cfg(spi, mw.CFG_RUN_MERGE, d)
            what = f"RunMerge 0x{d:02x} ({'ok' if ok else 'rejected'})"
        elif op < 0.50:
            idx = rng.randrange(64)
            rule = mw.pack_rule(key_val=rng.getrandbits(20), key_mask=rng.getrandbits(20), valid=False,
                                next_state=rng.randrange(32))
            m.commit(idx)
            await mw.commit_rule(spi, idx, rule)
            what = f"COMMIT_RULE {idx:#04x}"
        elif op < 0.65:
            e = rng.randrange(4)
            n = rng.randrange(1, 4)
            for _ in range(n):
                if m.tx[e] < m.TX_CAP[e]:
                    m.tx[e] += 1
                else:
                    m.fifo_err[e] = 1
            await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, e] + [rng.randrange(256) for _ in range(n)])
            what = f"PUSH_TX E{e} x{n}"
        elif op < 0.72:
            e = rng.randrange(4)
            m.fifo_err[e] = 1        # every RX FIFO is empty: popping underflows
            await mw.spi_xfer(spi, [mw.CMD_POP_RX, e, 0x00])
            what = f"POP_RX E{e}"
        elif op < 0.80:
            mask = rng.randrange(256)
            for e in range(4):
                if mask & (1 << e):
                    m.tx[e] = 0
            await mw.write_cfg(spi, mw.CFG_FLUSH_FIFO, mask)
            what = f"FlushFifo 0x{mask:02x}"
        elif op < 0.88:
            m.wle = 0
            m.fifo_err = [0, 0, 0, 0]
            await mw.write_cfg(spi, mw.CFG_CLEAR_STICKY, rng.randrange(256))
            what = "ClearSticky"
        elif op < 0.94:
            irq_en = rng.randrange(8)
            await mw.write_cfg(spi, mw.CFG_IRQ_EN, irq_en)
            what = f"IrqEn {irq_en}"
        else:
            await mw.write_cfg(spi, mw.CFG_CLEAR_IRQ, rng.randrange(16))
            what = "ClearIrq"
        await ClockCycles(dut.clk, rng.randrange(1, 20))
        ctx = f"step {step}: {what}"
        run_wdog = await mw.read_status(spi, mw.STAT_RUN_WDOG)
        assert run_wdog == sum(b << e for e, b in enumerate(m.run)), f"{ctx}: RunWdog {run_wdog:#04x}, model {m.run}"
        flags = await mw.read_status(spi, mw.STAT_FIFO_FLAGS)
        exp_flags = sum((m.tx[e] < m.TX_CAP[e]) << e for e in range(4))
        assert flags == exp_flags, f"{ctx}: FifoFlags {flags:#04x}, expected {exp_flags:#04x} (tx {m.tx})"
        sticky = await mw.read_status(spi, mw.STAT_STICKY_ERR)
        exp_sticky = (m.wle << 7) | sum(b << e for e, b in enumerate(m.fifo_err))
        assert sticky == exp_sticky, f"{ctx}: StickyErr {sticky:#04x}, expected {exp_sticky:#04x}"
        assert await mw.read_status(spi, mw.STAT_IRQ_STICKY) == 0, ctx
        assert int(dut.uo_out.value) & 0x02 == 0, f"{ctx}: host IRQ pin high with nothing pending"
    # A short seed can go by without one rejected merge, so end with one that has to be refused:
    # halt, start E1 alone, then ask for merge_01, which would absorb the running E1.
    for d, want in ((0x00, True), (0x02, True), (0x12, False), (0x00, True)):
        ok = m.run_merge(d)
        assert ok == want, f"model: RunMerge 0x{d:02x} accepted={ok}"
        accepted += ok
        rejected += not ok
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, d)
        run_wdog = await mw.read_status(spi, mw.STAT_RUN_WDOG)
        assert run_wdog == sum(b << e for e, b in enumerate(m.run)), f"RunMerge 0x{d:02x}: RunWdog {run_wdog:#04x}"
        assert (await mw.read_status(spi, mw.STAT_STICKY_ERR) >> 7) == m.wle, f"RunMerge 0x{d:02x}: lock flag"
    dut._log.info(f"RunMerge writes: {accepted} accepted, {rejected} rejected")
    assert rejected > 0


# --------------------------------------------------------------------------------------------
# USB low-speed receive with clock drift
# --------------------------------------------------------------------------------------------

@cocotb.test()
async def fuzz_usb_ls_dpll_rx(dut):
    """usb_ls_dpll_rx (2x24) against a low-speed USB host model: SYNC plus 1-4 random payload
    bytes (biased towards 0xFF runs so bit stuffing kicks in), NRZI on D+/D-, EOP, and a bit
    rate off by up to +/-1.5% from 1.5 Mb/s. The receiver must hand back exactly the
    payload bytes."""
    rng = fuzz_rng(dut, "fuzz_usb_ls_dpll_rx")
    spi = await mw.setup_dut(dut)
    await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, mw.USB_BIT - 1, 0, (mw.USB_BIT - 1) // 2 - 1, 0)
    await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x57)
    await mw.write_cfg(spi, mw.CFG_ENG0_CONST_CFG, 0x80)
    await mw.write_cfg(spi, mw.CFG_ENG0_IN_MUX, 0x10)       # inA = uio[0] (D-), inB = uio[1] (D+)
    await mw.write_cfg(spi, mw.CFG_ENG0_CTRL_EV, 0x00)
    await mw.write_cfg(spi, mw.CFG_ENG0_MATCH_MODE, 0x05)
    await mw.load_program(spi, mw.load_verified_rules("usb_ls_dpll_rx"))
    cell = mw.CLK_HZ / 1.5e6
    for _ in range(n_cases(6)):
        payload = [rng.choice([0xFF, 0x7F, 0xFE, rng.randrange(256)]) for _ in range(rng.randrange(1, 5))]
        drift = rng.uniform(-0.015, 0.015)
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x10)
        await mw.write_cfg(spi, mw.CFG_FLUSH_FIFO, 0xFF)
        dut.uio_in.value = 0x01                               # idle J: D- high, D+ low
        await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x11)
        await ClockCycles(dut.clk, 40)
        bits = [(b >> i) & 1 for b in [0x80] + payload for i in range(8)]
        stuffed, ones = [], 0
        for b in bits:
            stuffed.append(b)
            ones = ones + 1 if b else 0
            if ones == 6:
                stuffed.append(0)
                ones = 0
        j = True
        syms = []
        for b in stuffed:
            if b == 0:
                j = not j
            syms.append(0x01 if j else 0x02)                  # J = D- high, K = D+ high
        syms += [0x00, 0x00, 0x01]                            # EOP: SE0, SE0, J
        period = cell * (1.0 + drift)
        t = 0
        for k, s in enumerate(syms):
            nxt = round((k + 1) * period)
            dut.uio_in.value = s
            await ClockCycles(dut.clk, nxt - t)
            t = nxt
        dut.uio_in.value = 0x01
        await ClockCycles(dut.clk, 200)
        got = await mw.pop_rx_burst(spi, 0, len(payload))
        assert got == payload, f"drift={drift * 100:+.2f}%: received {got}, sent {payload}"
        assert (await mw.read_status(spi, mw.STAT_FIFO_FLAGS) & 0x10) == 0, f"drift={drift * 100:+.2f}%: extra bytes"
        assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0
    dut.uio_in.value = 0


# --------------------------------------------------------------------------------------------
# CAN 2.0A arbitration
# --------------------------------------------------------------------------------------------

def can_stuff(bits):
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
async def fuzz_can_arbitration(dut):
    """can_20a_tx_arb (1x48, open drain on uio[0], 12 cycles per bit) on a shared bus with a
    competing node model: random payload, random busy time before the bus goes idle, and either
    no competitor or one that wins arbitration at a random recessive bit. Checks the 11-bit idle
    wait before SOF, the stuffed bit stream (exact 12-cycle bits), that the node lets go of the
    bus for good after losing, that it drains its TX FIFO, and the IRQ."""
    rng = fuzz_rng(dut, "fuzz_can_arbitration")
    spi = await mw.setup_dut(dut)
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x70)
    await mw.write_cfg(spi, mw.CFG_OD_MASK, 0x01)
    await mw.write_cfg(spi, mw.CFG_UIO_OUT_SEL0, 0x00)
    await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, 7, 0, 3, 0)
    await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x37)
    await mw.write_cfg(spi, mw.CFG_ENG0_IN_MUX, 0x00)
    await mw.write_cfg(spi, mw.CFG_ENG0_CTRL_EV, 0x80)
    await mw.write_cfg(spi, mw.CFG_ENG0_MATCH_MODE, 0x04)
    await mw.load_program(spi, mw.load_verified_rules("can_20a_tx_arb"))
    dut.i2c_sda_slave_o.value = 1
    dut.i2c_scl_slave_o.value = 1
    dut.i2c_bus_en.value = 1
    try:
        for _ in range(n_cases(4)):
            payload = [rng.randrange(256) for _ in range(rng.randrange(1, 5))]
            # ISO 11898-1: SOF (0) participates in bit stuffing (SOF + four 0s triggers a 1 stuff bit)
            ours = can_stuff([0] + [(b >> (7 - k)) & 1 for b in payload for k in range(8)])
            ones = [i for i, b in enumerate(ours) if b == 1 and i >= 1]
            lose_at = rng.choice(ones) if ones and rng.random() < 0.5 else None
            busy = rng.randrange(1, 60)
            winner_tail = [rng.randrange(2) for _ in range(len(ours) + 20)]
            await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x70)
            await mw.write_cfg(spi, mw.CFG_FLUSH_FIFO, 0xFF)
            await mw.write_cfg(spi, mw.CFG_CLEAR_IRQ, 0x0F)
            await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00] + payload)
            dut.i2c_sda_slave_o.value = 0  # hold bus dominant BEFORE write_cfg so E0 genuinely sees busy bus
            log, errors = [], []
            state = {"sof": None, "release": busy, "late": False}
            active = True

            async def competitor():
                cyc = 0
                while active:
                    await RisingEdge(dut.clk)
                    cyc += 1
                    oe = int(dut.uio_oe.value) & 1
                    if oe and int(dut.uio_out.value) & 1:
                        errors.append("CAN node drove the bus high")
                    if cyc < busy:
                        dut.i2c_sda_slave_o.value = 0
                        if oe:
                            errors.append(f"CAN drove bus while dominant busy at cycle {cyc}")
                        continue
                    if state["sof"] is None and oe:
                        state["sof"] = cyc
                    slot = (cyc - state["sof"]) // 12 if state["sof"] is not None else -1
                    if lose_at is not None and slot >= lose_at:
                        if slot == lose_at:
                            dut.i2c_sda_slave_o.value = 0
                        else:
                            idx = slot - lose_at
                            dut.i2c_sda_slave_o.value = winner_tail[idx] if idx < len(winner_tail) else 1
                        if slot >= lose_at + 1 and oe:
                            state["late"] = True
                    else:
                        dut.i2c_sda_slave_o.value = 1
                    log.append((int(dut.i2c_sda_bus.value), oe))

            await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x71)
            task = cocotb.start_soon(competitor())
            await ClockCycles(dut.clk, busy + 160 + 12 * (len(ours) + 20))
            active = False
            await task
            dut.i2c_sda_slave_o.value = 1
            ctx = f"payload={payload} busy={busy} lose_at={lose_at}"
            assert not errors, f"{ctx}: {errors[:2]}"
            assert state["sof"] is not None, f"{ctx}: never sent SOF"
            assert state["sof"] - busy >= 144, f"{ctx}: SOF only {state['sof'] - busy} cycles after the bus went idle"
            start = state["sof"] - busy     # log starts at cycle busy
            if lose_at is None:
                wire = [log[start + 12 * i + 6][0] for i in range(len(ours))]
                for i in range(len(ours)):
                    cell = [b for b, _oe in log[start + 12 * i:start + 12 * i + 12]]
                    assert len(set(cell)) == 1, f"{ctx}: bit {i} not a clean 12-cycle cell {cell}"
                assert wire == ours, f"{ctx}: wire {wire}, expected {ours}"
                after = log[start + 12 * len(ours):]
                assert all(b == 1 and oe == 0 for b, oe in after), f"{ctx}: bus not released after frame end"
            else:
                if lose_at > 0:
                    pre_wire = [log[start + 12 * i + 6][0] for i in range(lose_at)]
                    assert pre_wire == ours[:lose_at], f"{ctx}: pre-loss wire {pre_wire} != {ours[:lose_at]}"
                assert not state["late"], f"{ctx}: kept driving after losing arbitration"
                await _assert_e0_tx_empty(spi)
            assert await mw.read_status(spi, mw.STAT_IRQ_STICKY) & 0x01, f"{ctx}: no IRQ"
            assert await mw.read_status(spi, mw.STAT_ENG0_STATE) == 0, f"{ctx}: not back to idle"
            assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0, ctx
    finally:
        dut.i2c_sda_slave_o.value = 1
        dut.i2c_bus_en.value = 0
