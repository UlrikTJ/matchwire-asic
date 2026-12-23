# SPDX-FileCopyrightText: © 2026 Ulrik
# SPDX-License-Identifier: Apache-2.0
"""
MatchWire v1.4 Tiny Tapeout RP2040 / RP2350 MicroPython Bring-Up Script.

Compatible with both MicroPython (Tiny Tapeout DemoBoard REPL) and standard
CPython unit tests.

Host SPI pinout on tt_um_matchwire:
  ui_in[0]  -> sclk (Mode 0: idle low, sampled rising, shifted falling)
  ui_in[1]  -> cs_n (active low)
  ui_in[2]  -> mosi
  uo_out[0] -> miso
  uo_out[1] -> host_irq
"""

import math

try:
    from host.matchwire_sdk import (
        CfgAddr,
        MatchWireHost,
        StatusIdx,
        VERSION_V14,
        WHOAMI_MAGIC,
        i2c_master_bidir_1x48_rules,
        uart_tx_rules,
    )
except ImportError:  # flat layout on the demo board: matchwire_sdk.py next to this file
    from matchwire_sdk import (
        CfgAddr,
        MatchWireHost,
        StatusIdx,
        VERSION_V14,
        WHOAMI_MAGIC,
        i2c_master_bidir_1x48_rules,
        uart_tx_rules,
    )

try:
    from host.matchwire_timing import i2c_master as _i2c_master_timing
except ImportError:
    try:
        from matchwire_timing import i2c_master as _i2c_master_timing
    except ImportError:
        _i2c_master_timing = None


def _release_uio_outputs(host, pins=range(8)):
    """Route uio[pins] to Hi-Z (14) before changing OD_MASK so open-drain lines never glitch HIGH."""
    for p in pins:
        host.route_uio_out(p, 14)


def _pick_i2c_timers(clock_hz, i2c_hz, stretching=True):
    """Pick UM10204-compliant (t0, t1) for i2c_master_bidir_1x48.

    Uses host.matchwire_timing.i2c_master() when available, and falls back to the same
    tLOW/tHIGH/fSCL inequalities on a flat MicroPython layout where matchwire_timing.py
    may not be copied over.
    """
    if i2c_hz <= 100_000:
        mode = "standard"
        tlow_min, thigh_min = 4.7e-6, 4.0e-6
    elif i2c_hz <= 400_000:
        mode = "fast"
        tlow_min, thigh_min = 1.3e-6, 0.6e-6
    else:
        mode = "fast-plus"
        tlow_min, thigh_min = 0.5e-6, 0.26e-6

    if _i2c_master_timing is not None:
        r = _i2c_master_timing(clock_hz, mode=mode, stretching=stretching, max_scl_hz=i2c_hz)
        t0, t1 = r["T0"], r["T1"]
        if t0 < 3:
            t0 = 3
        return t0, t1

    cyc = 1.0 / float(clock_hz)
    t0 = max(3, int(math.ceil(tlow_min / (2.0 * cyc))) - 1)
    if stretching:
        t0 = max(t0, int(math.ceil(thigh_min / cyc)) - 3)
    t1 = max(4, int(math.ceil(thigh_min / cyc)) - t0 - 2)
    min_period = int(math.ceil(float(clock_hz) / float(i2c_hz)))
    if 3 * (t0 + 1) + (t1 + 1) < min_period:
        t1 = min_period - 3 * (t0 + 1) - 1
    if not (0 <= t0 <= 0xFFFF and 0 <= t1 <= 0xFFFF):
        raise ValueError(f"I2C timers out of 16-bit range: T0={t0}, T1={t1}")
    return t0, t1


class DemoBoardSpiTransport:
    """Bit-banged SPI Mode 0 transport over ttboard.demoboard.DemoBoard pins."""

    def __init__(self, tt, settle_fn=None):
        self.tt = tt
        self._settle_fn = settle_fn
        # Idle: sclk=0, cs_n=1, mosi=0; preserve upper protocol inputs ui_in[7:3]
        self._write_spi(0, 1, 0)

    def _write_spi(self, sclk, cs_n, mosi):
        upper = int(self.tt.ui_in.value) & 0xF8
        self.tt.ui_in.value = upper | (sclk & 1) | ((cs_n & 1) << 1) | ((mosi & 1) << 2)
        if self._settle_fn is not None:
            self._settle_fn()

    def read_miso(self):
        return int(self.tt.uo_out.value) & 0x01

    def read_irq(self):
        return (int(self.tt.uo_out.value) >> 1) & 0x01

    def __call__(self, tx_bytes):
        rx_bytes = []
        self._write_spi(0, 0, 0)
        try:
            for byte in tx_bytes:
                val = byte & 0xFF
                rx = 0
                for bit in range(7, -1, -1):
                    mosi = (val >> bit) & 1
                    self._write_spi(0, 0, mosi)
                    # Sample before raising SCLK: the chip loads the next POP_RX byte on the rising
                    # edge that ends a byte, so reading after the edge would see that byte's MSB.
                    rx = (rx << 1) | self.read_miso()
                    self._write_spi(1, 0, mosi)
                    self._write_spi(0, 0, mosi)
                rx_bytes.append(rx)
        finally:
            self._write_spi(0, 1, 0)
        return rx_bytes


class MachineSpiTransport:
    """Hardware MicroPython machine.SPI transport wrapper for external wiring."""

    def __init__(self, spi, cs_pin):
        self._spi = spi
        self._cs = cs_pin
        self._cs.value(1)

    def __call__(self, tx_bytes):
        tx = bytearray([b & 0xFF for b in tx_bytes])
        rx = bytearray(len(tx))
        self._cs.value(0)
        try:
            self._spi.write_readinto(tx, rx)
        finally:
            self._cs.value(1)
        return list(rx)


def bringup_check(
    tt, project_name="tt_um_matchwire", clock_hz=10_000_000, settle_fn=None, expected_version=VERSION_V14
):
    """Enable design on TT demo board, reset, verify WHOAMI (0xA5), VERSION (0x14), flags, and timestamp."""
    if hasattr(tt, "shuttle") and hasattr(tt.shuttle, project_name):
        getattr(tt.shuttle, project_name).enable()

    if clock_hz and hasattr(tt, "clock_project_PWM"):
        tt.clock_project_PWM(clock_hz)

    if hasattr(tt, "reset_project"):
        tt.reset_project(True)
        if settle_fn is not None:
            settle_fn()
        tt.reset_project(False)
        if settle_fn is not None:
            settle_fn()

    transport = DemoBoardSpiTransport(tt, settle_fn=settle_fn)
    host = MatchWireHost(transport)

    who = host.whoami()
    if who != WHOAMI_MAGIC:
        raise RuntimeError(f"MatchWire WHOAMI mismatch: got 0x{who:02x}, expected 0x{WHOAMI_MAGIC:02x}")

    if expected_version is not None:
        ver = host.version()
        if ver != expected_version:
            raise RuntimeError(
                f"MatchWire VERSION mismatch: got 0x{ver:02x}, expected 0x{expected_version:02x}"
            )

    sticky = host.read_sticky_err()
    if sticky != 0:
        raise RuntimeError(f"Non-zero STICKY_ERR after reset: 0x{sticky:02x}")

    run_wdog = host.read_run_wdog()
    if run_wdog != 0:
        raise RuntimeError(f"Expected RUN_WDOG == 0 after reset, got 0x{run_wdog:02x}")

    t0 = host.read_timestamp()
    t1 = host.read_timestamp()
    if clock_hz and t1 == t0:
        raise RuntimeError(f"Global timestamp counter stalled at {t0}")

    return host, transport


def demo_uart_tx(host, message=b"MatchWire!\r\n", baud=115200, clock_hz=10_000_000, bundle=None, max_polls=1000):
    """Load 8N1 UART TX onto Engine 0 -> uo_out[2] and stream message."""
    t0 = max(1, int(round(clock_hz / baud)) - 1)
    if t0 > 0xFFFF:
        raise ValueError(f"UART timer reload T0={t0} exceeds 16-bit limit (65535)")
    host.set_run_merge(run_mask=0)
    host.flush_fifo(tx_mask=0x01, rx_mask=0x01)
    host.set_match_mode(0)
    if bundle is not None:
        host.load_verified_protocol(0, bundle, "uart_tx")
    else:
        host.load_program(0, uart_tx_rules(), rules_per_bank=12)

    host.configure_engine(0, t0=t0, n_cfg=7)
    host.route_uo_out(0, 0)  # uo_out[2] <- E0.outA
    host.set_run_merge(run_mask=0x01)

    idx = 0
    polls = 0
    while idx < len(message):
        _, tx_ready = host.read_fifo_flags()
        # tx_ready only guarantees >= 1 free slot (SyncFifo: ready = count != depth),
        # so push exactly one byte per ready check to never overflow the 8-deep E0 TX FIFO.
        if tx_ready & 0x01:
            host.push_tx(0, [message[idx]])
            idx += 1
        else:
            polls += 1
            if polls >= max_polls:
                raise RuntimeError("Timed out waiting for Engine 0 TX FIFO space")


def demo_photonic_coincidence(
    host, bundle, in_a_sel=8, in_b_sel=9, window_cycles=10, strobe_cycles=6
):
    """Configure Engine 0 as a coincidence trigger on ui_in[3] & ui_in[4] -> uo_out[2].

    window_cycles and strobe_cycles are T0/T1 timer reload values (hardware waits value + 1 cycles).
    """
    host.set_run_merge(run_mask=0)
    host.set_match_mode(0)
    host.load_verified_protocol(0, bundle, "photonic_coincidence")
    host.configure_engine(0, t0=window_cycles, t1=strobe_cycles, in_a_sel=in_a_sel, in_b_sel=in_b_sel)
    host.route_uo_out(0, 0)  # uo_out[2] <- E0.outA
    host.set_run_merge(run_mask=0x01)


def demo_i2c_bidir_read(
    host,
    dev_addr_7bit,
    reg_addr,
    read_len=1,
    clock_hz=10_000_000,
    i2c_hz=100_000,
    bundle=None,
    max_polls=5000,
):
    """Load the 44-rule 1x48 I2C Master onto uio[0]=SDA, uio[1]=SCL and execute Write->RStart->Read."""
    if not (1 <= read_len <= 15):
        raise ValueError("read_len must be 1..15 (4-bit aux_cfg)")
    host.set_run_merge(run_mask=0)
    host.flush_fifo(tx_mask=0x01, rx_mask=0x01)
    if bundle is not None:
        host.load_verified_protocol(0, bundle, "i2c_master_bidir_1x48")
    else:
        host.load_program(0, i2c_master_bidir_1x48_rules(), rules_per_bank=12)

    t0, t1 = _pick_i2c_timers(clock_hz, i2c_hz)
    host.set_open_drain_mask(0x03)  # uio[0]=SDA, uio[1]=SCL open-drain enforced at pad edge
    host.route_uio_out(0, 0)        # uio[0] <- E0.outA (SDA)
    host.route_uio_out(1, 1)        # uio[1] <- E0.outB (SCL)
    host.configure_engine(
        0,
        t0=t0,
        t1=t1,
        n_cfg=7,
        aux_cfg=read_len & 0x0F,
        const_cfg=((dev_addr_7bit & 0x7F) << 1) | 0x01,
        in_a_sel=0,  # uio_in[0]
        in_b_sel=1,  # uio_in[1]
        msb_first=True,
    )
    host.set_match_mode(0, phase_key_mode=True)
    host.clear_irq(0x01)
    # Queue the whole write while halted: a bit-banged host is far slower than one I2C byte, and
    # the engine decides "write more or repeated START" at the address ACK.
    host.push_tx(0, [(dev_addr_7bit & 0x7F) << 1, reg_addr & 0xFF])
    host.set_run_merge(run_mask=0x01, merge_01=True, merge_23=True, merge_all=True)  # 0x71 -> 1x48

    rx_bytes = []
    polls = 0
    while len(rx_bytes) < read_len:
        rx_valid, _ = host.read_fifo_flags()
        if rx_valid & 0x01:
            rx_bytes.append(host.pop_rx(0))
        else:
            if (host.read_irq_sticky() & 0x01) and host.read_status(StatusIdx.ENG0_STATE) == 0:
                raise RuntimeError("I2C NACK from target during read transaction")
            polls += 1
            if polls >= max_polls:
                raise RuntimeError("Timed out waiting for I2C RX data from Engine 0")
    return rx_bytes


def demo_i2c_target_slave(host, bundle, dev_addr_7bit=0x42, t0_wait=5, sda_pin=0, scl_pin=1):
    """Configure Engine 0+1 (2x24) as a live I2C Target/Slave with hardware 7-bit address filtering."""
    host.set_run_merge(run_mask=0)
    host.flush_fifo(tx_mask=0x01, rx_mask=0x01)
    _release_uio_outputs(host, [p for p in range(8) if p not in (sda_pin, scl_pin)])
    host.load_verified_protocol(0, bundle, "i2c_target_slave")
    host.set_open_drain_mask((1 << sda_pin) | (1 << scl_pin))
    host.route_uio_out(sda_pin, 0)  # E0.outA
    host.route_uio_out(scl_pin, 1)  # E0.outB
    host.configure_engine(
        0,
        t0=t0_wait,
        n_cfg=7,
        const_cfg=(dev_addr_7bit & 0x7F) << 1,
        in_a_sel=sda_pin,
        in_b_sel=scl_pin,
        msb_first=True,
    )
    host.set_match_mode(0, sr_eq_mode=True, sr_eq_7bit=True)
    host.set_run_merge(run_mask=0x01, merge_01=True)


def demo_spi_snoop_fault(
    host,
    bundle,
    target_opcode=0xA5,
    trigger_cycles=3,
    glitch_cycles=5,
    snoop_timeout=80,
    mosi_pin=0,
    sclk_pin=1,
    glitch_pin=2,
    trigger_uo_pin=None,
):
    """Arm E0 as an SPI opcode snooper firing ev_bus[0] into E1 open-drain glitch injector.

    trigger_cycles, glitch_cycles, and snoop_timeout are T0/T1 reload values (hardware waits value + 1 cycles).
    """
    host.set_run_merge(run_mask=0)
    host.flush_fifo(tx_mask=0x03, rx_mask=0x03)
    _release_uio_outputs(host, [p for p in range(8) if p != glitch_pin])
    host.load_verified_protocol(0, bundle, "spi_snoop_trigger")
    host.load_verified_protocol(1, bundle, "fault_injector")
    host.set_open_drain_mask(1 << glitch_pin)
    host.route_uio_out(glitch_pin, 3)  # uio[glitch_pin] <- E1.outA
    if trigger_uo_pin is not None:
        host.route_uo_out(trigger_uo_pin, 4)  # uo_out[2+trigger_uo_pin] <- E1.outB
    host.configure_engine(
        0,
        t0=snoop_timeout,
        n_cfg=7,
        const_cfg=target_opcode & 0xFF,
        in_a_sel=mosi_pin,
        in_b_sel=sclk_pin,
        msb_first=True,
    )
    host.set_match_mode(0, sr_eq_mode=True)
    host.set_ev_pin_sel(1, 13, 13)  # E1 ev_in[1:0] <- evBus
    host.configure_engine(1, t0=trigger_cycles, t1=glitch_cycles, ev_in0=0, ev_in1=1)
    host.set_run_merge(run_mask=0x03)


def setup_eth_frame_tx(host, bundle, clock_hz=50_000_000, wdog_limit=0xFFFF):
    """Start the 10BASE-T frame transmitter: E0 (banks 0+1) sends, E2 keeps time, TD+/TD- are uo_out[2]/[3].

    It sends link pulses while idle. Send a frame with host.push_tx(0, frame), where frame starts at the
    destination MAC address: the chip adds the preamble, pads to 60 bytes and appends the FCS. Wait for the
    IRQ before pushing the next one.

    The whole frame has to go in one SPI burst at about the speed of the wire, 40 project clocks per byte at
    50 MHz (see "Sending Ethernet frames" in docs/ARCHITECTURE.md). Bit-banged DemoBoardSpiTransport is far
    too slow for that. If the host falls behind, the line goes silent and the watchdog fault of E0 is set:
    call this again to recover.
    """
    if clock_hz not in (50_000_000, 60_000_000):
        raise ValueError("10BASE-T frames need a 50 or 60 MHz project clock")
    bit = clock_hz // 10_000_000
    byte = 8 * bit
    host.set_run_merge(run_mask=0)
    host.flush_fifo(tx_mask=0x01, rx_mask=0x01)
    host.clear_sticky()
    host.clear_irq(0x01)
    meta = host.load_verified_protocol(0, bundle, "eth_10baset_frame_tx")
    host.apply_verified_setup(0, meta, t0=bit // 2 - 1, t1=bit - bit // 2 - 1, ev_in0=4, ev_in1=5, wdog_limit=wdog_limit)
    host.set_ev_pin_sel(0, 13, 13)
    meta = host.load_verified_protocol(2, bundle, "eth_10baset_frame_clock")
    host.apply_verified_setup(2, meta, t0=68 * byte - 5, t1=byte - 1, ev_in0=0)
    host.set_ev_pin_sel(2, 13, 13)
    host.route_uo_out(0, 0)  # uo_out[2] <- E0.outA (TD+)
    host.route_uo_out(1, 1)  # uo_out[3] <- E0.outB (TD-)
    host.set_run_merge(run_mask=0x05, merge_01=True)


def demo_eth_fcs32_tx(host, bundle, payload=b"Hi", pid=0xD5, clock_hz=50_000_000):
    """Stream an IEEE 802.3 10BASE-T frame with E0 hardware CRC-32 FCS (uses E0 8-deep TX FIFO)."""
    if len(payload) > 8:
        raise ValueError("Burst payload exceeds E0 8-byte TX FIFO depth")
    if clock_hz not in (50_000_000, 60_000_000):
        raise ValueError("10BASE-T frames need a 50 or 60 MHz project clock")
    bit = clock_hz // 10_000_000
    host.set_run_merge(run_mask=0)
    host.flush_fifo(tx_mask=0x01, rx_mask=0x01)
    _release_uio_outputs(host)
    host.set_match_mode(0)
    host.load_verified_protocol(0, bundle, "eth_10baset_fcs32_tx")
    host.route_uo_out(0, 0)  # uo_out[2] <- E0.outA (TD+)
    host.route_uo_out(1, 1)  # uo_out[3] <- E0.outB (TD-)
    # Write only CRC_CTRL so the shared 16-bit CRC polynomial (E1..E3) is not overwritten
    host.write_cfg(CfgAddr.CRC_CTRL, 0x0B)
    host.configure_engine(0, t0=bit // 2 - 1, t1=bit - bit // 2 - 1, n_cfg=7, aux_cfg=3, const_cfg=pid & 0xFF, msb_first=False)
    host.push_tx(0, list(payload))
    host.set_run_merge(run_mask=0x01, merge_01=True)
