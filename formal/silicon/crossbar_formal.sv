// Universal proof of the pin crossbar and its safety guards, as taped out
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
    input wire [7:0] io_odMask,
    input wire [3:0] io_uioOutSel_0,
    input wire [3:0] io_uioOutSel_1,
    input wire [3:0] io_uioOutSel_2,
    input wire [3:0] io_uioOutSel_3,
    input wire [3:0] io_uioOutSel_4,
    input wire [3:0] io_uioOutSel_5,
    input wire [3:0] io_uioOutSel_6,
    input wire [3:0] io_uioOutSel_7,
    input wire [3:0] io_uoOutSel_0,
    input wire [3:0] io_uoOutSel_1,
    input wire [3:0] io_uoOutSel_2,
    input wire [3:0] io_uoOutSel_3,
    input wire [3:0] io_uoOutSel_4,
    input wire [3:0] io_uoOutSel_5,
    input wire [3:0] io_inASel_0,
    input wire [3:0] io_inBSel_0,
    input wire [3:0] io_inASel_1,
    input wire [3:0] io_inBSel_1,
    input wire [3:0] io_inASel_2,
    input wire [3:0] io_inBSel_2,
    input wire [3:0] io_inASel_3,
    input wire [3:0] io_inBSel_3,
    input wire io_engOutA_0_v,
    input wire io_engOutA_0_oe,
    input wire io_engOutA_1_v,
    input wire io_engOutA_1_oe,
    input wire io_engOutA_2_v,
    input wire io_engOutA_2_oe,
    input wire io_engOutA_3_v,
    input wire io_engOutA_3_oe,
    input wire io_engOutB_0_v,
    input wire io_engOutB_0_oe,
    input wire io_engOutB_1_v,
    input wire io_engOutB_1_oe,
    input wire io_engOutB_2_v,
    input wire io_engOutB_2_oe,
    input wire io_engOutB_3_v,
    input wire io_engOutB_3_oe,
    input wire io_engOutC_0_v,
    input wire io_engOutC_0_oe,
    input wire io_engOutC_1_v,
    input wire io_engOutC_1_oe,
    input wire io_engOutC_2_v,
    input wire io_engOutC_2_oe,
    input wire io_engOutC_3_v,
    input wire io_engOutC_3_oe
);
  wire [5:0] io_protoUoOut;
  wire [7:0] io_uioOut, io_uioOe;
  wire [12:0] io_syncPins, sync1, prev;
  wire [3:0] inA;
  wire [3:0] inARise;
  wire [3:0] inAFall;
  wire [3:0] inB;
  wire [3:0] inBRise;
  wire [3:0] inBFall;
  PinCrossbarSafety dut (
      .clock(clock), .reset(reset), .io_protoUiIn(io_protoUiIn), .io_protoUioIn(io_protoUioIn),
      .io_protoUoOut(io_protoUoOut), .io_uioOut(io_uioOut), .io_uioOe(io_uioOe), .io_odMask(io_odMask),
      .io_uioOutSel_0(io_uioOutSel_0), .io_uioOutSel_1(io_uioOutSel_1), .io_uioOutSel_2(io_uioOutSel_2), .io_uioOutSel_3(io_uioOutSel_3), .io_uioOutSel_4(io_uioOutSel_4), .io_uioOutSel_5(io_uioOutSel_5), .io_uioOutSel_6(io_uioOutSel_6), .io_uioOutSel_7(io_uioOutSel_7),
      .io_uoOutSel_0(io_uoOutSel_0), .io_uoOutSel_1(io_uoOutSel_1), .io_uoOutSel_2(io_uoOutSel_2), .io_uoOutSel_3(io_uoOutSel_3), .io_uoOutSel_4(io_uoOutSel_4), .io_uoOutSel_5(io_uoOutSel_5),
      .io_inASel_0(io_inASel_0), .io_inBSel_0(io_inBSel_0), .io_inASel_1(io_inASel_1), .io_inBSel_1(io_inBSel_1), .io_inASel_2(io_inASel_2), .io_inBSel_2(io_inBSel_2), .io_inASel_3(io_inASel_3), .io_inBSel_3(io_inBSel_3),
      .io_engOutA_0_v(io_engOutA_0_v), .io_engOutA_0_oe(io_engOutA_0_oe), .io_engOutA_1_v(io_engOutA_1_v), .io_engOutA_1_oe(io_engOutA_1_oe), .io_engOutA_2_v(io_engOutA_2_v), .io_engOutA_2_oe(io_engOutA_2_oe), .io_engOutA_3_v(io_engOutA_3_v), .io_engOutA_3_oe(io_engOutA_3_oe),
      .io_engOutB_0_v(io_engOutB_0_v), .io_engOutB_0_oe(io_engOutB_0_oe), .io_engOutB_1_v(io_engOutB_1_v), .io_engOutB_1_oe(io_engOutB_1_oe), .io_engOutB_2_v(io_engOutB_2_v), .io_engOutB_2_oe(io_engOutB_2_oe), .io_engOutB_3_v(io_engOutB_3_v), .io_engOutB_3_oe(io_engOutB_3_oe),
      .io_engOutC_0_v(io_engOutC_0_v), .io_engOutC_0_oe(io_engOutC_0_oe), .io_engOutC_1_v(io_engOutC_1_v), .io_engOutC_1_oe(io_engOutC_1_oe), .io_engOutC_2_v(io_engOutC_2_v), .io_engOutC_2_oe(io_engOutC_2_oe), .io_engOutC_3_v(io_engOutC_3_v), .io_engOutC_3_oe(io_engOutC_3_oe),
      .io_engInA_0(inA[0]), .io_engInA_1(inA[1]), .io_engInA_2(inA[2]), .io_engInA_3(inA[3]),
      .io_engInARise_0(inARise[0]), .io_engInARise_1(inARise[1]), .io_engInARise_2(inARise[2]), .io_engInARise_3(inARise[3]),
      .io_engInAFall_0(inAFall[0]), .io_engInAFall_1(inAFall[1]), .io_engInAFall_2(inAFall[2]), .io_engInAFall_3(inAFall[3]),
      .io_engInB_0(inB[0]), .io_engInB_1(inB[1]), .io_engInB_2(inB[2]), .io_engInB_3(inB[3]),
      .io_engInBRise_0(inBRise[0]), .io_engInBRise_1(inBRise[1]), .io_engInBRise_2(inBRise[2]), .io_engInBRise_3(inBRise[3]),
      .io_engInBFall_0(inBFall[0]), .io_engInBFall_1(inBFall[1]), .io_engInBFall_2(inBFall[2]), .io_engInBFall_3(inBFall[3]),
      .io_syncPins(io_syncPins), .sync1(sync1), .prev(prev)
  );

`ifdef FORMAL
  reg f_init = 1'b1;
  always @(posedge clock) f_init <= 1'b0;
  always @(*) if (f_init) assume (reset);
  wire chk = !f_init && !reset;

  // ---------------- Spec: source pool ----------------
  // slot 3e+0 = engine e out A, 3e+1 = out B, 3e+2 = out C, 12 = const 0, 13 = const 1, 14/15 = undriven
  wire [15:0] src_v, src_oe;
  assign src_v[0] = io_engOutA_0_v;  assign src_oe[0] = io_engOutA_0_oe;
  assign src_v[1] = io_engOutB_0_v;  assign src_oe[1] = io_engOutB_0_oe;
  assign src_v[2] = io_engOutC_0_v;  assign src_oe[2] = io_engOutC_0_oe;
  assign src_v[3] = io_engOutA_1_v;  assign src_oe[3] = io_engOutA_1_oe;
  assign src_v[4] = io_engOutB_1_v;  assign src_oe[4] = io_engOutB_1_oe;
  assign src_v[5] = io_engOutC_1_v;  assign src_oe[5] = io_engOutC_1_oe;
  assign src_v[6] = io_engOutA_2_v;  assign src_oe[6] = io_engOutA_2_oe;
  assign src_v[7] = io_engOutB_2_v;  assign src_oe[7] = io_engOutB_2_oe;
  assign src_v[8] = io_engOutC_2_v;  assign src_oe[8] = io_engOutC_2_oe;
  assign src_v[9] = io_engOutA_3_v;  assign src_oe[9] = io_engOutA_3_oe;
  assign src_v[10] = io_engOutB_3_v;  assign src_oe[10] = io_engOutB_3_oe;
  assign src_v[11] = io_engOutC_3_v;  assign src_oe[11] = io_engOutC_3_oe;
  assign src_v[12] = 1'b0;  assign src_oe[12] = 1'b1;
  assign src_v[13] = 1'b1;  assign src_oe[13] = 1'b1;
  assign src_v[15:14] = 2'b00;  assign src_oe[15:14] = 2'b00;

  wire [3:0] uio_sel [0:7];
  wire [3:0] uo_sel [0:5];
  assign uio_sel[0] = io_uioOutSel_0;
  assign uio_sel[1] = io_uioOutSel_1;
  assign uio_sel[2] = io_uioOutSel_2;
  assign uio_sel[3] = io_uioOutSel_3;
  assign uio_sel[4] = io_uioOutSel_4;
  assign uio_sel[5] = io_uioOutSel_5;
  assign uio_sel[6] = io_uioOutSel_6;
  assign uio_sel[7] = io_uioOutSel_7;
  assign uo_sel[0] = io_uoOutSel_0;
  assign uo_sel[1] = io_uoOutSel_1;
  assign uo_sel[2] = io_uoOutSel_2;
  assign uo_sel[3] = io_uoOutSel_3;
  assign uo_sel[4] = io_uoOutSel_4;
  assign uo_sel[5] = io_uoOutSel_5;
  wire [3:0] a_sel [0:3];
  wire [3:0] b_sel [0:3];
  assign a_sel[0] = io_inASel_0;  assign b_sel[0] = io_inBSel_0;
  assign a_sel[1] = io_inASel_1;  assign b_sel[1] = io_inBSel_1;
  assign a_sel[2] = io_inASel_2;  assign b_sel[2] = io_inBSel_2;
  assign a_sel[3] = io_inASel_3;  assign b_sel[3] = io_inBSel_3;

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

`default_nettype wire
