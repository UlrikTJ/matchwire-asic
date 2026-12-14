`default_nettype none
`timescale 1ns / 1ps

/* MatchWire testbench harness exposing Host SPI and protocol pins cleanly
   for cocotbext-spi and cocotbext-uart across RTL and Gate-Level Simulation.
*/
module tb ();

  initial begin
    $dumpfile("tb.fst");
    $dumpvars(0, tb);
    #1;
  end

  reg clk;
  reg rst_n;
  reg ena;

  reg       host_sclk;
  reg       host_cs_n;
  reg       host_mosi;
  reg       uart_rx_pin;
  reg [3:0] proto_in_hi;
  reg [7:0] uio_in;

  wire [7:0] uo_out;
  wire [7:0] uio_out;
  wire [7:0] uio_oe;

  wire [7:0] ui_in = {proto_in_hi, uart_rx_pin, host_mosi, host_cs_n, host_sclk};
  wire host_miso   = uo_out[0];
  wire host_irq    = uo_out[1];
  wire uart_tx_pin = uo_out[2];

  tt_um_matchwire user_project (
      .ui_in  (ui_in),
      .uo_out (uo_out),
      .uio_in (uio_in),
      .uio_out(uio_out),
      .uio_oe (uio_oe),
      .ena    (ena),
      .clk    (clk),
      .rst_n  (rst_n)
  );

endmodule
