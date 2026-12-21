#!/usr/bin/env python3
"""Mutation check for the silicon-level proofs.

Each mutant is one small textual change to a module in a copy of src/MatchWireTop.v (a wrong
constant, a dropped guard, an off-by-one select). For every mutant the matching harness must
fail; a mutant that still passes means the proof has a blind spot.

A k-induction proof can also fail without the bug being reachable: the mutant may only break a
strengthening invariant. So a mutant counts as caught only when a bounded check from reset (the
same harness in bmc mode, BMC_DEPTH cycles deep, or DEEP for the few bugs that need long SPI
frames) finds a trace where an assertion fails. The results are:
    caught   a counterexample from reset
    deep     listed in DEEP_ONLY: too deep for a bounded check, and the unbounded proof fails
    weak     no counterexample within the depth, but the unbounded proof no longer closes
    MISSED   the proof still passes
    ERROR    anything else (solver error, timeout, missing tool, a mutant that doesn't parse)

Run from formal/silicon with sby and yosys on PATH:  python3 run_mutants.py [-j N] [-k filter]
It uses yices for the bounded checks when it's installed (the OSS CAD Suite has it) and z3
otherwise; with z3 the crossbar checks are very slow. CI runs it in the formal workflow.
"""
import argparse, os, re, shutil, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "../../src/MatchWireTop.v")

# Cycles from reset that the bounded check explores, per harness. host_spi needs whole SPI bytes
# through the synchronizers (its covers reach every command within 44 cycles).
BMC_DEPTH = {"fifo.sby": 12, "host_spi.sby": 44, "crossbar.sby": 4, "crc.sby": 8, "control.sby": 6, "tcam.sby": 4, "engine_core.sby": 6}
# Bugs that need longer frames: 4 bytes for an auto-incremented WRITE_CFG, a POP_RX continuation
# byte, and 17 bytes in one frame for the byte counter.
DEEP = {"no WRITE_CFG auto-increment": 72, "POP_RX continuation inverted": 56, "byte counter wraps after 16 bytes": 300}
# Search hints: extra assumptions added to the harness for the bounded check only. They narrow
# where it looks (fixed crossbar selects; one long SPI frame clocked as fast as the synchronizers
# allow), so any counterexample found is still a real one, and the solver gets there in seconds.
def _assume(*conds):
    return "".join(f"  always @(*) assume ({c});\n" for c in conds)
_FIXED_SELECTS = _assume(*([f"io_uioOutSel_{p} == 4'd14" for p in range(8)] + [f"io_uoOutSel_{k} == 4'd12" for k in range(6)]
                           + ["io_odMask == 8'd0"] + [f"io_in{ab}Sel_{e} == 4'd{e}" for e in range(4) for ab in "AB" if (e, ab) != (3, "B")]))
_FAST_FRAME = ("  reg h_sclk = 1'b0;\n  always @(posedge clock) h_sclk <= !h_sclk;\n"
               + _assume("io_sclk == h_sclk", "f_init || !io_csN", "!io_mosi"))
HINTS = {
    "edge detector one flop short": _FIXED_SELECTS + _assume("io_inBSel_3 == 4'd0"),
    "E3 B-fall reads wrong pin": _FIXED_SELECTS + _assume("io_inBSel_3 == 4'd12"),
    "byte counter wraps after 16 bytes": _FAST_FRAME,
}
DEEP.update({"edge detector one flop short": 5, "E3 B-fall reads wrong pin": 5, "byte counter wraps after 16 bytes": 280})
# Bugs a bounded check can't reach in practice, with why they are reachable at all. For these the
# evidence is that the unbounded proof fails ("weak"), which run_mutants accepts as "deep".
DEEP_ONLY = {
    "event counter wraps at 0xFFFF": "needs 65,535 counted events; the counter only ever adds one per event",
    "timestamp latch on the wrong read": "the timestamp's high byte is 0 for the first 256 cycles after reset",
}
SOLVER = "yices" if shutil.which("yices-smt2") else "z3"
TIMEOUT = 1800

# (proof, task, module, original text, mutated text, what the mutant breaks)
MUTANTS = [
    ("fifo.sby", "fifo4_prove", "SyncFifo_1", "readyWire = countReg != 3'h4", "readyWire = countReg != 3'h3", "full flag one entry early"),
    ("fifo.sby", "fifo4_prove", "SyncFifo_1", "assign io_popData = validWire ? casez_tmp : 8'h0", "assign io_popData = casez_tmp", "stale data when empty"),
    ("fifo.sby", "fifo4_prove", "SyncFifo_1", "        wrPtr <= 2'h0;\n        countReg <= 3'h0;", "        countReg <= 3'h0;", "flush leaves write pointer"),
    ("fifo.sby", "fifo4_prove", "SyncFifo_1", "ovfReg <=\n        ~io_clearSticky & (", "ovfReg <=\n        (io_clearSticky & ovfReg) | (", "clear loses to overflow"),
    ("fifo.sby", "fifo8_prove", "SyncFifo", "wire       doPush = ~io_flush & io_push & (readyWire | doPop);", "wire       doPush = ~io_flush & io_push & readyWire;", "no push+pop when full"),
    ("fifo.sby", "fifo8_prove", "SyncFifo", "if (io_flush | ~(doPush & wrPtr == 3'h5)) begin", "if (io_flush | ~(doPush & wrPtr == 3'h6)) begin", "wrong slot written"),
    ("fifo.sby", "fifo8_prove", "SyncFifo", "udfReg <= ~io_clearSticky & (~io_flush & io_pop & ~validWire | udfReg);", "udfReg <= ~io_clearSticky & (io_pop & ~validWire | udfReg);", "underflow flagged during flush"),
    ("host_spi.sby", "prove", "HostSpiSlave", "cfgAddr <= _io_rxPopEng_T ? rxNextByte : cfgAddr + 8'h1;", "cfgAddr <= _io_rxPopEng_T ? rxNextByte : cfgAddr;", "no WRITE_CFG auto-increment"),
    ("host_spi.sby", "prove", "HostSpiSlave", "staging <= {staging[60:0], rxShift, mosiSync};", "staging <= {rxShift, mosiSync, staging[68:8]};", "staging shifts the wrong way"),
    ("host_spi.sby", "prove", "HostSpiSlave", ": ~(sclkFall & misoHold) & misoHold);", ": misoHold);", "MISO hold never released"),
    ("host_spi.sby", "prove", "HostSpiSlave", "assign io_miso = ~csSync & misoReg[7];", "assign io_miso = misoReg[7];", "MISO driven while deselected"),
    ("host_spi.sby", "prove", "HostSpiSlave", "& (_io_rxPopEng_T | mosiSync);\n  assign io_rxPopEng", "& (_io_rxPopEng_T | ~mosiSync);\n  assign io_rxPopEng", "POP_RX continuation inverted"),
    ("host_spi.sby", "prove", "HostSpiSlave", "if (sclkRise & _GEN_0 & byteIdx != 4'hF)", "if (sclkRise & _GEN_0)", "byte counter wraps after 16 bytes"),
    ("host_spi.sby", "prove", "HostSpiSlave", "csSync <= csSync_REG;", "csSync <= io_csN;", "one-flop CS synchronizer"),
    ("host_spi.sby", "prove", "HostSpiSlave", "ruleWrIdxReg <= {rxShift[4:0], mosiSync};", "ruleWrIdxReg <= {rxShift[5:1], mosiSync};", "wrong commit index bits"),
    ("host_spi.sby", "prove", "HostSpiSlave", "wire        _GEN = csSync | ~csSync & csPrev;", "wire        _GEN = csSync;", "frame starts a cycle early"),
    ("host_spi.sby", "prove", "HostSpiSlave", "cfgWrEnReg <= ~_GEN & _GEN_3 & ~_GEN_12 & _GEN_5 & _GEN_11;", "cfgWrEnReg <= ~_GEN & _GEN_3 & ~_GEN_12 & _GEN_5;", "address byte written as data"),
    ("crossbar.sby", "prove", "PinCrossbarSafety", "      prev <= sync2;", "      prev <= sync1;", "edge detector one flop short"),
    ("crossbar.sby", "prove", "PinCrossbarSafety", "{~(io_odMask[7]) & casez_tmp_37,", "{casez_tmp_37,", "open-drain pin 7 drives high"),
    ("crossbar.sby", "prove", "PinCrossbarSafety", "{(~(io_odMask[7]) | ~casez_tmp_37) & casez_tmp_38,", "{casez_tmp_38,", "open-drain pin 7 enable ignores data"),
    ("crossbar.sby", "prove", "PinCrossbarSafety", "{casez_tmp_50 & casez_tmp_49,", "{casez_tmp_49,", "uo_out[7] drives when undriven"),
    ("crossbar.sby", "prove", "PinCrossbarSafety", "assign io_engInA_3 = _io_engInAFall_3_T_28 | ~_io_engInAFall_3_T_26 & casez_tmp_17;", "assign io_engInA_3 = ~_io_engInAFall_3_T_26 & casez_tmp_17;", "E3 const-1 input missing"),
    ("crossbar.sby", "prove", "PinCrossbarSafety", "casez_tmp_22 = io_engInAFall_0_muxTable_12_2;", "casez_tmp_22 = io_engInAFall_0_muxTable_11_2;", "E3 B-fall reads wrong pin"),
    ("crc.sby", "e1_prove", "EngineDatapath_1", "? {1'h0, crc[15:1]} ^ (crc[0] ^ crcBitIn ? io_crcPoly : 16'h0)", "? {1'h0, crc[15:1]} ^ (crc[1] ^ crcBitIn ? io_crcPoly : 16'h0)", "wrong reflected feedback tap"),
    ("crc.sby", "e1_prove", "EngineDatapath_1", "crc <= {16{io_crcInitOnes}};", "crc <= 16'hFFFF;", "init-zero ignored"),
    ("crc.sby", "e1_prove", "EngineDatapath_1", "wire [15:0] crcEffective = {16{io_crcXorout}} ^ crc;", "wire [15:0] crcEffective = crc;", "xorout ignored on readback"),
    ("crc.sby", "e1_prove", "EngineDatapath_1", "wire        crcBitIn = _crcBitIn_T ? io_inA : srNextOutBit;", "wire        crcBitIn = _crcBitIn_T ? io_inB : srNextOutBit;", "StepInA reads the wrong pin"),
    ("crc.sby", "e1_prove", "EngineDatapath_1", "wire        _GEN_22 = ~io_runEn | _GEN_21;", "wire        _GEN_22 = _GEN_21;", "CRC steps while halted"),
    ("crc.sby", "e1_prove", "EngineDatapath_1", "wire        crcBitIn = _crcBitIn_T ? io_inA : srNextOutBit;", "wire        crcBitIn = _crcBitIn_T ? io_inA : ~srNextOutBit;", "StepSrBit feeds the inverted bit"),
    ("crc.sby", "e0_prove", "EngineDatapath", "32'hEDB88320", "32'hEDB88321", "wrong CRC-32 polynomial"),
    ("crc.sby", "e0_prove", "EngineDatapath", "io_action[25:24] == 2'h0 & io_crc32Mode & io_action[19:17] == 3'h6", "io_action[25:24] == 2'h0 & io_crc32Mode & io_action[19:17] == 3'h7", "CRC-32 readout shifts on the wrong op"),
    ("crc.sby", "e0_prove", "EngineDatapath", "casez_tmp_4 = io_crc32Mode ? {32{io_crcInitOnes}} : {16'h0, {16{io_crcInitOnes}}};", "casez_tmp_4 = {32{io_crcInitOnes}};", "CRC-16 reset sets upper bits"),
    ("control.sby", "prove", "MatchWireTop", "    .io_locked     (merge01 ? runEn[0] : runEn[1]),", "    .io_locked     (runEn[1]),", "bank 1 unlocked under a running 2x24 E0"),
    ("control.sby", "prove", "MatchWireTop", "    .io_locked     (gAllReg ? runEn[0] : merge23 ? runEn[2] : runEn[3]),", "    .io_locked     (gAllReg ? runEn[0] : runEn[3]),", "bank 3 unlocked under a running 2x24 E2"),
    ("control.sby", "prove", "MatchWireTop", "& (_badGAll_T_1 | runEn[1] & _spi_io_cfgWrData[1] | _spi_io_cfgWrData[4] & runEn[1])", "& (runEn[1] & _spi_io_cfgWrData[1] | _spi_io_cfgWrData[4] & runEn[1])", "merge01 allowed under running E0"),
    ("control.sby", "prove", "MatchWireTop", "| _spi_io_cfgWrData[4] & runEn[1])", ")", "merge01 set while halting a running E1"),
    ("control.sby", "prove", "MatchWireTop", "| _spi_io_cfgWrData[5] & runEn[3] |", "|", "merge23 set while halting a running E3"),
    ("control.sby", "prove", "MatchWireTop", "_badGAll_T_4 | newGAll & (runEn[2] | runEn[3]));", "_badGAll_T_4);", "merge_all set while halting a running E2"),
    ("control.sby", "prove", "MatchWireTop", "| _spi_io_cfgWrEn & _GEN & _GEN_0 | ~clearStickyPulse\n        & writeLockedErr;", "| ~clearStickyPulse\n        & writeLockedErr;", "rejected RunMerge not flagged"),
    ("control.sby", "prove", "MatchWireTop", "  wire        _newEngIrq_WIRE_2 = _engines_2_io_irqOut & ~_engines_2_io_wdogFault;", "  wire        _newEngIrq_WIRE_2 = _engines_2_io_irqOut;", "IRQ from a faulted engine"),
    ("control.sby", "prove", "MatchWireTop", "        & ~(_spi_io_cfgWrEn & _spi_io_cfgWrAddr == 8'h7 ? _spi_io_cfgWrData[3:0] : 4'h0)", "        & ~(_spi_io_cfgWrEn & _spi_io_cfgWrAddr == 8'h6 ? _spi_io_cfgWrData[3:0] : 4'h0)", "ClearSticky clears IRQs"),
    ("control.sby", "prove", "MatchWireTop", "    _spi_io_cfgWrData[6] & _spi_io_cfgWrData[4] & _spi_io_cfgWrData[5];", "    _spi_io_cfgWrData[6];", "merge_all without the pair merges"),
    ("control.sby", "prove", "MatchWireTop", "else if (evCntEn & casez_tmp_15 & evCnt != 16'hFFFF)", "else if (evCntEn & casez_tmp_15)", "event counter wraps at 0xFFFF"),
    ("control.sby", "prove", "MatchWireTop", "if (_spi_io_statusRdEn & _statusVal_T_31)\n        spiTsHiLatch", "if (_spi_io_statusRdEn & _statusVal_T_41)\n        spiTsHiLatch", "timestamp latch on the wrong read"),
    ("control.sby", "prove", "MatchWireTop", "        spiEvHiLatch <= evCnt[15:8];", "        spiEvHiLatch <= evCnt[7:0];", "event-counter latch takes the low byte"),
    ("tcam.sby", "prove", "TcamBank", "  wire        _GEN_4 = io_wrEn & ~io_locked;", "  wire        _GEN_4 = io_wrEn;", "locked bank still written"),
    ("tcam.sby", "prove", "TcamBank", "if (_GEN_4 & io_wrIdx == 4'h9) begin", "if (_GEN_4 & io_wrIdx[2:0] == 3'h1) begin", "slot 9 aliased"),
    ("tcam_equiv.ys", None, "TcamBank", "(_GEN ? (h ? actReg_0 : actReg_1) : h_2 ? actReg_2 : actReg_3)", "(_GEN ? (h ? actReg_1 : actReg_0) : h_2 ? actReg_2 : actReg_3)", "priority swapped between rules 0 and 1"),
    # New control.sby theorems: FlushFifo & OffEvPinSel
    ("control.sby", "prove", "MatchWireTop", "  wire        flushFifoEn = _spi_io_cfgWrEn & _spi_io_cfgWrAddr == 8'h8;", "  wire        flushFifoEn = _spi_io_cfgWrEn & _spi_io_cfgWrAddr == 8'h9;", "FlushFifo on wrong address"),
    ("control.sby", "prove", "MatchWireTop", "      ev0PinSel_0 <= 4'hD;", "      ev0PinSel_0 <= 4'h0;", "E0 ev0PinSel resets to pin 0 instead of evBus"),
    ("control.sby", "prove", "MatchWireTop", "        ev0PinSel_2 <= _spi_io_cfgWrData[3:0];", "        ev0PinSel_2 <= _spi_io_cfgWrData[7:4];", "E2 ev0PinSel writes wrong nibble"),
    ("control.sby", "prove", "MatchWireTop", "      evBus_6 <= _engines_3_io_ev0Out;", "      evBus_6 <= _engines_3_io_ev1Out;", "evBus channel 6 swapped with 7"),
    # New engine_core.sby theorems on EngineDatapath / EngineDatapath_1
    ("engine_core.sby", "e0_prove", "EngineDatapath", "  wire        shiftInBit = io_nrziRxMode ? _shiftInBit_T : io_inA;", "  wire        shiftInBit = io_nrziRxMode ? ~_shiftInBit_T : io_inA;", "E0 NRZI shift input inverted"),
    ("engine_core.sby", "e0_prove", "EngineDatapath", "      casez_tmp_0 = timerZeroReg ? timer : timer - 16'h1;", "      casez_tmp_0 = timer - 16'h1;", "E0 timer underflows past zero"),
    ("engine_core.sby", "e0_prove", "EngineDatapath", "  wire        srNextOutBit = io_msbFirst ? casez_tmp[7] : casez_tmp[0];", "  wire        srNextOutBit = io_msbFirst ? sr[7] : sr[0];", "E0 outA/B skips srNext forwarding"),
    ("engine_core.sby", "e0_prove", "EngineDatapath", "      wdogFaultReg <= ~_GEN & wdogTrip | ~io_clearSticky & wdogFaultReg;", "      wdogFaultReg <= ~io_clearSticky & wdogFaultReg;", "E0 watchdog fault never latches"),
    ("engine_core.sby", "e1_prove", "EngineDatapath_1", "        tsHiLatch <= io_timestamp[15:8];", "        tsHiLatch <= io_timestamp[7:0];", "E1-E3 tsHiLatch captures low byte"),
    ("engine_core.sby", "e1_prove", "EngineDatapath_1", "     io_phaseKeyMode ? outCValReg : _shiftInBit_T,", "     io_phaseKeyMode ? _shiftInBit_T : outCValReg,", "E1-E3 phaseKeyMode swapped"),
    ("engine_core.sby", "e1_prove", "EngineDatapath_1", "      if (_GEN_0)\n        state <= 5'h0;", "      if (wdogFaultReg)\n        state <= 5'h0;", "E1-E3 halt leaves state nonzero"),
]


def mutate(src, module, old, new):
    m = re.search(r"^module %s\(.*?^endmodule" % re.escape(module), src, re.S | re.M)
    body = m.group(0)
    if old not in body:
        raise SystemExit(f"pattern not found in {module}: {old!r}")
    return src[:m.start()] + body.replace(old, new, 1) + src[m.end():]


def as_bmc(sby_text, depth):
    """The same harness, run as a bounded check from reset instead of k-induction."""
    out = re.sub(r"^prove: mode prove$", "prove: mode bmc", sby_text, flags=re.M)
    out = re.sub(r"^prove: depth \d+$", f"prove: depth {depth}", out, flags=re.M)
    out = re.sub(r"^smtbmc (?:z3|yices)$", f"smtbmc {SOLVER}", out, flags=re.M)
    if out.count("mode bmc") != 1 or f"depth {depth}" not in out:
        raise SystemExit("no 'prove: mode prove' / 'prove: depth' options to rewrite")
    return out


def sby(work, proof, task):
    try:
        r = subprocess.run(["sby", "-f", proof, task], cwd=work, capture_output=True, text=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        return "TIMEOUT"
    for status in ("PASS", "FAIL", "UNKNOWN"):
        if f"DONE ({status}" in r.stdout:
            return status
    return "ERROR"


def run(proof, task, module, old, new, what=""):
    src = open(SRC).read()
    d = tempfile.mkdtemp(prefix="mutant_")
    try:
        work = os.path.join(d, "formal", "silicon")
        os.makedirs(work)
        os.makedirs(os.path.join(d, "src"))
        for f in os.listdir(HERE):
            if f.endswith((".sv", ".sby", ".ys")):
                shutil.copy(os.path.join(HERE, f), work)
        shutil.copy(os.path.join(HERE, "../tcam_bank_equiv.sv"), os.path.join(d, "formal"))
        open(os.path.join(d, "src", "MatchWireTop.v"), "w").write(mutate(src, module, old, new))
        if proof.endswith(".ys"):
            # equivalence checking: a failure is a concrete counterexample over all inputs
            r = subprocess.run(["yosys", "-q", "-s", proof], cwd=work, capture_output=True, text=True)
            if r.returncode == 0:
                return "MISSED"
            return "caught" if "unproven $equiv cells" in r.stdout + r.stderr else "ERROR"
        harness = re.search(r"^(\S+_formal\.sv)$", open(os.path.join(work, proof)).read(), re.M).group(1)
        path = os.path.join(work, harness)
        original = open(path).read()
        if what in HINTS:
            k = original.rindex("`endif")
            open(path, "w").write(original[:k] + HINTS[what] + original[k:])
        bmc = "bmc_" + proof
        with open(os.path.join(work, bmc), "w") as fh:
            fh.write(as_bmc(open(os.path.join(work, proof)).read(), DEEP.get(what, BMC_DEPTH[proof])))
        b = sby(work, bmc, task) if what not in DEEP_ONLY else "PASS"
        if b == "FAIL":
            return "caught"
        if b != "PASS":
            return "ERROR" if b != "TIMEOUT" else "ERROR (bmc timeout)"
        open(path, "w").write(original)            # the unbounded proof runs without hints
        p = sby(work, proof, task)
        weak = "deep" if what in DEEP_ONLY else "weak"
        return {"PASS": "MISSED", "FAIL": weak, "UNKNOWN": weak}.get(p, "ERROR")
    finally:
        shutil.rmtree(d)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("-j", "--jobs", type=int, default=os.cpu_count() or 1)
    ap.add_argument("-k", "--filter", default="", help="only mutants whose proof or description contains this")
    args = ap.parse_args()
    todo = [m for m in MUTANTS if args.filter in m[0] or args.filter in m[5]]
    print(f"{len(todo)} mutants, bounded checks with {SOLVER}, {args.jobs} at a time", flush=True)
    with ThreadPoolExecutor(args.jobs) as pool:
        results = list(pool.map(lambda m: run(*m[:5], what=m[5]), todo))
    for (proof, task, module, old, new, what), result in zip(todo, results):
        print(f"{result:7s} {proof:14s} {module:18s} {what}")
    counts = {r: results.count(r) for r in sorted(set(results))}
    print(f"\n{counts.get('caught', 0)}/{len(todo)} mutants caught with a counterexample from reset; {counts}")
    for what, why in DEEP_ONLY.items():
        if any(m[5] == what for m in todo):
            print(f"deep: {what}: {why}")
    ok = counts.get("caught", 0) + counts.get("deep", 0) == len(todo)
    sys.exit(0 if ok else 1)
