# MatchWire — Silicon Lineage & Forward Dual-Track Roadmap

* **Competition Deadline:** January 18, 2027 (11:59 pm AoE)
* **Hard RTL Freeze:** January 13, 2027 (29 days remaining from December 15, 2026)
* **Shuttle Target:** Tiny Tapeout IHP 130nm (`ihp-sg13cmos5l`, March 2027) · `8×4` tiles (`1.225 mm²` die / `1.208 mm²` core)

> **Why keep a compact milestone tally?** Retaining a chronological silicon-and-verification ledger makes every architectural trade-off (such as `Metal3` routing saturation, pre-registered zero flags, and `RSZ-2001` IOPad exclusion) immediately citable in `report/main.pdf` and preserves verified rollback tags without cluttering forward plans.

---

## 1. Completed Milestones & Silicon Lineage Tally

| Version / Tag | Commit | Live / Signoff Run | Key Changes | Measured Metrics & Status |
| :--- | :--- | :--- | :--- | :--- |
| **`v1.0` Baseline** (`tapeout-v1.0-baseline`) | `727c21c` | GDS [`49346351516`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49346351516) | Initial hardened `4×12 ↔ 2×24 ↔ 1×48` TCAM ASIC + `gAllReg` | **`50.47 MHz`** slow (`+0.19 ns` setup), `40,351` cells (`51.04%` util), **`Metal3 55.64%`**, `0` DRC/LVS, **`10/10` Precheck**, **`7/7` `gl_test`**, `viewer` pass (**4/4 Green Safety Net**) |
| **`v1.2` Frozen** (`tapeout-v1.2-frozen`) | `1d1b8d1` | GDS [`49416236513`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49416236513) | `timerZeroReg`/`cntZeroReg`/`auxZeroReg`, `OffMatchMode`, `spiTsHiLatch`, strict `ALLOW_SETUP_VIOS: false` | **`51.04 MHz`** slow (`+0.41 ns` setup, `+0.026 ns` fast hold), `42,143` cells (`51.83%` util), **`Metal3 62.55%`**, `10/10` `gl_test`, `viewer` pass (`precheck` superseded/cancelled) |
| **`v1.3` Pre-Resizer Attempt** | `28c03c1` | GDS [`49449668686`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49449668686) | `crc_reflect`, `E0` `CRC-32`, `E0` 8-deep TX FIFO, streaming `POP_RX`, `phase_key_mode`, `EXTRA_EXCLUDED_CELLS` | **`Metal3 66.88%`** (`0` ovf), `0` DRC/LVS/Antenna/Hold (`+59.5 ps` fast hold); missed slow setup by **`-0.3281 ns`** on 1 net cone (`sync2[5]`) because `RUN_POST_GRT_RESIZER_TIMING` defaults to `false` |
| **`v1.3` Frozen Silicon (`tapeout-v1.3-frozen`)** | `fd9b3a5` | GDS [`49520049410`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49520049410) | Zero RTL edits vs `28c03c1`; enabled `RUN_POST_GRT_RESIZER_TIMING: true` (`GRT_RESIZER_SETUP_MAX_BUFFER_PCT: 5`) + `PL_RESIZER_SETUP_SLACK_MARGIN: 6.5`; `34/34` protocols, `50` Scala, `15/15` cocotb, `16` SBY + `2` equiv, ECP5-25F FPGA [`49456583849`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49456583849) | **`53.25 MHz`** slow (`+1.2209 ns` setup, `+0.5094 ns` hold), **`84.54 MHz`** typ, **`128.04 MHz`** fast (`+59.8 ps` hold), `42,856` cells (`52.61%` util), **`Metal3 66.93%` (`0` ovf)**, `0` DRC/LVS/Antenna, **`10/10` Precheck**, **`15/15` `gl_test` (`1,352.7 s`)**, `viewer` pass (**4/4 Green Locked Tapeout Candidate**); ECP5-25F `37%` comb / `19%` FF / `39.91 MHz` |

---

## 2. Quantitative Decision Gate — PASSED (`49520049410` 4/4 Green → Track A Locked!)

| Outcome of `v1.3` GDS ([`49520049410`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49520049410)) | Decision |
| :--- | :--- |
| ✅ **`4/4` Green (`gds`, `viewer`, `gl_test` `15/15`, `precheck` `10/10`) + `Metal3 66.93%` + `+1.221 ns` slow setup + `+59.8 ps` fast hold** | **Tagged `tapeout-v1.3-frozen` on `fd9b3a5`!** Silicon (`chisel/src/main` & `src/config.json`) is **now permanently frozen** on **Track A** through Jan 18 submission — zero further silicon risk needed. |

---

## 3. Track A — Non-Silicon Plan (Zero Edits to RTL or `config.json` — Active)

**Goal:** With `tapeout-v1.3-frozen` signed off 4-for-4 green at `53.25 MHz` (`+1.22 ns` slack), freeze silicon permanently so zero routing, setup, or fast-hold regressions can jeopardize tapeout. Channel 100% of effort into zero-RTL demonstrations, developer/FPGA verification, real waveform/layout figures, and a publication-grade final report.

| Phase | Target Window | Concrete Deliverables (`chisel/src/main` & `src/config.json` FROZEN) | Exit Gate |
| :--- | :--- | :--- | :--- |
| **A1. Lock Silicon & Validate ECP5-25F FPGA** | Dec 15–20 | ✅ **DONE:** Streamed [`49520049410`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49520049410) PnR/precheck/GLS reports in RAM, tagged **`tapeout-v1.3-frozen`** on `fd9b3a5`, and validated Lattice **ECP5-25F** ([`49456583849`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49456583849): `8,996/24,288` `TRELLIS_COMB` `37%`, `4,711/24,288` `TRELLIS_FF` `19%`, `39.91 MHz` post-route vs. `198%` overflow on `iCE40UP5K` vs. `53.25 MHz` ASIC). | ✅ `tapeout-v1.3-frozen` tagged + green ECP5-25F build |
| **A2. Developer Tooling & Final Zero-RTL Demos** | Dec 21–Jan 2 | Add a **VCD/FST Protocol Waveform Annotator** in `host/` decoding live `uio`/`uo` traces alongside engine state transitions; expand zero-RTL multi-engine demos (e.g. full USB-LS `TOKEN + DATA0 + ACK` loopback, CAN 2.0A collision/CRC-15 check, live MITM SPI/I²C fault injection) & verify [host/tt_rp2040_bringup.py](../host/tt_rp2040_bringup.py). | Green CI (`test`, `formal`, `docs`), CLI annotator tested on real `tb.fst` |
| **A3. Figures & Competition Report (`report/`)** | Jan 3–Jan 12 | Extract real figures into `report/figures/`: post-PnR die/routing heatmaps, `4×16` (`104.6%` `Metal3`) → `4×12` → `v1.3` congestion/timing evolution charts, real `tb.fst` waveforms (I²C stretching EEPROM, USB-LS DPLL+CRC-16, 10BASE-T+FCS-32, CAN arb, photonic ΔT), and five-layer verification pyramid. Draft all chapters in `report/sections/` candidly covering constraints (`Metal3`, `50 MHz` `2+3` Ethernet, `E0`-only fixed `0xEDB88320` CRC-32, `clk/10` SPI framing) and **AI Tooling Disclosure**. | Complete `report/main.pdf` compiled cleanly with real metrics/plots |
| **A4. Pre-Submission Lock & Final Audit** | Jan 13–18 | Verify Jan 13 hard RTL freeze (zero diff between `main` silicon files and tagged `tapeout-v1.3-frozen` GDS), proofread `README.md`, `docs/info.md`, and `report/main.pdf`, and submit before **Jan 18, 11:59 pm AoE**. | Clean final submission & verified archive |

---

## 4. Track B — Silicon Change Plan (Conditional: Contingency OR Strictly Gated v1.4)

**Philosophy:** Never risk an existing green tapeout without strict quantitative gates and a clean rollback path (`tapeout-v1.0-baseline` / `tapeout-v1.3-frozen`), and finalize **all RTL/PnR iterations strictly before January 13**.

### Track B1 — Contingency Triage (Triggered ONLY If `v1.4` GDS [`49903685532`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49903685532) Fails)
1. **If `Build GDS` fails DRC / setup / fast-corner hold (`nom_fast_1p32V_m40C`):** Stream LibreLane corner reports in RAM via `Range` requests (per `AGENTS.md`). Trim only non-essential `v1.4` additions (`EvCnt` counter FFs) OR tune `PL_RESIZER_HOLD_SLACK_MARGIN` / `GPL_CELL_PADDING`.
2. **If `gl_test` fails on post-layout netlist:** Inspect exact failing test in `GATES=yes` Icarus logs (often reset/init timing or compact `T0`/`T1` divider timeout rather than logic bugs) before altering RTL.
3. **If `precheck` rejects metadata/GDS:** Verify no edits touched `src/config.json` below `"!!! DO NOT CHANGE ANYTHING BELOW THIS POINT !!!"` and re-check pin/magic rules.
4. **Hard fallback:** Lock **`tapeout-v1.3-frozen`** (`fd9b3a5` / GDS [`49520049410`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49520049410), `53.25 MHz`, `Metal3 66.93%`, `10/10` Precheck, `15/15` GLS, `0` DRC/LVS) and ship on Track A cleanly.

### Track B2 — Strictly Gated `v1.4` Polish Pass (Active Candidate [`49903685532`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49903685532) — Gate: `Metal3 < 72%`, Slow Setup `>= +0.35 ns`, Fast Hold `>= +0.03 ns`, `4/4` Green)
Implemented in `12a1ee9` (`StatusIdx.Version = 0x14`) after [`49520049410`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49520049410) cleared Track B2 gates cleanly (`Metal3 66.93%`, `+1.2209 ns` slow setup, `+0.0598 ns` fast hold):
1. **`OffEvPinSel` (`0x0B`):** Per-engine external pin select (`0..12` = `syncPins`, `13..15` = `evBus`) enabling 4-input protocols (`spi_slave_cs_mode0`, `i2s_stereo_rx`) directly in `MatchWireTop` without touching `EngineDatapath`.
2. **W1C `IrqSticky` (`0x0A` / `ClearIrq 0x07`) & `FlushFifo` (`0x08`):** Persistent host-visible engine interrupts (`host_irq` held until cleared) + explicit TX/RX FIFO flushing.
3. **`RunMerge` Write-Lock + `UioIn` (`0x0C`) + `EvCnt` (`0x09`/`0x0D..0x0E`) + `Version` (`0x0B=0x14`):** Blocks live merge-bypass mutations while preserving single-write `0x11 -> 0x00` halt+unmerge, adds 16-bit event counter, and exposes silicon version ID.
4. **Hard Gate & Guardrails:** Do **NOT** revert to `4×16` TCAM, expand `E1..E3` FIFOs, or add 48-rule parallel readback muxes. `v1.4` MUST achieve **`4/4` Green (`gds`, `precheck`, `gl_test`, `viewer`)**, `0` DRC/LVS/Antenna errors, slow setup slack `>= +0.35 ns`, and fast hold slack `>= +0.03 ns` prior to Jan 13, or else `tapeout-v1.3-frozen` (`49520049410`) remains the final submission.

---

## 5. Active Technical Risks & Mitigations

| Risk | Why It Matters | Concrete Mitigation |
| :--- | :--- | :--- |
| **Fast-Corner Hold vs. Slow-Corner Setup (`ihp-sg13cmos5l`)** | `dlygate4sd3_1` hold buffers (`~0.6 ns`) added at `nom_fast_1p32V_m40C` eat slow-corner (`nom_slow_1p08V_125C`) setup margin; v1.2 fast hold was `+26.4 ps`, v1.3 closed `+1.2209 ns` setup / `+59.8 ps` hold (`49520049410`). | Gate `v1.4` (`49903685532`) strictly at `>= +0.35 ns` slow setup & `>= +0.03 ns` fast hold; revert to `tapeout-v1.3-frozen` (`49520049410`) on any regression. |
| **`Metal3` Horizontal Routing Congestion** | `Metal3` is the sole fine-pitch horizontal signal layer; v1.0 (`55.64%`) → v1.3 (`66.93%`). | Never add wide horizontal readback/FIFO buses; keep `v1.4` muxes local (`OffEvPinSel`). |
| **Host SPI `clk/10` (`80` clks/byte) TX Bandwidth** | Fast wire protocols (`10BASE-T` `40` clks/byte, `JTAG` `65` clks/byte) underrun if `run_en` starts before bursts are pushed. | Pre-load TX FIFO (up to 8 bytes on `E0`, 4 on `E1..E3`) while halted, and document candidly in `report/main.pdf`. |
| **Simulation & Report Realism** | Unsubstantiated performance claims or missing edge caveats hurt judge credibility. | Document single-engine photonic 2-cyc ΔT floor (vs. 2-engine zero-deadtime), shared CRC regs, CAN partial framing, 120 ns snoop-to-glitch, +10 ns pad delay, crystal ppm, and RP2350 `60 MHz` clock vs `53.25 MHz` slow signoff transparently. |
