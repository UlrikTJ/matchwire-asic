#!/usr/bin/env python3
# SPDX-FileCopyrightText: © 2026 Ulrik
# SPDX-License-Identifier: Apache-2.0
"""Lightweight VCD waveform parser, ASCII timeline renderer, and optional matplotlib plotter.

Zero required third-party dependencies (Python 3 stdlib only for parsing and --ascii output).
Install matplotlib for SVG/PNG export via `--out` (used to generate publication-quality figures from
test/sigrok_captures/*.vcd).

Usage:
    python3 -m host.matchwire_wave test/sigrok_captures/uart_tx.vcd --ascii
    python3 -m host.matchwire_wave test/sigrok_captures/i2c_master_bidir.vcd --window 0:50000 --out out.png
"""

import argparse
import json
import os
import re
import sys

_TIMESCALE_NS = {
    "fs": 1e-6,
    "ps": 1e-3,
    "ns": 1.0,
    "us": 1e3,
    "ms": 1e6,
    "s": 1e9,
}


def parse_vcd(path):
    """Parse a standard 1-bit/vector VCD file.

    Returns dict:
        timescale_ns: float (nanoseconds per VCD tick)
        signals: list of {"id": str, "name": str, "width": int}
        events: list of (time_ns: float, name: str, value: str)
        end_ns: float
    """
    timescale_ns = 1.0
    id_to_infos = {}
    signals = []
    events = []
    in_defs = True
    cur_t = 0.0
    end_ns = 0.0
    scope = []

    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        raw = fh.read()

    tokens = raw.split()
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if in_defs:
            if tok == "$timescale":
                parts = []
                i += 1
                while i < n and tokens[i] != "$end":
                    parts.append(tokens[i])
                    i += 1
                ts_str = "".join(parts).strip()
                m = re.match(r"^(\d+(?:\.\d+)?)(fs|ps|ns|us|ms|s)$", ts_str)
                if m:
                    timescale_ns = float(m.group(1)) * _TIMESCALE_NS[m.group(2)]
            elif tok == "$scope":
                if i + 2 < n:
                    scope.append(tokens[i + 2])
                while i < n and tokens[i] != "$end":
                    i += 1
            elif tok == "$upscope":
                if scope:
                    scope.pop()
                while i < n and tokens[i] != "$end":
                    i += 1
            elif tok == "$var":
                # $var <type> <width> <id> <name> [<range>] $end
                if i + 4 < n:
                    width = int(tokens[i + 2])
                    sid = tokens[i + 3]
                    name_parts = []
                    j = i + 4
                    while j < n and tokens[j] != "$end":
                        name_parts.append(tokens[j])
                        j += 1
                    name = "".join(name_parts)
                    full_name = f"{'.'.join(scope)}.{name}" if scope else name
                    info = {"id": sid, "name": full_name, "width": width}
                    id_to_infos.setdefault(sid, []).append(info)
                    signals.append(info)
                    i = j
                else:
                    while i < n and tokens[i] != "$end":
                        i += 1
            elif tok == "$enddefinitions":
                in_defs = False
                while i < n and tokens[i] != "$end":
                    i += 1
            elif tok.startswith("$") and tok != "$end":
                # Skip $comment, $date, $version, etc. up to matching $end
                while i < n and tokens[i] != "$end":
                    i += 1
            i += 1
            continue

        if tok.startswith("#"):
            cur_t = int(tok[1:]) * timescale_ns
            if cur_t > end_ns:
                end_ns = cur_t
        elif tok.startswith("$dump"):
            pass
        elif tok == "$end" or tok == "$comment":
            if tok == "$comment":
                while i < n and tokens[i] != "$end":
                    i += 1
        elif tok[0] in ("b", "B", "r", "R") and i + 1 < n:
            val = tok[1:]
            sid = tokens[i + 1]
            for info in id_to_infos.get(sid, ()):
                events.append((cur_t, info["name"], val))
            i += 1
        elif tok[0] in ("0", "1", "x", "X", "z", "Z") and len(tok) > 1:
            val = tok[0]
            sid = tok[1:]
            for info in id_to_infos.get(sid, ()):
                events.append((cur_t, info["name"], val))
        i += 1

    return {
        "timescale_ns": timescale_ns,
        "signals": signals,
        "events": events,
        "end_ns": end_ns,
    }


def load_companion_meta(vcd_path):
    """Load optional <stem>.json companion metadata created by test_sigrok.py / test_challenge.py."""
    stem, _ = os.path.splitext(vcd_path)
    meta_path = stem + ".json"
    if not os.path.exists(meta_path):
        return None
    with open(meta_path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _format_time(ns):
    mag = abs(ns)
    if mag >= 1e9:
        return f"{ns / 1e9:.3f} s"
    if mag >= 1e6:
        return f"{ns / 1e6:.3f} ms"
    if mag >= 1e3:
        return f"{ns / 1e3:.2f} us"
    if mag == 0.0:
        return "0 ns"
    if mag < 1e-3:
        return f"{ns * 1e6:.0f} fs"
    if mag < 1.0:
        return f"{ns * 1e3:.1f} ps"
    if abs(ns - round(ns)) < 1e-6:
        return f"{ns:.0f} ns"
    return f"{ns:.2f} ns"


def render_ascii(vcd, window=None, width=72, signals=None):
    """Render parsed VCD signals as a compact ASCII timing diagram (no external deps)."""
    if width < 1:
        raise ValueError("width must be >= 1")
    all_names = [s["name"] for s in vcd["signals"]]
    chosen = [n for n in (signals or all_names) if n in all_names]
    if not chosen:
        return "(no matching signals)"

    t0, t1 = window if window is not None else (0.0, vcd["end_ns"])
    if t1 <= t0:
        t1 = t0 + max(vcd["timescale_ns"], 1.0)

    # Track per-signal last value before t0 and transitions in [t0, t1]
    val_at_start = {n: "x" for n in chosen}
    series = {n: [] for n in chosen}
    for t, name, val in vcd["events"]:
        if name not in series:
            continue
        if t <= t0:
            val_at_start[name] = val
        elif t <= t1:
            series[name].append((t, val))

    def sample_at(name, t):
        cur = val_at_start[name]
        for et, ev in series[name]:
            if et <= t:
                cur = ev
            else:
                break
        return cur

    # Detect transitions inside each column bucket so narrow pulses stay visible
    dt = (t1 - t0) / float(width)
    label_w = max(len(n) for n in chosen)
    lines = [
        f"Window: {_format_time(t0)} .. {_format_time(t1)} ({_format_time(t1 - t0)} total, "
        f"{_format_time(dt)}/col)"
    ]
    ruler = "|" if width == 1 else "|" + "-" * max(0, width - 2) + "|"
    lines.append(" " * (label_w + 2) + ruler)
    for name in chosen:
        row = []
        w = next(s["width"] for s in vcd["signals"] if s["name"] == name)
        for col in range(width):
            ca = t0 + col * dt
            cb = t1 if col == width - 1 else t0 + (col + 1) * dt
            vals = {sample_at(name, ca)}
            for et, ev in series[name]:
                if ca < et <= cb:
                    vals.add(ev)
            if w > 1:
                row.append("=" if len(vals) == 1 else "#")
            elif len(vals) > 1:
                row.append("|")
            else:
                v = next(iter(vals))
                if v == "1":
                    row.append("\u2588")
                elif v == "0":
                    row.append("_")
                else:
                    row.append("?")
        lines.append(f"{name.rjust(label_w)}  {''.join(row)}")
    return "\n".join(lines)


def format_transitions(vcd, window=None, limit=40, signals=None):
    """Return a concise text table of edge transitions within `window`."""
    all_names = [s["name"] for s in vcd["signals"]]
    chosen = set(signals or all_names)
    t0, t1 = window if window is not None else (0.0, vcd["end_ns"])
    out = []
    for t, name, val in vcd["events"]:
        if name not in chosen or t < t0 or t > t1:
            continue
        out.append(f"{_format_time(t):>12s}  {name} = {val}")
        if limit and len(out) >= limit:
            out.append("  ... (truncated)")
            break
    return "\n".join(out)


def plot_vcd(vcd, out_path, window=None, title=None, signals=None, meta=None):
    """Render a crisp digital timing diagram to SVG/PNG using optional matplotlib."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError as exc:
        raise ImportError(
            "SVG/PNG export requires matplotlib. Install with `pip install matplotlib`."
        ) from exc

    all_names = [s["name"] for s in vcd["signals"]]
    chosen = [n for n in (signals or all_names) if n in all_names]
    if not chosen:
        raise ValueError("No matching signals to plot")
    t0, t1 = window if window is not None else (0.0, vcd["end_ns"])
    if t1 <= t0:
        t1 = t0 + max(vcd["timescale_ns"], 1.0)

    unit_div, unit_lbl = (1e6, "ms") if t1 >= 1e6 else ((1e3, "µs") if t1 >= 1e3 else (1.0, "ns"))

    fig, ax = plt.subplots(figsize=(10, max(2.2, 0.75 * len(chosen) + 1.0)))
    for row_idx, name in enumerate(reversed(chosen)):
        base = row_idx * 1.4
        cur = 0.5
        xs = [t0 / unit_div]
        ys = [base + 0.85 * cur]
        started = False
        for t, sname, val in vcd["events"]:
            if sname != name:
                continue
            v_num = 1.0 if val == "1" else (0.0 if val == "0" else 0.5)
            if t <= t0:
                cur = v_num
                ys[0] = base + 0.85 * cur
                continue
            if t > t1:
                break
            if not started:
                ys[0] = base + 0.85 * cur
                started = True
            xs.extend([t / unit_div, t / unit_div])
            ys.extend([base + 0.85 * cur, base + 0.85 * v_num])
            cur = v_num
        xs.append(t1 / unit_div)
        ys.append(base + 0.85 * cur)
        ax.plot(xs, ys, linewidth=1.4, color="#1f4e79")
        ax.fill_between(xs, base, ys, alpha=0.08, color="#1f4e79")

    ax.set_yticks([i * 1.4 + 0.42 for i in range(len(chosen))])
    ax.set_yticklabels(list(reversed(chosen)), fontfamily="monospace", fontsize=9)
    ax.set_xlim(t0 / unit_div, t1 / unit_div)
    ax.set_ylim(-0.3, len(chosen) * 1.4 + 0.1)
    ax.set_xlabel(f"Time ({unit_lbl})")
    ax.grid(axis="x", linestyle="--", alpha=0.35)
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)

    heading = title
    if heading is None and meta is not None:
        heading = f"{meta.get('decoder', '')} ({os.path.basename(out_path)})".strip()
    if heading:
        ax.set_title(heading, fontsize=11)

    fig.tight_layout()
    fig.savefig(out_path, dpi=200)
    plt.close(fig)


def _parse_window(text):
    if not text:
        return None
    parts = text.split(":")
    if len(parts) != 2:
        raise ValueError(f"Expected START:END in nanoseconds, got {text!r}")
    return float(parts[0]), float(parts[1])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("vcd", help="Input VCD waveform file")
    ap.add_argument("--window", help="Time window START:END in nanoseconds")
    ap.add_argument("--signals", help="Comma-separated signal names to display")
    ap.add_argument("--ascii", action="store_true", help="Print an ASCII timing diagram")
    ap.add_argument("--width", type=int, default=72, help="Columns for --ascii output")
    ap.add_argument("--edges", type=int, default=0, help="Print up to N edge transitions")
    ap.add_argument("--out", help="Write SVG/PNG plot to this path (needs matplotlib)")
    ap.add_argument("--title", help="Plot title for --out")
    args = ap.parse_args(argv)

    if args.width < 1:
        ap.error("--width must be >= 1")
    if args.edges < 0:
        ap.error("--edges must be >= 0")
    try:
        window = _parse_window(args.window)
        if window is not None and window[1] <= window[0]:
            raise ValueError(f"Window end must be > start, got {args.window!r}")
    except ValueError as exc:
        ap.error(str(exc))

    vcd = parse_vcd(args.vcd)
    meta = load_companion_meta(args.vcd)
    sigs = [s.strip() for s in args.signals.split(",") if s.strip()] if args.signals else None

    if args.ascii or (not args.out and not args.edges):
        print(render_ascii(vcd, window=window, width=args.width, signals=sigs))
        exp = (meta.get("expected") if "expected" in meta else meta.get("expect")) if meta else None
        if exp:
            print(f"Decoder: {meta.get('decoder')}  Expected lines: {len(exp)}")
    if args.edges > 0:
        print(format_transitions(vcd, window=window, limit=args.edges, signals=sigs))
    if args.out:
        plot_vcd(vcd, args.out, window=window, title=args.title, signals=sigs, meta=meta)
    return 0


if __name__ == "__main__":
    sys.exit(main())
