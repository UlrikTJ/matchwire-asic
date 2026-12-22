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
import math
import sys

# UM10204 rev. 7, table 10: (max f_SCL Hz, min tLOW ns, min tHIGH ns)
I2C_MODES = {
    "standard": (100e3, 4.7e-6, 4.0e-6),
    "fast": (400e3, 1.3e-6, 0.6e-6),
    "fast-plus": (1e6, 0.5e-6, 0.26e-6),
}
_I2C_MODES_NS = {
    "standard": (100_000, 4700, 4000),
    "fast": (400_000, 1300, 600),
    "fast-plus": (1_000_000, 500, 260),
}
# UM10204 rev. 7, table 10: START hold, repeated-START setup, STOP setup, bus free between STOP and START
I2C_LIMITS = {
    "standard": {"hd_sta": 4.0e-6, "su_sta": 4.7e-6, "su_sto": 4.0e-6, "buf": 4.7e-6},
    "fast": {"hd_sta": 0.6e-6, "su_sta": 0.6e-6, "su_sto": 0.6e-6, "buf": 1.3e-6},
    "fast-plus": {"hd_sta": 0.26e-6, "su_sta": 0.26e-6, "su_sto": 0.26e-6, "buf": 0.5e-6},
}
_I2C_LIMITS_NS = {
    "standard": {"hd_sta": 4000, "su_sta": 4700, "su_sto": 4000, "buf": 4700},
    "fast": {"hd_sta": 600, "su_sta": 600, "su_sto": 600, "buf": 1300},
    "fast-plus": {"hd_sta": 260, "su_sta": 260, "su_sto": 260, "buf": 500},
}

# WS2812B datasheet: T0H 0.40 us, T1H 0.80 us, T0L 0.85 us, T1L 0.45 us, each +/-150 ns; period 1.25 us +/-600 ns
WS2812B = {
    "t0h": 0.40e-6,
    "t1h": 0.80e-6,
    "t0l": 0.85e-6,
    "t1l": 0.45e-6,
    "tol": 150e-9,
    "period": 1.25e-6,
    "period_tol": 600e-9,
}


def _check_positive(name, value):
    if value <= 0:
        raise ValueError(f"{name} must be > 0, got {value}")


def _ceil_div(num, den):
    return (num + den - 1) // den


def _check_u16(name, value):
    if not (0 <= value <= 0xFFFF):
        raise ValueError(f"{name}={value} does not fit in a 16-bit timer reload (0..65535)")


def uart(clock_hz, baud, max_error_ppm=20_000):
    """T0/T1 for uart_tx and uart_rx at `baud`. Also returns how much baud-rate error the
    receiver tolerates: the stop-bit sample must land inside the stop bit, allowing 2-4 cycles of
    synchronizer delay and a cycle of margin (the same window fuzz_uart_rx draws from)."""
    _check_positive("clock_hz", clock_hz)
    _check_positive("baud", baud)
    bit = round(clock_hz / baud)
    if bit < 4:
        raise ValueError(f"{baud} baud needs a bit of {clock_hz / baud:.2f} cycles; the minimum is 4")
    t0 = bit - 1
    t1 = bit // 2 - 1
    _check_u16("T0", t0)
    _check_u16("T1", t1)
    actual = clock_hz / bit
    err_ppm = (actual - baud) / baud * 1e6
    if abs(err_ppm) > max_error_ppm:
        raise ValueError(f"{baud} baud: nearest is {actual:.1f} ({err_ppm:+.0f} ppm), over {max_error_ppm} ppm")
    h = t1 + 1
    rx_tol = min((2 + h - 1) / (9.5 * bit), (bit - 4 - h - 1) / (10 * bit))
    return {"T0": t0, "T1": t1, "bit_cycles": bit, "actual_baud": actual, "error_ppm": err_ppm,
            "rx_drift_tolerance": max(0.0, rx_tol)}


def spi_master(clock_hz, max_sclk_hz, full_duplex=True):
    """Smallest T0 whose SCLK (clock / (2(T0+1))) doesn't exceed `max_sclk_hz`. Reading MISO needs
    a half period of at least 4 cycles (T0 >= 3) to get through the synchronizer."""
    _check_positive("clock_hz", clock_hz)
    _check_positive("max_sclk_hz", max_sclk_hz)
    t0 = max(0, math.ceil(clock_hz / (2 * max_sclk_hz)) - 1)
    if full_duplex:
        t0 = max(t0, 3)
    _check_u16("T0", t0)
    return {"T0": t0, "half_period_cycles": t0 + 1, "sclk_hz": clock_hz / (2 * (t0 + 1)),
            "miso_ok": t0 >= 3}


def i2c_master(clock_hz, mode="fast", stretching=True, max_scl_hz=None):
    """T0/T1 for i2c_master_bidir_1x48: the fastest SCL that meets the UM10204 limits for `mode`
    (minimum tLOW and tHIGH, maximum f_SCL), with T1 >= 4 so SCL reads back through the
    synchronizer. Pass `max_scl_hz` to cap f_SCL below the mode limit. With `stretching` (the
    default) tHIGH must also hold after a device stretches the clock, when the master holds SCL
    high for only T0+3 cycles. In standard mode that costs speed: 4.0 us after a stretch needs
    T0 >= 197 at 50 MHz, about 83.5 kHz. Pass stretching=False only if no device stretches SCL.

    START hold, repeated-START setup, STOP setup and the bus free time after STOP are each
    2(T0+1) cycles, the same as tLOW, and the setup times count from when SCL reads high. In every
    mode UM10204's minimum tLOW is at least as long as those four minimums, so they follow from the
    tLOW check; they're returned (and checked) anyway."""
    _check_positive("clock_hz", clock_hz)
    if mode not in I2C_MODES:
        raise ValueError(f"Unknown I2C mode {mode!r}; expected one of {tuple(I2C_MODES)}")
    if max_scl_hz is not None:
        _check_positive("max_scl_hz", max_scl_hz)
    f_max_ns, tlow_ns, thigh_ns = _I2C_MODES_NS[mode]
    f_cap = f_max_ns if max_scl_hz is None else min(f_max_ns, max_scl_hz)
    clk_int = int(round(clock_hz))
    use_exact_int = abs(clock_hz - clk_int) == 0.0
    ns_per_s = 1_000_000_000

    # Closed-form minimum T0 (integer nanosecond arithmetic avoids float boundary errors like 20/40 MHz)
    if use_exact_int:
        t0 = max(0, _ceil_div(tlow_ns * clk_int, 2 * ns_per_s) - 1)
        if stretching:
            t0 = max(t0, _ceil_div(thigh_ns * clk_int, ns_per_s) - 3)
        for _name, min_ns in _I2C_LIMITS_NS[mode].items():
            t0 = max(t0, _ceil_div(min_ns * clk_int, 2 * ns_per_s) - 1)
        t1_thigh = _ceil_div(thigh_ns * clk_int, ns_per_s) - t0 - 2
    else:
        cyc = 1.0 / clock_hz
        t0 = max(0, math.ceil((tlow_ns * 1e-9) / (2.0 * cyc)) - 1)
        if stretching:
            t0 = max(t0, math.ceil((thigh_ns * 1e-9) / cyc) - 3)
        for _name, min_s in I2C_LIMITS[mode].items():
            t0 = max(t0, math.ceil(min_s / (2.0 * cyc)) - 1)
        t1_thigh = math.ceil((thigh_ns * 1e-9) / cyc) - t0 - 2

    f_cap_int = int(round(f_cap))
    if use_exact_int and abs(f_cap - f_cap_int) == 0.0:
        min_period = _ceil_div(clk_int, f_cap_int)
    else:
        min_period = math.ceil(clock_hz / f_cap)
    t1_freq = min_period - 3 * (t0 + 1) - 1
    t1 = max(4, t1_thigh, t1_freq)
    _check_u16("T0", t0)
    _check_u16("T1", t1)
    period = 3 * (t0 + 1) + (t1 + 1)

    cyc = 1.0 / clock_hz
    two_periods = 2 * (t0 + 1) * cyc
    for name, min_ns in _I2C_LIMITS_NS[mode].items():
        if use_exact_int:
            if 2 * (t0 + 1) * ns_per_s < min_ns * clk_int:
                raise ValueError(f"{name}: {two_periods * 1e9:.0f} ns < {min_ns} ns")
        elif two_periods < min_ns * 1e-9:
            raise ValueError(f"{name}: {two_periods * 1e9:.0f} ns < {min_ns} ns")
    return {"T0": t0, "T1": t1, "scl_hz": clock_hz / period,
            "hd_sta_s": two_periods, "su_sta_s": two_periods, "su_sto_s": two_periods, "buf_s": two_periods,
            "tlow_s": two_periods, "thigh_s": (t0 + t1 + 2) * cyc,
            "thigh_stretched_s": (t0 + 3) * cyc, "limits": dict(zip(("f_max", "tlow_min", "thigh_min"), I2C_MODES[mode]))}


def ws2812b(clock_hz):
    """T0 (the 1-bit high time) and T1 (the 0-bit high time) for ws2812b_tx, checked against the
    WS2812B datasheet tolerances (T0H, T1H, T0L, T1L and period)."""
    _check_positive("clock_hz", clock_hz)
    raw_t0 = round(WS2812B["t1h"] * clock_hz) - 1
    raw_t1 = round(WS2812B["t0h"] * clock_hz) - 1
    t0 = max(0, raw_t0)
    t1 = max(0, raw_t1)
    cyc = 1.0 / clock_hz
    t1h_s = (t0 + 1) * cyc
    t0h_s = (t1 + 1) * cyc
    # ws2812b_tx reuses T0+1 for T0L and T1+1 for T1L
    t0l_s = (t0 + 1) * cyc
    t1l_s = (t1 + 1) * cyc
    period_s = (t0 + t1 + 2) * cyc
    res = {"T0": t0, "T1": t1, "t1h_s": t1h_s, "t0h_s": t0h_s, "t0l_s": t0l_s, "t1l_s": t1l_s, "period_s": period_s}
    tol = WS2812B["tol"]
    res["ok"] = (
        0 <= raw_t0 <= 0xFFFF
        and 0 <= raw_t1 <= 0xFFFF
        and abs(t1h_s - WS2812B["t1h"]) <= tol
        and abs(t0h_s - WS2812B["t0h"]) <= tol
        and abs(t0l_s - WS2812B["t0l"]) <= tol
        and abs(t1l_s - WS2812B["t1l"]) <= tol
        and abs(period_s - WS2812B["period"]) <= WS2812B["period_tol"]
    )
    return res


def main(argv=None):
    import argparse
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
        print(
            f"T0={r['T0']} T1={r['T1']}: {r['actual_baud']:.1f} baud ({r['error_ppm']:+.0f} ppm); the receiver tolerates about +/-{100 * r['rx_drift_tolerance']:.1f}% baud error"
        )
    elif a.protocol == "spi":
        r = spi_master(a.clock, a.sclk)
        print(f"T0={r['T0']}: SCLK {r['sclk_hz'] / 1e6:.3f} MHz")
    elif a.protocol == "i2c":
        r = i2c_master(a.clock, a.mode, stretching=not a.no_stretch)
        print(
            f"T0={r['T0']} T1={r['T1']}: SCL {r['scl_hz'] / 1e3:.1f} kHz, tLOW {r['tlow_s'] * 1e6:.2f} us, tHIGH {r['thigh_s'] * 1e6:.2f} us ({r['thigh_stretched_s'] * 1e6:.2f} us after a stretch)"
        )
    else:
        r = ws2812b(a.clock)
        print(
            f"T0={r['T0']} T1={r['T1']}: T1H {r['t1h_s'] * 1e6:.2f} us, T0H {r['t0h_s'] * 1e6:.2f} us, period {r['period_s'] * 1e6:.2f} us, {'within' if r['ok'] else 'OUTSIDE'} the datasheet"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
