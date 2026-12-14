`default_nettype none

`ifdef TCAM_GATE
module TcamBankGateWrap (
    input  wire        clock,
    input  wire        reset,
    input  wire [19:0] io_liveKey,
    input  wire        io_locked,
    input  wire        io_wrEn,
    input  wire [3:0]  io_wrIdx,
    input  wire [68:0] io_wrData,
    output wire        out_hit,
    output wire [3:0]  out_matchedIdx,
    output wire [27:0] out_action,
    output wire        out_wrRejected
);
  wire        dut_hit;
  wire [3:0]  dut_matchedIdx;
  wire [27:0] dut_action;
  wire        dut_wrRejected;

  TcamBank dut (
      .clock        (clock),
      .reset        (reset),
      .io_liveKey   (io_liveKey),
      .io_hit       (dut_hit),
      .io_matchedIdx(dut_matchedIdx),
      .io_action    (dut_action),
      .io_locked    (io_locked),
      .io_wrEn      (io_wrEn),
      .io_wrIdx     (io_wrIdx),
      .io_wrData    (io_wrData),
      .io_wrRejected(dut_wrRejected)
  );

  assign out_hit        = dut_hit;
  assign out_matchedIdx = dut_hit ? dut_matchedIdx : 4'd0;
  assign out_action     = dut_hit ? dut_action : 28'd0;
  assign out_wrRejected = dut_wrRejected;
endmodule
`endif

`ifdef TCAM_GOLD
module TcamBankGold (
    input  wire        clock,
    input  wire        reset,
    input  wire [19:0] io_liveKey,
    output wire        io_hit,
    output wire [3:0]  io_matchedIdx,
    output wire [27:0] io_action,
    input  wire        io_locked,
    input  wire        io_wrEn,
    input  wire [3:0]  io_wrIdx,
    input  wire [68:0] io_wrData,
    output wire        io_wrRejected
);
  reg [19:0] keyVal_0, keyVal_1, keyVal_2, keyVal_3, keyVal_4, keyVal_5;
  reg [19:0] keyVal_6, keyVal_7, keyVal_8, keyVal_9, keyVal_10, keyVal_11;
  reg [19:0] keyMask_0, keyMask_1, keyMask_2, keyMask_3, keyMask_4, keyMask_5;
  reg [19:0] keyMask_6, keyMask_7, keyMask_8, keyMask_9, keyMask_10, keyMask_11;
  reg        valid_0, valid_1, valid_2, valid_3, valid_4, valid_5;
  reg        valid_6, valid_7, valid_8, valid_9, valid_10, valid_11;
  reg [27:0] actReg_0, actReg_1, actReg_2, actReg_3, actReg_4, actReg_5;
  reg [27:0] actReg_6, actReg_7, actReg_8, actReg_9, actReg_10, actReg_11;

  wire wr_ok = io_wrEn && !io_locked;
  assign io_wrRejected = io_wrEn && (io_locked || (io_wrIdx >= 4'd12));

  `define TCAM_GOLD_WR(IDX) \
    if (wr_ok && (io_wrIdx == 4'd``IDX)) begin \
      keyVal_``IDX  <= io_wrData[19:0]; \
      keyMask_``IDX <= io_wrData[39:20]; \
      valid_``IDX   <= io_wrData[40]; \
      actReg_``IDX  <= io_wrData[68:41]; \
    end

  always @(posedge clock) begin
    if (reset) begin
      keyVal_0  <= 20'd0; keyVal_1  <= 20'd0; keyVal_2  <= 20'd0; keyVal_3  <= 20'd0;
      keyVal_4  <= 20'd0; keyVal_5  <= 20'd0; keyVal_6  <= 20'd0; keyVal_7  <= 20'd0;
      keyVal_8  <= 20'd0; keyVal_9  <= 20'd0; keyVal_10 <= 20'd0; keyVal_11 <= 20'd0;
      keyMask_0 <= 20'd0; keyMask_1 <= 20'd0; keyMask_2 <= 20'd0; keyMask_3 <= 20'd0;
      keyMask_4 <= 20'd0; keyMask_5 <= 20'd0; keyMask_6 <= 20'd0; keyMask_7 <= 20'd0;
      keyMask_8 <= 20'd0; keyMask_9 <= 20'd0; keyMask_10 <= 20'd0; keyMask_11 <= 20'd0;
      valid_0   <= 1'b0;  valid_1   <= 1'b0;  valid_2   <= 1'b0;  valid_3   <= 1'b0;
      valid_4   <= 1'b0;  valid_5   <= 1'b0;  valid_6   <= 1'b0;  valid_7   <= 1'b0;
      valid_8   <= 1'b0;  valid_9   <= 1'b0;  valid_10  <= 1'b0;  valid_11  <= 1'b0;
      actReg_0  <= 28'd0; actReg_1  <= 28'd0; actReg_2  <= 28'd0; actReg_3  <= 28'd0;
      actReg_4  <= 28'd0; actReg_5  <= 28'd0; actReg_6  <= 28'd0; actReg_7  <= 28'd0;
      actReg_8  <= 28'd0; actReg_9  <= 28'd0; actReg_10 <= 28'd0; actReg_11 <= 28'd0;
    end else begin
      `TCAM_GOLD_WR(0)  `TCAM_GOLD_WR(1)  `TCAM_GOLD_WR(2)  `TCAM_GOLD_WR(3)
      `TCAM_GOLD_WR(4)  `TCAM_GOLD_WR(5)  `TCAM_GOLD_WR(6)  `TCAM_GOLD_WR(7)
      `TCAM_GOLD_WR(8)  `TCAM_GOLD_WR(9)  `TCAM_GOLD_WR(10) `TCAM_GOLD_WR(11)
    end
  end
  `undef TCAM_GOLD_WR

  wire [11:0] match_vec;
  assign match_vec[0]  = valid_0  && (((io_liveKey ^ keyVal_0)  & keyMask_0)  == 20'd0);
  assign match_vec[1]  = valid_1  && (((io_liveKey ^ keyVal_1)  & keyMask_1)  == 20'd0);
  assign match_vec[2]  = valid_2  && (((io_liveKey ^ keyVal_2)  & keyMask_2)  == 20'd0);
  assign match_vec[3]  = valid_3  && (((io_liveKey ^ keyVal_3)  & keyMask_3)  == 20'd0);
  assign match_vec[4]  = valid_4  && (((io_liveKey ^ keyVal_4)  & keyMask_4)  == 20'd0);
  assign match_vec[5]  = valid_5  && (((io_liveKey ^ keyVal_5)  & keyMask_5)  == 20'd0);
  assign match_vec[6]  = valid_6  && (((io_liveKey ^ keyVal_6)  & keyMask_6)  == 20'd0);
  assign match_vec[7]  = valid_7  && (((io_liveKey ^ keyVal_7)  & keyMask_7)  == 20'd0);
  assign match_vec[8]  = valid_8  && (((io_liveKey ^ keyVal_8)  & keyMask_8)  == 20'd0);
  assign match_vec[9]  = valid_9  && (((io_liveKey ^ keyVal_9)  & keyMask_9)  == 20'd0);
  assign match_vec[10] = valid_10 && (((io_liveKey ^ keyVal_10) & keyMask_10) == 20'd0);
  assign match_vec[11] = valid_11 && (((io_liveKey ^ keyVal_11) & keyMask_11) == 20'd0);

  reg        hit_r;
  reg [3:0]  idx_r;
  reg [27:0] act_r;
  always @(*) begin
    hit_r = 1'b0;
    idx_r = 4'd0;
    act_r = 28'd0;
    if (match_vec[11]) begin hit_r = 1'b1; idx_r = 4'd11; act_r = actReg_11; end
    if (match_vec[10]) begin hit_r = 1'b1; idx_r = 4'd10; act_r = actReg_10; end
    if (match_vec[9])  begin hit_r = 1'b1; idx_r = 4'd9;  act_r = actReg_9;  end
    if (match_vec[8])  begin hit_r = 1'b1; idx_r = 4'd8;  act_r = actReg_8;  end
    if (match_vec[7])  begin hit_r = 1'b1; idx_r = 4'd7;  act_r = actReg_7;  end
    if (match_vec[6])  begin hit_r = 1'b1; idx_r = 4'd6;  act_r = actReg_6;  end
    if (match_vec[5])  begin hit_r = 1'b1; idx_r = 4'd5;  act_r = actReg_5;  end
    if (match_vec[4])  begin hit_r = 1'b1; idx_r = 4'd4;  act_r = actReg_4;  end
    if (match_vec[3])  begin hit_r = 1'b1; idx_r = 4'd3;  act_r = actReg_3;  end
    if (match_vec[2])  begin hit_r = 1'b1; idx_r = 4'd2;  act_r = actReg_2;  end
    if (match_vec[1])  begin hit_r = 1'b1; idx_r = 4'd1;  act_r = actReg_1;  end
    if (match_vec[0])  begin hit_r = 1'b1; idx_r = 4'd0;  act_r = actReg_0;  end
  end

  assign io_hit        = hit_r;
  assign io_matchedIdx = idx_r;
  assign io_action     = hit_r ? act_r : 28'd0;
endmodule

module TcamBankGoldWrap (
    input  wire        clock,
    input  wire        reset,
    input  wire [19:0] io_liveKey,
    input  wire        io_locked,
    input  wire        io_wrEn,
    input  wire [3:0]  io_wrIdx,
    input  wire [68:0] io_wrData,
    output wire        out_hit,
    output wire [3:0]  out_matchedIdx,
    output wire [27:0] out_action,
    output wire        out_wrRejected
);
  TcamBankGold dut (
      .clock        (clock),
      .reset        (reset),
      .io_liveKey   (io_liveKey),
      .io_hit       (out_hit),
      .io_matchedIdx(out_matchedIdx),
      .io_action    (out_action),
      .io_locked    (io_locked),
      .io_wrEn      (io_wrEn),
      .io_wrIdx     (io_wrIdx),
      .io_wrData    (io_wrData),
      .io_wrRejected(out_wrRejected)
  );
endmodule
`endif

`default_nettype wire
