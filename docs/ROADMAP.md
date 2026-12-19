# Roadmap and silicon history

**Where things stand (December 17, 2026):** v1.4 is the final silicon. GDS run [49941230664](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49941230664) on commit `3071644` passed all four Tiny Tapeout jobs. No further RTL or `src/config.json` changes are planned, so the rest of the time goes into demos, tooling, the report, and fixes that only touch rule programs and tests.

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
| Fast-corner hold slack | at least +0.03 ns | **+0.0041 ns** (`+4.1 ps`) in `final/metrics.json` — tighter than the `+0.03 ns` stretch target, with **0 hold violations** across all corners (`nom_typ` `+0.1900 ns`, `nom_slow` `+0.4877 ns`) |
| Metal3 usage | below 72% | Just over: 72.10%, with zero overflow and a clean detailed route |

The Metal3 gate was a margin, not a hard limit. It protected against a route that wouldn't converge on a later rebuild. This route converged cleanly and the RTL is done, so v1.4 goes ahead. Any future RTL change would have very little routing headroom left.

## Remaining work (until January 18)

### Rule-program and test fixes (Completed post-freeze — zero RTL changes)

All six items were resolved purely in rule bitstreams, catalog metadata, and tests against frozen v1.4 silicon (`3071644`):

- **SWD master (`swd_master_1x48`, 48/48 rules, 27 states).** Rewritten to sample SWDIO just before SWCLK rise (ADIv5 spec timing), latch RnW into `outC`/`phaseKeyMode` (eliminating contention on back-to-back queued reads), decode 3-bit ACKs (aborting + draining write bytes + raising IRQ on `WAIT`/`FAULT`), count 4 read bytes via `aux` (immune to stale RX bytes), and trigger a 112-high + 8-low line reset on `0x00`. Both Scala and cocotb target models now drive on the ADIv5 rising edge.
- **SPI slave with CS (`spi_slave_cs_mode0`, 12/12 rules, 6 states).** Added `IDLE_PRE`/`WAIT_B0_TX` so preloaded TX reply bytes survive `CS_N` going high between 1-byte frames, verified against `cocotbext-spi`.
- **I²C at 400 kHz (`i2c_master_bidir_1x48`).** Routed `bi2c_rx_sample_bit` through `RX_SCL_LO` and moved 400 kHz test dividers to `T0 = 32, T1 = 29` (`tLOW >= 1.32 µs`, `tHIGH >= 0.60 µs`), enforced by an edge-level SCL timing monitor across both Write and Repeated-Start Read.
- **CAN arbitration test.** Replaced both tautological checks with a 24-cycle forced-busy dominant prefix checking `>= 144` idle cycles before SOF, >=200 post-frame silent cycles, and an 8-byte push check proving 0 leftover bytes in E0's TX FIFO.
- **Catalog.** Promoted `photonic_dt_primary` (7 rules) and `photonic_dt_secondary` (2 rules) into the strict-verified catalog (`41/41` protocols).

### Demos and tooling

- A waveform annotator in `host/` that decodes `uio`/`uo_out` traces next to engine state changes.
- More multi-engine demos with no RTL changes: a full USB low-speed TOKEN, DATA0 and ACK loopback, and live man-in-the-middle fault injection on SPI or I²C.
- A run of [host/tt_rp2040_bringup.py](../host/tt_rp2040_bringup.py) against the simulator end to end.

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
| Fast-corner hold versus slow-corner setup | Hold buffers added at the fast corner (about 0.6 ns each) eat setup margin at the slow corner. | Already balanced for v1.4: +1.63 ns setup, no hold violations. |
| Host SPI bandwidth | At `clk/10` the host needs 80 clocks per byte. 10BASE-T uses a byte every 40 clocks and JTAG every 65, so a FIFO started too early runs dry mid-frame. | Fill the TX FIFO (8 bytes on E0, 4 on the others) while the engine is halted, then start it. |
| Overclaiming in the report | Judges will check. | State the limitations plainly: photonic single-engine ΔT floor, shared CRC settings, partial CAN framing, pad delays, crystal accuracy, `+4.1 ps` fast-corner hold margin, and the 60 MHz board clock against 54.45 MHz worst case. |
