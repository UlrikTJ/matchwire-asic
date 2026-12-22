`default_nettype none

module sync_fifo_formal (
    input wire       clock,
    input wire       reset,
    input wire       io_push,
    input wire [7:0] io_pushData,
    input wire       io_pop,
    input wire       io_flush,
    input wire       io_clearSticky
);

  wire [7:0] io_popData;
  wire       io_valid;
  wire       io_ready;
  wire [2:0] io_count;
  wire       io_overflow;
  wire       io_underflow;

  SyncFifo dut (
      .clock         (clock),
      .reset         (reset),
      .io_push       (io_push),
      .io_pushData   (io_pushData),
      .io_pop        (io_pop),
      .io_popData    (io_popData),
      .io_valid      (io_valid),
      .io_ready      (io_ready),
      .io_count      (io_count),
      .io_flush      (io_flush),
      .io_clearSticky(io_clearSticky),
      .io_overflow   (io_overflow),
      .io_underflow  (io_underflow)
  );

`ifdef FORMAL
  reg f_past_valid = 1'b0;
  always @(posedge clock) f_past_valid <= 1'b1;

  wire f_do_pop  = !reset && !io_flush && io_pop && io_valid;
  wire f_do_push = !reset && !io_flush && io_push && (io_ready || f_do_pop);

  always @(*) begin
    if (!f_past_valid) assume (reset);

    // Structural invariants (proved unboundedly via k-induction once initial sync reset has taken effect)
    if (f_past_valid) begin
      assert (io_count <= 3'd4);
      assert (io_valid == (io_count != 3'd0));
      assert (io_ready == (io_count != 3'd4));
      if (!io_valid) assert (io_popData == 8'd0);
    end
  end

  // Reset, exact count step, and sticky overflow/underflow transition invariants (unbounded)
  always @(posedge clock) begin
    if (f_past_valid && ($past(reset) || $past(io_flush))) begin
      assert (io_count == 3'd0);
      assert (!io_valid);
      assert (io_ready);
      if ($past(reset)) begin
        assert (!io_overflow);
        assert (!io_underflow);
      end else begin
        assert (io_overflow == ($past(io_clearSticky) ? 1'b0 : $past(io_overflow)));
        assert (io_underflow == ($past(io_clearSticky) ? 1'b0 : $past(io_underflow)));
      end
    end else if (f_past_valid && !$past(reset)) begin
      if ($past(f_do_push && !f_do_pop))
        assert (io_count == ($past(io_count) + 3'd1));
      else if ($past(!f_do_push && f_do_pop))
        assert (io_count == ($past(io_count) - 3'd1));
      else
        assert (io_count == $past(io_count));

      assert (io_overflow == ($past(io_clearSticky) ? 1'b0 :
              ($past(io_overflow) || ($past(io_push) && !$past(io_ready) && !$past(f_do_pop)))));
      assert (io_underflow == ($past(io_clearSticky) ? 1'b0 :
              ($past(io_underflow) || ($past(io_pop) && !$past(io_valid)))));
    end
  end

  // Two-element ordering & simultaneous push/pop data contract (exhaustive BMC from reset)
`ifdef BMC_ORDER
  (* anyconst *) reg [2:0] f_addr1;
  (* anyconst *) reg [7:0] f_data1;
  (* anyconst *) reg [7:0] f_data2;
  wire [2:0] f_addr2 = f_addr1 + 3'd1;

  reg [2:0] f_wr_addr = 3'd0;
  reg [2:0] f_rd_addr = 3'd0;
  reg [1:0] f_state   = 2'd0; // 0=IDLE, 1=WAIT_2, 2=BOTH_IN, 3=READ_2

  always @(posedge clock) begin
    if (reset || io_flush) begin
      f_wr_addr <= 3'd0;
      f_rd_addr <= 3'd0;
      f_state   <= 2'd0;
    end else begin
      if (f_do_push) f_wr_addr <= f_wr_addr + 3'd1;
      if (f_do_pop)  f_rd_addr <= f_rd_addr + 3'd1;

      case (f_state)
        2'd0: begin
          if (f_do_push && (f_wr_addr == f_addr1) && (io_pushData == f_data1))
            f_state <= 2'd1;
        end
        2'd1: begin
          if (f_do_pop && (f_rd_addr == f_addr1)) begin
            assert (io_popData == f_data1);
            if (f_do_push && (f_wr_addr == f_addr2) && (io_pushData == f_data2))
              f_state <= 2'd3;
            else
              f_state <= 2'd0;
          end else if (f_do_push && (f_wr_addr == f_addr2) && (io_pushData == f_data2)) begin
            f_state <= 2'd2;
          end
        end
        2'd2: begin
          if (f_do_pop && (f_rd_addr == f_addr1)) begin
            assert (io_popData == f_data1);
            f_state <= 2'd3;
          end
        end
        2'd3: begin
          if (f_do_pop && (f_rd_addr == f_addr2)) begin
            assert (io_popData == f_data2);
            f_state <= 2'd0;
          end
        end
      endcase
    end
  end
`endif

  // Cover reaching full FIFO, simultaneous push+pop when full, and draining
  reg f_saw_sim_full = 1'b0;
  always @(posedge clock) begin
    if (reset) f_saw_sim_full <= 1'b0;
    else if (!io_ready && io_push && io_pop && !io_flush) f_saw_sim_full <= 1'b1;

    cover (f_saw_sim_full && !io_valid);
    cover (f_past_valid && !$past(reset) && $past(io_overflow) && !io_overflow);
    cover (f_past_valid && !$past(reset) && $past(io_underflow) && !io_underflow);
    cover (f_past_valid && !reset && !$past(reset) && ($past(io_count) != 3'd0) && $past(io_flush) && (io_count == 3'd0));
  end
`endif

endmodule

`default_nettype wire
