`default_nettype none

module formal_top (
    input wire       clk,
    input wire       rst_n,
    input wire       ena,
    input wire [7:0] ui_in,
    input wire [7:0] uio_in
);

  wire [7:0] uo_out;
  wire [7:0] uio_out;
  wire [7:0] uio_oe;

  tt_um_matchwire dut (
      .ui_in  (ui_in),
      .uo_out (uo_out),
      .uio_in (uio_in),
      .uio_out(uio_out),
      .uio_oe (uio_oe),
      .ena    (ena),
      .clk    (clk),
      .rst_n  (rst_n)
  );

`ifdef FORMAL
  reg [2:0] f_past_cnt = 3'd0;

  always @(posedge clk) begin
    if (f_past_cnt < 3'd3) begin
      f_past_cnt <= f_past_cnt + 3'd1;
    end

    if (f_past_cnt == 3'd0) begin
      assume (!rst_n);
    end

    // Day-0 safety invariants: bidirectional pads never driven
    assert (uio_oe == 8'h00);
    assert (uio_out == 8'h00);

    // Synchronous active-low reset deterministically clears outputs
    if ((f_past_cnt >= 3'd1) && !$past(rst_n, 1)) begin
      assert (uo_out == 8'h00);
    end

    // Exact 3-cycle pipeline latency (2-FF synchronizer + registered sum)
    if ((f_past_cnt == 3'd3) && $past(rst_n, 1) && $past(rst_n, 2) && $past(rst_n, 3)) begin
      assert (uo_out == ($past(ui_in, 3) + $past(uio_in, 3)));
    end

    // Reachability cover check
    cover ((f_past_cnt == 3'd3) && $past(rst_n, 1) && $past(rst_n, 2) && $past(rst_n, 3) && (uo_out == 8'd50));
  end
`endif

endmodule

`default_nettype wire
