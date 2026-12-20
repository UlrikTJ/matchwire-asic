# Tests

This folder holds the cocotb testbench ([test.py](test.py) and [tb.v](tb.v)). It treats MatchWire as a black-box Tiny Tapeout project (`tt_um_matchwire`) and talks to it through the host SPI port, with cocotbext UART, SPI and I²C models on the protocol pins. The same 21 tests run on Verilator and Icarus. The last gate-level run, on the final routed netlist at the RTL freeze, passed the 20 tests that existed then.

## Running

Generate fresh Verilog from the Chisel source first (needs JDK 21 and sbt):

```sh
cd ../chisel && sbt --batch "runMain matchwire.EmitVerilog" && cd ../test
```

Then pick a simulator:

```sh
make -B SIM=verilator   # fastest
make -B SIM=icarus      # four-state, event-driven
make -B GATES=yes       # gate level; copy the routed netlist to test/gate_level_netlist.v first
```

To run one test: `make COCOTB_TEST_FILTER=test_uart_tx_with_cocotbext`.

Open the waveform with `gtkwave tb.fst tb.gtkw` or `surfer tb.fst`.

## Things that bite

- **Fast TX protocols.** One host SPI byte takes 80 system clocks. For fast TX protocols (10BASE-T, JTAG), push the TX bytes before starting the engine, or the FIFO runs dry mid-frame.
- **Receiver models and pin routing.** Attach receiver models such as `UartSink` only after the pin is routed and idling. Rerouting a pin can make a zero-width glitch in gate-level simulation, and the receiver will read it as a start bit.
- **Gate-level speed.** Keep timer values small, so the gate-level run stays reasonably fast.

## Other test suites

- Chisel unit, fuzzing, protocol and verifier tests: `cd ../chisel && sbt --batch test`
- Verify all 41 rule programs: `cd ../chisel && sbt --batch "runMain matchwire.VerifyAllProtocols"`
- Host SDK and compiler: `pytest ../host/test_sdk.py ../host/test_compiler.py`
- Formal proofs:
  ```sh
  cd ../chisel && sbt --batch "runMain matchwire.EmitFormal" && cd ../formal
  for f in sync_fifo sync_fifo8 tcam_bank safety_interlock bank_ganging engine_datapath; do sby -f $f.sby; done
  yosys -s equiv_proofs.ys
  ```
