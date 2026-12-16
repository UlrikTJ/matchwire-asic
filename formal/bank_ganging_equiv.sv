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

  // Independent monolithic 4x12 linear-scan TCAM banks (no BankGangingCluster.v/TcamBank.v RTL)
  wire [27:0] raw_b0_act, raw_b1_act, raw_b2_act, raw_b3_act;
  wire [3:0]  unused_idx_0, unused_idx_1, unused_idx_2, unused_idx_3;

  TcamBankGold banks_0 (
      .clock(clock), .reset(reset), .io_liveKey(out_bankLiveKey0),
      .io_hit(out_bankHit[0]), .io_matchedIdx(unused_idx_0), .io_action(raw_b0_act),
      .io_locked(out_bankLocked[0]), .io_wrEn(io_wrEn && (wr_bank == 2'd0)),
      .io_wrIdx(wr_slot), .io_wrData(io_wrData), .io_wrRejected(out_bankWrRejected[0])
  );
  TcamBankGold banks_1 (
      .clock(clock), .reset(reset), .io_liveKey(out_bankLiveKey1),
      .io_hit(out_bankHit[1]), .io_matchedIdx(unused_idx_1), .io_action(raw_b1_act),
      .io_locked(out_bankLocked[1]), .io_wrEn(io_wrEn && (wr_bank == 2'd1)),
      .io_wrIdx(wr_slot), .io_wrData(io_wrData), .io_wrRejected(out_bankWrRejected[1])
  );
  TcamBankGold banks_2 (
      .clock(clock), .reset(reset), .io_liveKey(out_bankLiveKey2),
      .io_hit(out_bankHit[2]), .io_matchedIdx(unused_idx_2), .io_action(raw_b2_act),
      .io_locked(out_bankLocked[2]), .io_wrEn(io_wrEn && (wr_bank == 2'd2)),
      .io_wrIdx(wr_slot), .io_wrData(io_wrData), .io_wrRejected(out_bankWrRejected[2])
  );
  TcamBankGold banks_3 (
      .clock(clock), .reset(reset), .io_liveKey(out_bankLiveKey3),
      .io_hit(out_bankHit[3]), .io_matchedIdx(unused_idx_3), .io_action(raw_b3_act),
      .io_locked(out_bankLocked[3]), .io_wrEn(io_wrEn && (wr_bank == 2'd3)),
      .io_wrIdx(wr_slot), .io_wrData(io_wrData), .io_wrRejected(out_bankWrRejected[3])
  );

  assign out_bankAction0 = out_bankHit[0] ? raw_b0_act : 28'd0;
  assign out_bankAction1 = out_bankHit[1] ? raw_b1_act : 28'd0;
  assign out_bankAction2 = out_bankHit[2] ? raw_b2_act : 28'd0;
  assign out_bankAction3 = out_bankHit[3] ? raw_b3_act : 28'd0;

  // Independent 4-bank linear priority scan over 4x12, 2x24, and 1x48 topologies
  wire [111:0] bank_act_flat = {out_bankAction3, out_bankAction2, out_bankAction1, out_bankAction0};

  reg        e0_hit_r, e1_hit_r, e2_hit_r, e3_hit_r;
  reg [27:0] e0_act_r, e1_act_r, e2_act_r, e3_act_r;
  integer b;
  always @(*) begin
    e0_hit_r = 1'b0; e0_act_r = 28'd0;
    e1_hit_r = 1'b0; e1_act_r = 28'd0;
    e2_hit_r = 1'b0; e2_act_r = 28'd0;
    e3_hit_r = 1'b0; e3_act_r = 28'd0;

    for (b = 3; b >= 0; b = b - 1) begin
      if (((b == 0) || (io_merge01 && (b == 1)) || gAll) && out_bankHit[b]) begin
        e0_hit_r = 1'b1;
        e0_act_r = bank_act_flat[b*28 +: 28];
      end
    end

    if (!io_merge01 && out_bankHit[1]) begin
      e1_hit_r = 1'b1;
      e1_act_r = bank_act_flat[1*28 +: 28];
    end

    if (!gAll) begin
      for (b = 3; b >= 2; b = b - 1) begin
        if (((b == 2) || io_merge23) && out_bankHit[b]) begin
          e2_hit_r = 1'b1;
          e2_act_r = bank_act_flat[b*28 +: 28];
        end
      end
    end

    if (!gAll && !io_merge23 && out_bankHit[3]) begin
      e3_hit_r = 1'b1;
      e3_act_r = bank_act_flat[3*28 +: 28];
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
