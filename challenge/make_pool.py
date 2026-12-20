#!/usr/bin/env python3
"""Build pool.json, the list of protocols the blind challenge draws from.

Usage: python3 make_pool.py /path/to/libsigrokdecode   (checked out at the commit in POOL_SOURCE)

The rules were fixed before the draw and are applied mechanically:
  1. every libsigrokdecode decoder whose input is raw logic (inputs = ['logic']);
  2. minus decoders tagged 'Util' (measurement tools such as counter or timing, not protocols);
  3. minus the protocols MatchWire already ships as programs.
Nothing else is removed: protocols that need more pins or speed than the chip has stay in, and
if one is drawn it is reported as out of reach, with the reason.
"""
import json
import os
import re
import subprocess
import sys

POOL_SOURCE = "https://github.com/sigrokproject/libsigrokdecode @ 71f451443029322d57376214c330b518efd84f88"
ALREADY_SHIPPED = {
    "can": "can_20a_tx_arb",
    "i2c": "i2c_master_tx, i2c_master_bidir_1x48, i2c_target_slave",
    "i2s": "i2s_stereo_tx, i2s_stereo_rx",
    "ir_nec": "nec_ir_rx",
    "jtag": "jtag_tap_master",
    "onewire_link": "onewire_master_tx",
    "ps2": "ps2_rx",
    "rgb_led_ws281x": "ws2812b_tx",
    "spi": "spi_master_mode0..3, spi_slave_mode0, spi_slave_cs_mode0",
    "swd": "swd_master_1x48",
    "uart": "uart_tx, uart_rx",
    "usb_signalling": "usb_ls_dpll_rx, usb_ls_diff_tx, usb_nrzi_stuff_tx, usb_nrzi_unstuff_rx",
}


def field(src, name):
    m = re.search(r"^\s+%s\s*=\s*(.+?)$" % name, src, re.M)
    return m.group(1).strip() if m else ""


def main(root):
    commit = subprocess.run(["git", "-C", root, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    assert POOL_SOURCE.endswith(commit), f"libsigrokdecode is at {commit}, expected {POOL_SOURCE}"
    dec_dir = os.path.join(root, "decoders")
    pool, removed = [], {}
    for d in sorted(os.listdir(dec_dir)):
        p = os.path.join(dec_dir, d, "pd.py")
        if not os.path.exists(p):
            continue
        src = open(p, encoding="utf-8", errors="replace").read()
        if field(src, "inputs") != "['logic']":
            continue
        tags = field(src, "tags")
        longname = field(src, "longname").strip("'\"")
        if "'Util'" in tags:
            removed[d] = "tagged Util (measurement tool)"
        elif d in ALREADY_SHIPPED:
            removed[d] = "already shipped: " + ALREADY_SHIPPED[d]
        else:
            pool.append({"id": d, "name": longname, "tags": tags})
    out = {"source": POOL_SOURCE, "rules": __doc__.split("The rules")[1].strip(), "pool": pool, "removed": removed}
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "pool.json"), "w") as fh:
        json.dump(out, fh, indent=2)
        fh.write("\n")
    print(f"{len(pool)} protocols in the pool, {len(removed)} removed")


if __name__ == "__main__":
    main(sys.argv[1])
