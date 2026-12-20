// Unbounded proof of the RX/TX FIFOs exactly as taped out (src/MatchWireTop.v).
//   SyncFifo   = 8-deep (E0 TX)        -> build with -DDEPTH8
//   SyncFifo_1 = 4-deep (all others)   -> default
//
// The harness keeps its own ideal queue (shift-register model, written independently of the
// circular-buffer RTL) and checks every output port against it on every cycle: pop data,
// valid, ready, overflow and underflow. Flush and reset are free inputs.
//
// The internal registers (mem_*, rdPtr, wrPtr, countReg) are made visible with the Yosys
// `expose` pass in the .sby script. They are only used for the strengthening invariant that
// lets k-induction close: the circular buffer holds exactly the ideal queue's contents.
`default_nettype none

module fifo_formal (
    input wire       clock,
    input wire       reset,
    input wire       io_push,
    input wire [7:0] io_pushData,
    input wire       io_pop,
    input wire       io_flush,
    input wire       io_clearSticky
);
`ifdef DEPTH8
  localparam integer D = 8;
  localparam integer AW = 3;
`else
  localparam integer D = 4;
  localparam integer AW = 2;
`endif
  localparam integer CW = AW + 1;

  wire [7:0]    io_popData;
  wire          io_valid, io_ready, io_overflow, io_underflow;
  wire [AW-1:0] rdPtr, wrPtr;
  wire [CW-1:0] countReg;
  wire [7:0]    mem [0:D-1];

`ifdef DEPTH8
  SyncFifo dut (
      .clock(clock), .reset(reset),
      .io_push(io_push), .io_pushData(io_pushData), .io_pop(io_pop), .io_popData(io_popData),
      .io_valid(io_valid), .io_ready(io_ready), .io_flush(io_flush), .io_clearSticky(io_clearSticky),
      .io_overflow(io_overflow), .io_underflow(io_underflow),
      .mem_0(mem[0]), .mem_1(mem[1]), .mem_2(mem[2]), .mem_3(mem[3]),
      .mem_4(mem[4]), .mem_5(mem[5]), .mem_6(mem[6]), .mem_7(mem[7]),
      .rdPtr(rdPtr), .wrPtr(wrPtr), .countReg(countReg)
  );
`else
  SyncFifo_1 dut (
      .clock(clock), .reset(reset),
      .io_push(io_push), .io_pushData(io_pushData), .io_pop(io_pop), .io_popData(io_popData),
      .io_valid(io_valid), .io_ready(io_ready), .io_flush(io_flush), .io_clearSticky(io_clearSticky),
      .io_overflow(io_overflow), .io_underflow(io_underflow),
      .mem_0(mem[0]), .mem_1(mem[1]), .mem_2(mem[2]), .mem_3(mem[3]),
      .rdPtr(rdPtr), .wrPtr(wrPtr), .countReg(countReg)
  );
`endif

`ifdef FORMAL
  reg f_init = 1'b1;
  always @(posedge clock) f_init <= 1'b0;
  always @(*) if (f_init) assume (reset);

  // ---------------- Ideal queue (the spec) ----------------
  reg [7:0]    q [0:D-1];   // q[0] is the oldest entry
  reg [CW-1:0] q_n = 0;
  reg          q_ovf = 1'b0, q_udf = 1'b0;

  // Spec handshake: a pop succeeds when there is data; a push succeeds when there is room,
  // or when the FIFO is full and a pop frees a slot in the same cycle. Flush wins over both.
  wire s_pop  = !io_flush && io_pop && (q_n != 0);
  wire s_push = !io_flush && io_push && ((q_n != D) || s_pop);

  integer i;
  always @(posedge clock) begin
    if (reset) begin
      q_n <= 0; q_ovf <= 1'b0; q_udf <= 1'b0;
    end else begin
      q_ovf <= !io_clearSticky && (q_ovf || (!io_flush && io_push && (q_n == D) && !s_pop));
      q_udf <= !io_clearSticky && (q_udf || (!io_flush && io_pop && (q_n == 0)));
      if (io_flush) begin
        q_n <= 0;
      end else begin
        for (i = 0; i < D; i = i + 1) begin
          if (s_pop) begin
            if (i < D - 1) q[i] <= q[i+1];
            if (s_push && (i == q_n - 1)) q[i] <= io_pushData;
          end else if (s_push && (i == q_n)) begin
            q[i] <= io_pushData;
          end
        end
        q_n <= q_n + (s_push ? 1 : 0) - (s_pop ? 1 : 0);
      end
    end
  end

  // ---------------- Port contract (checked every cycle) ----------------
  always @(*) begin
    if (!f_init && !reset) begin
      assert (io_valid == (q_n != 0));
      assert (io_ready == (q_n != D));
      assert (io_popData == ((q_n != 0) ? q[0] : 8'h00));
      assert (io_overflow == q_ovf);
      assert (io_underflow == q_udf);
    end
  end

  // ---------------- Strengthening invariants (internal) ----------------
  // The circular buffer holds exactly the queue: count matches, the write pointer sits
  // `count` slots after the read pointer, and slot rdPtr+k holds the k-th oldest entry.
  integer k;
  always @(*) begin
    if (!f_init && !reset) begin
      assert (countReg == q_n);
      assert (q_n <= D);
      assert (wrPtr == rdPtr + q_n[AW-1:0]);
      for (k = 0; k < D; k = k + 1)
        if (k < q_n) assert (mem[(rdPtr + k) % D] == q[k]);
    end
  end

  // ---------------- Covers ----------------
  always @(posedge clock) begin
    if (!f_init && !reset) begin
      cover (q_n == D);                                       // fills up
      cover ((q_n == D) && io_push && io_pop && !io_flush);   // push + pop when full
      cover (io_overflow && !io_underflow);
      cover (io_underflow && !io_overflow);
      cover ((q_n != 0) && io_flush);                         // flush with data inside
    end
  end
`endif
endmodule

`default_nettype wire
