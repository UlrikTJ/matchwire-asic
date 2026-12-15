`default_nettype none

module bank_ganging_formal (
    input wire        clock,
    input wire        reset,
    input wire [3:0]  io_runEn,
    input wire        io_merge01,
    input wire        io_merge23,
    input wire        io_mergeAll,
    input wire [19:0] io_engKey0,
    input wire [19:0] io_engKey1,
    input wire [19:0] io_engKey2,
    input wire [19:0] io_engKey3,
    input wire        io_wrEn,
    input wire [5:0]  io_wrRuleIdx,
    input wire [68:0] io_wrData
);

  wire [3:0]  io_engHit;
  wire [27:0] io_engAction0;
  wire [27:0] io_engAction1;
  wire [27:0] io_engAction2;
  wire [27:0] io_engAction3;
  wire [3:0]  io_bankLocked;
  wire [3:0]  io_bankWrRejected;
  wire [3:0]  io_bankHit;
  wire [27:0] io_bankAction0;
  wire [27:0] io_bankAction1;
  wire [27:0] io_bankAction2;
  wire [27:0] io_bankAction3;
  wire [19:0] io_bankLiveKey0;
  wire [19:0] io_bankLiveKey1;
  wire [19:0] io_bankLiveKey2;
  wire [19:0] io_bankLiveKey3;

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
      .io_engHit        (io_engHit),
      .io_engAction0    (io_engAction0),
      .io_engAction1    (io_engAction1),
      .io_engAction2    (io_engAction2),
      .io_engAction3    (io_engAction3),
      .io_bankLocked    (io_bankLocked),
      .io_bankWrRejected(io_bankWrRejected),
      .io_bankHit       (io_bankHit),
      .io_bankAction0   (io_bankAction0),
      .io_bankAction1   (io_bankAction1),
      .io_bankAction2   (io_bankAction2),
      .io_bankAction3   (io_bankAction3),
      .io_bankLiveKey0  (io_bankLiveKey0),
      .io_bankLiveKey1  (io_bankLiveKey1),
      .io_bankLiveKey2  (io_bankLiveKey2),
      .io_bankLiveKey3  (io_bankLiveKey3)
  );

`ifdef FORMAL
  reg f_past_valid = 1'b0;
  always @(posedge clock) f_past_valid <= 1'b1;

  wire f_gAll   = io_mergeAll && io_merge01 && io_merge23;
  wire [1:0] wr_bank = io_wrRuleIdx[5:4];
  wire [3:0] wr_slot = io_wrRuleIdx[3:0];

  wire [3:0] exp_locked;
  assign exp_locked[0] = io_runEn[0];
  assign exp_locked[1] = io_merge01 ? io_runEn[0] : io_runEn[1];
  assign exp_locked[2] = f_gAll ? io_runEn[0] : io_runEn[2];
  assign exp_locked[3] = f_gAll ? io_runEn[0] : (io_merge23 ? io_runEn[2] : io_runEn[3]);

  wire exp_hit01 = io_bankHit[0] || (io_merge01 && io_bankHit[1]);
  wire [27:0] exp_act01 = io_bankHit[0] ? io_bankAction0 : io_bankAction1;
  wire exp_hit23 = io_bankHit[2] || (io_merge23 && io_bankHit[3]);
  wire [27:0] exp_act23 = io_bankHit[2] ? io_bankAction2 : io_bankAction3;

  always @(*) begin
    if (!f_past_valid) assume (reset);

    // 1. Exact bank write-lock propagation across 4x12, 2x24, and 1x48
    assert (io_bankLocked == exp_locked);

    // 2. Exact write rejection & bounds enforcement per bank (12 slots per bank)
    assert (io_bankWrRejected[0] == (io_wrEn && (wr_bank == 2'd0) && (io_bankLocked[0] || (wr_slot >= 4'd12))));
    assert (io_bankWrRejected[1] == (io_wrEn && (wr_bank == 2'd1) && (io_bankLocked[1] || (wr_slot >= 4'd12))));
    assert (io_bankWrRejected[2] == (io_wrEn && (wr_bank == 2'd2) && (io_bankLocked[2] || (wr_slot >= 4'd12))));
    assert (io_bankWrRejected[3] == (io_wrEn && (wr_bank == 2'd3) && (io_bankLocked[3] || (wr_slot >= 4'd12))));

    // 3. LiveKey broadcast equivalence
    assert (io_bankLiveKey0 == io_engKey0);
    assert (io_bankLiveKey1 == (io_merge01 ? io_engKey0 : io_engKey1));
    assert (io_bankLiveKey2 == (f_gAll ? io_engKey0 : io_engKey2));
    assert (io_bankLiveKey3 == (f_gAll ? io_engKey0 : (io_merge23 ? io_engKey2 : io_engKey3)));

    // 4. Frozen partner isolation
    if (io_merge01) assert (!io_engHit[1]);
    if (io_merge23) assert (!io_engHit[3]);
    if (f_gAll)     assert ((io_engHit[3:1] == 3'b000));

    // 5. Exact 2-level priority resolution across banks
    assert (io_engHit[0] == (exp_hit01 || (f_gAll && exp_hit23)));
    if (io_engHit[0]) assert (io_engAction0 == (exp_hit01 ? exp_act01 : exp_act23));

    assert (io_engHit[1] == (!io_merge01 && io_bankHit[1]));
    if (io_engHit[1]) assert (io_engAction1 == io_bankAction1);

    assert (io_engHit[2] == (!f_gAll && exp_hit23));
    if (io_engHit[2]) assert (io_engAction2 == exp_act23);

    assert (io_engHit[3] == (!f_gAll && !io_merge23 && io_bankHit[3]));
    if (io_engHit[3]) assert (io_engAction3 == io_bankAction3);
  end

  // 6. Unbounded temporal write-lock immutability across merged partner banks
  always @(posedge clock) begin
    if (f_past_valid && !reset && !$past(reset) &&
        $past(io_runEn[0]) && $past(f_gAll) && f_gAll &&
        (io_engKey0 == $past(io_engKey0))) begin
      assert (io_engHit[0] == $past(io_engHit[0]));
      if (io_engHit[0]) assert (io_engAction0 == $past(io_engAction0));
    end
  end

  // 7. Monolithic 48-rule shadow TCAM check in depth-5 BMC (up to 4 sequential rule writes;
  // full 2^3312-state unbounded equivalence is proved by Yosys equiv_proofs.ys)
`ifdef BMC_EQUIV
  reg [19:0] f_kv    [0:47];
  reg [19:0] f_km    [0:47];
  reg        f_valid [0:47];
  reg [27:0] f_act   [0:47];

  wire [5:0] wr_flat = ({4'd0, wr_bank} * 6'd12) + {2'd0, wr_slot};

  integer k;
  always @(posedge clock) begin
    if (reset) begin
      for (k = 0; k < 48; k = k + 1) begin
        f_kv[k]    <= 20'd0;
        f_km[k]    <= 20'd0;
        f_valid[k] <= 1'b0;
        f_act[k]   <= 28'd0;
      end
    end else if (io_wrEn && !io_bankLocked[wr_bank] && (wr_slot < 4'd12)) begin
      f_kv[wr_flat]    <= io_wrData[19:0];
      f_km[wr_flat]    <= io_wrData[39:20];
      f_valid[wr_flat] <= io_wrData[40];
      f_act[wr_flat]   <= io_wrData[68:41];
    end
  end

  reg        f_e0_hit, f_e1_hit, f_e2_hit, f_e3_hit;
  reg [27:0] f_e0_act, f_e1_act, f_e2_act, f_e3_act;
  integer j;
  always @(*) begin
    f_e0_hit = 1'b0; f_e0_act = 28'd0;
    f_e1_hit = 1'b0; f_e1_act = 28'd0;
    f_e2_hit = 1'b0; f_e2_act = 28'd0;
    f_e3_hit = 1'b0; f_e3_act = 28'd0;

    for (j = 47; j >= 0; j = j - 1) begin
      if (((j < 12) || (io_merge01 && (j < 24)) || f_gAll) &&
          f_valid[j] && (((io_engKey0 ^ f_kv[j]) & f_km[j]) == 20'd0)) begin
        f_e0_hit = 1'b1;
        f_e0_act = f_act[j];
      end
    end

    if (!io_merge01) begin
      for (j = 23; j >= 12; j = j - 1) begin
        if (f_valid[j] && (((io_engKey1 ^ f_kv[j]) & f_km[j]) == 20'd0)) begin
          f_e1_hit = 1'b1;
          f_e1_act = f_act[j];
        end
      end
    end

    if (!f_gAll) begin
      for (j = 47; j >= 24; j = j - 1) begin
        if (((j < 36) || io_merge23) &&
            f_valid[j] && (((io_engKey2 ^ f_kv[j]) & f_km[j]) == 20'd0)) begin
          f_e2_hit = 1'b1;
          f_e2_act = f_act[j];
        end
      end
    end

    if (!f_gAll && !io_merge23) begin
      for (j = 47; j >= 36; j = j - 1) begin
        if (f_valid[j] && (((io_engKey3 ^ f_kv[j]) & f_km[j]) == 20'd0)) begin
          f_e3_hit = 1'b1;
          f_e3_act = f_act[j];
        end
      end
    end

    if (f_past_valid) begin
      assert (io_engHit[0] == f_e0_hit);
      if (f_e0_hit) assert (io_engAction0 == f_e0_act);
      assert (io_engHit[1] == f_e1_hit);
      if (f_e1_hit) assert (io_engAction1 == f_e1_act);
      assert (io_engHit[2] == f_e2_hit);
      if (f_e2_hit) assert (io_engAction2 == f_e2_act);
      assert (io_engHit[3] == f_e3_hit);
      if (f_e3_hit) assert (io_engAction3 == f_e3_act);
    end
  end
`endif

  // 8. Reachability covers for 1x48, 2x24, priority override, and ganged write lock
  always @(posedge clock) begin
    cover (f_past_valid && !reset && f_gAll && !io_bankHit[0] && !io_bankHit[1] && !io_bankHit[2] && io_bankHit[3] && io_engHit[0]);
    cover (f_past_valid && !reset && f_gAll && io_bankHit[0] && io_bankHit[3] && (io_bankAction0 != io_bankAction3) && (io_engAction0 == io_bankAction0));
    cover (f_past_valid && !reset && io_merge23 && !f_gAll && !io_bankHit[2] && io_bankHit[3] && io_engHit[2] && !io_engHit[3]);
    cover (f_past_valid && !reset && f_gAll && io_runEn[0] && !io_runEn[3] && io_bankWrRejected[3]);
  end
`endif

endmodule

`default_nettype wire
