# Project history and what's left

v1.4 is the final silicon: commit `cd407b0`, GDS run [51288619504](https://github.com/UlrikTJ/matchwire-asic/actions/runs/51288619504), all four Tiny Tapeout jobs green. The RTL and `src/config.json` are frozen. Rule programs, tests, tools and docs can still change, because none of them touch the chip.

The submission deadline is January 18, 2027, 11:59 pm AoE.

## Versions

| Version | Commit | GDS run | What changed | Result |
| :--- | :--- | :--- | :--- | :--- |
| 4×4-tile prototype | | [49194292759](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49194292759) | One 16-rule bank, 4-deep FIFOs | Clean signoff: 11,356 cells, 35.6% utilization, 58.74 MHz slow corner, 3/3 gate-level tests |
| 8×4 tiles, 4×16 rules | | [49203431773](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49203431773) | Four 16-rule banks, 8-deep FIFOs | 50,743 cells and 104.6% Metal3 usage; detailed routing timed out |
| v1.0 (`tapeout-v1.0-baseline`) | `727c21c` | [49346351516](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49346351516) | First full 4×12 design with ganging | 50.47 MHz, 40,351 cells, Metal3 55.64%, precheck 10/10, gate level 7/7 |
| v1.2 (`tapeout-v1.2-frozen`) | `1d1b8d1` | [49416236513](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49416236513) | Pre-registered zero flags, match modes, atomic timestamp reads, strict setup signoff | 51.04 MHz, 42,143 cells, Metal3 62.55%, gate level 10/10 |
| v1.3, first attempt | `28c03c1` | [49449668686](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49449668686) | Reflected CRC, CRC-32 on E0, 8-deep E0 TX FIFO, streaming RX pops, phase flag | Missed slow-corner setup by 0.33 ns on one path |
| v1.3 (`tapeout-v1.3-frozen`) | `fd9b3a5` | [49520049410](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49520049410) | Same RTL, with post-route timing repair turned on | 53.25 MHz, 42,856 cells, Metal3 66.93%, precheck 10/10, gate level 15/15 |
| v1.4, first run | `12a1ee9` | [49903685532](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49903685532) | Event pin select, sticky IRQs, FIFO flush, event counter, version register, merge write-lock | Layout and precheck passed; one gate-level test failed because of the test |
| v1.4, first full signoff | `3071644` | [49941230664](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49941230664) | Same RTL, fixed test | 54.45 MHz, 44,282 cells, Metal3 72.10%, precheck pass, gate level 20/20 |
| **v1.4 (final)** | `cd407b0` | [51288619504](https://github.com/UlrikTJ/matchwire-asic/actions/runs/51288619504) | Same RTL, larger timing-repair margins | **68.77 MHz, 44,828 cells, Metal3 72.38%, precheck pass, gate level 61/61** |

v1.4 has no tag, because pushing a `tapeout-*` tag starts another GDS run. The earlier v1.4 build and the tagged v1.3 stay as fallbacks.

## v1.4 against its targets

These were set before the v1.4 build started:

| Check | Target | Result |
| :--- | :--- | :--- |
| All four jobs green | `gds`, `precheck`, `gl_test`, `viewer` | Met |
| Physical checks | 0 DRC, LVS and antenna errors | Met |
| Slow-corner setup slack | at least +0.35 ns | Met: +5.46 ns (68.77 MHz) |
| Fast-corner hold slack | at least +0.03 ns | Met: +0.082 ns (typical +0.28 ns, slow +0.62 ns) |
| Metal3 usage | below 72% | Just missed: 72.38%, with zero overflow |

The Metal3 miss is a margin, not a failure: the target was there to keep later rebuilds routable, and this one routed cleanly. The earlier v1.4 build also missed the hold target, at +0.004 ns. The final build fixed that.

## After the freeze

With the chip fixed, work moved to everything around it:

- **Rule programs.** Every program was checked against its protocol's spec. Many were corrected or rewritten, among them the SWD, I²C and 1-Wire masters, CAN, NEC infrared and PS/2. The two-engine photonic ΔT tagger and the Ethernet frame transmitter brought the catalog to 43. Each fix has a regression test, mostly in `test/test_review.py`. What a program still can't do is listed in [ARCHITECTURE.md](ARCHITECTURE.md#known-program-limits).
- **Proofs on the real chip.** [formal/silicon/](../formal/silicon/README.md) proves properties of `src/MatchWireTop.v` itself, and 83 planted bugs check that the proofs can fail.
- **Fuzzing.** Seventeen randomized fuzzers run in CI, with [long campaigns](LONG_RUNS.md) on a separate server.
- **Outside checks.** sigrok's decoders read our waveforms, and a [public random draw](../challenge/README.md) picked six protocols we hadn't planned for. Five of them run.
- **Host tools.** The bundle carries each program's engine settings. There's a timing calculator, a rule minimizer, a waveform viewer, and a bring-up script for the demo board that's tested against the simulated chip and under MicroPython 1.22.1.

## Things worth remembering

**One metal layer decided the size of the chip.** Metal3 is the only fine-pitch layer that runs horizontally, and matching 48 rules at once needs a lot of wide horizontal buses. Sixteen rules per bank needed 104.6% of the tracks. That's why there are 12.

**The last timing failure was a tool setting.** The first v1.3 build missed setup by 0.33 ns on a single path. Nothing was wrong with the design: the tool's post-route timing repair was off by default. Turning it on gave 53.25 MHz from the same RTL.

**The tool stops when it thinks it's done.** The earlier v1.4 build reached 54.45 MHz. The layout tool improves a path only until its estimate looks good enough, and it makes that estimate before the real wires exist. Asking for more spare time at two points in the flow, and for twice the hold margin, gave 68.77 MHz and twenty times the hold slack from the same RTL. It cost 546 extra cells, about 1%. We tried the settings on our own server first, where a control build with the old settings matched GitHub's layout byte for byte.

**Zero-width glitches are real enough to matter.** In gate-level simulation, the four flops of a pin's source select update one after another within the same instant, so the pin glitched for zero time. A UART model that was already listening read that as a start bit. RTL simulation never shows it. On the board the same mux can glitch for real, so reroute a pin only while nothing is listening.

**Ethernet doesn't divide evenly.** 10BASE-T splits each bit into two halves of 50 ns, which is 2.5 clocks at 50 MHz. Alternating 2 and 3 clocks gives exactly 10 Mbit/s, with the mid-bit edge 10 ns off centre.

**Padding can hide a mistake.** Short Ethernet frames have to be filled with zeros up to 60 bytes. The first version of the frame transmitter did that whenever its FIFO was empty, so a host that was slightly late got zeros in the middle of its data, followed by a perfectly valid checksum. Now a byte that arrives after padding has begun stops the frame.

**A spare output makes a good flag.** The I²C master took 42 rules and all 32 states until one of the engine's outputs was fed back into the match key as a one-bit memory. Two similar subroutines became one, and the program shrank to 34 rules. The space was later spent on proper START and STOP timing (44 rules now).

**A NACK turned data into an address.** The I²C fuzzer found that after a device refused a transfer, the master sent STOP and then started again with whatever was left in the FIFO. The next data byte went out as a device address. It now drops the leftovers.

**Sometimes the model is wrong.** The CAN fuzzer once failed because our model of the bus didn't count the start-of-frame bit when looking for five equal bits in a row. The chip did. Before fixing a failure, work out which side is wrong.

**A passing test needs a reason to fail.** The SWD tests masked an overflow flag that the program was really setting. The USB receivers were missing a setting in the bundle, but the tests wrote that register by hand and passed. And most of the first planted bugs only stopped a proof from closing, without showing a trace where anything goes wrong. All three checks are stricter now.

**Proving every module doesn't prove the chip.** Nine bugs planted in the wires between modules went unnoticed, because each proof stopped at its module's edge. `wiring.sby` now covers every connection.

## What's left

- The competition report (`report/`), with figures of the routed die, the congestion history and real waveforms.
- Optional: a USB low-speed demo that runs a whole TOKEN, DATA0 and ACK exchange.
- A final check before submitting: `src/` on `main` still matches `cd407b0`, and the README, the [datasheet](info.md) and the report agree with each other.

The report should be plain about the limits: single-engine ΔT can't separate gaps of 0 to 2 cycles, CRC settings are shared, CAN needs help from the host, and the pads add delay.
