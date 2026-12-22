![](../../workflows/test/badge.svg) ![](../../workflows/formal/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/gds/badge.svg)

# MatchWire

MatchWire is a programmable protocol emulator chip for [Tiny Tapeout](https://tinytapeout.com) (IHP 130 nm, `ihp-sg13cmos5l`, 8×4 tiles), built for the Jane Street Protocol Emulator ASIC Competition.

Instead of fixed UART, SPI and I²C blocks, or a small CPU bit-banging pins, MatchWire runs protocols as tables of ternary match rules. Every clock cycle, each engine compares its current state, input pins, counters and FIFO status against all of its rules at once. The highest-priority matching rule says what happens next: the next state, what the output pins do, and what the timer, counters, shift register, FIFOs and CRC unit should do.

The chip has 48 rules split into four banks of 12. The banks can drive four independent engines, or be ganged so that one engine gets 24 or all 48 rules. A protocol is just a rule program loaded over SPI. The repo ships 41 of them, each checked by a static verifier before it ever reaches the chip.

Rule decisions take one clock cycle. From an input pin changing to an output pin responding takes three cycles (60 ns at 50 MHz): two synchronizer flops, then one engine cycle. The pads add roughly another 10 ns.

A 3D view of the final layout is at https://ulriktj.github.io/matchwire-asic/.

## How it works

```text
                       ┌──────────────────────────────┐
  Host SPI (5 pins) ──►│ Config registers, 72-bit     │  rule writes are blocked
  sclk cs_n mosi       │ rule staging register,       │  while a bank is running
  miso irq             │ FIFO push/pop                │
                       └──┬───────┬───────┬───────┬───┘
                          ▼       ▼       ▼       ▼
                      ┌───────┐┌───────┐┌───────┐┌───────┐
  match keys ────────►│Bank 0 ││Bank 1 ││Bank 2 ││Bank 3 │  4 × 12 ternary rules (0/1/X),
                      │12 rule││12 rule││12 rule││12 rule│  all matched in one cycle
                      └───┬───┘└───┬───┘└───┬───┘└───┬───┘
                          └───┬────┘        └───┬────┘      ganging: 4×12, 2×24,
                              ▼                 ▼            1×24 + 2×12, or 1×48
                      ┌──────────────────────────────────┐
                      │  Engines E0–E3: state, timers,   │
                      │  counters, shift reg, CRC, FIFOs │
                      └───────────────┬──────────────────┘
                                      ▼
                  Output crossbar, open-drain mask, watchdogs
                                      ▼
                19 protocol pins: uio[7:0], ui_in[7:3], uo_out[7:2]
```

**Rule banks.** Each bank holds 12 rules. A rule is a 20-bit value, a 20-bit mask and a 28-bit action. Within a bank, the lowest-numbered matching rule wins. When banks are ganged, Bank 0 beats Bank 1, and the pair (0, 1) beats the pair (2, 3). Halted banks can be reprogrammed while the other engines keep running.

**Engines.** Each engine has:

- a 5-bit state
- a 16-bit down-timer with two reload values (`T0`, `T1`)
- two 4-bit counters
- an 8-bit shift register
- a CRC unit: 16-bit programmable on every engine, plus a fixed CRC-32 on E0
- TX and RX FIFOs (E0's TX FIFO is 8 deep, the rest are 4 deep)

Engines signal each other through a shared 8-bit event bus, and can capture a 16-bit cycle timestamp.

**Match key.** The 20 bits a rule matches on are:

- the engine state
- two input pins, plus their rising and falling edges
- the timer, counter and aux-counter zero flags
- FIFO status
- the next shift-register bit
- two event inputs

Optional match modes reuse some of those bits for byte or 7-bit address comparison, NRZI decoding, or a one-bit "phase" flag.

**Pins and safety.** Every output pin chooses its own source, so two engines can never fight over a pin. All inputs go through two-flop synchronizers, and bidirectional pins read the real pad, not the chip's own output. An open-drain mask stops an engine from driving a shared bus high. A per-engine watchdog stops a stuck engine, releases its pins and raises the host interrupt; the host restarts it.

**Toolchain.** Rules are written in a small Scala DSL (Chisel 7 project). `MatchWireVerifier` checks every program before it's turned into a bitstream: does it fit, can every rule actually fire, are any rules shadowed by higher-priority ones, does it respect the open-drain contract, and are there synchronizer read-back hazards. A Python compiler and disassembler (`host/matchwire_compiler.py`) does the same checks on the host side.

The full register map and rule format are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

### What v1.4 added

- **Event pin select** (`OffEvPinSel`): each engine's two event inputs can come straight from an external pin. That gives four-input protocols such as an SPI slave with chip select, or I²S receive with LRCLK.
- **Sticky interrupts**: engine interrupts now stay set until the host clears them, instead of pulsing for one cycle.
- **FIFO flush**: the host can explicitly empty any engine's TX or RX FIFO.
- **Event counter**: a 16-bit counter on any event-bus channel.
- **Pin readback**: the live `uio_in` pins can be read back over SPI.
- **Version register**: reads `0x14`.
- **Merge write-lock** on `RunMerge`, so a running engine's bank layout can't be changed under it.

Five new protocol programs came with v1.4, and two more (the two-engine photonic ΔT tagger pair) were promoted after the RTL freeze, bringing the total to 41.

## Protocols

All 41 programs are in [Protocols.scala](chisel/src/main/scala/matchwire/Protocols.scala). Each one passes the strict static verifier and is simulated cycle by cycle in [MatchWireProtocolSpec.scala](chisel/src/test/scala/matchwire/MatchWireProtocolSpec.scala) and the cocotb suite under [test/](test/README.md).

"Layout" means the bank arrangement a program needs: `1×12` fits in one bank, `2×24` needs two banks ganged, and `1×48` needs all four.

| Protocol | Layout | Rules | States | Notes |
| :--- | :---: | :---: | :---: | :--- |
| UART TX (8N1) | 1×12 | 7 | 4 | Streams from the TX FIFO; tested up to 115200 baud |
| UART RX (8N1) | 1×12 | 8 | 5 | Samples mid-bit, checks the stop bit, raises an IRQ on a break |
| SPI master, modes 0–3 | 1×12 | 7 | 4 | Full duplex in all four CPOL/CPHA modes; CS stays low while bytes are queued |
| SPI slave, mode 0 / with CS | 1×12 | 7 / 12 | 4 / 6 | CS version tri-states MISO when deselected and keeps queued replies across frames (v1.4) |
| I²C master write | 2×24 | 24 | 16 | The whole TX FIFO as one transaction, ACK checked per byte, NACK raises an IRQ; clock stretching |
| I²C master, write + read + repeated start | 1×48 | 44 | 29 | Tested against an I²C EEPROM model at the standard-mode setting (about 83.5 kHz, safe with clock stretching) and the 400 kHz setting (about 388 kHz), with UM10204 `tLOW`, `tHIGH`, START, repeated START, STOP and bus-free times checked |
| I²C target (slave) | 2×24 | 24 | 13 | Hardware 7-bit address match |
| SPI snooper + trigger | 1×12 | 10 | 5 | Watches a live bus and fires an event on a matching byte |
| Fault injector | 1×12 | 4 | 3 | Pulls a line low for T1+1 cycles, T0+1 cycles after a snooper trigger (in the test, 120 ns long and starting 160 ns after the matching byte) |
| WS2812B LED TX | 1×12 | 12 | 5 | Pulse-width encoding |
| Manchester TX / RX | 1×12 | 6 / 8 | 3 / 4 | IEEE 802.3 encoding; RX recovers the clock from edges |
| 10BASE-T TX / SFD RX / link pulses | 1×12 | 8 / 12 / 4 | 4 / 5 / 3 | Exactly 10 Mbit/s at 50 MHz; normal link pulses every 15.7 ms |
| 10BASE-T TX with FCS-32 | 2×24 | 15 | 8 | Appends the Ethernet CRC-32 using E0's hardware CRC |
| Modbus RTU TX with CRC-16 | 1×12 | 12 | 7 | Reflected CRC-16 appended after the frame; 8N2 or 8N1 |
| 1-Wire master | 1×12 | 12 | 8 | Standard-speed reset, presence, write and read slots; one transaction per batch of bytes |
| PS/2 receive | 1×12 | 12 | 4 | Device-supplied clock, odd parity and stop bit checked, timeout on a cut-off frame |
| USB low-speed NRZI + bit stuffing TX / RX | 2×24 | 16 / 16 | 9 / 7 | Stuffing and unstuffing across byte boundaries, on one line. The pair talks to each other, not to standard USB: its end of packet is one bit long, not two. For real USB receive, use the DPLL below |
| USB low-speed DATA packet with CRC-16 | 2×24 | 24 | 10 | SYNC, PID, payload, CRC-16, end of packet, every bit 33 cycles at 50 MHz (last CRC bit 32 cycles / 20 ns short) |
| USB low-speed receive (DPLL) / handshake TX | 2×24 | 24 / 18 | 8 / 11 | Clock recovery at 33.33 cycles per bit, tolerant of D+/D- skew; the ACK follows USB's 2-bit-time turnaround and the TX lets go of the lines when idle |
| CAN 2.0A TX with arbitration | 1×48 | 37 | 19 | Waits for bus idle, bit stuffing (including after the last bit), backs off on lost arbitration. The host supplies the CRC-15; whole frames decode cleanly in sigrok |
| ARM SWD master | 1×48 | 48 | 27 | 32-bit reads and writes with ADIv5 timing, ACK checking (WAIT and FAULT raise an IRQ), parity from the CRC unit, line reset |
| JTAG TAP master | 2×24 | 16 | 12 | Programmable TMS sequence; 4-bit IR, reads a 32-bit IDCODE |
| Framed packet TX with CRC-16/CCITT | 2×24 | 19 | 12 | Start and end markers, uses two banks |
| I²S stereo TX / RX | 1×12 | 10 / 8 | 5 / 4 | Left-justified framing; RX uses event pin select (v1.4) |
| DMX512 TX | 1×12 | 11 | 7 | Lighting frames with a 96 µs break and 12 µs mark-after-break |
| NEC IR receive | 2×24 | 21 | 9 | Pulse-distance decode, repeat codes (IRQ with no data), timeouts on cut-off frames |
| Photonic coincidence / ΔT / DAC / 2-engine ΔT | 1×12 | 8 / 11 / 7 / 11+2 | 4 / 8 / 4 / 6+2 | Coincidence strobe, 20 ns timestamps, SPI DAC update, signed ΔT pair with no dead time on the B side (strobes for all `\|dT\| <= T0`) |

Multi-engine setups tested end to end:

- four protocols at once: UART TX, SPI master, 1-Wire and photonic ΔT
- a photonic feed-forward router: coincidence and ΔT on E0 trigger an SPI DAC on E1 and UART telemetry on E2
- a ΔT tagger built from two engines, with no dead time on the B side
- USB low-speed receive that triggers an ACK on another engine
- 10BASE-T with TX, SFD receive and link pulses on three engines
- CAN arbitration using all 48 rules
- SPI snooper triggering the fault injector (trigger 120 ns after the matching byte, glitch at 160 ns)
- swapping the program in one bank while the other engines keep running
- switching a target from JTAG to SWD: `spi_master_mode0` sends the select sequence, then the SWD program is loaded and reads the target's ID

Every program in [host/verified_bitstreams.json](host/verified_bitstreams.json) comes with a `setup` block listing the engine settings it expects (bit count, aux count, bit order, constant byte, CRC settings, timestamp capture). A `null` means the program doesn't use that setting or it's your choice, and `notes` says which. `MatchWireHost.apply_verified_setup()` in the SDK writes them for you.

## Changes since the RTL freeze

The silicon was frozen at `3071644`. Everything below changed only rule programs, the bitstream bundle, the SDK and tests. The Verilog in `src/` is the same.

- **SWD master, rewritten.** It samples SWDIO just before the SWCLK rising edge, as ADIv5 specifies. It checks the three ACK bits. On WAIT or FAULT it stops, drops that write's data from the TX FIFO, pushes the ACK to the RX FIFO and raises an interrupt. An OK write puts nothing in the RX FIFO. The engine remembers whether a transfer is a read, so it never drives SWDIO while the target owns the line. Sending `0x00` does a line reset (112 ones, then 8 zeros).
- **SPI slave with chip select.** A reply byte queued while CS is high now survives until the next frame.
- **I²C master at 400 kHz.** The read path now samples at the right point. The 400 kHz test uses `T0 = 32` and `T1 = 29`, which gives a 1.32 µs low and 1.26 µs high time. That's about 388 kHz, inside the UM10204 limits (1.3 µs and 0.6 µs minimum).
- **I²C master NACK handling.** Found by the fuzzers (below). When a device NACKed, the old program sent STOP and then started a new transfer with whatever was left in the TX FIFO, so a data byte went out as a device address. Now it raises the interrupt, drops everything left in the TX FIFO (including any transfer queued behind it), and then sends STOP (36 rules initially; now 44 of 48 after the Round 2 UM10204 START/STOP/bus-free timing fixes).
- **Two-engine ΔT tagger.** Added to the verified catalog, which brings it to 41 programs.
- **Engine setup in the bundle.** The `setup` block and `apply_verified_setup()` described above.
- **Tests.** The CAN arbitration test now measures the idle time and checks the TX FIFO is empty, where before it couldn't fail. The SWD test checks the error flags without masking them, and a new test switches a target from JTAG to SWD.
- **Host tools.** [host/matchwire_timing.py](host/matchwire_timing.py) picks T0/T1 for a bus speed and checks them against datasheet limits (UART, SPI, I²C, WS2812B). `matchwire_compiler.py minimize` merges rules that can be merged without changing behaviour, and checks the result against the original on all 2^20 keys.

## Blind protocol challenge

To test the "protocols it wasn't designed for" claim without choosing easy cases ourselves, a public random beacon picked six protocols from the 49 logic-level decoders in libsigrokdecode that MatchWire didn't already ship. The rules and the drand round were committed before the draw ([challenge/](challenge/README.md)). It drew RC-6 infrared, the T55xx RFID downlink, SEGA's Maple Bus, the AM2302/DHT22 sensor wire, Morse code and the Intel MCS-48 memory bus.

Five of the six run as rule programs on the frozen silicon, each checked by the strict verifier, a model of the far end and sigrok's own decoder:

| Protocol | Rules | Notes |
| :--- | :--- | :--- |
| IR RC-6 (transmit) | 14 | Leader, Manchester bits, double-width toggle bit; modes 0 and 6 |
| T55xx downlink (reader) | 12 | 125 kHz carrier with write gaps; 0 and 1 bursts from one counter counting up or down |
| Maple Bus (transmit) | 12 | Bits on alternating clock lines at about 2 Mbit/s |
| AM2302/DHT22 | 22 / 12 | Both ends: the chip as the sensor, and as the host reading one |
| Morse (transmit) | 12 + 3 | A second engine is the prescaler, so 20 WPM fits the 16-bit timer |

MCS-48 doesn't fit: it moves eight data bits in parallel, and the four engines can present at most four independent bits at once. The challenge README lists what else we left out (the RC-6 carrier, Maple Bus receive, on-chip checksums).

## Silicon status

**v1.4 is the final silicon.** GDS run [49941230664](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49941230664) on commit `3071644` passed all four Tiny Tapeout jobs: `gds`, `precheck`, `gl_test` and `viewer`.

| | v1.4 (final) | v1.3 (`tapeout-v1.3-frozen`) |
| :--- | ---: | ---: |
| Standard cells | 44,282 | 42,856 |
| Flip-flops | 4,775 | 4,711 |
| Placement utilization | 54.0% | 52.6% |
| Metal3 routing usage | 72.10% | 66.93% |
| Routing overflow, DRC, LVS, antenna | all clean | all clean |
| Max clock, slow corner (1.08 V, 125 °C) | 54.45 MHz | 53.25 MHz |
| Max clock, typical (1.20 V, 25 °C) | 86.25 MHz | 84.54 MHz |
| Max clock, fast corner (1.32 V, −40 °C) | 131.22 MHz | 128.04 MHz |
| Setup slack at 50 MHz, slow corner | +1.63 ns | +1.22 ns |
| Hold | +0.0041 ns worst (fast corner, 0 violations) | +0.060 ns worst (fast corner) |
| Routed wire length | 2,373,372 µm | 2,237,991 µm |
| Power (typical) | 19.7 mW | 19.4 mW |
| Gate-level simulation | 20 / 20 at the freeze (61 / 61 post-freeze) | 15 / 15 |

The hold figure needs some context. LibreLane signs off with 0.25 ns of clock uncertainty and a 5% timing derate, so the +4.1 ps is what's left after that guard band, not the distance to a failure. It is still well short of the +0.03 ns we were aiming for, and it means there's no room for further RTL changes.

Metal3 is the only fine-pitch horizontal routing layer in this process, and it's what limits how much logic fits. v1.4 uses 72.1% of it, just over the 72% guard band we had set. It routed with zero overflow and zero DRC violations, and no further RTL changes are planned, so it stands.

Earlier versions are kept as tags: [`tapeout-v1.0-baseline`](https://github.com/UlrikTJ/matchwire-asic/releases/tag/tapeout-v1.0-baseline) (50.47 MHz, full signoff), [`tapeout-v1.2-frozen`](https://github.com/UlrikTJ/matchwire-asic/releases/tag/tapeout-v1.2-frozen) (51.04 MHz; precheck cancelled) and [`tapeout-v1.3-frozen`](https://github.com/UlrikTJ/matchwire-asic/releases/tag/tapeout-v1.3-frozen) (53.25 MHz, full signoff). The full history, including the early experiments that hit 104% Metal3 congestion, is in [docs/ROADMAP.md](docs/ROADMAP.md).

The v1.3 RTL (`f6f5147`) also maps onto a Lattice ECP5-25F FPGA (37% of LUTs, 19% of flip-flops, 39.91 MHz after routing; run [49456583849](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49456583849)). It does not fit an iCE40UP5K.

## How it's verified

1. **Static rule checks.** All 41 programs pass `[PASS (STRICT)]` in both the Scala verifier and the Python compiler. A mutation sweep also feeds the verifier deliberately broken variants of all 41 programs ([MatchWireVerifierSpec.scala](chisel/src/test/scala/matchwire/MatchWireVerifierSpec.scala)).
2. **Differential fuzzing against a reference model.** 100,000 random cycles per run in CI (60,000 on a single bank, 40,000 across ganged layouts) are compared cycle by cycle against a second, hand-written Scala model of the engine ([GoldenModel.scala](chisel/src/main/scala/matchwire/GoldenModel.scala)). It was written alongside the RTL and follows its structure closely, so it catches mistakes in the Chisel and the generated hardware, not misreadings of the spec; the protocol tests and models of the far end cover those. This is part of 62 Scala test specs. On December 21, 2026, a scaled run of **50 seeds × `MW_FUZZ_SCALE=10` (50,000,000 randomized cycles)** passed with 0 failures.
3. **Simulation.** 45 cocotb tests (including [test/test_bringup.py](test/test_bringup.py), which drives the unmodified MicroPython [host/tt_rp2040_bringup.py](host/tt_rp2040_bringup.py) helpers directly against `MatchWireTop`) and 16 randomized fuzzers run on both Verilator and Icarus (61 tests total). They use the cocotbext UART, SPI and I²C models as the other side of the wire, covering things like 115200-baud UART with clock drift, an I²C EEPROM with clock stretching, and an SPI master talking to the chip's SPI slave. One demo streams UART on E0 without a gap while banks 2 and 3 are reprogrammed three times around it (SPI master, then a snoop-and-fault-inject pair, then a 24-rule CRC framer after merging the two banks live); the test checks E0 is still sending when the last phase ends. There are also 23 pytest tests for the host SDK, compiler and VCD waveform annotator ([host/matchwire_wave.py](host/matchwire_wave.py)), and Verilator lint is clean with `-Wall`.

   **Third-party decoders.** CI also runs [sigrok](https://sigrok.org)'s decoders, which we didn't write, over pin captures from the simulation: UART, SPI in all four modes, I²C with clock stretching, WS2812B, whole CAN frames, USB low-speed DATA packets, and the six blind-challenge captures. Each must decode to exactly the bytes or fields that were sent ([test/check_sigrok.py](test/check_sigrok.py)).

   The fuzzers in [test/test_fuzz.py](test/test_fuzz.py) each pit a program from the bundle against a model of the other end of the wire: a UART line with baud drift and glitches, an SPI slave in all four modes, an I²C EEPROM that stretches the clock at random, an I²C bus master, an ADIv5 SWD target that answers WAIT, FAULT or bad parity, a low-speed USB host whose bit rate is off by up to 1.5%, a CAN node that wins arbitration at a random bit, a PS/2 keyboard with an uneven clock, and more. They check every byte and the timing of every bit cell. One fuzzer drives random host traffic (merges, rule writes, FIFO abuse) through the real SPI port against a model of the register docs. CI runs one seed of each; `test/run_fuzz_campaign.py` runs thousands of seeds in parallel. On December 21, 2026, three long campaigns ran **5,180 randomized fuzzer runs** across Verilator and Icarus 13.0 with **0 failures** (200 seeds × scale 3 × all 16 fuzzers on Verilator; 300 seeds × scale 10 × 5 hard fuzzers on Verilator; 30 seeds × scale 2 × all 16 fuzzers on Icarus 13.0) after fixing an ISO 11898-1 SOF bit-stuffing bug in the test model (`fuzz_can_arbitration` and `review_can_final_stuff_bit`).
4. **Formal.** 16 SymbiYosys tasks (6 unbounded proofs, 4 bounded checks, 6 cover). They cover the FIFOs, a rule bank, the pin safety logic, bank ganging, and the engine's zero flags and watchdog. Yosys equivalence proofs show the rule bank matches its spec for every possible 12-rule table (862 of 862 cells). The ganging cluster is shown equivalent with the banks treated as black boxes (3,684 of 3,684 cells). See [formal/equiv_proofs.ys](formal/equiv_proofs.ys).

   A second set of proofs, in [formal/silicon/](formal/silicon/README.md), runs on `src/MatchWireTop.v` itself, the Verilog that was taped out, rather than on modules regenerated from Chisel. All eight suites are unbounded (plus `host_spi.sby cover_deep`, 7/7 traces through step 51). They show:
   - both FIFO sizes behave exactly like an ideal queue
   - the SPI command decoder matches a model of all six commands
   - every pin and engine input follows the crossbar tables, and open-drain pins never drive high
   - the CRC unit matches a bit-serial CRC spec for every polynomial. With the SWD program's settings, the CRC register is exactly the parity of the bits fed in.
   - a running engine's banks can never change under it, a merge that would absorb a running engine is refused, rule writes into a live bank are always rejected, and `FlushFifo` / `OffEvPinSel` follow their specs (`control.sby` on `yices`)
   - each TCAM bank's lookup equals a linear priority scan
   - both engine datapaths (`EngineDatapath` and `EngineDatapath_1`) match a behavioral spec for safe-idle, zero flags, live match key assembly across all match modes, counters, `srNext` forwarding, pin outputs, events, timestamp capture, watchdog, and what goes into and out of both FIFOs (`engine_core.sby`)
   - the wiring between all of these: every input of every submodule and every chip output matches the register map in ARCHITECTURE.md, including reset values, the status registers, bank merging and event routing (`wiring.sby`). Its generator stops if any connection has no spec.

   To check that the proofs can fail, 83 deliberate bugs are planted in copies of the Verilog, one at a time, on every push. For 81 of them a bounded check from reset finds a trace where the harness's assertions fail. The other two only show after 256 cycles or 65,535 events, too deep for a bounded check, and for those the unbounded proof fails.
5. **Gate level.** All 20 cocotb tests that existed at the freeze passed in Tiny Tapeout's `gl_test` job on run [49941230664](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49941230664), with clean precheck, DRC, LVS and antenna checks. On December 22, 2026, all **61/61** post-freeze cocotb tests (rule rewrites, 16 fuzzers, live hot-swap demo, all 6 sigrok captures including whole CAN frames and USB-LS DATA packets, 6 blind-challenge protocols, 10 deep-review regressions and `test_bringup.py`) also passed at gate level (`GATES=yes`, Tiny Tapeout Icarus 13.0, 13 parallel shards, `1h32m33s`, 0 failures) against that exact frozen routed netlist, and **15/15** gate-level captures decoded cleanly with `sigrok-cli` (`libsigrokdecode` 0.5.3). The host modules (`matchwire_sdk.py`, `matchwire_timing.py`, `tt_rp2040_bringup.py`) also pass under real MicroPython 1.22.1 (both with and without `matchwire_timing.py`), after fixing implicitly concatenated adjacent f-strings that MicroPython rejected.

## Known limitations

- **Program size.** 48 rules is the whole budget, and the biggest programs (I²C bidirectional, CAN, SWD) use 37–48 of them.
- **CAN is transmit only, and the host does part of the work.** The program handles bus idle, start of frame, bit stuffing and arbitration. The host computes the CRC-15 and has to change one setting during the last byte, or the trailing padding bits trigger a spurious stuff bit or false arbitration loss on the ACK slot. The program doesn't look at the ACK slot. The steps are in [ARCHITECTURE.md](docs/ARCHITECTURE.md#known-program-limits).
- **SWD needs the host to keep up.** E0's RX FIFO holds 4 bytes, which is one read. Pop each read before the next one finishes, or the FIFO overflows and sets `StickyErr`. Writes put nothing in the FIFO, so they can be queued back to back.
- **No built-in JTAG-to-SWD switch.** The SWD program uses all 48 rules, so the select sequence (`0xE79E`) doesn't fit. Send it with `spi_master_mode0` set to LSB first, then load the SWD program. The test suite does exactly this.
- **SPI slave with chip select.** A reply byte already loaded for the next frame survives `FlushFifo`; halt the engine to drop it. With the watchdog on, waiting between frames with a reply loaded counts as busy, so a long gap will trip it.
- **Outputs that idle high.** `uo_out` pins are push-pull and drive 0 whenever they're unrouted or their engine is halted (including after a watchdog trip). A UART TX on `uo_out` therefore looks like a break until its engine runs, and an active-low chip select on `uo_out` is asserted while its engine is halted. Start the engine before queuing data so the line idles at its proper level, or use a `uio` pin with a pull-up.
- **Rerouting a pin can glitch.** The output crossbar mux is combinational, so change pin routing only while nothing is listening on that pin.
- **Program limits.** A deep review in December 2026 checked every program against its protocol's spec. Two rounds of fixes followed, each fix with a regression test; what remains is listed per program in [ARCHITECTURE.md](docs/ARCHITECTURE.md#known-program-limits). The biggest: the SWD master needs a write's data queued before the data phase (all 48 rules are in use), and the USB, 10BASE-T and long SPI or 1-Wire transfers need the host to keep the FIFOs fed.
- **Chip behaviours that surprise people** (silicon, documented in ARCHITECTURE.md): a watchdog trip stops the engine until the host writes `ClearSticky`, which is global; `POP_RX` returns each byte during the *next* SPI byte, so a frame must end with a byte whose bit 0 is clear or one byte is lost; `IrqEn` resets to `0x07`, so the IRQ pin is live from reset; MISO drives 0 while CS is high, so the chip can't share an SPI bus.
- **Photonic ΔT on a single engine** can't tell 0, 1 or 2 cycles apart; all read as 2. The two-engine tagger removes that floor and measures signed gaps at 20 ns resolution.
- **I²C timing after clock stretching.** When a device holds SCL low for longer than the master's T1 wait, the master holds SCL high for only T0+3 cycles after it sees the release. To keep standard mode's 4.0 µs high time even then, use T0 ≥ 197 at 50 MHz (about 83.5 kHz). The standard-mode tests use that setting (T0 = 197, T1 = 4). Running at a full 100 kHz (T0 = T1 = 124) meets 4.0 µs only while stretches end within the T1 wait. Fast mode is unaffected: T0 = 32, T1 = 25 gives exactly 400 kHz (the tests use T1 = 29, about 388 kHz). `host/matchwire_timing.py` does this arithmetic.
- **Shared CRC settings.** The CRC polynomial and control bits are global, and CRC-32 exists only on E0.
- **I²S** uses left-justified framing, not the one-bit-delayed Philips format.
- **Clock.** Guaranteed timing is 54.45 MHz worst case (slow silicon at 1.08 V and 125 °C), and 86.25 MHz at typical conditions. The demo board's default 60 MHz is fine at room temperature but outside the worst-case guarantee. Protocol timing tracks the board's crystal, and the pads add about 10 ns on top of the internal latencies above.

## Repository layout

```text
challenge/                         blind protocol challenge: pool, drand draw, programs for the drawn protocols
chisel/src/main/scala/matchwire/   Chisel RTL, rule DSL, protocol programs, golden model, verifier
chisel/src/test/scala/matchwire/   unit, fuzzing, protocol and verifier tests
formal/                            SymbiYosys harnesses and Yosys equivalence proofs
host/                              Python SDK, compiler, demo-board bring-up, verified_bitstreams.json
report/                            LaTeX competition report
src/                               generated Verilog, Tiny Tapeout wrapper, LibreLane config
test/                              cocotb tests, fuzzers, sigrok captures and gate-level simulation harness
docs/                              architecture spec, roadmap, Tiny Tapeout datasheet
.github/workflows/                 CI: test, formal and docs on every push; GDS on demand
```

## Running things

Chisel tests, protocol verification and Verilog generation (JDK 21 and sbt):

```sh
cd chisel && sbt --batch test "runMain matchwire.VerifyAllProtocols" "runMain matchwire.EmitBitstreams" "runMain matchwire.EmitVerilog"
```

Lint, host tests and cocotb:

```sh
verilator --lint-only -Wall -Wno-DECLFILENAME --top-module tt_um_matchwire src/project.v src/MatchWireTop.v
pytest host/test_sdk.py host/test_compiler.py
cd test && make SIM=verilator      # or SIM=icarus, or GATES=yes for gate level
python3 check_sigrok.py            # after the cocotb run; needs sigrok-cli
```

Host tools:

```sh
python3 host/matchwire_timing.py i2c --mode fast       # T0/T1 for a bus speed, checked against the spec
python3 host/matchwire_compiler.py minimize            # rules that can be merged, per program
python3 challenge/programs.py                          # the blind-challenge programs at 50 MHz
```

Formal:

```sh
cd chisel && sbt --batch "runMain matchwire.EmitFormal"
cd ../formal
for f in sync_fifo sync_fifo8 tcam_bank safety_interlock bank_ganging engine_datapath; do sby -f $f.sby; done
yosys -s equiv_proofs.ys
```

Proofs on the taped-out Verilog (no sbt needed; see [formal/silicon/README.md](formal/silicon/README.md)):

```sh
cd formal/silicon
for f in fifo crossbar crc control tcam engine_core wiring; do sby -f $f.sby; done
sby -f host_spi.sby prove cover
yosys -q -s tcam_equiv.ys
```

GDS is built on GitHub Actions with `gh workflow run gds.yaml --ref main`. Pushing a `gds-*` or `tapeout-*` tag also starts a build.

More detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) (register map and rule format), [docs/ROADMAP.md](docs/ROADMAP.md) (history and remaining work), [docs/info.md](docs/info.md) (Tiny Tapeout datasheet).

## Use of AI tools

AI coding assistants were used throughout: exploring the architecture, prototyping the Chisel RTL, writing formal harnesses and protocol rules, and debugging tests. A person reviewed the work at every step. Every commit is checked by differential fuzzing against a second model of the engine, formal proofs, lint, simulation on two simulators, and Tiny Tapeout's physical signoff flow.
