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
    failed = 0
    for meta_path in caps:
        meta = json.load(open(meta_path))
        vcd = meta_path[:-5] + ".vcd"
        cmd = ["sigrok-cli", "-I", "vcd", "-i", vcd, "-P", meta["decoder"], "-A", meta["annotations"]]
        out = subprocess.run(cmd, capture_output=True, text=True)
        # each annotation line looks like "<decoder>-1: <text>"
        texts = [re.sub(r"^[\w-]+-\d+:\s*", "", ln).strip() for ln in out.stdout.splitlines() if ln.strip()]
        texts = [t for t in texts if t not in meta.get("ignore", [])]
        ok = texts == meta["expected"]
        failed += not ok
        name = os.path.basename(vcd)
        print(f"{'PASS' if ok else 'FAIL'} {name}: {meta['decoder']}")
        if not ok:
            print(f"  command : {' '.join(cmd)}")
            print(f"  expected: {meta['expected']}")
            print(f"  decoded : {texts}")
            if out.stderr.strip():
                print(f"  stderr  : {out.stderr.strip()[:500]}")
    print(f"{len(caps) - failed}/{len(caps)} captures decoded as expected by libsigrokdecode")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
