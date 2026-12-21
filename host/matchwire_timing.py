#!/usr/bin/env python3
"""Pick timer reloads (T0/T1) for a target bus speed and check them against datasheet limits.

The formulas describe the programs in host/verified_bitstreams.json. Each one is measured cycle
by cycle in simulation, by the test named next to it, so they aren't guesses:

    uart_tx / uart_rx      bit = T0+1 cycles                     test_fuzz.fuzz_uart_tx / fuzz_uart_rx
    spi_master_mode0..3    SCLK half period = T0+1 cycles        test_fuzz.fuzz_spi_master
    i2c_master_bidir_1x48  SCL low  = 2(T0+1) cycles              test_fuzz.fuzz_i2c_master
                           SCL high = (T0+1)+(T1+1) cycles,
                                      at least T0+3 after a device stretches the clock
    ws2812b_tx             high = T0+1 (bit 1) or T1+1 (bit 0), period T0+T1+2   test_fuzz.fuzz_ws2812b_tx

Usage:
    python3 -m host.matchwire_timing uart --baud 115200
    python3 -m host.matchwire_timing i2c --mode fast
    python3 -m host.matchwire_timing spi --sclk 6e6
    python3 -m host.matchwire_timing ws2812b
Add --clock 60e6 for the demo board's 60 MHz clock (default 50 MHz).
"""
import argparse
import math
import sys

SYNC_CYCLES = 3      # two-flop synchronizer plus edge detect, pin to engine

# UM10204 rev. 7, table 10: (max f_SCL, min tLOW, min tHIGH), seconds
I2C_MODES = {
    "standard": (100e3, 4.7e-6, 4.0e-6),
    "fast": (400e3, 1.3e-6, 0.6e-6),
    "fast-plus": (1e6, 0.5e-6, 0.26e-6),
}
# UM10204 rev. 7, table 10: START hold, repeated-START setup, STOP setup, bus free between STOP and START
I2C_LIMITS = {
    "standard": {"hd_sta": 4.0e-6, "su_sta": 4.7e-6, "su_sto": 4.0e-6, "buf": 4.7e-6},
    "fast": {"hd_sta": 0.6e-6, "su_sta": 0.6e-6, "su_sto": 0.6e-6, "buf": 1.3e-6},
    "fast-plus": {"hd_sta": 0.26e-6, "su_sta": 0.26e-6, "su_sto": 0.26e-6, "buf": 0.5e-6},
}

# WS2812B datasheet: T0H 0.40 us, T1H 0.80 us, each +/-150 ns; period 1.25 us +/-600 ns
WS2812B = {"t0h": 0.40e-6, "t1h": 0.80e-6, "tol": 150e-9, "period": 1.25e-6, "period_tol": 600e-9}


def uart(clock_hz, baud, max_error_ppm=20_000):
    """T0/T1 for uart_tx and uart_rx at `baud`. Also returns how much baud-rate error the
    receiver tolerates: the stop-bit sample must land inside the stop bit, allowing 2-4 cycles of
    synchronizer delay and a cycle of margin (the same window fuzz_uart_rx draws from)."""
    bit = round(clock_hz / baud)
    if bit < 4:
        raise ValueError(f"{baud} baud needs a bit of {clock_hz / baud:.2f} cycles; the minimum is 4")
    actual = clock_hz / bit
    err_ppm = (actual - baud) / baud * 1e6
    if abs(err_ppm) > max_error_ppm:
        raise ValueError(f"{baud} baud: nearest is {actual:.1f} ({err_ppm:+.0f} ppm), over {max_error_ppm} ppm")
    t1 = bit // 2 - 1
    h = t1 + 1
    rx_tol = min((2 + h - 1) / (9.5 * bit), (bit - 4 - h - 1) / (10 * bit))
    return {"T0": bit - 1, "T1": t1, "bit_cycles": bit, "actual_baud": actual, "error_ppm": err_ppm,
            "rx_drift_tolerance": max(0.0, rx_tol)}


def spi_master(clock_hz, max_sclk_hz, full_duplex=True):
    """Smallest T0 whose SCLK (clock / (2(T0+1))) doesn't exceed `max_sclk_hz`. Reading MISO needs
    a half period of at least 4 cycles (T0 >= 3) to get through the synchronizer."""
    t0 = max(0, math.ceil(clock_hz / (2 * max_sclk_hz)) - 1)
    if full_duplex:
        t0 = max(t0, 3)
    return {"T0": t0, "half_period_cycles": t0 + 1, "sclk_hz": clock_hz / (2 * (t0 + 1)),
            "miso_ok": t0 >= 3}


def i2c_master(clock_hz, mode="fast", stretching=True):
    """T0/T1 for i2c_master_bidir_1x48: the fastest SCL that meets the UM10204 limits for `mode`
    (minimum tLOW and tHIGH, maximum f_SCL), with T1 >= 4 so SCL reads back through the
    synchronizer. With `stretching` (the default) tHIGH must also hold after a device stretches
    the clock, when the master holds SCL high for only T0+3 cycles. In standard mode that costs
    speed: 4.0 us after a stretch needs T0 >= 197 at 50 MHz, about 83.5 kHz. Pass
    stretching=False only if no device on the bus ever stretches SCL.

    START hold, repeated-START setup, STOP setup and the bus free time after STOP are each
    2(T0+1) cycles, the same as tLOW, and the setup times count from when SCL reads high. In every
    mode UM10204's minimum tLOW is at least as long as those four minimums, so they follow from the
    tLOW check; they're returned (and checked) anyway."""
    f_max, tlow_min, thigh_min = I2C_MODES[mode]
    cyc = 1.0 / clock_hz
    best = None
    for t0 in range(0, 4096):
        if 2 * (t0 + 1) * cyc < tlow_min or (stretching and (t0 + 3) * cyc < thigh_min):
            continue
        for t1 in range(4, 4096):
            period = 3 * (t0 + 1) + (t1 + 1)
            if (t0 + t1 + 2) * cyc >= thigh_min and clock_hz / period <= f_max:
                if best is None or period < best[2]:
                    best = (t0, t1, period)
                break
        if best is not None and 3 * (t0 + 1) + 5 > best[2]:
            break
    t0, t1, period = best
    two_periods = 2 * (t0 + 1) * cyc
    for name, minimum in I2C_LIMITS[mode].items():
        assert two_periods >= minimum, f"{name}: {two_periods * 1e9:.0f} ns < {minimum * 1e9:.0f} ns"
    return {"T0": t0, "T1": t1, "scl_hz": clock_hz / period,
            "hd_sta_s": two_periods, "su_sta_s": two_periods, "su_sto_s": two_periods, "buf_s": two_periods,
            "tlow_s": 2 * (t0 + 1) * cyc, "thigh_s": (t0 + t1 + 2) * cyc,
            "thigh_stretched_s": (t0 + 3) * cyc, "limits": dict(zip(("f_max", "tlow_min", "thigh_min"), I2C_MODES[mode]))}


def ws2812b(clock_hz):
    """T0 (the 1-bit high time) and T1 (the 0-bit high time) for ws2812b_tx, checked against the
    WS2812B datasheet tolerances."""
    t0 = round(WS2812B["t1h"] * clock_hz) - 1
    t1 = round(WS2812B["t0h"] * clock_hz) - 1
    cyc = 1.0 / clock_hz
    res = {"T0": t0, "T1": t1, "t1h_s": (t0 + 1) * cyc, "t0h_s": (t1 + 1) * cyc, "period_s": (t0 + t1 + 2) * cyc}
    res["ok"] = (abs(res["t1h_s"] - WS2812B["t1h"]) <= WS2812B["tol"]
                 and abs(res["t0h_s"] - WS2812B["t0h"]) <= WS2812B["tol"]
                 and abs(res["period_s"] - WS2812B["period"]) <= WS2812B["period_tol"])
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("protocol", choices=["uart", "spi", "i2c", "ws2812b"])
    ap.add_argument("--clock", type=float, default=50e6)
    ap.add_argument("--baud", type=float, default=115200)
    ap.add_argument("--sclk", type=float, default=5e6)
    ap.add_argument("--mode", default="fast", choices=list(I2C_MODES))
    ap.add_argument("--no-stretch", action="store_true", help="I2C: assume no device stretches SCL")
    a = ap.parse_args(argv)
    if a.protocol == "uart":
        r = uart(a.clock, a.baud)
        print(f"T0={r['T0']} T1={r['T1']}: {r['actual_baud']:.1f} baud ({r['error_ppm']:+.0f} ppm); "
              f"the receiver tolerates about +/-{100 * r['rx_drift_tolerance']:.1f}% baud error")
    elif a.protocol == "spi":
        r = spi_master(a.clock, a.sclk)
        print(f"T0={r['T0']}: SCLK {r['sclk_hz'] / 1e6:.3f} MHz")
    elif a.protocol == "i2c":
        r = i2c_master(a.clock, a.mode, stretching=not a.no_stretch)
        print(f"T0={r['T0']} T1={r['T1']}: SCL {r['scl_hz'] / 1e3:.1f} kHz, tLOW {r['tlow_s'] * 1e6:.2f} us, "
              f"tHIGH {r['thigh_s'] * 1e6:.2f} us ({r['thigh_stretched_s'] * 1e6:.2f} us after a stretch)")
    else:
        r = ws2812b(a.clock)
        print(f"T0={r['T0']} T1={r['T1']}: T1H {r['t1h_s'] * 1e6:.2f} us, T0H {r['t0h_s'] * 1e6:.2f} us, "
              f"period {r['period_s'] * 1e6:.2f} us, {'within' if r['ok'] else 'OUTSIDE'} the datasheet")
    return 0


if __name__ == "__main__":
    sys.exit(main())
