#!/usr/bin/env python3
"""Run the cocotb fuzzers (test_fuzz.py) over many seeds in parallel.

Meant for a many-core machine, not CI. Each worker gets its own directory under --out with its
own simulator build and a copy of tb.v without waveform dumping, so workers never share files.

Examples:
    python3 run_fuzz_campaign.py --seeds 1-200 --scale 5
    python3 run_fuzz_campaign.py --seeds 1000-1999 --jobs 12 --sim verilator --tests 'fuzz_(swd|i2c).*'
    python3 run_fuzz_campaign.py --seeds 7 --scale 1 --tests fuzz_uart_rx     # re-run one failure

A failing (seed, test) pair is reproduced exactly with:
    cd test && FUZZ_SEED=<seed> FUZZ_SCALE=<scale> make COCOTB_TEST_MODULES=test_fuzz COCOTB_TEST_FILTER=<test>
"""
import argparse
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.abspath(os.path.join(HERE, "..", "src"))


def parse_seeds(text):
    seeds = []
    for part in text.split(","):
        if "-" in part:
            a, b = part.split("-")
            seeds += list(range(int(a, 0), int(b, 0) + 1))
        else:
            seeds.append(int(part, 0))
    return seeds


def make_worker_dir(out, idx):
    d = os.path.join(out, f"worker{idx}")
    os.makedirs(d, exist_ok=True)
    tb = open(os.path.join(HERE, "tb.v")).read()
    # no waveform dumping: long campaigns would write gigabytes and run slower
    tb = re.sub(r"\n\s*initial begin\s*\n\s*\$dumpfile.*?end\n", "\n", tb, count=1, flags=re.S)
    open(os.path.join(d, "tb.v"), "w").write(tb)
    return d


def run_one(workdir, seed, args):
    results = os.path.join(workdir, f"results_{seed}.xml")
    log = os.path.join(workdir, f"log_{seed}.txt")
    env = dict(os.environ)
    env.update(PWD=workdir, PYTHONPATH=HERE + os.pathsep + env.get("PYTHONPATH", ""),
               FUZZ_SEED=str(seed), FUZZ_SCALE=str(args.scale))
    cmd = ["make", "-f", os.path.join(HERE, "Makefile"), f"SIM={args.sim}", f"SRC_DIR={SRC}",
           "COCOTB_TEST_MODULES=test_fuzz", f"COCOTB_RESULTS_FILE={results}"]
    if args.tests:
        cmd.append(f"COCOTB_TEST_FILTER='{args.tests}'")
    t = time.time()
    with open(log, "w") as fh:
        rc = subprocess.run(cmd, cwd=workdir, env=env, stdout=fh, stderr=subprocess.STDOUT).returncode
    outcome = {}
    if os.path.exists(results):
        for tc in ET.parse(results).getroot().iter("testcase"):
            failed = tc.find("failure") is not None or tc.find("error") is not None
            outcome[tc.get("name")] = "FAIL" if failed else "PASS"
        os.remove(results)
    if rc == 0 and outcome and "FAIL" not in outcome.values():
        os.remove(log)       # keep logs only for failures
    return {"seed": seed, "rc": rc, "tests": outcome, "seconds": round(time.time() - t, 1), "log": log}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seeds", default="1-50", help="e.g. 1-200 or 3,7,11 (default 1-50)")
    ap.add_argument("--scale", type=float, default=5.0, help="FUZZ_SCALE per run (default 5)")
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--sim", default="icarus", choices=["icarus", "verilator"])
    ap.add_argument("--tests", default="", help="regex of test names (COCOTB_TEST_FILTER)")
    ap.add_argument("--out", default=os.path.join(HERE, "fuzz_campaign"))
    args = ap.parse_args()

    seeds = parse_seeds(args.seeds)
    os.makedirs(args.out, exist_ok=True)
    todo = queue.Queue()
    for s in seeds:
        todo.put(s)
    results, lock = [], threading.Lock()

    def worker(idx):
        d = make_worker_dir(args.out, idx)
        while True:
            try:
                seed = todo.get_nowait()
            except queue.Empty:
                return
            r = run_one(d, seed, args)
            with lock:
                results.append(r)
                bad = [t for t, o in r["tests"].items() if o != "PASS"]
                status = "FAIL " + ",".join(bad) if bad or r["rc"] else "pass"
                if not r["tests"]:
                    status = f"NO RESULTS (rc={r['rc']}, see {r['log']})"
                print(f"[{len(results)}/{len(seeds)}] seed {seed}: {status} ({r['seconds']} s)", flush=True)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(min(args.jobs, len(seeds)))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    failures = [(r["seed"], t) for r in results for t, o in r["tests"].items() if o != "PASS"]
    broken = [r["seed"] for r in results if not r["tests"]]
    summary = {"seeds": len(seeds), "scale": args.scale, "sim": args.sim, "tests": args.tests,
               "failures": failures, "no_results": broken,
               "runs": sorted(results, key=lambda r: r["seed"])}
    with open(os.path.join(args.out, "summary.json"), "w") as fh:
        json.dump(summary, fh, indent=2)
    print(f"\n{len(seeds)} seeds, {len(failures)} failing (seed, test) pairs, {len(broken)} runs without results")
    for seed, test in failures:
        print(f"  FUZZ_SEED={seed} FUZZ_SCALE={args.scale} make COCOTB_TEST_MODULES=test_fuzz COCOTB_TEST_FILTER={test}")
    print(f"Summary: {os.path.join(args.out, 'summary.json')}")
    sys.exit(1 if failures or broken else 0)


if __name__ == "__main__":
    main()
