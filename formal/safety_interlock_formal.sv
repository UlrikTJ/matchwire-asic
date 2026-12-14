`default_nettype none

module safety_interlock_formal (
    input wire       clock,
    input wire       reset,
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
    input wire       io_engOutA_0_v,
    input wire       io_engOutA_0_oe,
    input wire       io_engOutB_0_v,
    input wire       io_engOutB_0_oe,
    input wire       io_engOutC_0_v,
    input wire       io_engOutC_0_oe
);

  wire [5:0] io_protoUoOut;
  wire [7:0] io_uioOut;
  wire [7:0] io_uioOe;
  wire       io_engInA_0;
  wire       io_engInARise_0;
  wire       io_engInAFall_0;
  wire       io_engInB_0;
  wire       io_engInBRise_0;
  wire       io_engInBFall_0;

  PinCrossbarSafety dut (
      .clock          (clock),
      .reset          (reset),
      .io_protoUiIn   (io_protoUiIn),
      .io_protoUioIn  (io_protoUioIn),
      .io_protoUoOut  (io_protoUoOut),
      .io_uioOut      (io_uioOut),
      .io_uioOe       (io_uioOe),
      .io_odMask      (io_odMask),
      .io_uioOutSel_0 (io_uioOutSel_0),
      .io_uioOutSel_1 (io_uioOutSel_1),
      .io_uioOutSel_2 (io_uioOutSel_2),
      .io_uioOutSel_3 (io_uioOutSel_3),
      .io_uioOutSel_4 (io_uioOutSel_4),
      .io_uioOutSel_5 (io_uioOutSel_5),
      .io_uioOutSel_6 (io_uioOutSel_6),
      .io_uioOutSel_7 (io_uioOutSel_7),
      .io_uoOutSel_0  (io_uoOutSel_0),
      .io_uoOutSel_1  (io_uoOutSel_1),
      .io_uoOutSel_2  (io_uoOutSel_2),
      .io_uoOutSel_3  (io_uoOutSel_3),
      .io_uoOutSel_4  (io_uoOutSel_4),
      .io_uoOutSel_5  (io_uoOutSel_5),
      .io_inASel_0    (io_inASel_0),
      .io_inBSel_0    (io_inBSel_0),
      .io_engOutA_0_v (io_engOutA_0_v),
      .io_engOutA_0_oe(io_engOutA_0_oe),
      .io_engOutB_0_v (io_engOutB_0_v),
      .io_engOutB_0_oe(io_engOutB_0_oe),
      .io_engOutC_0_v (io_engOutC_0_v),
      .io_engOutC_0_oe(io_engOutC_0_oe),
      .io_engInA_0    (io_engInA_0),
      .io_engInARise_0(io_engInARise_0),
      .io_engInAFall_0(io_engInAFall_0),
      .io_engInB_0    (io_engInB_0),
      .io_engInBRise_0(io_engInBRise_0),
      .io_engInBFall_0(io_engInBFall_0)
  );

`ifdef FORMAL
  reg f_past_valid = 1'b0;
  always @(posedge clock) f_past_valid <= 1'b1;

  integer p;
  always @(*) begin
    if (!f_past_valid) assume (reset);

    // Unbypassable Pad-Edge Open-Drain Theorem across all 8 uio pins
    for (p = 0; p < 8; p = p + 1) begin
      if (io_odMask[p]) begin
        assert (!(io_uioOe[p] && io_uioOut[p]));
      end
    end

    // Push-pull dedicated output Hi-Z safely drives 0
    if (io_uoOutSel_0 >= 4'd14) assert (!io_protoUoOut[0]);
    if (io_uoOutSel_1 >= 4'd14) assert (!io_protoUoOut[1]);
    if (io_uoOutSel_2 >= 4'd14) assert (!io_protoUoOut[2]);
    if (io_uoOutSel_3 >= 4'd14) assert (!io_protoUoOut[3]);
    if (io_uoOutSel_4 >= 4'd14) assert (!io_protoUoOut[4]);
    if (io_uoOutSel_5 >= 4'd14) assert (!io_protoUoOut[5]);
  end

  always @(posedge clock) begin
    if (f_past_valid && $past(reset) && (io_inASel_0 <= 4'd12)) begin
      assert (!io_engInA_0);
      assert (!io_engInARise_0);
      assert (!io_engInAFall_0);
    end
    if (f_past_valid && $past(reset) && (io_inBSel_0 <= 4'd12)) begin
      assert (!io_engInB_0);
      assert (!io_engInBRise_0);
      assert (!io_engInBFall_0);
    end

    // Cover an open-drain pin transitioning between drive-0 and Hi-Z while engine requests DRIVE_1
    cover (f_past_valid && !reset && io_odMask[0] && (io_uioOutSel_0 == 4'd0) && io_engOutA_0_oe && io_engOutA_0_v && !io_uioOe[0]);
  end
`endif

endmodule

`default_nettype wire
