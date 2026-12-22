# SPDX-License-Identifier: Apache-2.0
"""Live reconfiguration demo: one engine keeps streaming while the other half of the chip is
reprogrammed three times.

E0 sends a long UART message on uo_out[2] the whole time. Meanwhile banks 2 and 3 are loaded,
run and replaced, one program after another, over the same host SPI port that keeps E0's TX FIFO
topped up:

    phase 1  E2 = SPI master                      -> bytes checked by an SPI slave model
    phase 2  E2 = SPI snooper, E3 = fault injector -> trigger and open-drain glitch on a match
    phase 3  banks 2+3 merged live (2x24), E2 = framed CRC-16 packet sender -> frame and CRC checked

Along the way the host also tries two things the lock must refuse while E0 runs: writing a rule
into bank 0 and merging banks 0+1. Both must be rejected with the write-lock flag.

Every UART bit cell is checked cycle by cycle, and the gap between frames is bounded, so any
glitch or stall on E0 caused by the reprogramming fails the test. The message is long enough
that E0 is still sending when phase 3 ends, and the test checks that after every phase.
"""
import random

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge

import test as mw
from test_fuzz import crc16_ccitt_false

BIT = 48                     # E0 UART: 48 cycles per bit (about 1 Mbaud at 50 MHz)
E2, E3 = 0x60, 0x70


@cocotb.test()
async def demo_live_hot_swap(dut):
    rng = random.Random(0xD3A0)
    spi = await mw.setup_dut(dut)
    message = [rng.randrange(256) for _ in range(330)]   # outlasts all three phases (about 275 bytes)

    # ---- E0: UART TX streaming on uo_out[2] ----
    await mw.write_cfg(spi, mw.CFG_UO_OUT_SEL0, 0x00, 0x06, 0x07, 0x08)   # uo_out[2]=E0.A, [3..5]=E2.A/B/C
    await mw.write_cfg(spi, mw.CFG_ENG0_T0_LO, BIT - 1, 0)
    await mw.write_cfg(spi, mw.CFG_ENG0_CNT_AUX, 0x07)
    await mw.write_cfg(spi, mw.CFG_ENG0_CTRL_EV, 0x00)
    await mw.load_program(spi, mw.load_verified_rules("uart_tx"), bank=0)
    await mw.write_cfg(spi, mw.CFG_RUN_MERGE, 0x01)
    await ClockCycles(dut.clk, 10)

    frames, starts, errors = [], [], []

    async def uart_monitor():
        cyc = 0
        await RisingEdge(dut.clk)
        while True:
            if int(dut.uart_tx_pin.value) == 1:
                await RisingEdge(dut.clk)
                cyc += 1
                continue
            starts.append(cyc)
            levels = []
            for _ in range(10):
                cell = []
                for _ in range(BIT):
                    cell.append(int(dut.uart_tx_pin.value))
                    await RisingEdge(dut.clk)
                    cyc += 1
                if len(set(cell)) != 1:
                    errors.append(f"frame {len(frames)}: glitch inside a bit cell")
                levels.append(cell[0])
            if levels[0] != 0 or levels[9] != 1:
                errors.append(f"frame {len(frames)}: bad framing {levels}")
            frames.append(sum(levels[1 + k] << k for k in range(8)))

    mon = cocotb.start_soon(uart_monitor())
    sent = 0

    async def topup():
        """Keep up to 7 bytes in flight in E0's 8-deep TX FIFO."""
        nonlocal sent
        n = min(len(message) - sent, 7 - (sent - len(frames)))
        if n > 0:
            await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x00] + message[sent:sent + n])
            sent += n

    async def load_bank(rules, bank):
        """Commit a program rule by rule, topping up the UART after each commit."""
        blank = mw.pack_rule(valid=False)
        nbanks = (len(rules) + 11) // 12
        for i in range(nbanks * 12):
            r = rules[i] if i < len(rules) else blank
            await mw.commit_rule(spi, ((bank + i // 12) << 4) | (i % 12), r)
            await topup()

    def still_streaming(phase):
        assert len(frames) < len(message), f"{phase}: E0 had already sent the whole message"

    async def wcfg(addr, *vals):
        await mw.write_cfg(spi, addr, *vals)
        await topup()

    await topup()

    # ---- lock checks while E0 runs ----
    await mw.commit_rule(spi, 0x05, mw.pack_rule(valid=False))
    assert await mw.read_status(spi, mw.STAT_STICKY_ERR) & 0x80, "rule write into E0's live bank was not refused"
    await wcfg(mw.CFG_CLEAR_STICKY, 0x00)
    assert not await mw.read_status(spi, mw.STAT_STICKY_ERR) & 0x80
    await wcfg(mw.CFG_RUN_MERGE, 0x11)              # merge banks 0+1 under running E0
    assert (await mw.read_status(spi, mw.STAT_RUN_WDOG)) & 0x0F == 0x01, "RunMerge changed under E0"
    assert await mw.read_status(spi, mw.STAT_STICKY_ERR) & 0x80, "refused RunMerge did not raise the lock flag"
    await wcfg(mw.CFG_CLEAR_STICKY, 0x00)
    await topup()

    # ---- phase 1: E2 = SPI master mode 0 on uo_out[3..5] ----
    await wcfg(E2 + 0x00, 3, 0)
    await wcfg(E2 + 0x04, 0x07)
    await wcfg(E2 + 0x07, 0x80)
    await load_bank(mw.load_verified_rules("spi_master_mode0"), bank=2)
    await wcfg(mw.CFG_RUN_MERGE, 0x05)               # E0 + E2
    await ClockCycles(dut.clk, 10)
    spi_bytes = [rng.randrange(256) for _ in range(3)]
    got_spi = []

    async def spi_slave():
        cur = bits = 0
        prev = 0
        while len(got_spi) < len(spi_bytes):
            await RisingEdge(dut.clk)
            uo = int(dut.uo_out.value)
            mosi, sclk, csn = (uo >> 3) & 1, (uo >> 4) & 1, (uo >> 5) & 1
            if csn == 0 and prev == 0 and sclk == 1:
                cur = ((cur << 1) | mosi) & 0xFF
                bits += 1
                if bits == 8:
                    got_spi.append(cur)
                    cur = bits = 0
            prev = sclk

    slave = cocotb.start_soon(spi_slave())
    await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x02] + spi_bytes)
    for _ in range(40):
        await topup()
        if len(got_spi) == len(spi_bytes):
            break
        await ClockCycles(dut.clk, 200)
    assert got_spi == spi_bytes, f"phase 1: SPI slave got {got_spi}, expected {spi_bytes}"
    still_streaming("phase 1")
    slave.kill()
    await mw.pop_rx_burst(spi, 2, len(spi_bytes))                # MISO bytes, not checked here

    # ---- phase 2: E2 = SPI snooper (match 0x3C), E3 = fault injector glitching uio[2] ----
    await wcfg(mw.CFG_RUN_MERGE, 0x01)               # halt E2, E0 keeps going
    await topup()
    await wcfg(mw.CFG_OD_MASK, 0x04)
    await wcfg(mw.CFG_UIO_OUT_SEL0 + 2, 0x09)        # uio[2] = E3.outA (open drain)
    await wcfg(E2 + 0x00, 80, 0)
    await wcfg(E2 + 0x05, 0x3C)
    await wcfg(E2 + 0x06, 0x10)                      # inA = uio[0] MOSI, inB = uio[1] SCLK
    await wcfg(E2 + 0x0A, 0x01)                      # byte compare
    await wcfg(E3 + 0x00, 1, 0, 5, 0)
    await wcfg(E3 + 0x07, 0x2C)                      # E3 event inputs = E2's events
    await load_bank(mw.load_verified_rules("spi_snoop_trigger"), bank=2)
    await load_bank(mw.load_verified_rules("fault_injector"), bank=3)
    await wcfg(mw.CFG_RUN_MERGE, 0x0D)               # E0 + E2 + E3
    await topup()
    glitches = []
    watching = True

    async def glitch_watch():
        while watching:
            await RisingEdge(dut.clk)
            oe, out = int(dut.uio_oe.value), int(dut.uio_out.value)
            if oe & out & 0x04:
                errors.append("fault injector drove uio[2] high")
            glitches.append(1 if (oe & 0x04) and not (out & 0x04) else 0)

    gw = cocotb.start_soon(glitch_watch())

    async def drive_spi_byte(b):
        for k in range(7, -1, -1):
            m = (b >> k) & 1
            dut.uio_in.value = m
            await ClockCycles(dut.clk, 6)
            dut.uio_in.value = 0x02 | m
            await ClockCycles(dut.clk, 6)
            dut.uio_in.value = m
            await ClockCycles(dut.clk, 6)

    await drive_spi_byte(0xA5)
    await topup()
    no_match = sum(glitches)
    await drive_spi_byte(0x3C)
    await ClockCycles(dut.clk, 40)
    watching = False
    await gw
    assert no_match == 0, "phase 2: fault injected on a non-matching byte"
    g_idx = [i for i, v in enumerate(glitches) if v == 1]
    assert g_idx == list(range(g_idx[0], g_idx[0] + 6)) and glitches[-1] == 0, (
        f"phase 2: expected single 6-cycle glitch pulse, got indices {g_idx}"
    )
    still_streaming("phase 2")
    dut.uio_in.value = 0
    await topup()

    # ---- phase 3: merge banks 2+3 live, E2 = framed CRC-16 packet sender (2x24) ----
    await wcfg(mw.CFG_RUN_MERGE, 0x01)               # halt E2 and E3
    await wcfg(mw.CFG_OD_MASK, 0x00)
    await wcfg(mw.CFG_UIO_OUT_SEL0 + 2, 0x0F)
    await wcfg(mw.CFG_CRC_POLY_LO, 0x21, 0x10, 0x01)
    await wcfg(E2 + 0x00, 3, 0)
    await wcfg(E2 + 0x04, 0x27)                      # 3-byte payload
    await wcfg(E2 + 0x05, 0x7E)
    await wcfg(E2 + 0x0A, 0x00)
    await load_bank(mw.load_verified_rules("framed_crc16_tx"), bank=2)
    payload = [rng.randrange(256) for _ in range(3)]
    await mw.spi_xfer(spi, [mw.CMD_PUSH_TX, 0x02] + payload)
    got_frame = []

    async def sniff():
        cur = bits = 0
        prev = 0
        while True:
            await RisingEdge(dut.clk)
            uo = int(dut.uo_out.value)
            mosi, sclk, csn = (uo >> 3) & 1, (uo >> 4) & 1, (uo >> 5) & 1
            if csn == 0 and prev == 0 and sclk == 1:
                cur = ((cur << 1) | mosi) & 0xFF
                bits += 1
                if bits == 8:
                    got_frame.append(cur)
                    cur = bits = 0
            prev = sclk

    sn = cocotb.start_soon(sniff())
    await wcfg(mw.CFG_RUN_MERGE, 0x25)               # merge_23 + run E2, E0 untouched
    assert (await mw.read_status(spi, mw.STAT_RUN_WDOG)) & 0x0F == 0x05, "live merge of banks 2+3 was refused"
    crc = crc16_ccitt_false(payload)
    expected_frame = [0x7E] + payload + [crc >> 8, crc & 0xFF, 0x7E]
    for _ in range(40):
        await topup()
        if len(got_frame) >= len(expected_frame):
            break
        await ClockCycles(dut.clk, 200)
    sn.kill()
    assert got_frame == expected_frame, f"phase 3: frame {got_frame}, expected {expected_frame}"
    still_streaming("phase 3")
    dut._log.info(f"UART frames sent by the end of phase 3: {len(frames)} of {len(message)}")

    # ---- drain the UART message and check every frame ----
    for _ in range(800):
        await topup()
        if len(frames) >= len(message):
            break
        await ClockCycles(dut.clk, 4 * BIT)
    await ClockCycles(dut.clk, 2 * BIT)  # confirm no spurious 331st start bit after final stop bit
    mon.kill()
    assert not errors, errors[:3]
    assert frames == message, f"UART stream corrupted: {len(frames)} frames, first difference at " \
        f"{next((i for i, (a, b) in enumerate(zip(frames, message)) if a != b), None)}"
    gaps = [b - a - 10 * BIT for a, b in zip(starts, starts[1:])]
    dut._log.info(f"UART: {len(frames)} frames, longest idle gap between frames {max(gaps)} cycles")
    assert max(gaps) <= 2 * BIT, f"UART stream stalled for {max(gaps)} cycles during reconfiguration"
    assert await mw.read_status(spi, mw.STAT_STICKY_ERR) == 0
