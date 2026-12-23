<!---

This file is used to generate your project datasheet. Please fill in the information below and delete any unused
sections.

You can also include images in this folder and reference them in the markdown. Each image must be less than
512 kb in size, and the combined size of all images must be less than 1 MB.
-->

## How it works

MatchWire is a programmable protocol emulator. Instead of fixed UART, SPI or I2C blocks, it runs protocols as tables of ternary (0/1/don't-care) match rules.

There are 48 rules in four banks of 12, feeding four engines. Every clock cycle, each engine compares its state, two input pins and their edges, its timer and counters, its FIFO status and two event inputs against its rules. The highest-priority match decides the next state, what the output pins do, and what the engine's timer, counters, shift register, FIFOs and CRC unit do. Banks can be ganged, so one engine can use 24 or all 48 rules for bigger protocols, or four engines can run four protocols at once.

Rule programs are loaded over a 5-pin SPI host port. The repository includes 43 verified programs, among them UART, SPI master and slave, I2C master and target, 1-Wire, CAN arbitration, JTAG, USB low-speed with CRC-16, whole 10BASE-T Ethernet frames, WS2812B, DMX512 and I2S.

Every output pin chooses its own source, so engines can't fight over a pin. All inputs are synchronized. An open-drain mask stops engines from driving shared buses high, and a per-engine watchdog stops a stuck engine, releases its pins and interrupts the host.

The design runs at 50 MHz. It signs off at 68.77 MHz in the slow corner and 108 MHz typical. The full register map and rule format are in [ARCHITECTURE.md](ARCHITECTURE.md).

## How to test

With the demo board's microcontroller as SPI host:

1. Read status register `0x04` (`WhoAmI`, should return `0xA5`) and `0x0B` (`Version`, should return `0x14`) to check the link.
2. Load a rule program from `host/verified_bitstreams.json` with the Python SDK in `host/`. Each rule is a `WRITE_STAGING` of 9 bytes followed by `COMMIT_RULE`.
3. Set the engine's timer reloads, input selects and output pin routing with `WRITE_CFG`. Each program's `setup` block in the same file lists the other engine settings it needs.
4. Push bytes with `PUSH_TX`, start the engine by setting its bit in `RunMerge` (`0x00`), and read results with `POP_RX`.

`host/tt_rp2040_bringup.py` walks through this for several protocols.

In simulation: `make` in `test/` runs the cocotb suite (`SIM=icarus`, `SIM=verilator` or `GATES=yes`). `sbt test` in `chisel/` runs the Chisel unit, fuzzing and protocol tests. The `.sby` files in `formal/` hold the formal proofs.

## External hardware

The host port uses `ui[0]` (SCLK), `ui[1]` (CS_N), `ui[2]` (MOSI), `uo[0]` (MISO) and `uo[1]` (IRQ).

Connect protocol devices to `uio[7:0]`, `ui[7:3]` and `uo[7:2]` as the loaded program needs. Open-drain buses (I2C, 1-Wire, CAN) need pull-up resistors on `uio` pins. `uo` outputs are push-pull and drive low while unused or while their engine is halted, so put idle-high lines such as UART TX on a `uio` pin with a pull-up if the receiver mustn't see a break.
