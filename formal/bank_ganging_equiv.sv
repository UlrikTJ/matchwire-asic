`default_nettype none

`ifdef GANG_GATE
module BankGangingGateWrap (
    input  wire        clock,
    input  wire        reset,
    input  wire [3:0]  io_runEn,
    input  wire        io_merge01,
    input  wire        io_merge23,
    input  wire        io_mergeAll,
    input  wire [19:0] io_engKey0,
    input  wire [19:0] io_engKey1,
    input  wire [19:0] io_engKey2,
    input  wire [19:0] io_engKey3,
    input  wire        io_wrEn,
    input  wire [5:0]  io_wrRuleIdx,
    input  wire [68:0] io_wrData,
    output wire [3:0]  out_engHit,
    output wire [27:0] out_engAction0,
    output wire [27:0] out_engAction1,
    output wire [27:0] out_engAction2,
    output wire [27:0] out_engAction3,
    output wire [3:0]  out_bankLocked,
    output wire [3:0]  out_bankWrRejected,
    output wire [3:0]  out_bankHit,
    output wire [27:0] out_bankAction0,
    output wire [27:0] out_bankAction1,
    output wire [27:0] out_bankAction2,
    output wire [27:0] out_bankAction3,
    output wire [19:0] out_bankLiveKey0,
    output wire [19:0] out_bankLiveKey1,
    output wire [19:0] out_bankLiveKey2,
    output wire [19:0] out_bankLiveKey3
);
  wire [27:0] raw_engAction0, raw_engAction1, raw_engAction2, raw_engAction3;
  wire [27:0] raw_bankAction0, raw_bankAction1, raw_bankAction2, raw_bankAction3;

  BankGangingCluster dut (
      .clock            (clock),
      .reset            (reset),
      .io_runEn         (io_runEn),
      .io_merge01       (io_merge01),
      .io_merge23       (io_merge23),
      .io_mergeAll      (io_mergeAll),
      .io_engKey0       (io_engKey0),
      .io_engKey1       (io_engKey1),
      .io_engKey2       (io_engKey2),
      .io_engKey3       (io_engKey3),
      .io_wrEn          (io_wrEn),
      .io_wrRuleIdx     (io_wrRuleIdx),
      .io_wrData        (io_wrData),
      .io_engHit        (out_engHit),
      .io_engAction0    (raw_engAction0),
      .io_engAction1    (raw_engAction1),
      .io_engAction2    (raw_engAction2),
      .io_engAction3    (raw_engAction3),
      .io_bankLocked    (out_bankLocked),
      .io_bankWrRejected(out_bankWrRejected),
      .io_bankHit       (out_bankHit),
      .io_bankAction0   (raw_bankAction0),
      .io_bankAction1   (raw_bankAction1),
      .io_bankAction2   (raw_bankAction2),
      .io_bankAction3   (raw_bankAction3),
      .io_bankLiveKey0  (out_bankLiveKey0),
      .io_bankLiveKey1  (out_bankLiveKey1),
      .io_bankLiveKey2  (out_bankLiveKey2),
      .io_bankLiveKey3  (out_bankLiveKey3)
  );

  assign out_engAction0  = out_engHit[0]  ? raw_engAction0  : 28'd0;
  assign out_engAction1  = out_engHit[1]  ? raw_engAction1  : 28'd0;
  assign out_engAction2  = out_engHit[2]  ? raw_engAction2  : 28'd0;
  assign out_engAction3  = out_engHit[3]  ? raw_engAction3  : 28'd0;
  assign out_bankAction0 = out_bankHit[0] ? raw_bankAction0 : 28'd0;
  assign out_bankAction1 = out_bankHit[1] ? raw_bankAction1 : 28'd0;
  assign out_bankAction2 = out_bankHit[2] ? raw_bankAction2 : 28'd0;
  assign out_bankAction3 = out_bankHit[3] ? raw_bankAction3 : 28'd0;
endmodule
`endif

`ifdef GANG_GOLD
module TcamBankGoldStorage (
    input  wire        clock,
    input  wire        reset,
    input  wire [19:0] io_liveKey,
    output wire        io_hit,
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

  `define GANG_WR(IDX) \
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
      `GANG_WR(0)  `GANG_WR(1)  `GANG_WR(2)  `GANG_WR(3)
      `GANG_WR(4)  `GANG_WR(5)  `GANG_WR(6)  `GANG_WR(7)
      `GANG_WR(8)  `GANG_WR(9)  `GANG_WR(10) `GANG_WR(11)
    end
  end
  `undef GANG_WR

  reg        hit_r;
  reg [27:0] act_r;
  always @(*) begin
    hit_r = 1'b0;
    act_r = 28'd0;
    if (valid_11 && (((io_liveKey ^ keyVal_11) & keyMask_11) == 20'd0)) begin hit_r = 1'b1; act_r = actReg_11; end
    if (valid_10 && (((io_liveKey ^ keyVal_10) & keyMask_10) == 20'd0)) begin hit_r = 1'b1; act_r = actReg_10; end
    if (valid_9  && (((io_liveKey ^ keyVal_9)  & keyMask_9)  == 20'd0)) begin hit_r = 1'b1; act_r = actReg_9;  end
    if (valid_8  && (((io_liveKey ^ keyVal_8)  & keyMask_8)  == 20'd0)) begin hit_r = 1'b1; act_r = actReg_8;  end
    if (valid_7  && (((io_liveKey ^ keyVal_7)  & keyMask_7)  == 20'd0)) begin hit_r = 1'b1; act_r = actReg_7;  end
    if (valid_6  && (((io_liveKey ^ keyVal_6)  & keyMask_6)  == 20'd0)) begin hit_r = 1'b1; act_r = actReg_6;  end
    if (valid_5  && (((io_liveKey ^ keyVal_5)  & keyMask_5)  == 20'd0)) begin hit_r = 1'b1; act_r = actReg_5;  end
    if (valid_4  && (((io_liveKey ^ keyVal_4)  & keyMask_4)  == 20'd0)) begin hit_r = 1'b1; act_r = actReg_4;  end
    if (valid_3  && (((io_liveKey ^ keyVal_3)  & keyMask_3)  == 20'd0)) begin hit_r = 1'b1; act_r = actReg_3;  end
    if (valid_2  && (((io_liveKey ^ keyVal_2)  & keyMask_2)  == 20'd0)) begin hit_r = 1'b1; act_r = actReg_2;  end
    if (valid_1  && (((io_liveKey ^ keyVal_1)  & keyMask_1)  == 20'd0)) begin hit_r = 1'b1; act_r = actReg_1;  end
    if (valid_0  && (((io_liveKey ^ keyVal_0)  & keyMask_0)  == 20'd0)) begin hit_r = 1'b1; act_r = actReg_0;  end
  end

  assign io_hit    = hit_r;
  assign io_action = hit_r ? act_r : 28'd0;
endmodule

module BankGangingGoldCluster (
    input  wire        clock,
    input  wire        reset,
    input  wire [3:0]  io_runEn,
    input  wire        io_merge01,
    input  wire        io_merge23,
    input  wire        io_mergeAll,
    input  wire [19:0] io_engKey0,
    input  wire [19:0] io_engKey1,
    input  wire [19:0] io_engKey2,
    input  wire [19:0] io_engKey3,
    input  wire        io_wrEn,
    input  wire [5:0]  io_wrRuleIdx,
    input  wire [68:0] io_wrData,
    output wire [3:0]  out_engHit,
    output wire [27:0] out_engAction0,
    output wire [27:0] out_engAction1,
    output wire [27:0] out_engAction2,
    output wire [27:0] out_engAction3,
    output wire [3:0]  out_bankLocked,
    output wire [3:0]  out_bankWrRejected,
    output wire [3:0]  out_bankHit,
    output wire [27:0] out_bankAction0,
    output wire [27:0] out_bankAction1,
    output wire [27:0] out_bankAction2,
    output wire [27:0] out_bankAction3,
    output wire [19:0] out_bankLiveKey0,
    output wire [19:0] out_bankLiveKey1,
    output wire [19:0] out_bankLiveKey2,
    output wire [19:0] out_bankLiveKey3
);
  wire gAll = io_mergeAll && io_merge01 && io_merge23;
  wire [1:0] wr_bank = io_wrRuleIdx[5:4];
  wire [3:0] wr_slot = io_wrRuleIdx[3:0];

  assign out_bankLocked[0] = io_runEn[0];
  assign out_bankLocked[1] = io_merge01 ? io_runEn[0] : io_runEn[1];
  assign out_bankLocked[2] = gAll ? io_runEn[0] : io_runEn[2];
  assign out_bankLocked[3] = gAll ? io_runEn[0] : (io_merge23 ? io_runEn[2] : io_runEn[3]);

  assign out_bankLiveKey0 = io_engKey0;
  assign out_bankLiveKey1 = io_merge01 ? io_engKey0 : io_engKey1;
  assign out_bankLiveKey2 = gAll ? io_engKey0 : io_engKey2;
  assign out_bankLiveKey3 = gAll ? io_engKey0 : (io_merge23 ? io_engKey2 : io_engKey3);

  TcamBankGoldStorage banks_0 (
      .clock(clock), .reset(reset), .io_liveKey(out_bankLiveKey0),
      .io_hit(out_bankHit[0]), .io_action(out_bankAction0),
      .io_locked(out_bankLocked[0]), .io_wrEn(io_wrEn && (wr_bank == 2'd0)),
      .io_wrIdx(wr_slot), .io_wrData(io_wrData), .io_wrRejected(out_bankWrRejected[0])
  );
  TcamBankGoldStorage banks_1 (
      .clock(clock), .reset(reset), .io_liveKey(out_bankLiveKey1),
      .io_hit(out_bankHit[1]), .io_action(out_bankAction1),
      .io_locked(out_bankLocked[1]), .io_wrEn(io_wrEn && (wr_bank == 2'd1)),
      .io_wrIdx(wr_slot), .io_wrData(io_wrData), .io_wrRejected(out_bankWrRejected[1])
  );
  TcamBankGoldStorage banks_2 (
      .clock(clock), .reset(reset), .io_liveKey(out_bankLiveKey2),
      .io_hit(out_bankHit[2]), .io_action(out_bankAction2),
      .io_locked(out_bankLocked[2]), .io_wrEn(io_wrEn && (wr_bank == 2'd2)),
      .io_wrIdx(wr_slot), .io_wrData(io_wrData), .io_wrRejected(out_bankWrRejected[2])
  );
  TcamBankGoldStorage banks_3 (
      .clock(clock), .reset(reset), .io_liveKey(out_bankLiveKey3),
      .io_hit(out_bankHit[3]), .io_action(out_bankAction3),
      .io_locked(out_bankLocked[3]), .io_wrEn(io_wrEn && (wr_bank == 2'd3)),
      .io_wrIdx(wr_slot), .io_wrData(io_wrData), .io_wrRejected(out_bankWrRejected[3])
  );

  // Monolithic flat 48-rule shadow priority resolution across all ganging modes
  wire [19:0] flat_kv [0:47];
  wire [19:0] flat_km [0:47];
  wire        flat_v  [0:47];
  wire [27:0] flat_a  [0:47];

  genvar i;
  generate
    for (i = 0; i < 12; i = i + 1) begin : g_flat
      if (i == 0) begin
        assign flat_kv[0]  = banks_0.keyVal_0;   assign flat_km[0]  = banks_0.keyMask_0;   assign flat_v[0]  = banks_0.valid_0;   assign flat_a[0]  = banks_0.actReg_0;
        assign flat_kv[12] = banks_1.keyVal_0;   assign flat_km[12] = banks_1.keyMask_0;   assign flat_v[12] = banks_1.valid_0;   assign flat_a[12] = banks_1.actReg_0;
        assign flat_kv[24] = banks_2.keyVal_0;   assign flat_km[24] = banks_2.keyMask_0;   assign flat_v[24] = banks_2.valid_0;   assign flat_a[24] = banks_2.actReg_0;
        assign flat_kv[36] = banks_3.keyVal_0;   assign flat_km[36] = banks_3.keyMask_0;   assign flat_v[36] = banks_3.valid_0;   assign flat_a[36] = banks_3.actReg_0;
      end else if (i == 1) begin
        assign flat_kv[1]  = banks_0.keyVal_1;   assign flat_km[1]  = banks_0.keyMask_1;   assign flat_v[1]  = banks_0.valid_1;   assign flat_a[1]  = banks_0.actReg_1;
        assign flat_kv[13] = banks_1.keyVal_1;   assign flat_km[13] = banks_1.keyMask_1;   assign flat_v[13] = banks_1.valid_1;   assign flat_a[13] = banks_1.actReg_1;
        assign flat_kv[25] = banks_2.keyVal_1;   assign flat_km[25] = banks_2.keyMask_1;   assign flat_v[25] = banks_2.valid_1;   assign flat_a[25] = banks_2.actReg_1;
        assign flat_kv[37] = banks_3.keyVal_1;   assign flat_km[37] = banks_3.keyMask_1;   assign flat_v[37] = banks_3.valid_1;   assign flat_a[37] = banks_3.actReg_1;
      end else if (i == 2) begin
        assign flat_kv[2]  = banks_0.keyVal_2;   assign flat_km[2]  = banks_0.keyMask_2;   assign flat_v[2]  = banks_0.valid_2;   assign flat_a[2]  = banks_0.actReg_2;
        assign flat_kv[14] = banks_1.keyVal_2;   assign flat_km[14] = banks_1.keyMask_2;   assign flat_v[14] = banks_1.valid_2;   assign flat_a[14] = banks_1.actReg_2;
        assign flat_kv[26] = banks_2.keyVal_2;   assign flat_km[26] = banks_2.keyMask_2;   assign flat_v[26] = banks_2.valid_2;   assign flat_a[26] = banks_2.actReg_2;
        assign flat_kv[38] = banks_3.keyVal_2;   assign flat_km[38] = banks_3.keyMask_2;   assign flat_v[38] = banks_3.valid_2;   assign flat_a[38] = banks_3.actReg_2;
      end else if (i == 3) begin
        assign flat_kv[3]  = banks_0.keyVal_3;   assign flat_km[3]  = banks_0.keyMask_3;   assign flat_v[3]  = banks_0.valid_3;   assign flat_a[3]  = banks_0.actReg_3;
        assign flat_kv[15] = banks_1.keyVal_3;   assign flat_km[15] = banks_1.keyMask_3;   assign flat_v[15] = banks_1.valid_3;   assign flat_a[15] = banks_1.actReg_3;
        assign flat_kv[27] = banks_2.keyVal_3;   assign flat_km[27] = banks_2.keyMask_3;   assign flat_v[27] = banks_2.valid_3;   assign flat_a[27] = banks_2.actReg_3;
        assign flat_kv[39] = banks_3.keyVal_3;   assign flat_km[39] = banks_3.keyMask_3;   assign flat_v[39] = banks_3.valid_3;   assign flat_a[39] = banks_3.actReg_3;
      end else if (i == 4) begin
        assign flat_kv[4]  = banks_0.keyVal_4;   assign flat_km[4]  = banks_0.keyMask_4;   assign flat_v[4]  = banks_0.valid_4;   assign flat_a[4]  = banks_0.actReg_4;
        assign flat_kv[16] = banks_1.keyVal_4;   assign flat_km[16] = banks_1.keyMask_4;   assign flat_v[16] = banks_1.valid_4;   assign flat_a[16] = banks_1.actReg_4;
        assign flat_kv[28] = banks_2.keyVal_4;   assign flat_km[28] = banks_2.keyMask_4;   assign flat_v[28] = banks_2.valid_4;   assign flat_a[28] = banks_2.actReg_4;
        assign flat_kv[40] = banks_3.keyVal_4;   assign flat_km[40] = banks_3.keyMask_4;   assign flat_v[40] = banks_3.valid_4;   assign flat_a[40] = banks_3.actReg_4;
      end else if (i == 5) begin
        assign flat_kv[5]  = banks_0.keyVal_5;   assign flat_km[5]  = banks_0.keyMask_5;   assign flat_v[5]  = banks_0.valid_5;   assign flat_a[5]  = banks_0.actReg_5;
        assign flat_kv[17] = banks_1.keyVal_5;   assign flat_km[17] = banks_1.keyMask_5;   assign flat_v[17] = banks_1.valid_5;   assign flat_a[17] = banks_1.actReg_5;
        assign flat_kv[29] = banks_2.keyVal_5;   assign flat_km[29] = banks_2.keyMask_5;   assign flat_v[29] = banks_2.valid_5;   assign flat_a[29] = banks_2.actReg_5;
        assign flat_kv[41] = banks_3.keyVal_5;   assign flat_km[41] = banks_3.keyMask_5;   assign flat_v[41] = banks_3.valid_5;   assign flat_a[41] = banks_3.actReg_5;
      end else if (i == 6) begin
        assign flat_kv[6]  = banks_0.keyVal_6;   assign flat_km[6]  = banks_0.keyMask_6;   assign flat_v[6]  = banks_0.valid_6;   assign flat_a[6]  = banks_0.actReg_6;
        assign flat_kv[18] = banks_1.keyVal_6;   assign flat_km[18] = banks_1.keyMask_6;   assign flat_v[18] = banks_1.valid_6;   assign flat_a[18] = banks_1.actReg_6;
        assign flat_kv[30] = banks_2.keyVal_6;   assign flat_km[30] = banks_2.keyMask_6;   assign flat_v[30] = banks_2.valid_6;   assign flat_a[30] = banks_2.actReg_6;
        assign flat_kv[42] = banks_3.keyVal_6;   assign flat_km[42] = banks_3.keyMask_6;   assign flat_v[42] = banks_3.valid_6;   assign flat_a[42] = banks_3.actReg_6;
      end else if (i == 7) begin
        assign flat_kv[7]  = banks_0.keyVal_7;   assign flat_km[7]  = banks_0.keyMask_7;   assign flat_v[7]  = banks_0.valid_7;   assign flat_a[7]  = banks_0.actReg_7;
        assign flat_kv[19] = banks_1.keyVal_7;   assign flat_km[19] = banks_1.keyMask_7;   assign flat_v[19] = banks_1.valid_7;   assign flat_a[19] = banks_1.actReg_7;
        assign flat_kv[31] = banks_2.keyVal_7;   assign flat_km[31] = banks_2.keyMask_7;   assign flat_v[31] = banks_2.valid_7;   assign flat_a[31] = banks_2.actReg_7;
        assign flat_kv[43] = banks_3.keyVal_7;   assign flat_km[43] = banks_3.keyMask_7;   assign flat_v[43] = banks_3.valid_7;   assign flat_a[43] = banks_3.actReg_7;
      end else if (i == 8) begin
        assign flat_kv[8]  = banks_0.keyVal_8;   assign flat_km[8]  = banks_0.keyMask_8;   assign flat_v[8]  = banks_0.valid_8;   assign flat_a[8]  = banks_0.actReg_8;
        assign flat_kv[20] = banks_1.keyVal_8;   assign flat_km[20] = banks_1.keyMask_8;   assign flat_v[20] = banks_1.valid_8;   assign flat_a[20] = banks_1.actReg_8;
        assign flat_kv[32] = banks_2.keyVal_8;   assign flat_km[32] = banks_2.keyMask_8;   assign flat_v[32] = banks_2.valid_8;   assign flat_a[32] = banks_2.actReg_8;
        assign flat_kv[44] = banks_3.keyVal_8;   assign flat_km[44] = banks_3.keyMask_8;   assign flat_v[44] = banks_3.valid_8;   assign flat_a[44] = banks_3.actReg_8;
      end else if (i == 9) begin
        assign flat_kv[9]  = banks_0.keyVal_9;   assign flat_km[9]  = banks_0.keyMask_9;   assign flat_v[9]  = banks_0.valid_9;   assign flat_a[9]  = banks_0.actReg_9;
        assign flat_kv[21] = banks_1.keyVal_9;   assign flat_km[21] = banks_1.keyMask_9;   assign flat_v[21] = banks_1.valid_9;   assign flat_a[21] = banks_1.actReg_9;
        assign flat_kv[33] = banks_2.keyVal_9;   assign flat_km[33] = banks_2.keyMask_9;   assign flat_v[33] = banks_2.valid_9;   assign flat_a[33] = banks_2.actReg_9;
        assign flat_kv[45] = banks_3.keyVal_9;   assign flat_km[45] = banks_3.keyMask_9;   assign flat_v[45] = banks_3.valid_9;   assign flat_a[45] = banks_3.actReg_9;
      end else if (i == 10) begin
        assign flat_kv[10] = banks_0.keyVal_10;  assign flat_km[10] = banks_0.keyMask_10;  assign flat_v[10] = banks_0.valid_10;  assign flat_a[10] = banks_0.actReg_10;
        assign flat_kv[22] = banks_1.keyVal_10;  assign flat_km[22] = banks_1.keyMask_10;  assign flat_v[22] = banks_1.valid_10;  assign flat_a[22] = banks_1.actReg_10;
        assign flat_kv[34] = banks_2.keyVal_10;  assign flat_km[34] = banks_2.keyMask_10;  assign flat_v[34] = banks_2.valid_10;  assign flat_a[34] = banks_2.actReg_10;
        assign flat_kv[46] = banks_3.keyVal_10;  assign flat_km[46] = banks_3.keyMask_10;  assign flat_v[46] = banks_3.valid_10;  assign flat_a[46] = banks_3.actReg_10;
      end else begin
        assign flat_kv[11] = banks_0.keyVal_11;  assign flat_km[11] = banks_0.keyMask_11;  assign flat_v[11] = banks_0.valid_11;  assign flat_a[11] = banks_0.actReg_11;
        assign flat_kv[23] = banks_1.keyVal_11;  assign flat_km[23] = banks_1.keyMask_11;  assign flat_v[23] = banks_1.valid_11;  assign flat_a[23] = banks_1.actReg_11;
        assign flat_kv[35] = banks_2.keyVal_11;  assign flat_km[35] = banks_2.keyMask_11;  assign flat_v[35] = banks_2.valid_11;  assign flat_a[35] = banks_2.actReg_11;
        assign flat_kv[47] = banks_3.keyVal_11;  assign flat_km[47] = banks_3.keyMask_11;  assign flat_v[47] = banks_3.valid_11;  assign flat_a[47] = banks_3.actReg_11;
      end
    end
  endgenerate

  reg        e0_hit_r, e1_hit_r, e2_hit_r, e3_hit_r;
  reg [27:0] e0_act_r, e1_act_r, e2_act_r, e3_act_r;
  integer j;
  always @(*) begin
    e0_hit_r = 1'b0; e0_act_r = 28'd0;
    e1_hit_r = 1'b0; e1_act_r = 28'd0;
    e2_hit_r = 1'b0; e2_act_r = 28'd0;
    e3_hit_r = 1'b0; e3_act_r = 28'd0;

    for (j = 47; j >= 0; j = j - 1) begin
      if (((j < 12) || (io_merge01 && (j < 24)) || gAll) &&
          flat_v[j] && (((io_engKey0 ^ flat_kv[j]) & flat_km[j]) == 20'd0)) begin
        e0_hit_r = 1'b1;
        e0_act_r = flat_a[j];
      end
    end

    if (!io_merge01) begin
      for (j = 23; j >= 12; j = j - 1) begin
        if (flat_v[j] && (((io_engKey1 ^ flat_kv[j]) & flat_km[j]) == 20'd0)) begin
          e1_hit_r = 1'b1;
          e1_act_r = flat_a[j];
        end
      end
    end

    if (!gAll) begin
      for (j = 47; j >= 24; j = j - 1) begin
        if (((j < 36) || io_merge23) &&
            flat_v[j] && (((io_engKey2 ^ flat_kv[j]) & flat_km[j]) == 20'd0)) begin
          e2_hit_r = 1'b1;
          e2_act_r = flat_a[j];
        end
      end
    end

    if (!gAll && !io_merge23) begin
      for (j = 47; j >= 36; j = j - 1) begin
        if (flat_v[j] && (((io_engKey3 ^ flat_kv[j]) & flat_km[j]) == 20'd0)) begin
          e3_hit_r = 1'b1;
          e3_act_r = flat_a[j];
        end
      end
    end
  end

  assign out_engHit     = {e3_hit_r, e2_hit_r, e1_hit_r, e0_hit_r};
  assign out_engAction0 = e0_hit_r ? e0_act_r : 28'd0;
  assign out_engAction1 = e1_hit_r ? e1_act_r : 28'd0;
  assign out_engAction2 = e2_hit_r ? e2_act_r : 28'd0;
  assign out_engAction3 = e3_hit_r ? e3_act_r : 28'd0;
endmodule

module BankGangingGoldWrap (
    input  wire        clock,
    input  wire        reset,
    input  wire [3:0]  io_runEn,
    input  wire        io_merge01,
    input  wire        io_merge23,
    input  wire        io_mergeAll,
    input  wire [19:0] io_engKey0,
    input  wire [19:0] io_engKey1,
    input  wire [19:0] io_engKey2,
    input  wire [19:0] io_engKey3,
    input  wire        io_wrEn,
    input  wire [5:0]  io_wrRuleIdx,
    input  wire [68:0] io_wrData,
    output wire [3:0]  out_engHit,
    output wire [27:0] out_engAction0,
    output wire [27:0] out_engAction1,
    output wire [27:0] out_engAction2,
    output wire [27:0] out_engAction3,
    output wire [3:0]  out_bankLocked,
    output wire [3:0]  out_bankWrRejected,
    output wire [3:0]  out_bankHit,
    output wire [27:0] out_bankAction0,
    output wire [27:0] out_bankAction1,
    output wire [27:0] out_bankAction2,
    output wire [27:0] out_bankAction3,
    output wire [19:0] out_bankLiveKey0,
    output wire [19:0] out_bankLiveKey1,
    output wire [19:0] out_bankLiveKey2,
    output wire [19:0] out_bankLiveKey3
);
  BankGangingGoldCluster dut (
      .clock             (clock),
      .reset             (reset),
      .io_runEn          (io_runEn),
      .io_merge01        (io_merge01),
      .io_merge23        (io_merge23),
      .io_mergeAll       (io_mergeAll),
      .io_engKey0        (io_engKey0),
      .io_engKey1        (io_engKey1),
      .io_engKey2        (io_engKey2),
      .io_engKey3        (io_engKey3),
      .io_wrEn           (io_wrEn),
      .io_wrRuleIdx      (io_wrRuleIdx),
      .io_wrData         (io_wrData),
      .out_engHit        (out_engHit),
      .out_engAction0    (out_engAction0),
      .out_engAction1    (out_engAction1),
      .out_engAction2    (out_engAction2),
      .out_engAction3    (out_engAction3),
      .out_bankLocked    (out_bankLocked),
      .out_bankWrRejected(out_bankWrRejected),
      .out_bankHit       (out_bankHit),
      .out_bankAction0   (out_bankAction0),
      .out_bankAction1   (out_bankAction1),
      .out_bankAction2   (out_bankAction2),
      .out_bankAction3   (out_bankAction3),
      .out_bankLiveKey0  (out_bankLiveKey0),
      .out_bankLiveKey1  (out_bankLiveKey1),
      .out_bankLiveKey2  (out_bankLiveKey2),
      .out_bankLiveKey3  (out_bankLiveKey3)
  );
endmodule
`endif

`default_nettype wire
