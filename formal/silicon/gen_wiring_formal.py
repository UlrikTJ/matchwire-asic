#!/usr/bin/env python3
"""Generates wiring_formal.sv: the top level's register map and wiring, on src/MatchWireTop.v.

The other silicon proofs each check one module, or the top level's lock and interrupt logic. This
one checks what connects them. wiring.sby removes all ten submodules (SPI decoder, crossbar, four
TCAM banks, four engines) with Yosys `expose -evert`, which turns every submodule port into a port
of the top level: the submodules' outputs become free inputs that can take any value on any cycle,
and their inputs become outputs the harness can check.

SPEC below gives the expected value of every submodule input, written from the register tables in
docs/ARCHITECTURE.md. The generator stops if a submodule input or a chip output has no entry, so
no connection can be left out by accident.
"""
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "../../src/MatchWireTop.v"), "r", encoding="utf-8") as _fh:
    SRC = _fh.read()

INSTANCES = ([("spi", "HostSpiSlave"), ("crossbar", "PinCrossbarSafety")]
             + [(f"banks_{b}", "TcamBank") for b in range(4)]
             + [("engines_0", "EngineDatapath")] + [(f"engines_{e}", "EngineDatapath_1") for e in (1, 2, 3)])


def ports(module):
    hdr = re.search(r"^module %s\((.*?)\);" % module, SRC, re.S | re.M).group(1)
    out, d, w = [], None, ""
    for line in hdr.split("\n"):
        line = line.strip().rstrip(",")
        if not line:
            continue
        m = re.match(r"(input|output)\s*(\[\d+:\d+\])?\s*(\w+)$", line)
        if m:
            d, w, name = m.group(1), m.group(2) or "", m.group(3)
        else:
            name = line
        out.append((d, w, name))
    return out


# Registers of the top level the harness can see: name, width. control.sby proves how the first
# group changes; the rest are tied to the spec registers below.
EXPOSED = [
    ("runEn", "[3:0]"), ("merge01", ""), ("merge23", ""), ("gAllReg", ""),
    ("writeLockedErr", ""), ("engIrqSticky", "[3:0]"), ("hostIrqReg", ""),
    ("evCnt", "[15:0]"), ("spiEvHiLatch", "[7:0]"), ("spiTsHiLatch", "[7:0]"), ("timestamp", "[15:0]"),
]
EXPOSED += [(f"evBus_{k}", "") for k in range(8)]
EXPOSED += [(f"ev{i}PinSel_{e}", "[3:0]") for i in (0, 1) for e in range(4)]
EXPOSED += [(f"evIn{i}Sel_{e}", "[2:0]") for i in (0, 1) for e in range(4)]

# Writable config registers that hold a value: address -> (bits that exist, reset value)
REGS = {0x01: (0xFF, 0x00), 0x02: (0xFF, 0x21), 0x03: (0xFF, 0x10), 0x04: (0x0F, 0x00)}
REGS.update({a: (0x0F, 0x0E) for a in range(0x10, 0x1E)})
for _e in range(4):
    for _off in range(0x0C):
        _reset = {0x06: 0xDD, 0x0B: 0xDD}.get(_off, 0x00)
        REGS[0x40 + 0x10 * _e + _off] = (0x0F if _off == 0x0A else 0xFF, _reset)


def r(addr, hi=7, lo=0):
    assert addr in REGS, hex(addr)
    return f"r{addr:02X}" if (hi, lo) == (7, 0) else (f"r{addr:02X}[{hi}]" if hi == lo else f"r{addr:02X}[{hi}:{lo}]")


SPEC, WHEN = {}, {}


def spec(inst, port, expr, when=None):
    assert (inst, port) not in SPEC, (inst, port)
    SPEC[(inst, port)] = expr
    if when:
        WHEN[(inst, port)] = when


for _i, _m in INSTANCES:
    spec(_i, "reset", "reset")

# ---- SPI decoder ----
spec("spi", "io_sclk", "io_ui_in[0]")
spec("spi", "io_csN", "io_ui_in[1]")
spec("spi", "io_mosi", "io_ui_in[2]")
spec("spi", "io_rxPopData", "s_pop")
spec("spi", "io_statusData", "s_status")

# ---- crossbar ----
spec("crossbar", "io_protoUiIn", "io_ui_in[7:3]")
spec("crossbar", "io_protoUioIn", "io_uio_in")
spec("crossbar", "io_odMask", r(0x01))
for _p in range(8):
    spec("crossbar", f"io_uioOutSel_{_p}", r(0x10 + _p, 3, 0))
for _k in range(6):
    spec("crossbar", f"io_uoOutSel_{_k}", r(0x18 + _k, 3, 0))
for _e in range(4):
    _b = 0x40 + 0x10 * _e
    spec("crossbar", f"io_inASel_{_e}", r(_b + 6, 3, 0))
    spec("crossbar", f"io_inBSel_{_e}", r(_b + 6, 7, 4))
    for _x in "ABC":
        for _s in ("v", "oe"):
            spec("crossbar", f"io_engOut{_x}_{_e}_{_s}", f"engines_{_e}_io_out{_x}_{_s}")

# ---- TCAM banks: key and lock come from the bank's owner ----
_OWN = {0: "2'd0", 1: "(merge01 ? 2'd0 : 2'd1)", 2: "(gAllReg ? 2'd0 : 2'd2)",
        3: "(gAllReg ? 2'd0 : merge23 ? 2'd2 : 2'd3)"}
for _b in range(4):
    spec(f"banks_{_b}", "io_liveKey", f"s_key[{_OWN[_b]}]")
    spec(f"banks_{_b}", "io_locked", f"runEn[{_OWN[_b]}]")
    spec(f"banks_{_b}", "io_wrEn", f"spi_io_ruleWrEn && spi_io_ruleWrIdx[5:4] == 2'd{_b}")
    spec(f"banks_{_b}", "io_wrIdx", "spi_io_ruleWrIdx[3:0]")
    spec(f"banks_{_b}", "io_wrData", "spi_io_ruleWrData")

# ---- engines ----
for _e in range(4):
    _i, _b = f"engines_{_e}", 0x40 + 0x10 * _e
    spec(_i, "io_runEn", f"runEn[{_e}]")
    spec(_i, "io_hit", f"s_hit[{_e}]")
    spec(_i, "io_action", f"s_act[{_e}]", when=f"s_hit[{_e}]")       # the action only matters on a hit
    for _x in "AB":
        for _s in ("", "Rise", "Fall"):
            spec(_i, f"io_in{_x}{_s}", f"crossbar_io_engIn{_x}{_s}_{_e}")
    spec(_i, "io_evIn", "{" + f"s_route({r(_b + 0xB, 7, 4)}, {r(_b + 7, 5, 3)}), s_route({r(_b + 0xB, 3, 0)}, {r(_b + 7, 2, 0)})" + "}")
    spec(_i, "io_t0", "{" + f"{r(_b + 1)}, {r(_b)}" + "}")
    spec(_i, "io_t1", "{" + f"{r(_b + 3)}, {r(_b + 2)}" + "}")
    spec(_i, "io_nCfg", r(_b + 4, 3, 0))
    spec(_i, "io_auxCfg", r(_b + 4, 7, 4))
    spec(_i, "io_constCfg", r(_b + 5))
    spec(_i, "io_tsCaptureMode", r(_b + 7, 6, 6))
    spec(_i, "io_msbFirst", r(_b + 7, 7, 7))
    spec(_i, "io_wdogLimit", "{" + f"{r(_b + 9)}, {r(_b + 8)}" + "}")
    spec(_i, "io_srEqMode", r(_b + 0xA, 0, 0))
    spec(_i, "io_srEq7Bit", r(_b + 0xA, 1, 1))
    spec(_i, "io_nrziRxMode", r(_b + 0xA, 2, 2))
    spec(_i, "io_phaseKeyMode", r(_b + 0xA, 3, 3))
    spec(_i, "io_crcPoly", "{" + f"{r(0x03)}, {r(0x02)}" + "}")
    spec(_i, "io_crcInitOnes", r(0x04, 0, 0))
    spec(_i, "io_crcXorout", r(0x04, 1, 1))
    spec(_i, "io_crcReflect", r(0x04, 2, 2))
    if _e == 0:
        spec(_i, "io_crc32Mode", r(0x04, 3, 3))
    spec(_i, "io_clearSticky", "wr && wa == 8'h06")
    spec(_i, "io_timestamp", "s_ts")
    spec(_i, "io_hostTxPush", f"spi_io_txPushEn && spi_io_txPushEng == 2'd{_e}")
    spec(_i, "io_hostTxData", "spi_io_txPushData")
    spec(_i, "io_hostRxPop", f"spi_io_rxPopEn && spi_io_rxPopEng == 2'd{_e}")
    spec(_i, "io_flushTx", f"wr && wa == 8'h08 && wd[{_e}]")
    spec(_i, "io_flushRx", f"wr && wa == 8'h08 && wd[{4 + _e}]")

# ---- chip outputs ----
TOP_SPEC = {"io_uo_out": "{crossbar_io_protoUoOut, hostIrqReg, spi_io_miso}",
            "io_uio_out": "crossbar_io_uioOut", "io_uio_oe": "crossbar_io_uioOe"}


def check_complete():
    want = {(i, n) for i, m in INSTANCES for d, _, n in ports(m) if d == "input" and n != "clock"}
    if want != set(SPEC):
        raise SystemExit(f"submodule inputs without a spec: {sorted(want - set(SPEC))}; "
                         f"specs for ports that don't exist: {sorted(set(SPEC) - want)}")
    top = ports("MatchWireTop")
    if {n for d, _, n in top if d == "output"} != set(TOP_SPEC):
        raise SystemExit("chip outputs without a spec")
    body = SRC[SRC.index("module MatchWireTop("):]
    cells = re.findall(r"^  (\w+) (\w+) \(\n\s*\.clock\s*\(clock\)", body, re.M)
    if sorted((i, m) for m, i in cells) != sorted(INSTANCES):
        raise SystemExit(f"submodules changed, or one isn't clocked by the chip clock: {cells}")


def generate():
    free = [(w, f"{i}_{n}") for i, m in INSTANCES for d, w, n in ports(m) if d == "output"]
    seen = [(w, f"{i}_{n}") for i, m in INSTANCES for d, w, n in ports(m) if d == "input"]
    top = ports("MatchWireTop")
    L = ["// Register map and wiring of MatchWireTop as taped out (src/MatchWireTop.v).",
         "// Generated by gen_wiring_formal.py, which explains the method. Every input of every submodule",
         "// and every chip output is compared with its spec, on every cycle, for all submodule behaviour.",
         "`default_nettype none", "", "module wiring_formal ("]
    ins = [f"    input wire {w} {n}" for d, w, n in top if d == "input"]
    ins += [f"    input wire {w} {n}" for w, n in free]
    L += [",\n".join(ins), ");"]
    L += [f"  wire {w} {n};" for d, w, n in top if d == "output"]
    L += [f"  wire {w} {n};" for w, n in seen]
    L += [f"  wire {w} {n};" for n, w in EXPOSED]
    names = [n for _, _, n in top] + [n for _, n in free + seen] + [n for n, _ in EXPOSED]
    L += ["  MatchWireTop dut (", ",\n".join(f"      .{n}({n})" for n in names), "  );", ""]
    L.append("""`ifdef FORMAL
  reg f_init = 1'b1;
  always @(posedge clock) f_init <= 1'b0;
  always @(*) if (f_init) assume (reset);
  wire chk = !f_init && !reset;

  wire       wr = spi_io_cfgWrEn;
  wire [7:0] wa = spi_io_cfgWrAddr, wd = spi_io_cfgWrData;

  // ---------------- Spec: config registers ----------------""")
    for a, (mask, reset) in sorted(REGS.items()):
        L.append(f"  reg [7:0] r{a:02X} = 8'h{reset:02X};")
    L.append("  always @(posedge clock) begin\n    if (reset) begin")
    for a, (mask, reset) in sorted(REGS.items()):
        L.append(f"      r{a:02X} <= 8'h{reset:02X};")
    L.append("    end else if (wr) begin\n      case (wa)")
    for a, (mask, _) in sorted(REGS.items()):
        L.append(f"        8'h{a:02X}: r{a:02X} <= wd" + (";" if mask == 0xFF else f" & 8'h{mask:02X};"))
    L.append("        default: ;\n      endcase\n    end\n  end")
    L.append("""
  // ---------------- Spec: timestamp, event bus, event inputs ----------------
  reg [15:0] s_ts = 16'd0;
  reg [7:0]  s_bus = 8'd0;
  always @(posedge clock) begin
    s_ts  <= reset ? 16'd0 : s_ts + 16'd1;
    s_bus <= reset ? 8'd0 : {engines_3_io_ev1Out, engines_3_io_ev0Out, engines_2_io_ev1Out, engines_2_io_ev0Out,
                             engines_1_io_ev1Out, engines_1_io_ev0Out, engines_0_io_ev1Out, engines_0_io_ev0Out};
  end
  // 0-12 is a synchronized pin, anything above is the chosen event-bus channel
  function automatic s_route(input [3:0] psel, input [2:0] chan);
    s_route = (psel <= 4'd12) ? crossbar_io_syncPins[psel] : s_bus[chan];
  endfunction

  // ---------------- Spec: rule lookup across merged banks ----------------
  wire [19:0] s_key [0:3];
  assign s_key[0] = engines_0_io_liveKey;
  assign s_key[1] = engines_1_io_liveKey;
  assign s_key[2] = engines_2_io_liveKey;
  assign s_key[3] = engines_3_io_liveKey;
  wire [3:0]  b_hit = {banks_3_io_hit, banks_2_io_hit, banks_1_io_hit, banks_0_io_hit};
  wire [27:0] b_act [0:3];
  assign b_act[0] = banks_0_io_action;
  assign b_act[1] = banks_1_io_action;
  assign b_act[2] = banks_2_io_action;
  assign b_act[3] = banks_3_io_action;
  // which engine owns each bank
  wire [1:0] own [0:3];
  assign own[0] = 2'd0;
  assign own[1] = merge01 ? 2'd0 : 2'd1;
  assign own[2] = gAllReg ? 2'd0 : 2'd2;
  assign own[3] = gAllReg ? 2'd0 : merge23 ? 2'd2 : 2'd3;
  // an engine hits when any of its banks hits, and the lowest-numbered bank wins
  reg [3:0]  s_hit;
  reg [27:0] s_act [0:3];
  integer e, b;
  always @(*) begin
    for (e = 0; e < 4; e = e + 1) begin
      s_hit[e] = 1'b0;
      s_act[e] = 28'd0;
      for (b = 3; b >= 0; b = b - 1)
        if (own[b] == e[1:0] && b_hit[b]) begin
          s_hit[e] = 1'b1;
          s_act[e] = b_act[b];
        end
    end
  end

  // ---------------- Spec: host reads ----------------
  reg [7:0] s_pop, s_status;
  always @(*) begin
    case (spi_io_rxPopEng)
      2'd0: s_pop = engines_0_io_hostRxData;
      2'd1: s_pop = engines_1_io_hostRxData;
      2'd2: s_pop = engines_2_io_hostRxData;
      default: s_pop = engines_3_io_hostRxData;
    endcase
    case (spi_io_statusAddr)
      8'h00: s_status = {engines_3_io_wdogFault, engines_2_io_wdogFault, engines_1_io_wdogFault, engines_0_io_wdogFault, runEn};
      8'h01: s_status = {engines_3_io_rxValid, engines_2_io_rxValid, engines_1_io_rxValid, engines_0_io_rxValid,
                         engines_3_io_txReady, engines_2_io_txReady, engines_1_io_txReady, engines_0_io_txReady};
      8'h02: s_status = {writeLockedErr, 3'd0, engines_3_io_fifoErr, engines_2_io_fifoErr, engines_1_io_fifoErr, engines_0_io_fifoErr};
      8'h03: s_status = {3'd0, engines_0_io_stateOut};
      8'h04: s_status = 8'hA5;
      8'h05: s_status = {3'd0, engines_1_io_stateOut};
      8'h06: s_status = {3'd0, engines_2_io_stateOut};
      8'h07: s_status = {3'd0, engines_3_io_stateOut};
      8'h08: s_status = s_ts[7:0];
      8'h09: s_status = spiTsHiLatch;
      8'h0A: s_status = {4'd0, engIrqSticky};
      8'h0B: s_status = 8'h14;
      8'h0C: s_status = crossbar_io_syncPins[7:0];
      8'h0D: s_status = evCnt[7:0];
      8'h0E: s_status = spiEvHiLatch;
      default: s_status = 8'h00;
    endcase
  end

  // ---------------- Every submodule input ----------------
  always @(*) if (chk) begin""")
    for i, m in INSTANCES:
        L.append(f"    // {i} ({m})")
        for d, _, n in ports(m):
            if d == "input" and n != "clock":
                guard = f"if ({WHEN[(i, n)]}) " if (i, n) in WHEN else ""
                L.append(f"    {guard}assert ({i}_{n} == ({SPEC[(i, n)]}));")
    L.append("    // chip outputs")
    L += [f"    assert ({n} == {e});" for n, e in TOP_SPEC.items()]
    L.append("  end\n\n  // Proof aids: internal registers that only reach a port through a mux")
    L.append("  always @(*) if (chk) begin")
    L.append("    assert (timestamp == s_ts);")
    L.append("    assert (!gAllReg || (merge01 && merge23));")
    L += [f"    assert (evBus_{k} == s_bus[{k}]);" for k in range(8)]
    for e in range(4):
        base = 0x40 + 0x10 * e
        L.append(f"    assert (ev0PinSel_{e} == {r(base + 0xB, 3, 0)} && ev1PinSel_{e} == {r(base + 0xB, 7, 4)});")
        L.append(f"    assert (evIn0Sel_{e} == {r(base + 7, 2, 0)} && evIn1Sel_{e} == {r(base + 7, 5, 3)});")
    L.append("""  end

  always @(*) if (chk) begin
    cover (gAllReg && engines_0_io_hit && b_hit == 4'b1000 && engines_0_io_action == 28'h5A5A5A5);  // E0 hit from bank 3
    cover (merge23 && !gAllReg && engines_2_io_hit && !b_hit[2]);                                    // E2 hit from bank 3
    cover (engines_3_io_t1 == 16'hBEEF && engines_3_io_evIn == 2'b11);
    cover (spi_io_statusAddr == 8'h02 && spi_io_statusData == 8'h8F);
  end
`endif
endmodule

`default_nettype wire
""")
    return "\n".join(L)


if __name__ == "__main__":
    check_complete()
    text = generate()
    with open(os.path.join(HERE, "wiring_formal.sv"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    print(f"Wrote wiring_formal.sv ({text.count(chr(10))} lines, {len(SPEC)} submodule inputs checked)")
