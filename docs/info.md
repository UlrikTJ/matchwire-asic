<!---

This file is used to generate your project datasheet. Please fill in the information below and delete any unused
sections.

You can also include images in this folder and reference them in the markdown. Each image must be less than
512 kb in size, and the combined size of all images must be less than 1 MB.
-->

## How it works

**MatchWire** is a tiled, gangable TCAM match-action programmable protocol emulator ASIC built in Chisel for IHP 130nm (`ihp-sg13cmos5l`). Instead of hardcoding fixed UART/SPI/I2C blocks or building a conventional pipelined CPU, MatchWire evaluates ternary (`0`/`1`/`X`) rule tables in 1 clock cycle across 4 dynamically gangable 16-rule banks (`4×16 ↔ 2×32 ↔ 1×64`) with pad-edge open-drain and watchdog safety interlocks.

See [ARCHITECTURE.md](ARCHITECTURE.md) for the complete MatchWire v1.1 hardware specification, bit formats, and verification plan.

## How to test

1. **Chisel 7 unit tests (`ChiselSim` + Verilator) & Verilog emission:** run `sbt --batch test "runMain matchwire.EmitVerilog"` inside `chisel/`.
2. **Verilator lint & dual-simulator Cocotb (`SIM=verilator`, `SIM=icarus`, or `GATES=yes`):** run `make` inside `test/`.
3. **SymbiYosys formal verification:** run `sby -f matchwire_top.sby` inside `formal/`.
4. **Cloud CI:** GitHub Actions automatically runs Chisel unit tests, Verilator static lint, dual-simulator `cocotb` + `cocotbext-{uart,i2c,spi}` suites, SymbiYosys formal proofs, LibreLane `ihp-sg13cmos5l` GDS generation, Tiny Tapeout precheck, and gate-level verification on every push.

## External hardware

Connect via the Tiny Tapeout demo board RP2040 SPI host interface (`ui[0..2]`, `uo[0..1]`) to load rule bitstreams and exchange TX/RX FIFO payloads, and wire `uio[7:0]` / `ui[7:3]` / `uo[7:2]` to external UART, SPI, I2C (with pull-up resistors), or optical/pulse-timing targets.
