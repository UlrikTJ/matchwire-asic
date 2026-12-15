# SPDX-FileCopyrightText: © 2026 Ulrik
# SPDX-License-Identifier: Apache-2.0
"""
MatchWire v1.3 Tiny Tapeout RP2040 / RP2350 MicroPython Bring-Up Script.

Compatible with both MicroPython (Tiny Tapeout DemoBoard REPL) and standard
CPython unit tests.

Host SPI pinout on tt_um_matchwire:
  ui_in[0]  -> sclk (Mode 0: idle low, sampled rising, shifted falling)
  ui_in[1]  -> cs_n (active low)
  ui_in[2]  -> mosi
  uo_out[0] -> miso
  uo_out[1] -> host_irq
"""

try:
    from host.matchwire_sdk import (
        MatchWireHost,
        WHOAMI_MAGIC,
        i2c_master_bidir_1x48_rules,
        uart_tx_rules,
    )
except ImportError:
    from matchwire_sdk import (
        MatchWireHost,
        WHOAMI_MAGIC,
        i2c_master_bidir_1x48_rules,
        uart_tx_rules,
    )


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
        for byte in tx_bytes:
            val = byte & 0xFF
            rx = 0
            for bit in range(7, -1, -1):
                mosi = (val >> bit) & 1
                self._write_spi(0, 0, mosi)
                self._write_spi(1, 0, mosi)
                rx = (rx << 1) | self.read_miso()
                self._write_spi(0, 0, mosi)
            rx_bytes.append(rx)
        self._write_spi(0, 1, 0)
        return rx_bytes


class MachineSpiTransport:
    """Hardware MicroPython machine.SPI transport wrapper for external wiring."""

    def __init__(self, spi, cs_pin):
        self._spi = spi
        self._cs = cs_pin
        self._cs.value(1)

    def __call__(self, tx_bytes):
        tx = bytearray(b & 0xFF for b in tx_bytes)
        rx = bytearray(len(tx))
        self._cs.value(0)
        try:
            self._spi.write_readinto(tx, rx)
        finally:
            self._cs.value(1)
        return list(rx)


def bringup_check(tt, project_name="tt_um_matchwire", clock_hz=10_000_000, settle_fn=None):
    """Enable design on TT demo board, reset, verify WHOAMI (0xA5), flags, and timestamp."""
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
    host.set_run_merge(run_mask=0)
    if bundle is not None:
        host.load_verified_protocol(0, bundle, "uart_tx")
    else:
        host.load_program(0, uart_tx_rules(), rules_per_bank=12)

    t0 = max(1, int(round(clock_hz / baud)) - 1)
    host.configure_engine(0, t0=t0, n_cfg=7)
    host.route_uo_out(0, 0)  # uo_out[2] <- E0.outA
    host.set_run_merge(run_mask=0x01)

    idx = 0
    polls = 0
    while idx < len(message):
        _, tx_ready = host.read_fifo_flags()
        # tx_ready only guarantees >= 1 free slot (SyncFifo: ready = count != depth),
        # so push exactly one byte per ready check to never overflow the 4-deep FIFO.
        if tx_ready & 0x01:
            host.push_tx(0, [message[idx]])
            idx += 1
        else:
            polls += 1
            if polls >= max_polls:
                raise RuntimeError("Timed out waiting for Engine 0 TX FIFO space")


def demo_photonic_coincidence(host, bundle, in_a_sel=8, in_b_sel=9):
    """Configure Engine 0 as a single-cycle coincidence trigger on ui_in[3] & ui_in[4] -> uo_out[2]."""
    host.set_run_merge(run_mask=0)
    host.load_verified_protocol(0, bundle, "photonic_coincidence")
    host.configure_engine(0, t0=1, in_a_sel=in_a_sel, in_b_sel=in_b_sel)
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
    """Load 33-rule 1x48 I2C Master onto uio[0]=SDA, uio[1]=SCL and execute Write->RStart->Read."""
    host.set_run_merge(run_mask=0)
    if bundle is not None:
        host.load_verified_protocol(0, bundle, "i2c_master_bidir_1x48")
    else:
        host.load_program(0, i2c_master_bidir_1x48_rules(), rules_per_bank=12)

    quarter_period = max(2, int(round(clock_hz / (4.0 * i2c_hz))) - 1)
    host.set_open_drain_mask(0x03)  # uio[0]=SDA, uio[1]=SCL open-drain enforced at pad edge
    host.route_uio_out(0, 0)        # uio[0] <- E0.outA (SDA)
    host.route_uio_out(1, 1)        # uio[1] <- E0.outB (SCL)
    host.configure_engine(
        0,
        t0=quarter_period,
        t1=quarter_period,
        n_cfg=7,
        aux_cfg=read_len & 0x0F,
        const_cfg=((dev_addr_7bit & 0x7F) << 1) | 0x01,
        in_a_sel=0,  # uio_in[0]
        in_b_sel=1,  # uio_in[1]
        msb_first=True,
    )
    host.set_match_mode(0, phase_key_mode=True)
    host.set_run_merge(run_mask=0x01, merge_01=True, merge_23=True, merge_all=True)  # 0x71 -> 1x48
    host.push_tx(0, [(dev_addr_7bit & 0x7F) << 1, reg_addr & 0xFF])

    rx_bytes = []
    polls = 0
    while len(rx_bytes) < read_len:
        rx_valid, _ = host.read_fifo_flags()
        if rx_valid & 0x01:
            rx_bytes.append(host.pop_rx(0))
        else:
            polls += 1
            if polls >= max_polls:
                raise RuntimeError("Timed out waiting for I2C RX data from Engine 0")
    return rx_bytes
