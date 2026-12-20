#!/usr/bin/env python3
"""Mutation check for the silicon-level proofs.

Each mutant is one small textual change to a module in a copy of src/MatchWireTop.v (a wrong
constant, a dropped guard, an off-by-one select). For every mutant the matching proof is re-run
and must FAIL; a mutant that still passes means the proof has a blind spot.

Run from formal/silicon with sby, yosys and z3 on PATH:  python3 run_mutants.py
Takes a few minutes. Not part of CI.
"""
import os, re, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "../../src/MatchWireTop.v")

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
    ("crc.sby", "e0_prove", "EngineDatapath", "32'hEDB88320", "32'hEDB88321", "wrong CRC-32 polynomial"),
    ("crc.sby", "e0_prove", "EngineDatapath", "io_action[25:24] == 2'h0 & io_crc32Mode & io_action[19:17] == 3'h6", "io_action[25:24] == 2'h0 & io_crc32Mode & io_action[19:17] == 3'h7", "CRC-32 readout shifts on the wrong op"),
    ("crc.sby", "e0_prove", "EngineDatapath", "casez_tmp_4 = io_crc32Mode ? {32{io_crcInitOnes}} : {16'h0, {16{io_crcInitOnes}}};", "casez_tmp_4 = {32{io_crcInitOnes}};", "CRC-16 reset sets upper bits"),
    ("control.sby", "prove", "MatchWireTop", "    .io_locked     (merge01 ? runEn[0] : runEn[1]),", "    .io_locked     (runEn[1]),", "bank 1 unlocked under a running 2x24 E0"),
    ("control.sby", "prove", "MatchWireTop", "    .io_locked     (gAllReg ? runEn[0] : merge23 ? runEn[2] : runEn[3]),", "    .io_locked     (gAllReg ? runEn[0] : runEn[3]),", "bank 3 unlocked under a running 2x24 E2"),
    ("control.sby", "prove", "MatchWireTop", "& (_badGAll_T_1 | runEn[1] & _spi_io_cfgWrData[1] | _spi_io_cfgWrData[4] & runEn[1])", "& (runEn[1] & _spi_io_cfgWrData[1] | _spi_io_cfgWrData[4] & runEn[1])", "merge01 allowed under running E0"),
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
]


def mutate(src, module, old, new):
    m = re.search(r"^module %s\(.*?^endmodule" % re.escape(module), src, re.S | re.M)
    body = m.group(0)
    if old not in body:
        raise SystemExit(f"pattern not found in {module}: {old!r}")
    return src[:m.start()] + body.replace(old, new, 1) + src[m.end():]


def run(proof, task, module, old, new):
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
            r = subprocess.run(["yosys", "-q", "-s", proof], cwd=work, capture_output=True, text=True)
            return r.returncode != 0
        r = subprocess.run(["sby", "-f", proof, task], cwd=work, capture_output=True, text=True)
        return "DONE (PASS" not in r.stdout
    finally:
        shutil.rmtree(d)


if __name__ == "__main__":
    missed = 0
    for proof, task, module, old, new, what in MUTANTS:
        caught = run(proof, task, module, old, new)
        missed += not caught
        print(f"{'caught' if caught else 'MISSED':7s} {proof:14s} {module:18s} {what}", flush=True)
    print(f"\n{len(MUTANTS) - missed}/{len(MUTANTS)} mutants caught")
    sys.exit(1 if missed else 0)
