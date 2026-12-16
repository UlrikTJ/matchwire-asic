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

  // Optional open-drain I2C bus bridge on uio[1:0] for cocotbext-i2c I2cMemory tests
  reg       i2c_bus_en;
  reg       i2c_sda_slave_o;
  reg       i2c_scl_slave_o;

  // Optional SPI slave bridge on ui_in[5:4]/uio[1:0] for cocotbext-spi SpiMaster tests
  reg       spi_proto_en;
  reg       pspi_sclk;
  reg       pspi_cs_n;
  reg       pspi_mosi;

  wire [7:0] uo_out;
  wire [7:0] uio_out;
  wire [7:0] uio_oe;

  wire       i2c_sda_bus = (~(uio_oe[0] & ~uio_out[0])) & i2c_sda_slave_o;
  wire       i2c_scl_bus = (~(uio_oe[1] & ~uio_out[1])) & i2c_scl_slave_o;
  wire [7:0] uio_in_eff  = i2c_bus_en
      ? {uio_in[7:2], i2c_scl_bus, i2c_sda_bus}
      : (spi_proto_en ? {uio_in[7:2], pspi_mosi, uio_in[0]} : uio_in);

  wire [3:0] proto_hi_eff = spi_proto_en ? {proto_in_hi[3:2], pspi_cs_n, pspi_sclk} : proto_in_hi;
  wire [7:0] ui_in = {proto_hi_eff, uart_rx_pin, host_mosi, host_cs_n, host_sclk};
  wire host_miso   = uo_out[0];
  wire host_irq    = uo_out[1];
  wire uart_tx_pin = uo_out[2];
  wire pspi_miso   = uio_oe[0] ? uio_out[0] : 1'b1;

  tt_um_matchwire user_project (
      .ui_in  (ui_in),
      .uo_out (uo_out),
      .uio_in (uio_in_eff),
      .uio_out(uio_out),
      .uio_oe (uio_oe),
      .ena    (ena),
      .clk    (clk),
      .rst_n  (rst_n)
  );

endmodule
