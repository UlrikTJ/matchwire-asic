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
    output wire        io_wrRejected,
    output wire [239:0] dbg_kv,
    output wire [239:0] dbg_km,
    output wire [11:0]  dbg_v,
    output wire [335:0] dbg_a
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

  assign dbg_kv = {
    keyVal_11, keyVal_10, keyVal_9, keyVal_8, keyVal_7, keyVal_6,
    keyVal_5,  keyVal_4,  keyVal_3, keyVal_2, keyVal_1, keyVal_0
  };
  assign dbg_km = {
    keyMask_11, keyMask_10, keyMask_9, keyMask_8, keyMask_7, keyMask_6,
    keyMask_5,  keyMask_4,  keyMask_3, keyMask_2, keyMask_1, keyMask_0
  };
  assign dbg_v = {
    valid_11, valid_10, valid_9, valid_8, valid_7, valid_6,
    valid_5,  valid_4,  valid_3, valid_2, valid_1, valid_0
  };
  assign dbg_a = {
    actReg_11, actReg_10, actReg_9, actReg_8, actReg_7, actReg_6,
    actReg_5,  actReg_4,  actReg_3, actReg_2, actReg_1, actReg_0
  };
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

  wire [239:0] b0_kv, b1_kv, b2_kv, b3_kv;
  wire [239:0] b0_km, b1_km, b2_km, b3_km;
  wire [11:0]  b0_v,  b1_v,  b2_v,  b3_v;
  wire [335:0] b0_a,  b1_a,  b2_a,  b3_a;

  TcamBankGoldStorage banks_0 (
      .clock(clock), .reset(reset), .io_liveKey(out_bankLiveKey0),
      .io_hit(out_bankHit[0]), .io_action(out_bankAction0),
      .io_locked(out_bankLocked[0]), .io_wrEn(io_wrEn && (wr_bank == 2'd0)),
      .io_wrIdx(wr_slot), .io_wrData(io_wrData), .io_wrRejected(out_bankWrRejected[0]),
      .dbg_kv(b0_kv), .dbg_km(b0_km), .dbg_v(b0_v), .dbg_a(b0_a)
  );
  TcamBankGoldStorage banks_1 (
      .clock(clock), .reset(reset), .io_liveKey(out_bankLiveKey1),
      .io_hit(out_bankHit[1]), .io_action(out_bankAction1),
      .io_locked(out_bankLocked[1]), .io_wrEn(io_wrEn && (wr_bank == 2'd1)),
      .io_wrIdx(wr_slot), .io_wrData(io_wrData), .io_wrRejected(out_bankWrRejected[1]),
      .dbg_kv(b1_kv), .dbg_km(b1_km), .dbg_v(b1_v), .dbg_a(b1_a)
  );
  TcamBankGoldStorage banks_2 (
      .clock(clock), .reset(reset), .io_liveKey(out_bankLiveKey2),
      .io_hit(out_bankHit[2]), .io_action(out_bankAction2),
      .io_locked(out_bankLocked[2]), .io_wrEn(io_wrEn && (wr_bank == 2'd2)),
      .io_wrIdx(wr_slot), .io_wrData(io_wrData), .io_wrRejected(out_bankWrRejected[2]),
      .dbg_kv(b2_kv), .dbg_km(b2_km), .dbg_v(b2_v), .dbg_a(b2_a)
  );
  TcamBankGoldStorage banks_3 (
      .clock(clock), .reset(reset), .io_liveKey(out_bankLiveKey3),
      .io_hit(out_bankHit[3]), .io_action(out_bankAction3),
      .io_locked(out_bankLocked[3]), .io_wrEn(io_wrEn && (wr_bank == 2'd3)),
      .io_wrIdx(wr_slot), .io_wrData(io_wrData), .io_wrRejected(out_bankWrRejected[3]),
      .dbg_kv(b3_kv), .dbg_km(b3_km), .dbg_v(b3_v), .dbg_a(b3_a)
  );

  // Monolithic flat 48-rule shadow priority resolution across all ganging modes
  wire [48*20-1:0] flat_kv = {b3_kv, b2_kv, b1_kv, b0_kv};
  wire [48*20-1:0] flat_km = {b3_km, b2_km, b1_km, b0_km};
  wire [47:0]      flat_v  = {b3_v,  b2_v,  b1_v,  b0_v};
  wire [48*28-1:0] flat_a  = {b3_a,  b2_a,  b1_a,  b0_a};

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
          flat_v[j] && (((io_engKey0 ^ flat_kv[j*20 +: 20]) & flat_km[j*20 +: 20]) == 20'd0)) begin
        e0_hit_r = 1'b1;
        e0_act_r = flat_a[j*28 +: 28];
      end
    end

    if (!io_merge01) begin
      for (j = 23; j >= 12; j = j - 1) begin
        if (flat_v[j] && (((io_engKey1 ^ flat_kv[j*20 +: 20]) & flat_km[j*20 +: 20]) == 20'd0)) begin
          e1_hit_r = 1'b1;
          e1_act_r = flat_a[j*28 +: 28];
        end
      end
    end

    if (!gAll) begin
      for (j = 47; j >= 24; j = j - 1) begin
        if (((j < 36) || io_merge23) &&
            flat_v[j] && (((io_engKey2 ^ flat_kv[j*20 +: 20]) & flat_km[j*20 +: 20]) == 20'd0)) begin
          e2_hit_r = 1'b1;
          e2_act_r = flat_a[j*28 +: 28];
        end
      end
    end

    if (!gAll && !io_merge23) begin
      for (j = 47; j >= 36; j = j - 1) begin
        if (flat_v[j] && (((io_engKey3 ^ flat_kv[j*20 +: 20]) & flat_km[j*20 +: 20]) == 20'd0)) begin
          e3_hit_r = 1'b1;
          e3_act_r = flat_a[j*28 +: 28];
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
