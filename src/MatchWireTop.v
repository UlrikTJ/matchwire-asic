// Day-0 bring-up Verilog matching MatchWireTop.scala.
// Regenerated automatically in CI via: sbt --batch "runMain matchwire.EmitVerilog"
module MatchWireTop(
  input        clock,
  input        reset,
  input  [7:0] io_ui_in,
  output [7:0] io_uo_out,
  input  [7:0] io_uio_in,
  output [7:0] io_uio_out,
  output [7:0] io_uio_oe
);
  reg [7:0] uiSync_REG;
  reg [7:0] uiSync;
  reg [7:0] uioSync_REG;
  reg [7:0] uioSync;
  reg [7:0] outReg;

  assign io_uo_out  = outReg;
  assign io_uio_out = 8'h0;
  assign io_uio_oe  = 8'h0;

  always @(posedge clock) begin
    if (reset) begin
      uiSync_REG  <= 8'h0;
      uiSync      <= 8'h0;
      uioSync_REG <= 8'h0;
      uioSync     <= 8'h0;
      outReg      <= 8'h0;
    end else begin
      uiSync_REG  <= io_ui_in;
      uiSync      <= uiSync_REG;
      uioSync_REG <= io_uio_in;
      uioSync     <= uioSync_REG;
      outReg      <= uiSync + uioSync;
    end
  end
endmodule
