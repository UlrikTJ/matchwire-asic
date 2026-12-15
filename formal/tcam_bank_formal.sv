`default_nettype none

module tcam_bank_formal (
    input wire        clock,
    input wire        reset,
    input wire [19:0] io_liveKey,
    input wire        io_locked,
    input wire        io_wrEn,
    input wire [3:0]  io_wrIdx,
    input wire [68:0] io_wrData
);

  wire        io_hit;
  wire [3:0]  io_matchedIdx;
  wire [27:0] io_action;
  wire        io_wrRejected;

  TcamBank dut (
      .clock        (clock),
      .reset        (reset),
      .io_liveKey   (io_liveKey),
      .io_hit       (io_hit),
      .io_matchedIdx(io_matchedIdx),
      .io_action    (io_action),
      .io_locked    (io_locked),
      .io_wrEn      (io_wrEn),
      .io_wrIdx     (io_wrIdx),
      .io_wrData    (io_wrData),
      .io_wrRejected(io_wrRejected)
  );

`ifdef FORMAL
  reg f_past_valid = 1'b0;
  always @(posedge clock) f_past_valid <= 1'b1;

  always @(*) begin
    if (!f_past_valid) assume (reset);

    // Combinational write-lock & bounds reject invariant (unbounded)
    assert (io_wrRejected == (io_wrEn && (io_locked || (io_wrIdx >= 4'd12))));
    if (!io_hit) assert (io_action == 28'd0);
  end

  always @(posedge clock) begin
    // Reset clears all valid bits
    if (f_past_valid && $past(reset)) begin
      assert (!io_hit);
      assert (io_action == 28'd0);
    end

    // Unbounded write-lock & idle-write immutability: locked bank or non-write ignores writes
    if (f_past_valid && !reset && !$past(reset) &&
        ($past(io_locked) || !$past(io_wrEn) || ($past(io_wrIdx) >= 4'd12)) &&
        (io_liveKey == $past(io_liveKey))) begin
      assert (io_hit == $past(io_hit));
      assert (io_matchedIdx == $past(io_matchedIdx));
      assert (io_action == $past(io_action));
    end
  end

  // Shadow model in depth-5 BMC verifying lowest-index priority resolution across up to 4 sequential rule writes
  // (Full 2^828-state unbounded equivalence across all 12 rules is proved by Yosys equiv_proofs.ys)
`ifdef BMC_PRIO
  reg [19:0] f_kv    [0:11];
  reg [19:0] f_km    [0:11];
  reg        f_valid [0:11];
  reg [27:0] f_act   [0:11];

  integer k;
  always @(posedge clock) begin
    if (reset) begin
      for (k = 0; k < 12; k = k + 1) begin
        f_kv[k]    <= 20'd0;
        f_km[k]    <= 20'd0;
        f_valid[k] <= 1'b0;
        f_act[k]   <= 28'd0;
      end
    end else if (io_wrEn && !io_locked && (io_wrIdx < 4'd12)) begin
      f_kv[io_wrIdx]    <= io_wrData[19:0];
      f_km[io_wrIdx]    <= io_wrData[39:20];
      f_valid[io_wrIdx] <= io_wrData[40];
      f_act[io_wrIdx]   <= io_wrData[68:41];
    end
  end

  reg        f_exp_hit;
  reg [3:0]  f_exp_idx;
  reg [27:0] f_exp_act;
  integer j;
  always @(*) begin
    f_exp_hit = 1'b0;
    f_exp_idx = 4'd0;
    f_exp_act = 28'd0;
    for (j = 11; j >= 0; j = j - 1) begin
      if (f_valid[j] && (((io_liveKey ^ f_kv[j]) & f_km[j]) == 20'd0)) begin
        f_exp_hit = 1'b1;
        f_exp_idx = j[3:0];
        f_exp_act = f_act[j];
      end
    end

    if (f_past_valid) begin
      assert (io_hit == f_exp_hit);
      if (f_exp_hit) begin
        assert (io_matchedIdx == f_exp_idx);
        assert (io_action == f_exp_act);
      end
    end
  end
`endif

  // Cover hitting non-zero rule indices including last slot 11 while lower rules don't match
  always @(posedge clock) begin
    cover (f_past_valid && !reset && io_hit && (io_matchedIdx == 4'd5));
    cover (f_past_valid && !reset && io_hit && (io_matchedIdx == 4'd11));
  end
`endif

endmodule

`default_nettype wire
