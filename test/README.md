# MatchWire Verification & Simulation Suite

This directory hosts the `cocotb` + `cocotbext-{spi,uart,i2c}` verification harness ([test.py](test.py) and [tb.v](tb.v)) that tests MatchWire as a black-box Tiny Tapeout peripheral (`tt_um_matchwire`) across **Verilator**, **Icarus Verilog**, and **Post-PnR Gate-Level Simulation (`GATES=yes`)**.

## Running Tests

First emit fresh Verilog from the Chisel 7 source (requires JDK 21 + sbt):

```sh
cd ../chisel && sbt --batch "runMain matchwire.EmitVerilog" && cd ../test
```

Then run `cocotb` on either simulator:

```sh
# Fast Verilator RTL simulation + FST waveform
make -B SIM=verilator

# Event-driven 4-state Icarus Verilog simulation
make -B SIM=icarus

# Gate-level simulation (after copying the routed netlist to test/gate_level_netlist.v)
make -B GATES=yes
```

Inspect waveforms (`tb.fst`):

```sh
gtkwave tb.fst tb.gtkw
# or: surfer tb.fst
```

## Full Chisel, Static Verifier & Formal Suite

- **ChiselSim + Differential Fuzzers + Protocol Specs + Verifier Tests:** `cd ../chisel && sbt --batch test`
- **Protocol Verification Certificate CLI:** `cd ../chisel && sbt --batch "runMain matchwire.VerifyAllProtocols"`
- **Host Python SDK Tests:** `pytest ../host/test_sdk.py`
- **SymbiYosys Unbounded Formal Proofs:** `cd ../chisel && sbt --batch "runMain matchwire.EmitFormal" && cd ../formal && sby -f sync_fifo.sby && sby -f tcam_bank.sby && sby -f safety_interlock.sby`
