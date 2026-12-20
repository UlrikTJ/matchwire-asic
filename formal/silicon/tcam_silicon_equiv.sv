// Wrappers for tcam_equiv.ys: the taped-out TcamBank (gate) against the linear-priority-scan
// reference model TcamBankGold from ../tcam_bank_equiv.sv (gold). The silicon module has no
// matchedIdx port (unused at the top level, so firtool removed it), so only hit, action and
// wrRejected are compared.
`default_nettype none

`ifdef SILICON_GATE
module SiliconTcamWrap (
    input  wire        clock, reset,
    input  wire [19:0] io_liveKey,
    input  wire        io_locked, io_wrEn,
    input  wire [3:0]  io_wrIdx,
    input  wire [68:0] io_wrData,
    output wire        out_hit,
    output wire [27:0] out_action,
    output wire        out_wrRejected
);
  TcamBank dut (
      .clock(clock), .reset(reset), .io_liveKey(io_liveKey), .io_hit(out_hit), .io_action(out_action),
      .io_locked(io_locked), .io_wrEn(io_wrEn), .io_wrIdx(io_wrIdx), .io_wrData(io_wrData),
      .io_wrRejected(out_wrRejected)
  );
endmodule
`endif

`ifdef SILICON_GOLD
module SiliconTcamWrap (
    input  wire        clock, reset,
    input  wire [19:0] io_liveKey,
    input  wire        io_locked, io_wrEn,
    input  wire [3:0]  io_wrIdx,
    input  wire [68:0] io_wrData,
    output wire        out_hit,
    output wire [27:0] out_action,
    output wire        out_wrRejected
);
  wire [3:0] unused_idx;
  TcamBankGold dut (
      .clock(clock), .reset(reset), .io_liveKey(io_liveKey), .io_hit(out_hit), .io_matchedIdx(unused_idx),
      .io_action(out_action), .io_locked(io_locked), .io_wrEn(io_wrEn), .io_wrIdx(io_wrIdx),
      .io_wrData(io_wrData), .io_wrRejected(out_wrRejected)
  );
endmodule
`endif

`default_nettype wire
