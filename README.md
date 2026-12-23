![](../../workflows/test/badge.svg) ![](../../workflows/formal/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/gds/badge.svg)

# MatchWire

MatchWire is a programmable protocol emulator chip for [Tiny Tapeout](https://tinytapeout.com) (IHP 130 nm, `ihp-sg13cmos5l`, 8×4 tiles), built for the Jane Street Protocol Emulator ASIC Competition.

Instead of fixed UART, SPI and I²C blocks, or a small CPU bit-banging pins, MatchWire runs protocols as tables of ternary match rules. Every clock cycle, each engine compares its current state, input pins, counters and FIFO status against all of its rules at once. The highest-priority matching rule says what happens next: the next state, what the output pins do, and what the timer, counters, shift register, FIFOs and CRC unit should do.

The chip has 48 rules split into four banks of 12. The banks can drive four independent engines, or be ganged so that one engine gets 24 or all 48 rules. A protocol is just a rule program loaded over SPI. The repo ships 43 of them, each checked by a static verifier before it ever reaches the chip.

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

**Host-side features.** The host can read back the live `uio` pins and a version register, flush any engine's FIFOs, count events on a bus channel, and clear engine interrupts one at a time (they stay set until it does). A `RunMerge` write that would change the bank layout under a running engine is refused.

The full register map and rule format are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Protocols

All 43 programs are in [Protocols.scala](chisel/src/main/scala/matchwire/Protocols.scala). Each one passes the strict static verifier and is simulated cycle by cycle in [MatchWireProtocolSpec.scala](chisel/src/test/scala/matchwire/MatchWireProtocolSpec.scala) and the cocotb suite under [test/](test/README.md).

"Layout" means the bank arrangement a program needs: `1×12` fits in one bank, `2×24` needs two banks ganged, and `1×48` needs all four.

| Protocol | Layout | Rules | States | Notes |
| :--- | :---: | :---: | :---: | :--- |
| UART TX (8N1) | 1×12 | 7 | 4 | Streams from the TX FIFO; tested up to 115200 baud |
| UART RX (8N1) | 1×12 | 8 | 5 | Samples mid-bit, checks the stop bit, raises an IRQ on a break |
| SPI master, modes 0–3 | 1×12 | 7 | 4 | Full duplex in all four CPOL/CPHA modes; CS stays low while bytes are queued |
| SPI slave, mode 0 / with CS | 1×12 | 7 / 12 | 4 / 6 | CS version tri-states MISO when deselected and keeps queued replies across frames |
| I²C master write | 2×24 | 24 | 16 | The whole TX FIFO as one transaction, ACK checked per byte, NACK raises an IRQ; clock stretching |
| I²C master, write + read + repeated start | 1×48 | 44 | 29 | Tested against an I²C EEPROM model at the standard-mode setting (about 83.5 kHz, safe with clock stretching) and the 400 kHz setting (about 388 kHz), with UM10204 `tLOW`, `tHIGH`, START, repeated START, STOP and bus-free times checked |
| I²C target (slave) | 2×24 | 24 | 13 | Hardware 7-bit address match |
| SPI snooper + trigger | 1×12 | 10 | 5 | Watches a live bus and fires an event on a matching byte |
| Fault injector | 1×12 | 4 | 3 | Pulls a line low for T1+1 cycles, T0+1 cycles after a snooper trigger (in the test, 120 ns long and starting 160 ns after the matching byte) |
| WS2812B LED TX | 1×12 | 12 | 5 | Pulse-width encoding |
| Manchester TX / RX | 1×12 | 6 / 8 | 3 / 4 | IEEE 802.3 encoding; RX recovers the clock from edges |
| 10BASE-T TX / SFD RX / link pulses | 1×12 | 8 / 12 / 4 | 4 / 5 / 3 | Exactly 10 Mbit/s at 50 MHz; normal link pulses every 15.7 ms |
| 10BASE-T TX with FCS-32 | 2×24 | 15 | 8 | Appends the Ethernet CRC-32 using E0's hardware CRC |
| 10BASE-T whole frames | 2×24 + 1×12 | 24 + 10 | 11 + 4 | Standard frames up to 1,514 bytes. The chip adds the preamble, pads to the 64-byte minimum, appends the FCS, keeps the gap between frames and sends link pulses while idle |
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
| I²S stereo TX / RX | 1×12 | 10 / 8 | 5 / 4 | Left-justified framing; RX takes LRCLK on an event pin |
| DMX512 TX | 1×12 | 11 | 7 | Lighting frames with a 96 µs break and 12 µs mark-after-break |
| NEC IR receive | 2×24 | 21 | 9 | Pulse-distance decode, repeat codes (IRQ with no data), timeouts on cut-off frames |
| Photonic coincidence / ΔT / DAC / 2-engine ΔT | 1×12 | 8 / 11 / 7 / 11+2 | 4 / 8 / 4 / 6+2 | Coincidence strobe, 20 ns timestamps, SPI DAC update, signed ΔT pair with no dead time on the B side (strobes for all `\|dT\| <= T0`) |

Multi-engine setups tested end to end:

- four protocols at once: UART TX, SPI master, 1-Wire and photonic ΔT
- a photonic feed-forward router: coincidence and ΔT on E0 trigger an SPI DAC on E1 and UART telemetry on E2
- a ΔT tagger built from two engines, with no dead time on the B side
- USB low-speed receive that triggers an ACK on another engine
- whole Ethernet frames from two engines, one sending and one keeping time, checked with a UDP broadcast packet
- 10BASE-T with TX, SFD receive and link pulses on three engines
- CAN arbitration using all 48 rules
- SPI snooper triggering the fault injector (trigger 120 ns after the matching byte, glitch at 160 ns)
- swapping the program in one bank while the other engines keep running
- switching a target from JTAG to SWD: `spi_master_mode0` sends the select sequence, then the SWD program is loaded and reads the target's ID

Every program in [host/verified_bitstreams.json](host/verified_bitstreams.json) comes with a `setup` block listing the engine settings it expects (bit count, aux count, bit order, constant byte, CRC settings, timestamp capture). A `null` means the program doesn't use that setting or it's your choice, and `notes` says which. `MatchWireHost.apply_verified_setup()` in the SDK writes them for you.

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

**v1.4 is the final silicon.** GDS run [51288619504](https://github.com/UlrikTJ/matchwire-asic/actions/runs/51288619504) on commit `cd407b0` passed all four Tiny Tapeout jobs: `gds`, `precheck`, `gl_test` and `viewer`. It's guaranteed to 68.77 MHz in the slow corner, so it covers the demo board's default 60 MHz with room to spare.

The earlier v1.4 build (`3071644`, GDS run [49941230664](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49941230664)) has exactly the same RTL. Only four timing-repair margins in `src/config.json` differ.

| | v1.4 (final) | v1.4, earlier build | v1.3 (`tapeout-v1.3-frozen`) |
| :--- | ---: | ---: | ---: |
| Standard cells | 44,828 | 44,282 | 42,856 |
| Flip-flops | 4,775 | 4,775 | 4,711 |
| Placement utilization | 55.0% | 54.0% | 52.6% |
| Metal3 routing usage | 72.38% | 72.10% | 66.93% |
| Routing overflow, DRC, LVS, antenna | all clean | all clean | all clean |
| Max clock, slow corner (1.08 V, 125 °C) | 68.77 MHz | 54.45 MHz | 53.25 MHz |
| Max clock, typical (1.20 V, 25 °C) | 108.04 MHz | 86.25 MHz | 84.54 MHz |
| Max clock, fast corner (1.32 V, −40 °C) | 152.78 MHz | 131.22 MHz | 128.04 MHz |
| Setup slack at 50 MHz, slow corner | +5.46 ns | +1.63 ns | +1.22 ns |
| Worst hold slack (fast corner) | +0.082 ns | +0.004 ns | +0.060 ns |
| Routed wire length | 2,388,498 µm | 2,373,372 µm | 2,237,991 µm |
| Power (typical) | 19.7 mW | 19.7 mW | 19.4 mW |
| Gate-level simulation | 66 / 66 | 66 / 66 | 15 / 15 |

The slacks are what's left after LibreLane's 0.25 ns of clock uncertainty and 5% timing derate. The number to watch is Metal3, the only fine-pitch horizontal routing layer in this process, which limits how much logic fits. At 72.4% it's just over the 72% we had set as a guard band, with zero overflow.

The rule programs, SDK and tests have kept improving since the RTL was frozen, but the RTL itself hasn't changed.

Earlier versions are kept as tags: [`tapeout-v1.0-baseline`](https://github.com/UlrikTJ/matchwire-asic/releases/tag/tapeout-v1.0-baseline) (50.47 MHz, full signoff), [`tapeout-v1.2-frozen`](https://github.com/UlrikTJ/matchwire-asic/releases/tag/tapeout-v1.2-frozen) (51.04 MHz; precheck cancelled) and [`tapeout-v1.3-frozen`](https://github.com/UlrikTJ/matchwire-asic/releases/tag/tapeout-v1.3-frozen) (53.25 MHz, full signoff). [docs/ROADMAP.md](docs/ROADMAP.md) has the full history.

The v1.3 RTL (`f6f5147`) also maps onto a Lattice ECP5-25F FPGA (37% of LUTs, 19% of flip-flops, 39.91 MHz after routing; run [49456583849](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49456583849)). It does not fit an iCE40UP5K.

## How it's verified

| Layer | What runs | Result |
| :--- | :--- | :--- |
| Static rule checks | Scala verifier and Python compiler on every program, plus deliberately broken variants | 43 / 43 pass strict |
| Differential fuzzing | The Chisel engine against a second Scala model, cycle by cycle | 100,000 cycles per push; one 50,000,000-cycle run |
| Simulation | 49 directed cocotb tests and 17 randomized fuzzers, on Verilator and Icarus | 66 / 66, plus 5,180 long fuzz runs |
| Third-party decoding | sigrok's decoders on pin captures from the simulation | 15 / 15 captures |
| Formal, Chisel modules | 16 SymbiYosys tasks and two Yosys equivalence proofs | all pass |
| Formal, final Verilog | Eight unbounded suites on `src/MatchWireTop.v`, and a TCAM equivalence proof | all pass; 83 / 83 planted bugs caught |
| Gate level | The cocotb tests on the final routed netlist | 66 / 66 |

**Static rule checks.** Both verifiers work on exact 20-bit ternary cubes, so "this rule can never fire" is a proof, not a guess. [MatchWireVerifierSpec.scala](chisel/src/test/scala/matchwire/MatchWireVerifierSpec.scala) feeds them broken versions of all 43 programs to check they complain.

**Differential fuzzing.** [GoldenModel.scala](chisel/src/main/scala/matchwire/GoldenModel.scala) is a second, separately written model of the engine. It was written alongside the RTL and follows its structure closely, so it catches mistakes in the Chisel and the generated hardware, not misreadings of the spec. The protocol tests and the models of the far end cover those. It's part of 63 Scala test specs.

**Simulation.** The directed tests use cocotbext's UART, SPI and I²C models as the other side of the wire. Each fuzzer puts a program against a model of its counterpart: a UART line with baud drift and glitches, an I²C EEPROM that stretches the clock at random, an SWD target that answers WAIT, FAULT or bad parity, a USB host running up to 1.5% off speed, a CAN node that wins arbitration at a random bit. They check every byte and the timing of every bit cell. One fuzzer sends random host traffic through the real SPI port and compares the chip with a model of the register docs. [test/README.md](test/README.md) lists them all. The host SDK, compiler and waveform tool have 24 pytest tests of their own.

**Third-party decoding.** [sigrok](https://sigrok.org)'s decoders, which we didn't write, read captures of UART, SPI in all four modes, I²C with clock stretching, WS2812B, whole CAN frames, USB low-speed DATA packets and the blind-challenge protocols. Each capture has to decode to exactly the bytes or fields that were sent.

**Formal.** The proofs in [formal/](formal/) cover modules generated from Chisel: the FIFOs, a rule bank, the pin safety logic, bank ganging, and the engine's zero flags and watchdog. Of the 16 tasks, 6 are unbounded proofs, 4 are bounded checks and 6 are covers. Yosys equivalence proofs show a rule bank matches its spec for every possible 12-rule table (862 of 862 cells), and the ganging network with the banks treated as black boxes (3,684 of 3,684 cells).

The proofs in [formal/silicon/](formal/silicon/README.md) read the final Verilog itself. They show that:

- the FIFOs behave exactly like ideal queues
- the SPI command decoder matches a model of all six commands
- every pin follows the crossbar tables, and open-drain pins never drive high
- the CRC unit matches a bit-serial spec for every polynomial
- a running engine's banks can never change under it
- each rule bank's lookup equals a linear priority scan
- both engine datapaths match a behavioural spec
- every connection between modules matches the register map

To check that the proofs can fail, 83 bugs are planted in copies of the Verilog, one at a time, on every push. For 81 of them a bounded check finds a failing trace from reset. The other two only show after 256 cycles or 65,535 events, too deep for that, and there the unbounded proof fails.

**Gate level.** 61 of the 66 cocotb tests passed in Tiny Tapeout's own `gl_test` job. The other five test Ethernet frames, came later and passed on the same routed netlist on our server. The 15 captures from the gate-level run decode in sigrok too.

## Known limitations

- **Program size.** 48 rules is the whole budget, and the biggest programs (I²C bidirectional, CAN, SWD) use 37–48 of them.
- **CAN is transmit only, and the host does part of the work.** The program handles bus idle, start of frame, bit stuffing and arbitration. The host computes the CRC-15 and has to change one setting during the last byte, or the trailing padding bits trigger a spurious stuff bit or false arbitration loss on the ACK slot. The program doesn't look at the ACK slot. The steps are in [ARCHITECTURE.md](docs/ARCHITECTURE.md#known-program-limits).
- **SWD needs the host to keep up.** E0's RX FIFO holds 4 bytes, which is one read. Pop each read before the next one finishes, or the FIFO overflows and sets `StickyErr`. Writes put nothing in the FIFO, so they can be queued back to back.
- **No built-in JTAG-to-SWD switch.** The SWD program uses all 48 rules, so the select sequence (`0xE79E`) doesn't fit. Send it with `spi_master_mode0` set to LSB first, then load the SWD program.
- **SPI slave with chip select.** A reply byte already loaded for the next frame survives `FlushFifo`; halt the engine to drop it. With the watchdog on, waiting between frames with a reply loaded counts as busy, so a long gap will trip it.
- **Outputs that idle high.** `uo_out` pins are push-pull and drive 0 whenever they're unrouted or their engine is halted (including after a watchdog trip). A UART TX on `uo_out` therefore looks like a break until its engine runs, and an active-low chip select on `uo_out` is asserted while its engine is halted. Start the engine before queuing data so the line idles at its proper level, or use a `uio` pin with a pull-up.
- **Rerouting a pin can glitch.** The output crossbar mux is combinational, so change pin routing only while nothing is listening on that pin.
- **Per-program limits** are listed in [ARCHITECTURE.md](docs/ARCHITECTURE.md#known-program-limits). The biggest: the SWD master needs a write's data queued before the data phase, and the USB, 10BASE-T and long SPI or 1-Wire transfers need the host to keep the FIFOs fed. A whole Ethernet frame has to arrive at the speed of the wire.
- **Chip behaviours that surprise people.** A watchdog trip stops the engine until the host writes `ClearSticky`, which is global; `POP_RX` returns each byte during the *next* SPI byte, so a frame must end with a byte whose bit 0 is clear or one byte is lost; `IrqEn` resets to `0x07`, so the IRQ pin is live from reset; MISO drives 0 while CS is high, so the chip can't share an SPI bus.
- **Photonic ΔT on a single engine** can't tell 0, 1 or 2 cycles apart; all read as 2. The two-engine tagger removes that floor and measures signed gaps at 20 ns resolution.
- **I²C timing after clock stretching.** When a device holds SCL low for longer than the master's T1 wait, the master holds SCL high for only T0+3 cycles after it sees the release. To keep standard mode's 4.0 µs high time even then, use T0 ≥ 197 at 50 MHz (about 83.5 kHz). The standard-mode tests use that setting (T0 = 197, T1 = 4). Running at a full 100 kHz (T0 = T1 = 124) meets 4.0 µs only while stretches end within the T1 wait. Fast mode is unaffected: T0 = 32, T1 = 25 gives exactly 400 kHz (the tests use T1 = 29, about 388 kHz). `host/matchwire_timing.py` does this arithmetic.
- **Shared CRC settings.** The CRC polynomial and control bits are global, and CRC-32 exists only on E0.
- **I²S** uses left-justified framing, not the one-bit-delayed Philips format.
- **Clock.** Guaranteed timing is 68.77 MHz worst case (slow silicon at 1.08 V and 125 °C), and 108 MHz at typical conditions. The project's clock is set to 50 MHz, and the timer values here are for that. The demo board's default 60 MHz is also within the guarantee, and all 66 tests pass at both clocks in simulation. The timer values have to change with the clock: [ARCHITECTURE.md](docs/ARCHITECTURE.md#timer-values-at-50-and-60-mhz) lists both sets. Protocol timing tracks the board's crystal, and the pads add about 10 ns on top of the internal latencies above.

## Things we learned

A few moments shaped the design more than anything planned:

- **Routing, not area, set the size.** The first full chip had 16 rules per bank. The cells fit, but the one horizontal routing layer needed 104.6% of its tracks. With 12 rules per bank and shorter FIFOs it needs between 56% and 72%.
- **One flip-flop held back the clock.** In one 46.45 MHz build, all 69 failing paths started at the same flip-flop, which fed a three-input AND. Storing the AND's result in a register instead, together with a larger setup margin, got the next build to 50.47 MHz.
- **A pulse of zero width broke a test.** In gate-level simulation, a pin's four select bits update one after another within the same instant. The UART model read the resulting glitch as a start bit. Real pins can glitch there too, so pins are only rerouted while nobody is listening.
- **Tests can hide bugs as well as find them.** A test masked an overflow flag that the SWD program was really setting. Two USB programs were missing a setting in the bundle, and nobody noticed because the tests wrote that register by hand.

[docs/ROADMAP.md](docs/ROADMAP.md#things-worth-remembering) has more of these.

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
docs/                              architecture spec, project history, Tiny Tapeout datasheet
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

Proofs on the final Verilog (no sbt needed; see [formal/silicon/README.md](formal/silicon/README.md)):

```sh
cd formal/silicon
for f in fifo crossbar crc control tcam engine_core wiring; do sby -f $f.sby; done
sby -f host_spi.sby prove cover
yosys -q -s tcam_equiv.ys
```

GDS is built on GitHub Actions with `gh workflow run gds.yaml --ref main`. Pushing a `gds-*` or `tapeout-*` tag also starts a build.

More detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) (register map and rule format), [docs/ROADMAP.md](docs/ROADMAP.md) (history and what's left), [docs/LONG_RUNS.md](docs/LONG_RUNS.md) (long fuzz, formal and gate-level runs), [docs/info.md](docs/info.md) (Tiny Tapeout datasheet).

## Use of AI tools

AI coding assistants were used throughout: exploring the architecture, prototyping the Chisel RTL, writing formal harnesses and protocol rules, and debugging tests. A person reviewed the work at every step. Every commit is checked by differential fuzzing against a second model of the engine, formal proofs, lint, simulation on two simulators, and Tiny Tapeout's physical signoff flow.
