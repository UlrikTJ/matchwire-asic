# Generates formal/silicon/crossbar_formal.sv (port lists are long, so they are generated).
E = 4
L = []
w = L.append
w("""// Universal proof of the pin crossbar and its safety guards, as taped out
// (PinCrossbarSafety in src/MatchWireTop.v, 4 engines). Every pin and every engine input is
// checked against a spec written from the select tables, for all select values, all open-drain
// masks and all engine drive values:
//
//   * uio[p], p = 0..7: source table (12 engine channels, const 0, const 1, two undriven slots),
//     then the open-drain guard: with od_mask[p] set the pin never drives high, and only pulls
//     low when the source drives 0 with its enable on
//   * uo_out[k], k = 0..5: push-pull, outputs 0 whenever its source is undriven
//   * engine inputs A and B, all 4 engines: synchronized pin 0..12, const 0 (13), const 1 (14),
//     0 (15); rise/fall strobes come from the same pin and are 0 for the constant selects
//   * every input goes through exactly two flops (reset to 0), edges compare against a third
//
// The synchronizer depth is pinned down by comparing with the harness's own three-stage delay
// line. The first and third flop stages are exposed (Yosys `expose`) only so that k-induction
// closes in one step.
`default_nettype none

module crossbar_formal (
    input wire clock,
    input wire reset,
    input wire [4:0] io_protoUiIn,
    input wire [7:0] io_protoUioIn,
    input wire [7:0] io_odMask,""")
for p in range(8): w(f"    input wire [3:0] io_uioOutSel_{p},")
for k in range(6): w(f"    input wire [3:0] io_uoOutSel_{k},")
for e in range(E): w(f"    input wire [3:0] io_inASel_{e},\n    input wire [3:0] io_inBSel_{e},")
for ch in "ABC":
    for e in range(E): w(f"    input wire io_engOut{ch}_{e}_v,\n    input wire io_engOut{ch}_{e}_oe,")
L[-1] = L[-1].rstrip(",")
w(");")
w("  wire [5:0] io_protoUoOut;\n  wire [7:0] io_uioOut, io_uioOe;\n  wire [12:0] io_syncPins, sync1, prev;")
for io in ["A", "B"]:
    for kind in ["", "Rise", "Fall"]:
        w(f"  wire [{E-1}:0] in{io}{kind};")
w("  PinCrossbarSafety dut (")
w("      .clock(clock), .reset(reset), .io_protoUiIn(io_protoUiIn), .io_protoUioIn(io_protoUioIn),")
w("      .io_protoUoOut(io_protoUoOut), .io_uioOut(io_uioOut), .io_uioOe(io_uioOe), .io_odMask(io_odMask),")
w("      " + ", ".join(f".io_uioOutSel_{p}(io_uioOutSel_{p})" for p in range(8)) + ",")
w("      " + ", ".join(f".io_uoOutSel_{k}(io_uoOutSel_{k})" for k in range(6)) + ",")
w("      " + ", ".join(f".io_inASel_{e}(io_inASel_{e}), .io_inBSel_{e}(io_inBSel_{e})" for e in range(E)) + ",")
for ch in "ABC":
    w("      " + ", ".join(f".io_engOut{ch}_{e}_v(io_engOut{ch}_{e}_v), .io_engOut{ch}_{e}_oe(io_engOut{ch}_{e}_oe)" for e in range(E)) + ",")
for io in ["A", "B"]:
    for kind in ["", "Rise", "Fall"]:
        w("      " + ", ".join(f".io_engIn{io}{kind}_{e}(in{io}{kind}[{e}])" for e in range(E)) + ",")
w("      .io_syncPins(io_syncPins), .sync1(sync1), .prev(prev)\n  );")
w("""
`ifdef FORMAL
  reg f_init = 1'b1;
  always @(posedge clock) f_init <= 1'b0;
  always @(*) if (f_init) assume (reset);
  wire chk = !f_init && !reset;

  // ---------------- Spec: source pool ----------------
  // slot 3e+0 = engine e out A, 3e+1 = out B, 3e+2 = out C, 12 = const 0, 13 = const 1, 14/15 = undriven
  wire [15:0] src_v, src_oe;""")
for e in range(E):
    for i, ch in enumerate("ABC"):
        w(f"  assign src_v[{3*e+i}] = io_engOut{ch}_{e}_v;  assign src_oe[{3*e+i}] = io_engOut{ch}_{e}_oe;")
w("""  assign src_v[12] = 1'b0;  assign src_oe[12] = 1'b1;
  assign src_v[13] = 1'b1;  assign src_oe[13] = 1'b1;
  assign src_v[15:14] = 2'b00;  assign src_oe[15:14] = 2'b00;

  wire [3:0] uio_sel [0:7];
  wire [3:0] uo_sel [0:5];""")
for p in range(8): w(f"  assign uio_sel[{p}] = io_uioOutSel_{p};")
for k in range(6): w(f"  assign uo_sel[{k}] = io_uoOutSel_{k};")
w("""  wire [3:0] a_sel [0:3];
  wire [3:0] b_sel [0:3];""")
for e in range(E): w(f"  assign a_sel[{e}] = io_inASel_{e};  assign b_sel[{e}] = io_inBSel_{e};")
w("""
  // ---------------- Spec: input synchronizers ----------------
  reg [12:0] d1 = 13'd0, d2 = 13'd0, d3 = 13'd0;
  always @(posedge clock) begin
    if (reset) begin d1 <= 0; d2 <= 0; d3 <= 0; end
    else begin d1 <= {io_protoUiIn, io_protoUioIn}; d2 <= d1; d3 <= d2; end
  end
  wire [12:0] s_rise = d2 & ~d3;
  wire [12:0] s_fall = ~d2 & d3;

  function automatic sel_level(input [3:0] sel, input [12:0] v);
    sel_level = (sel <= 4'd12) ? v[sel] : (sel == 4'd14);
  endfunction
  function automatic sel_edge(input [3:0] sel, input [12:0] v);
    sel_edge = (sel <= 4'd12) ? v[sel] : 1'b0;
  endfunction

  integer p, k, e;
  always @(*) if (chk) begin
    assert (io_syncPins == d2);
    assert (sync1 == d1 && prev == d3);   // proof aid
    // bidirectional uio pins with the open-drain guard
    for (p = 0; p < 8; p = p + 1) begin
      if (io_odMask[p]) begin
        assert (io_uioOut[p] == 1'b0);
        assert (io_uioOe[p] == (src_oe[uio_sel[p]] && !src_v[uio_sel[p]]));
      end else begin
        assert (io_uioOut[p] == src_v[uio_sel[p]]);
        assert (io_uioOe[p] == src_oe[uio_sel[p]]);
      end
    end
    // push-pull uo_out pins
    for (k = 0; k < 6; k = k + 1)
      assert (io_protoUoOut[k] == (src_oe[uo_sel[k]] ? src_v[uo_sel[k]] : 1'b0));
    // engine inputs
    for (e = 0; e < 4; e = e + 1) begin
      assert (inA[e] == sel_level(a_sel[e], d2));
      assert (inARise[e] == sel_edge(a_sel[e], s_rise));
      assert (inAFall[e] == sel_edge(a_sel[e], s_fall));
      assert (inB[e] == sel_level(b_sel[e], d2));
      assert (inBRise[e] == sel_edge(b_sel[e], s_rise));
      assert (inBFall[e] == sel_edge(b_sel[e], s_fall));
    end
  end

  // ---------------- Covers ----------------
  always @(*) if (chk) begin
    cover (io_odMask[7] && io_uioOe[7] && !io_uioOut[7]);   // open-drain pull-low on the last pin
    cover (inARise[3] && a_sel[3] == 4'd12);                // edge on the last pin, last engine
    cover (inB[2] && b_sel[2] == 4'd14);                    // const-1 input
  end
`endif
endmodule

`default_nettype wire""")
if __name__ == "__main__":
    out_path = __import__("os").path.join(__import__("os").path.dirname(__file__), "crossbar_formal.sv")
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(L) + "\n")
