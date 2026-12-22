#!/usr/bin/env python3
"""Random mutation sweep for the silicon-level proofs.

run_mutants.py checks a fixed list of bugs we thought of. This one lets Yosys's `mutate` pass pick:
it inverts, sticks or swaps single bits at random places in a module of src/MatchWireTop.v, and runs
the proofs that cover that module on each mutant. The results are:
    caught    one of the proofs no longer passes
    harmless  the proofs pass, and Yosys shows the mutant behaves the same as the original
    MISSED    the proofs pass, but the mutant isn't shown to be the same: either a blind spot, or a
              change that only matters in states the module can't reach. Check those by hand.

Run from formal/silicon with sby and yosys on PATH. It isn't part of CI (a few seconds per mutant):
    python3 random_mutants.py                           # 50 per module
    python3 random_mutants.py -n 300 -s 11 MatchWireTop
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

from run_mutants import HERE, SRC

TIMEOUT = 1800
# module: proofs that cover it, as (.sby file, task)
PROOFS = {
    "MatchWireTop": [("wiring.sby", "prove"), ("control.sby", "prove")],
    "EngineDatapath": [("engine_core.sby", "e0_prove"), ("crc.sby", "e0_prove")],
    "EngineDatapath_1": [("engine_core.sby", "e1_prove"), ("crc.sby", "e1_prove")],
    "SyncFifo": [("fifo.sby", "fifo8_prove")],
    "SyncFifo_1": [("fifo.sby", "fifo4_prove")],
    "PinCrossbarSafety": [("crossbar.sby", "prove")],
    "HostSpiSlave": [("host_spi.sby", "prove")],
    "TcamBank": [("tcam_equiv.ys", None), ("tcam.sby", "prove")],     # the first catches most, and is quicker
}


def section(text, name):
    return re.search(rf"^\[{name}\]\n(.*?)(?=^\[|\Z)", text, re.S | re.M).group(1).strip().split("\n")


def setup(module):
    """Yosys commands that load the module, as its .sby proof does."""
    return script(*next(p for p in PROOFS[module] if p[1]))[0]


def script(proof, task):
    """The proof's Yosys commands for one task, split before the harness is read."""
    with open(os.path.join(HERE, proof), encoding="utf-8") as fh:
        text = fh.read()
    tasks = [ln.split() for ln in section(text, "tasks")]
    every = {w for t in tasks for w in t}
    mine = next(set(t) for t in tasks if t[0] == task)
    out = []
    for ln in section(text, "script"):
        m = re.match(r"(\w+): (.*)", ln)
        if not (m and m.group(1) in every):
            out.append(ln)
        elif m.group(1) in mine:
            out.append(m.group(2))
    k = next(i for i, ln in enumerate(out) if ln.startswith("read_verilog -formal"))
    return out[:k], out[k:]


def in_workdir(fn):
    """Runs fn(work folder, ...) in a fresh copy of the sources."""
    def wrapped(*args):
        top = tempfile.mkdtemp(prefix="random_mutant_")
        try:
            work = os.path.join(top, "formal", "silicon")
            os.makedirs(work)
            os.makedirs(os.path.join(top, "src"))
            shutil.copy(SRC, work)
            shutil.copy(SRC, os.path.join(top, "src"))
            shutil.copy(os.path.join(HERE, "../tcam_bank_equiv.sv"), os.path.join(top, "formal"))
            for f in os.listdir(HERE):
                if f.endswith((".sv", ".ys")):
                    shutil.copy(os.path.join(HERE, f), work)
            return fn(work, *args)
        finally:
            shutil.rmtree(top)
    return wrapped


def yosys(work, lines):
    with open(os.path.join(work, "run.ys"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return subprocess.run(["yosys", "-q", "run.ys"], cwd=work, capture_output=True, text=True, timeout=TIMEOUT)


@in_workdir
def pick(work, module, count, seed):
    r = yosys(work, setup(module) + [f"select -module {module}", f"mutate -list {count} -seed {seed} -o list.txt"])
    if r.returncode:
        raise SystemExit(r.stdout + r.stderr)
    with open(os.path.join(work, "list.txt"), encoding="utf-8") as fh:
        return [ln.strip() for ln in fh if ln.startswith("mutate")]


@in_workdir
def passes(work, module, proof, task, mutation):
    if task is None:                # the TCAM lookup is an equivalence check on a written-out netlist
        r = yosys(work, setup(module)[:3] + [mutation, "write_verilog -noattr ../../src/MatchWireTop.v"])
        if r.returncode:
            raise SystemExit(r.stdout + r.stderr)
        r = subprocess.run(["yosys", "-q", "-s", proof], cwd=work, capture_output=True, text=True, timeout=TIMEOUT)
        if r.returncode and "unproven $equiv cells" not in r.stdout + r.stderr:
            raise SystemExit(r.stdout + r.stderr)
        return r.returncode == 0
    pre, post = script(proof, task)
    with open(os.path.join(work, "m.sby"), "w", encoding="utf-8") as fh:
        with open(os.path.join(HERE, proof), encoding="utf-8") as src:
            text = src.read()
        fh.write("\n".join(["[options]", "mode prove", re.search(r"^prove: (depth \d+)$", text, re.M).group(1), "[engines]"] + section(text, "engines") + ["[script]"]
                           + pre + [mutation] + post + ["[files]"] + [ln.split()[0] for ln in section(text, "files")]) + "\n")
    r = subprocess.run(["sby", "-f", "m.sby"], cwd=work, capture_output=True, text=True, timeout=TIMEOUT)
    status = re.search(r"DONE \((\w+)", r.stdout)
    if not status or status.group(1) not in ("PASS", "FAIL", "UNKNOWN"):
        raise SystemExit(f"{proof} {task} on {mutation}:\n{r.stdout[-2000:]}")
    return status.group(1) == "PASS"


@in_workdir
def same(work, module, mutation):
    pre = setup(module)
    r = yosys(work, pre + ["design -stash gold"] + pre + [
        mutation, "design -stash gate", f"design -copy-from gold -as gold {module}", f"design -copy-from gate -as gate {module}",
        "equiv_make gold gate equiv", "hierarchy -top equiv", "opt_clean", "equiv_simple", "equiv_induct", "equiv_status -assert"])
    return r.returncode == 0


def judge(module, mutation):
    if not all(passes(module, proof, task, mutation) for proof, task in PROOFS[module]):
        return "caught"
    return "harmless" if same(module, mutation) else "MISSED"


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("modules", nargs="*", help=f"from {', '.join(PROOFS)} (default: all)")
    ap.add_argument("-n", "--count", type=int, default=50, help="mutants per module")
    ap.add_argument("-s", "--seed", type=int, default=1)
    ap.add_argument("-j", "--jobs", type=int, default=os.cpu_count() or 1)
    args = ap.parse_args()
    if set(args.modules) - set(PROOFS):
        ap.error(f"unknown module {sorted(set(args.modules) - set(PROOFS))}")
    missed = 0
    for module in args.modules or PROOFS:
        for proof, task in PROOFS[module]:      # a proof that fails anyway would "catch" everything
            if not passes(module, proof, task, "# unchanged"):
                raise SystemExit(f"{proof} fails on the unchanged {module}")
        mutations = pick(module, args.count, args.seed)
        with ThreadPoolExecutor(args.jobs) as pool:
            results = list(pool.map(lambda m: judge(module, m), mutations))
        print(f"{module}: {len(mutations)} mutants, " + ", ".join(f"{results.count(r)} {r}" for r in ("caught", "harmless", "MISSED")), flush=True)
        for m, r in zip(mutations, results):
            if r == "MISSED":
                missed += 1
                print(f"  MISSED {m}")
    sys.exit(1 if missed else 0)
