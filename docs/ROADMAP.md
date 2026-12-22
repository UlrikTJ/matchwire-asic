# Roadmap and silicon history

**Where things stand (December 21, 2026):** v1.4 is the final silicon. GDS run [49941230664](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49941230664) on commit `3071644` passed all four Tiny Tapeout jobs. No further RTL or `src/config.json` changes are planned, so the rest of the time goes into demos, tooling, the report, and fixes that only touch rule programs and tests.

v1.4 isn't tagged. A `tapeout-*` tag would start another GDS run, and cancelling it would leave a red or grey run on the board. The last tagged version, [`tapeout-v1.3-frozen`](https://github.com/UlrikTJ/matchwire-asic/releases/tag/tapeout-v1.3-frozen), stays as the fallback.

| | |
| :--- | :--- |
| Submission deadline | January 18, 2027, 11:59 pm AoE |
| Shuttle | Tiny Tapeout IHP 130 nm (`ihp-sg13cmos5l`), 8×4 tiles |

## How we got here

| Version | Commit | GDS run | What changed | Result |
| :--- | :--- | :--- | :--- | :--- |
| Week 1: 4×4 prototype | | [49194292759](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49194292759) | One 16-rule bank, 4-deep FIFOs | Clean signoff: 11,356 cells, 35.6% utilization, 58.74 MHz slow corner, 3/3 gate-level tests |
| Week 2: 8×4 with 4×16 rules | | [49203431773](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49203431773) | Four 16-rule banks, 8-deep FIFOs | 50,743 cells and 104.6% Metal3 usage; detailed routing timed out. This is why the design has 12 rules per bank. |
| v1.0 (`tapeout-v1.0-baseline`) | `727c21c` | [49346351516](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49346351516) | First full 4×12 design with ganging | 50.47 MHz, 40,351 cells, Metal3 55.64%, precheck 10/10, gate level 7/7 |
| v1.2 (`tapeout-v1.2-frozen`) | `1d1b8d1` | [49416236513](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49416236513) | Pre-registered zero flags, match modes, atomic timestamp reads, strict setup signoff | 51.04 MHz, 42,143 cells, Metal3 62.55%, gate level 10/10 |
| v1.3 first attempt | `28c03c1` | [49449668686](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49449668686) | Reflected CRC, CRC-32 on E0, 8-deep E0 TX FIFO, streaming RX pops, phase flag | Missed slow-corner setup by 0.33 ns on one path, because post-route timing repair was off by default |
| v1.3 (`tapeout-v1.3-frozen`) | `fd9b3a5` | [49520049410](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49520049410) | No RTL change; turned on post-route timing repair | 53.25 MHz, 42,856 cells, Metal3 66.93%, precheck 10/10, gate level 15/15 |
| v1.4 first run | `12a1ee9` | [49903685532](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49903685532) | Event pin select, sticky IRQs, FIFO flush, event counter, version register, merge write-lock | Layout and precheck passed. One gate-level test failed because of the test, not the chip (see below). |
| **v1.4 (final)** | `3071644` | [49941230664](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49941230664) | Test fixes only; same RTL | **54.45 MHz, 44,282 cells, Metal3 72.10%, precheck pass, gate level 20/20** |

The v1.4 gate-level failure is worth remembering. A UART test attached its receiver model before routing the TX pin. In zero-delay gate-level simulation, the four flops of the pin's source select update one after another within the same instant, so the pin glitched for zero time. The receiver read that as a start bit. RTL simulation never shows it, because there the select changes as one value. The fix was to attach receivers only once the line is idling high. The same lesson applies to real hardware: the output crossbar mux is combinational, so reroute pins only while nothing is listening.

## v1.4 against its gates

Before starting v1.4, we set gates it had to meet to replace v1.3:

| Gate | Target | v1.4 result |
| :--- | :--- | :--- |
| All four jobs green | `gds`, `precheck`, `gl_test`, `viewer` | Met (run 49941230664) |
| Clean physical checks | 0 DRC, LVS and antenna errors | Met |
| Slow-corner setup slack | at least +0.35 ns | Met: +1.63 ns (54.45 MHz) |
| Fast-corner hold slack | at least +0.03 ns | Missed: +0.0041 ns (4.1 ps), with no hold violations. Typical corner +0.19 ns, slow corner +0.49 ns. |
| Metal3 usage | below 72% | Just over: 72.10%, with zero overflow and a clean detailed route |

Two gates were missed, and both were margins rather than hard limits.

The Metal3 gate protected against a route that wouldn't converge on a later rebuild. This route converged cleanly and the RTL is done, so v1.4 goes ahead. Any future RTL change would have very little routing headroom left.

The hold gate is the one to be honest about. LibreLane signs off with 0.25 ns of clock uncertainty and a 5% timing derate, and the +4.1 ps is what's left after that. So the chip isn't 4 ps from a hold failure, but it has much less margin than the +0.03 ns we wanted. Another reason not to touch the RTL.

## Remaining work (until January 18)

### Rule-program and test fixes (done, no RTL changes)

All of these changed only rule programs, the bitstream bundle, the SDK and tests. `src/` still matches `3071644`.

- **SWD master** (`swd_master_1x48`, 48/48 rules, 27 states). Rewritten to sample SWDIO just before the SWCLK rise, as ADIv5 specifies. The read/write bit is kept in `outC` with the phase flag, so the engine never drives SWDIO while the target owns it, even with reads queued back to back. The ACK is checked bit by bit: WAIT or FAULT drops the write's data, pushes the ACK to RX and raises an IRQ. Reads count their 4 bytes with `aux`. `0x00` sends a line reset (112 ones, 8 zeros). The Scala and cocotb target models now drive on the rising edge, like a real target.
- **SWD RX handling.** An OK write used to push its ACK into the RX FIFO. A host that didn't pop it overflowed the FIFO on the next read, and the tests hid that by masking the overflow bit. OK writes now push nothing. The tests check `StickyErr` unmasked, and the one case that still overflows (two reads queued without popping in between) is asserted and documented.
- **JTAG-to-SWD switch.** There's no room for the select sequence in the SWD program, so a new cocotb test sends it with `spi_master_mode0` (LSB first) and then loads the SWD program, against a target model that starts in JTAG mode.
- **SPI slave with CS** (`spi_slave_cs_mode0`, 12/12 rules, 6 states). A reply byte loaded while CS is high now survives to the next frame, checked against `cocotbext-spi`.
- **I²C at 400 kHz** (`i2c_master_bidir_1x48`). Read sampling now goes through `RX_SCL_LO`. The 400 kHz test uses `T0 = 32` and `T1 = 29`, giving a 1.32 µs low and 1.26 µs high time (about 388 kHz), and an edge-level monitor checks both against UM10204 in the write and the repeated-start read.
- **CAN arbitration test.** The two checks that couldn't fail were replaced. The test now holds the bus busy for 24 cycles, checks at least 144 idle cycles before the start of frame and 200 silent cycles after it, and checks the TX FIFO is empty after losing arbitration.
- **Catalog.** `photonic_dt_primary` (11 rules, 6 states — updated post-audit to strobe on `dT = +1` and negative `dT`) and `photonic_dt_secondary` (2 rules) are now strict-verified, for 41 programs in total.
- **Engine setup in the bundle.** Every program in `verified_bitstreams.json` now lists the engine settings it expects, and the SDK's `apply_verified_setup()` writes them.

### Proofs on the taped-out Verilog (done)

After the rule fixes, the next step was stronger formal proofs. sbt isn't available in every environment we work in, so instead of new Chisel probe modules the new proofs read `src/MatchWireTop.v` directly, using Yosys `expose` and `cutpoint`. That makes them proofs about the chip itself. They're in [formal/silicon/](../formal/silicon/README.md) and run in the `formal` workflow:

- unbounded FIFO data and ordering for both FIFO sizes (replacing the bounded ordering check)
- the host SPI decoder against a model of all six commands
- every crossbar pin and engine input, all four engines
- the CRC unit for every polynomial, plus the SWD parity theorem
- control plane: a running engine's banks never change, `RunMerge` is atomic and not stricter than needed, rule writes into live banks are rejected, IRQ clear rules, the event counter's saturation, the tear-free timestamp and event-counter latches, `FlushFifo` and `OffEvPinSel` (`smtbmc yices`)
- TCAM bank storage, write lock, and lookup equivalence on the silicon module
- full engine datapath (`engine_core.sby`): halt/watchdog safe-idle, zero flags, live match key assembly across all match modes, counters, `srNext` forwarding, pin outputs, events, timestamp capture, watchdog, and everything that goes into and out of both FIFOs
- the top level's register map and wiring (`wiring.sby`): every input of every submodule and every chip output, against the register tables in ARCHITECTURE.md

83 planted bugs (`run_mutants.py`, run in CI): **81/83** give a failing trace from reset, and **2/83** are documented `DEEP_ONLY` (256 cycles or 65,535 events), where the unbounded proof fails. `host_spi.sby cover_deep` also passed (7/7 traces through step 51, `17m36s`).

### Fuzzing (done)

`test/test_fuzz.py` adds 16 randomized fuzzers. Fifteen drive a program from the bundle against a model of the far end of the wire, and one throws random host traffic at the control plane through the real SPI port. Every failure prints a seed that reproduces it. CI runs one seed of each; `test/run_fuzz_campaign.py` runs many seeds in parallel. `MW_FUZZ_SCALE` and `MW_FUZZ_SEED` now scale the Scala differential fuzzing the same way.

What the fuzzers found so far:

- **I²C master after a NACK** (fixed in the rules). The program sent STOP and then started a new transfer with the leftover TX bytes, so a data byte went out as an address. It now drains the TX FIFO before STOP, which also drops any transfer queued behind the failed one.
- **Active-low chip select on `uo_out`** (documented). Halted engines drive `uo_out` low, so a chip select there is asserted until the program starts. Start the engine before queuing bytes.

All long runs listed in [LONG_RUNS.md](LONG_RUNS.md) completed with **0 failures** (see below): 5,180/5,180 randomized cocotb fuzzer runs and 50,000,000 cycles of Scala `GoldenModel` fuzzing (December 21, 2026, at `34cc8aa`), `host_spi.sby cover_deep`, and **61/61** post-freeze gate-level tests against the frozen `49941230664` netlist (re-run December 22, 2026 after the third review).

### Demos, tooling and the blind challenge (done)

- **Blind protocol challenge** ([challenge/](../challenge/README.md)). The rules, a pool of 49 sigrok protocols we didn't ship, and a future drand round were committed first; round 34996612 then drew six. Five run as rule programs on the frozen silicon (RC-6 transmit, the T55xx reader downlink, Maple Bus transmit, the AM2302 from both ends, and Morse with a second engine as prescaler), each against a model of the far end and sigrok's own decoder. MCS-48 doesn't fit: it needs eight parallel data bits.
- **Third-party decoding in CI.** sigrok's decoders read captures of UART, SPI (all four modes), I²C with stretching, WS2812B, CAN frames, USB low-speed DATA packets and the challenge protocols (`test/check_sigrok.py`).
- **Live hot-swap demo** (`test/test_demo.py`). E0 streams 330 UART frames with no gap while E2/E3 go from an SPI master to a snoop-and-fault-inject pair to a 24-rule CRC framer, including a live merge of banks 2+3. Writes into E0's bank and a merge of E0's banks are refused while it runs, each raising the lock flag. The first version's 150-byte message ran out before the third phase, so that phase wasn't really tested against a live stream; the test now checks E0 is still sending after every phase.
- **Timing helper** (`host/matchwire_timing.py`). Picks T0/T1 for UART, SPI, I²C and WS2812B and checks them against datasheet limits. It found that after a long clock stretch the I²C master holds SCL high for only T0+3 cycles; the fuzzer now asserts that bound.
- **Rule minimizer** (`matchwire_compiler.py minimize`). Merges same-action rules on adjacent key cubes without changing first-match order, and checks all 2^20 keys against the original. The shipped bundle has three such pairs; they're left as they are, since the bundle must match the Scala emitter.

Done (December 21, 2026):
- **Full engine datapath proof** (`formal/silicon/engine_core.sby`, `gen_engine_core_formal.py`): unbounded k-induction proof of `EngineDatapath` and `EngineDatapath_1` directly on `src/MatchWireTop.v` (cutting `txFifo`/`rxFifo` and exposing `crc`).
- **`control.sby` extended** with `FlushFifo` (`0x08`) and `OffEvPinSel` (`0x4B/5B/6B/7B`) routing proofs (switched to `smtbmc yices`, closing in 3 s).
- **Mutants expanded** from 48 to 59 (now 83, see the third review below).
- **`host_spi.sby cover_deep`** verified (`7/7` cover traces through step 51, `17m36s`).
- **Waveform annotator** ([host/matchwire_wave.py](../host/matchwire_wave.py)): pure-stdlib VCD parser, ASCII timing diagram and edge listing, with optional `matplotlib` SVG/PNG export.
- **End-to-end RP2040 bring-up test** ([test/test_bringup.py](../test/test_bringup.py)): drives the unmodified synchronous MicroPython [host/tt_rp2040_bringup.py](../host/tt_rp2040_bringup.py) helpers directly against `MatchWireTop` (Verilator, Icarus 13.0 and gate level). Caught and fixed a stale RX FIFO read in `demo_i2c_bidir_read()`, added `VERSION == 0x14` check and UM10204 `matchwire_timing` timer selection.
- **Long fuzz campaigns & post-freeze GLS** (run on a 12-thread Ubuntu server, zero `sudo`):
  - **61/61** cocotb tests passed at gate level (`GATES=yes`, Tiny Tapeout Icarus 13.0) against the frozen `49941230664` routed netlist (December 22, 2026: 13 parallel shards, `1h32m33s`, 0 failures, **15/15** gate-level `sigrok-cli` decodes; supersedes the earlier December 21 59/59 run on `34cc8aa`).
  - **5,180/5,180** randomized cocotb fuzzer runs passed with 0 failures (Campaign 1: 200 seeds × scale 3 × 16 fuzzers on Verilator; Campaign 2: 300 seeds × scale 10 × 5 hard fuzzers on Verilator; Campaign 3: 30 seeds × scale 2 × 16 fuzzers on Icarus 13.0) after fixing ISO 11898-1 SOF bit stuffing in `test/test_fuzz.py` and `test/test_review.py` (test-model bug; `can_20a_tx_arb` was right).
  - **50/50 seeds × `MW_FUZZ_SCALE=10` (50,000,000 randomized cycles)** of Scala `GoldenModel` differential fuzzing passed with 0 failures.

Still open before submission: an optional USB low-speed TOKEN/DATA0/ACK loopback demo, and the competition report (`report/sections/*.tex`).

### Deep review (December 2026)

Seven reviewers went through every program, the host tools, the tests and the proofs, each
against the relevant spec. The bugs that could be fixed without more rules are fixed, and each
fix in the bundle has a test that fails on the old bundle (`test/test_review.py`, plus the
existing SWD and I²C tests, which now check what they missed):

- **DMX512 TX.** The break was 16 µs and the mark-after-break 8 µs; E1.11 wants at least 92 µs
  and 12 µs from a transmitter. The break is now counted in T1 periods (96 µs with `aux_cfg = 11`)
  and the MAB gets one more state (12 µs). 11 rules now.
- **10BASE-T SFD receive.** The shift register kept the end of one frame, and with the next
  preamble's first edge it could make a false 0xD5. Both ways back to idle now clear it.
- **USB low-speed DPLL receive.** The edge rules also required D+ to have already flipped, so
  a few nanoseconds of skew between D+ and D- lost the edge and the bit. Edges now key on D-
  alone, and the test skews the lines by up to 9 cycles.
- **Event triggers.** Four trigger rules (`event_spi_dac_tx`, `fault_injector`, `usb_ls_diff_tx`)
  matched both event inputs, so a trigger arriving while the other event line was high was
  missed. They now look at event 0 only.
- **SWD write.** After a write's parity bit the master released SWDIO for the extra clock, and the
  pull-up made it read as the start bit of a new packet. It now drives 0.
- **Setup notes and docs.** 17 programs had notes or `aux_cfg` values that didn't match their
  rules (10BASE-T TX's TP_IDL was 240 ns, not 300). The architecture doc now covers the
  `POP_RX` byte timing, `WRITE_STAGING` byte order, reset values, `ClearSticky` and watchdog
  recovery, and lists the limits that remain per program ("Known program limits").
- **Host tools.** The RP2040 bring-up script sampled MISO after the rising edge, which for
  `POP_RX` is the edge that loads the next byte, so the last bit of a read byte came from the
  next one. It also imported `CfgAddr` in a way that fails on the board, and started the I²C
  demo before queueing the write. The SDK's test mock now models the chip's MISO timing. `verify_rules` ignored masked-off key bits in the value, `pack_action` didn't range-check
  fields, and `apply_verified_setup` now refuses to write T0 = 0 to a program that needs it.
- **Tests that couldn't fail.** The I²C target tests never checked the ACK bits, the SWD model
  didn't check the line after a write, and the CAN fuzzer's idle-time check was off by one when
  the bus was never held busy (seed 949 failed on that). The sigrok checks skipped silently in CI if `sigrok-cli` went
  missing; CI now requires it, and three tests decode their own captures too. The CRC proof
  now checks which bit StepSrBit feeds in (one more mutant, 48 in all at the time).
- **Challenge.** Morse could run two letters together, and the setups now set the input mux
  explicitly. The challenge README lists the limits that remain.

A second round took the fixes that needed more rules or a rewrite:

- **CAN**: a stuff bit after the last bit when it ends a run of five (37 rules). Fuzz seed 256 failed on this.
- **I²C master (1×48)**: START hold, repeated-START setup, STOP setup and the bus-free time after STOP are
  now each 2(T0+1) cycles, counted with the phase bit, so they meet UM10204 whenever `tLOW` does
  (before, tSU;STA was 520 ns at the 400 kHz setting and tBUF a single cycle). `matchwire_timing`
  returns and checks them. 44 rules.
- **I²C write master (2×24)**: rewritten. It sent every byte as its own START…STOP transaction and could
  move SDA and SCL in the same cycle; it now writes the whole FIFO as one transaction with the same
  timing as the 1×48 master, and a NACK raises the IRQ and drops the rest. 24 rules.
- **USB handshake TX**: waits two bit times after the trigger (it answered after 4–6 cycles), drives J
  for a bit after the EOP and then lets go of the lines, so it can share them with a receiver.
- **USB DATA packet TX**: SYNC and PID bits were a cycle short (4% fast); every bit is now 33 cycles (last CRC bit 32 cycles / 20 ns short).
- **USB NRZI receive**: no longer pushes a byte for the 1-bit end of packet that `usb_nrzi_stuff_tx` sends. (A standard 2-bit end of packet still looks like data on one line; `usb_ls_dpll_rx` is the receiver for that.)
- **1-Wire**: rewritten in the same 12 rules. A batch of bytes is one transaction (it used to reset
  before every byte), the reset, presence and slot times meet the standard-speed limits, and every
  slot samples the bus, so reads work (send 0xFF). The RX FIFO gets a presence byte first.
- **PS/2**: odd parity is checked (kept in `outC`), and a frame that stops part way times out (12 rules).
- **NEC IR**: repeat codes raise the IRQ without data, and a cut-off frame times out instead of
  knocking the receiver out of step (now 2×24, 21 rules).
- **SPI master**: CS stays low while bytes are queued, so multi-byte commands are one frame (7 rules).
- **Modbus**: the stop bits are timed by T1, so 8N2, the RTU framing without parity, works.
- **AM2302 host** (challenge): waits up to 1 ms for the sensor's answer instead of checking once at 45 µs.

Still open: late data in SWD writes (all 48 rules are in use) and Modbus with a parity bit. The full list is in ARCHITECTURE.md under "Known program limits". (The static verifier's read-back check was finished in the third review.)

### Third review (December 21, 2026)

Another pass over the rule programs, host tools, tests and proofs, including the fixes from the first
two rounds. The silicon is unaffected. Fixed:

- **USB receiver setup.** `usb_nrzi_unstuff_rx` and `usb_ls_dpll_rx` were missing `sr_eq_mode` in the
  bundle, so `apply_verified_setup()` left the SYNC byte check off. The cocotb tests set that register
  by hand, which hid it.
- **Two-engine photonic tagger.** The strobe stayed silent when B came first or one cycle after A. It
  now fires for every pair inside the window (`photonic_dt_primary`, 11 rules).
- **RP2040 bring-up script.** The I²C demo ignored the requested bus speed and didn't notice a NACK, and
  the demos could start with old bytes in the FIFOs or a pin still driven by the previous demo.
- **SDK.** Out-of-range arguments raise an error where they used to be cut to size, and loading a
  program clears every bank it owns, so rules from an earlier program can't fire.
- **Static verifier.** The read-back check follows several rules in a row, and counts `same_bit` and the
  NRZI reload as reads of the pin.
- **Proofs.** Nine bugs planted in the connections between modules went unnoticed. `wiring.sby` now checks
  every connection in the top level, and `engine_core.sby` every FIFO connection. The mutant list has
  83 bugs, and `random_mutants.py` tries random ones: of 800,
  754 were caught and the other 46 don't change what the chip does.
- **Tests.** Many checks are stricter, and sigrok now also decodes whole CAN frames and USB low-speed DATA
  packets with their CRC-16.

- **MicroPython 1.22.1 check.** Running `host/matchwire_sdk.py`, `host/matchwire_timing.py`, and `host/tt_rp2040_bringup.py` under real MicroPython 1.22.1 (both with and without `matchwire_timing.py`) caught implicitly concatenated adjacent f-strings in `matchwire_sdk.py` and `matchwire_timing.py`, which are now single f-strings; `MachineSpiTransport` also uses `bytearray([...])` for older MicroPython builds. All checks pass with 0 failures.

Two limits came out of it, both now under "Known program limits": CAN frames need the host to
change `n_cfg` during the last byte, and the single-line USB receiver only handles the one-bit end of
packet that its own transmitter sends.

### Report and figures (`report/`)

- Real figures: the routed die and congestion maps, the 4×16 → 4×12 → v1.3 → v1.4 congestion and timing story, and waveforms from `tb.fst` (I²C stretching against an EEPROM, USB low-speed with CRC-16, 10BASE-T with FCS-32, CAN arbitration, photonic ΔT).
- Chapters that are open about the constraints: Metal3, the asymmetric 2 + 3 cycle Ethernet half-bits at 50 MHz, CRC-32 on E0 only, SPI host bandwidth, worst-case clock versus the demo board's 60 MHz, and the AI tooling disclosure.

### Final check (January 13–18)

- Confirm `src/` and `src/config.json` on `main` match commit `3071644`, the commit GDS run 49941230664 was built from.
- Proofread the README, `docs/info.md` and the report, then submit.

## Risks to keep in mind

| Risk | Why it matters | What we do about it |
| :--- | :--- | :--- |
| Metal3 congestion | It's the only fine-pitch horizontal layer, and it's at 72.1%. | No more RTL. If something forced a change, keep it local and avoid wide horizontal buses, FIFOs or readback muxes. |
| Fast-corner hold versus slow-corner setup | Hold buffers added at the fast corner (about 0.6 ns each) eat setup margin at the slow corner. | v1.4 has +1.63 ns of setup slack, but fast-corner hold is only +4.1 ps after the 0.25 ns uncertainty guard band. There's no room for an RTL change. |
| Host SPI bandwidth | At `clk/10` the host needs 80 clocks per byte. 10BASE-T uses a byte every 40 clocks and JTAG every 65, so a FIFO started too early runs dry mid-frame. | Fill the TX FIFO (8 bytes on E0, 4 on the others) while the engine is halted, then start it. |
| Overclaiming in the report | Judges will check. | State the limitations plainly: photonic single-engine ΔT floor, shared CRC settings, partial CAN framing, pad delays, crystal accuracy, `+4.1 ps` fast-corner hold margin, and the 60 MHz board clock against 54.45 MHz worst case. |
