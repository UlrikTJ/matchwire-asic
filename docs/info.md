<!---

This file is used to generate your project datasheet. Please fill in the information below and delete any unused
sections.

You can also include images in this folder and reference them in the markdown. Each image must be less than
512 kb in size, and the combined size of all images must be less than 1 MB.
-->

## How it works

**MatchWire v1.4** (`Version = 0x14`) is a tiled, gangable TCAM match-action programmable protocol emulator ASIC built in Chisel for IHP 130nm (`ihp-sg13cmos5l`) on `8×4` Tiny Tapeout tiles. Instead of hardcoding fixed UART/SPI/I2C blocks or building a conventional pipelined CPU, MatchWire evaluates ternary (`0`/`1`/`X`) rule tables in 1 clock cycle through balanced-tree priority encoders across 4 dynamically gangable 12-rule banks (`4×12 ↔ 2×24 ↔ 1×48`) with an 8-byte `E0` TX FIFO (4-byte FIFOs elsewhere), streaming Host SPI bursts (`PUSH_TX`/`POP_RX`), pre-registered zero flags (`timerZeroReg`, `cntZeroReg`, `auxZeroReg`), zero-extra-bit `OffMatchMode` hardware byte/7-bit matching, differential NRZI RX decoding, and `phase_key_mode` subroutine flags, `v1.4` `OffEvPinSel` 4-input pin-selectable event keys, W1C sticky IRQs, explicit FIFO flush, and 16-bit `EvCnt`, LSB-first reflected CRC (including `0x0001` 32-bit SWD even parity) + optional `E0`-only fixed IEEE 802.3 `CRC-32` (`0xEDB88320`, +16 FFs), hardware-atomic `spiTsHiLatch` + 16-bit cycle timestamp capture, compile-time static verification (`MatchWireVerifier` + Python Protocol Compiler/Disassembler), and pad-edge open-drain & watchdog safety interlocks. Preserved baselines `tapeout-v1.0-baseline` (`50.47 MHz`, `10/10` precheck, `7/7` GLS) and `tapeout-v1.2-frozen` (`51.04 MHz`, `10/10` GLS) back up locked **`tapeout-v1.3-frozen`** (`53.25 MHz` worst slow corner, `Metal3 66.93%`, `10/10` precheck, `15/15` GLS, `0` DRC/LVS/Antenna errors) and the gated `v1.4` GDS candidate (`49903685532`).

See [ARCHITECTURE.md](ARCHITECTURE.md) for the complete MatchWire v1.4 hardware specification and [ROADMAP.md](ROADMAP.md) for the dual-track execution plan.

## How to test

1. **Chisel 7 unit tests (`ChiselSim` + Verilator), Static Verifier & Verilog emission:** run `sbt --batch test "runMain matchwire.VerifyAllProtocols" "runMain matchwire.EmitVerilog"` inside `chisel/`.
2. **Verilator lint & dual-simulator Cocotb (`SIM=verilator`, `SIM=icarus`, or `GATES=yes`):** run `make` inside `test/`.
3. **SymbiYosys & Yosys formal verification:** run `sby -f sync_fifo.sby && sby -f sync_fifo8.sby && sby -f tcam_bank.sby && sby -f safety_interlock.sby && sby -f bank_ganging.sby && sby -f engine_datapath.sby && yosys -s equiv_proofs.ys` inside `formal/`.
4. **Cloud CI:** GitHub Actions automatically runs `60` Chisel specs (including 100k-cycle differential fuzzing, `HostSpiSlave` & SWD parity unit tests, wire-level protocol fuzzing, USB-LS DPLL + reflected `CRC-16/USB` `DATA` transaction, 10BASE-T + FCS-32, Modbus CRC-16, CAN `1×48`, SWD `1×48`, JTAG 4-bit IR + 32-bit `IDCODE`, `spi_slave_cs_mode0`, `i2s_stereo_rx`, and `E0` 8-deep TX FIFO / streaming `POP_RX`), strict static verification across all `39` built-in protocols + `stateMask` & 39-protocol mutation sweep + `15` host SDK/compiler `pytest` tests, Verilator `-Wall` static lint, `20` dual-simulator `cocotb` + `cocotbext-{uart,spi,i2c}` suites, and `16` SymbiYosys formal tasks + `2`-step compositional Yosys unbounded equivalence proofs (`862/862` + `3,530/3,530` `$equiv` cells), with LibreLane `ihp-sg13cmos5l` GDS builds, precheck, and gate-level verification.

## External hardware

Connect via the Tiny Tapeout demo board RP2040 SPI host interface (`ui[0..2]`, `uo[0..1]`) to load rule bitstreams and exchange TX/RX FIFO payloads, and wire `uio[7:0]` / `ui[7:3]` / `uo[7:2]` to external UART, SPI, I2C (with pull-up resistors), or optical/pulse-timing targets.
