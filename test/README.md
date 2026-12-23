# Tests

This folder holds the cocotb testbench ([tb.v](tb.v) and eight test modules). It treats MatchWire as a black-box Tiny Tapeout project (`tt_um_matchwire`) and talks to it through the host SPI port, with cocotbext UART, SPI and I²C models on the protocol pins. Everything runs on Verilator and Icarus:

| Module | Tests | What's in it |
| :--- | :--- | :--- |
| [test.py](test.py) | 21 | The main suite: every protocol family, ganging, safety, hot swap |
| [test_fuzz.py](test_fuzz.py) | 17 | Randomized fuzzers (below) |
| [test_demo.py](test_demo.py) | 1 | `demo_live_hot_swap`: E0 streams UART with no gap while E2 and E3 are reprogrammed three times, including a live merge of banks 2+3 |
| [test_sigrok.py](test_sigrok.py) | 6 | Pin captures of UART, SPI (all modes), I²C with stretching, WS2812B, whole CAN frames and USB low-speed DATA packets for sigrok's decoders |
| [test_challenge.py](test_challenge.py) | 6 | The blind-challenge protocols ([challenge/](../challenge/README.md)), each against a model and with a sigrok capture |
| [test_review.py](test_review.py) | 10 | Regression tests for bugs found by checking each program against its protocol's spec: DMX512 break timing, back-to-back Ethernet frames, USB receive with D+/D- skew, USB ACK event routing, CAN's final stuff bit, I²C START/STOP timing, the I²C write master, the USB receiver's extra byte, 1-Wire timing and NEC repeat codes. |
| [test_ethernet.py](test_ethernet.py) | 4 | Whole Ethernet frames, checked from the TD+/TD- waveform: a UDP broadcast with both the 50 and 60 MHz settings, sizes from 1 to 1,514 bytes, a host that's too slow, and link pulses |
| [test_bringup.py](test_bringup.py) | 1 | `bringup_end_to_end_checks_and_demos`: runs the synchronous MicroPython `host/tt_rp2040_bringup.py` helpers directly against simulated `MatchWireTop` |

All 66 tests also pass at gate level, on the final routed netlist (the fuzzers and Ethernet tests with fewer cases). [docs/LONG_RUNS.md](../docs/LONG_RUNS.md) shows how to run that.

## Running

The checked-in `src/MatchWireTop.v` is ready to simulate directly (no `sbt` needed). To regenerate it from Chisel (requires JDK 21 and sbt):

```sh
cd ../chisel && sbt --batch "runMain matchwire.EmitVerilog" && cd ../test
```

Then pick a simulator:

```sh
make -B SIM=verilator   # fastest
make -B SIM=icarus      # four-state, event-driven
make -B GATES=yes       # gate level; copy the routed netlist to test/gate_level_netlist.v first
```

`CLK_MHZ=60 make -B SIM=verilator` runs the same tests with a 60 MHz clock (the default is 50, and CI runs both). Protocols with a fixed speed then get their [60 MHz timer values](../docs/ARCHITECTURE.md#timer-values-at-50-and-60-mhz) and are held to the same limits in real time. All 66 tests and the 15 sigrok decodes pass at both clocks on the Verilog.

To run one test: `make COCOTB_TEST_FILTER=test_uart_tx_with_cocotbext`. To run several, quote the regex for the shell that cocotb's makefile starts: `make "COCOTB_TEST_FILTER='fuzz_(swd|i2c).*'"`.

## Fuzzing

[test_fuzz.py](test_fuzz.py) has one randomized test per area, each with its own model of the far end of the wire:

| Fuzzer | Program(s) | Far end |
| :--- | :--- | :--- |
| `fuzz_uart_rx` | `uart_rx` | Bit-banged line: random rates, baud drift inside the sampling window, idle gaps, bad stop bits, short glitches |
| `fuzz_uart_tx` | `uart_tx` | Cycle-exact 8N1 decoder: every bit cell must be exactly `T0+1` cycles |
| `fuzz_spi_master` | `spi_master_mode0`–`3` | SPI slave model: random mode, divider and data; checks CS framing, SCLK idle level, half period `T0+1`, MOSI stable at sampling |
| `fuzz_spi_slave_cs` | `spi_slave_cs_mode0` | cocotbext-spi master: random frame lengths, queued replies, 0x55 fallback, MISO Hi-Z while deselected |
| `fuzz_i2c_master` | `i2c_master_bidir_1x48` | cocotbext-i2c EEPROM with random clock stretching; writes, repeated-start reads, NACKs; bus monitor for START/STOP and SDA timing |
| `fuzz_i2c_target` | `i2c_target_slave` | cocotbext-i2c master: random own address, writes, reads, traffic to other addresses |
| `fuzz_modbus_crc16_tx` | `modbus_crc16_tx` | 8N1/8N2 decoder plus an independent CRC-16/MODBUS |
| `fuzz_framed_crc16_tx` | `framed_crc16_tx` | SPI sniffer plus an independent CRC-16/CCITT-FALSE |
| `fuzz_eth_fcs32_tx` | `eth_10baset_fcs32_tx` | Cycle-exact Manchester check plus `zlib.crc32` |
| `fuzz_eth_frame_tx` | `eth_10baset_frame_tx` + `eth_10baset_frame_clock` | Decodes the whole frame from the wire and compares it with the standard; the host's speed, SCLK and phase are random |
| `fuzz_swd_master` | `swd_master_1x48` | ADIv5 target answering OK, WAIT, FAULT or bad parity |
| `fuzz_ps2_rx` | `ps2_rx` | PS/2 device with an irregular clock, bad stop bits, bad odd parity, and cut-off frame timeouts |
| `fuzz_ws2812b_tx` | `ws2812b_tx` | Pulse-width checker |
| `fuzz_manchester_loopback` | `manchester_tx` → `manchester_rx` | Independent Manchester decode of the wire, plus the receiver's output |
| `fuzz_usb_ls_dpll_rx` | `usb_ls_dpll_rx` | Low-speed USB host: NRZI, bit stuffing, EOP, bit rate off by up to ±1.5% |
| `fuzz_can_arbitration` | `can_20a_tx_arb` | Competing CAN node: random busy time, wins arbitration at a random recessive bit or stays quiet |
| `fuzz_control_plane` | (no program) | Random host traffic through the real SPI port against a model of the register docs |

`FUZZ_SEED` (default 1) picks the random stream and `FUZZ_SCALE` (default 1) multiplies the number of cases; gate-level runs use a quarter. Every failure message names its parameters, so `FUZZ_SEED=<seed> make COCOTB_TEST_MODULES=test_fuzz COCOTB_TEST_FILTER=<test>` reproduces it. For many seeds at once, use `python3 run_fuzz_campaign.py --seeds 1-200 --scale 3` (see [docs/LONG_RUNS.md](../docs/LONG_RUNS.md)).

Open the waveform with `gtkwave tb.fst tb.gtkw` or `surfer tb.fst`.

## Third-party decoding

`test_sigrok.py` and `test_challenge.py` write `sigrok_captures/<name>.vcd` plus a `<name>.json` naming the sigrok decoder, its options and the exact annotations it must print. After the cocotb run, [check_sigrok.py](check_sigrok.py) runs `sigrok-cli` (libsigrokdecode's own decoders) over each capture and fails on any difference. CI installs `sigrok-cli` from Ubuntu and sets `REQUIRE_SIGROK=1`, so a missing `sigrok-cli` fails there; locally the script skips. The UART, SPI and WS2812B tests also decode their own captures before writing them, so a broken capture fails in cocotb even without sigrok.

Programs timed for slow protocols are simulated with smaller timer values, and the capture is written at the matching speed (`cycle_ns`), or the decoder's speed option is set to match, so the decoder still sees real timing.

## Things that bite

- **Fast TX protocols.** One host SPI byte takes 80 system clocks. For fast TX protocols (10BASE-T, JTAG), push the TX bytes before starting the engine, or the FIFO runs dry mid-frame. cocotbext-spi also pauses between bytes, so whole Ethernet frames go in through `push_frame` in `test_ethernet.py`, which has its own timing.
- **Receiver models and pin routing.** Attach receiver models such as `UartSink` only after the pin is routed and idling. Rerouting a pin can make a zero-width glitch in gate-level simulation, and the receiver will read it as a start bit.
- **Icarus 13 and timestamps.** With Icarus 13.0, three photonic tests fail in RTL simulation because the captured timestamps read 0. They pass with Icarus 12 (which CI uses), with Verilator, and at gate level on Icarus 13.
- **Gate-level speed.** Keep timer values small, so the gate-level run stays reasonably fast.
- **Long frames.** A Maple Bus byte takes 192 cycles at 2 Mbit/s and a one-byte push about 240, so frames longer than the FIFO go in one burst. Slow protocols (Morse, T55xx) can be topped up by polling `FifoFlags`.
- **Pins while halted.** `uo_out` pins drive 0 while their engine is halted, so an active-low chip select there is asserted until the program runs. Start the engine before queuing bytes when the far end cares about the idle level.

## Other test suites

- Chisel unit, fuzzing, protocol and verifier tests: `cd ../chisel && sbt --batch test`
- Verify all 43 rule programs: `cd ../chisel && sbt --batch "runMain matchwire.VerifyAllProtocols"`
- Host SDK and compiler: `pytest ../host/test_sdk.py ../host/test_compiler.py`
- Formal proofs on Chisel-generated modules:
  ```sh
  cd ../chisel && sbt --batch "runMain matchwire.EmitFormal" && cd ../formal
  for f in sync_fifo sync_fifo8 tcam_bank safety_interlock bank_ganging engine_datapath; do sby -f $f.sby; done
  yosys -s equiv_proofs.ys
  ```
- Formal proofs directly on the final `src/MatchWireTop.v` (no sbt needed):
  ```sh
  cd ../formal/silicon
  for f in fifo crossbar crc control tcam engine_core wiring; do sby -f $f.sby; done
  sby -f host_spi.sby prove cover
  yosys -q -s tcam_equiv.ys
  python3 run_mutants.py -j 8
  ```
