#!/usr/bin/env python3
"""Decode every capture in sigrok_captures/ with sigrok-cli and compare against the expected
values written next to it. Run after the cocotb suite (which writes the captures).

Exit code 0 when every capture decodes to exactly the expected values, in order.
"""
import glob
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


EXPECTED_CAPTURES = {
    "uart_tx",
    "spi_master_mode0",
    "spi_master_mode1",
    "spi_master_mode2",
    "spi_master_mode3",
    "i2c_master_bidir",
    "ws2812b",
    "can_frame",
    "usb_ls_data",
    "challenge_morse",
    "challenge_ir_rc6",
    "challenge_maple_bus",
    "challenge_t55xx",
    "challenge_am230x_sensor",
    "challenge_am230x_host",
}


def main():
    if not shutil.which("sigrok-cli"):
        if os.environ.get("REQUIRE_SIGROK"):
            print("sigrok-cli not installed, and REQUIRE_SIGROK is set")
            return 1
        print("sigrok-cli not installed; skipping (CI installs it and sets REQUIRE_SIGROK)")
        return 0
    caps = sorted(glob.glob(os.path.join(HERE, "sigrok_captures", "*.json")))
    if not caps:
        print("no captures found: run the cocotb suite first")
        return 1
    found = {os.path.splitext(os.path.basename(p))[0] for p in caps}
    missing = sorted(EXPECTED_CAPTURES - found)
    failed = 0
    if missing:
        print(f"FAIL missing expected captures: {missing}")
        failed += len(missing)
    for meta_path in caps:
        with open(meta_path, "r", encoding="utf-8") as fh:
            meta = json.load(fh)
        vcd = meta_path[:-5] + ".vcd"
        name = os.path.basename(vcd)
        if not os.path.exists(vcd):
            print(f"FAIL {name}: missing VCD file")
            failed += 1
            continue
        cmd = ["sigrok-cli", "-I", "vcd", "-i", vcd, "-P", meta["decoder"], "-A", meta["annotations"]]
        out = subprocess.run(cmd, capture_output=True, text=True)
        # each annotation line looks like "<decoder>-1: <text>"
        texts = [re.sub(r"^[\w-]+-\d+:\s*", "", ln).strip() for ln in out.stdout.splitlines() if ln.strip()]
        texts = [t for t in texts if t not in meta.get("ignore", [])]
        ok = (out.returncode == 0) and (texts == meta["expected"])
        failed += not ok
        print(f"{'PASS' if ok else 'FAIL'} {name}: {meta['decoder']}")
        if not ok:
            print(f"  command : {' '.join(cmd)}")
            if out.returncode != 0:
                print(f"  rc      : {out.returncode}")
            print(f"  expected: {meta['expected']}")
            print(f"  decoded : {texts}")
            if out.stderr.strip():
                print(f"  stderr  : {out.stderr.strip()[:500]}")
    total = len(caps) + len(missing)
    print(f"{total - failed}/{total} captures decoded as expected by libsigrokdecode")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
