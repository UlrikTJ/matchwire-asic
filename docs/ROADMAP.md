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
| **`v1.3` Track B Silicon** (Live Build) | `28c03c1` | GDS [`49449668686`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49449668686) | `crc_reflect` (`CrcCtrl[2]`), `E0`-only `CRC-32` (`CrcCtrl[3]`, `0xEDB88320`), `E0` 8-deep TX FIFO, streaming `POP_RX`, `phase_key_mode`, `EXTRA_EXCLUDED_CELLS: ["sg13cmos5l_IOPad*"]`, `gds.yaml` `cancel-in-progress: false` | **`in_progress`** (`Build GDS`); `test` (`49448895989`), `formal` (`49448896061`), and `docs` (`49448895994`) all `success` |
| **`v1.3` Zero-RTL Polish** (Current `main`) | `0d534e2`+ | Test [`49454089028`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49454089028) / Formal [`49454089091`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49454089091) | Zero silicon changes vs `28c03c1`; `34/34` strict protocols (`MACK_WAIT_SCL` `34/25` I²C + `usb_ls_data_crc16_tx`), `50` Scala specs, `15/15` dual-sim `cocotb`, `14/14` Python SDK/compiler/bring-up tests, `sync_fifo8.sby` (`16` SBY tasks + `2` Yosys `equiv_*`), mode-aware compiler/disassembler + pruned Mermaid, ECP5-25F `fpga.yaml` | **`test`, `formal`, `docs` all `success`**; `src/MatchWireTop.v` & `src/config.json` byte-for-byte identical to `28c03c1` |

---

## 2. Quantitative Decision Gate (Evaluated When GDS `49449668686` Completes)

| Outcome of `v1.3` GDS ([`49449668686`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49449668686)) | Action |
| :--- | :--- |
| **`4/4` Green (`gds`, `precheck`, `gl_test`, `viewer`) + `Metal3 < 70%` & positive hold/setup** | **Tag `28c03c1` as `tapeout-v1.3-frozen` immediately** (cancelling the redundant tag-triggered `gds.yaml` run per `AGENTS.md`) and follow **Track A (Recommended Zero-RTL)** through submission! Only open **Track B2** if a gated v1.4 feature adds unmistakable judge value *and* leaves comfortable `Metal3`/hold margin well before Jan 13. |
| **Tight margin or single failure in `49449668686`** | Execute **Track B1** triage (or roll cleanly back to `tapeout-v1.0-baseline` / harden a surgical v1.3 fix) while keeping `tapeout-v1.0-baseline` intact. |

---

## 3. Track A — Non-Silicon Plan (Zero Edits to RTL or `config.json` — Recommended)

**Goal:** Once `tapeout-v1.3-frozen` goes 4-for-4 green, freeze silicon permanently so zero routing, setup, or fast-hold regressions can jeopardize tapeout. Channel 100% of effort into zero-RTL demonstrations, developer/FPGA verification, real waveform/layout figures, and a publication-grade final report.

| Phase | Target Window | Concrete Deliverables (`chisel/src/main` & `src/config.json` FROZEN) | Exit Gate |
| :--- | :--- | :--- | :--- |
| **A1. Lock Silicon & Validate ECP5-25F FPGA** | Dec 15–20 | Inspect `49449668686` PnR/precheck/GLS reports in RAM; tag `tapeout-v1.3-frozen` on `28c03c1`. Verify Lattice **ECP5-25F** (`24,288` LUT4s) PnR & compressed bitstream via [`.github/workflows/fpga.yaml`](../.github/workflows/fpga.yaml) and record exact ASIC (`42k+` sg13cmos5l stdcells, `>50 MHz`) vs. FPGA (`TRELLIS_COMB` / `TRELLIS_FF` / `Fmax`) numbers (plus why `iCE40UP5K` hit `198%`). | `tapeout-v1.3-frozen` tagged + green ECP5-25F `fpga.yaml` run |
| **A2. Developer Tooling & Final Zero-RTL Demos** | Dec 21–Jan 2 | Add a **VCD/FST Protocol Waveform Annotator** in `host/` decoding live `uio`/`uo` traces alongside engine state transitions; expand zero-RTL multi-engine demos (e.g. full USB-LS `TOKEN + DATA0 + ACK` loopback, CAN 2.0A collision/CRC-15 check, live MITM SPI/I²C fault injection) & verify [host/tt_rp2040_bringup.py](../host/tt_rp2040_bringup.py). | Green CI (`test`, `formal`, `docs`), CLI annotator tested on real `tb.fst` |
| **A3. Figures & Competition Report (`report/`)** | Jan 3–Jan 12 | Extract real figures into `report/figures/`: post-PnR die/routing heatmaps, `4×16` (`104.6%` `Metal3`) → `4×12` → `v1.3` congestion/timing evolution charts, real `tb.fst` waveforms (I²C stretching EEPROM, USB-LS DPLL+CRC-16, 10BASE-T+FCS-32, CAN arb, photonic ΔT), and five-layer verification pyramid. Draft all chapters in `report/sections/` candidly covering constraints (`Metal3`, `50 MHz` `2+3` Ethernet, `E0`-only fixed `0xEDB88320` CRC-32, `clk/10` SPI framing) and **AI Tooling Disclosure**. | Complete `report/main.pdf` compiled cleanly with real metrics/plots |
| **A4. Pre-Submission Lock & Final Audit** | Jan 13–18 | Verify Jan 13 hard RTL freeze (zero diff between `main` silicon files and tagged `tapeout-v1.3-frozen` GDS), proofread `README.md`, `docs/info.md`, and `report/main.pdf`, and submit before **Jan 18, 11:59 pm AoE**. | Clean final submission & verified archive |

---

## 4. Track B — Silicon Change Plan (Conditional: Contingency OR Strictly Gated v1.4)

**Philosophy:** Never risk an existing green tapeout without strict quantitative gates and a clean rollback path (`tapeout-v1.0-baseline` / `tapeout-v1.3-frozen`), and finalize **all RTL/PnR iterations strictly before January 13**.

### Track B1 — Contingency Triage (Triggered ONLY If GDS `49449668686` Fails)
1. **If `Build GDS` fails DRC / setup / fast-corner hold (`nom_fast_1p32V_m40C`):** Stream LibreLane corner reports in RAM via `Range` requests (per `AGENTS.md`). Trim or isolate only the offending v1.3 feature (`E0` `CRC-32` + 16 FFs vs. `E0` 8-deep TX FIFO) OR adjust `PL_RESIZER_HOLD_SLACK_MARGIN` / `GPL_CELL_PADDING` rather than pushing setup margins excessively.
2. **If `gl_test` fails on post-layout netlist:** Inspect exact failing test in `GATES=yes` Icarus logs (often reset/init timing or compact `T0`/`T1` divider timeout rather than logic bugs) before altering RTL.
3. **If `precheck` rejects metadata/GDS:** Verify no edits touched `src/config.json` below `"!!! DO NOT CHANGE ANYTHING BELOW THIS POINT !!!"` and re-check pin/magic rules.
4. **Hard fallback:** If closure proves fragile, lock **`tapeout-v1.2-frozen`** (re-running precheck) or **`tapeout-v1.0-baseline`** (`50.47 MHz`, `10/10` Precheck, `7/7` GLS) and pivot cleanly to **Track A**.

### Track B2 — Strictly Gated Optional `v1.4` Candidates (ONLY If `49449668686` Passes With `Metal3 < 68%`, Slow Setup `>= +0.35 ns`, Fast Hold `>= +0.03 ns`)
If we choose one final pre-Jan-13 silicon polish pass, limit scope to low-routing, high-usability upgrades that keep `Metal3` horizontal congestion bounded:
1. **`CMD_READ_CFG` Config Register Readback:** Tiny readback mux over existing Host SPI staging/status path so `MatchWireHost` can inspect/verify live `T0`/`T1`/`OdMask`/`OffMatchMode` settings in silicon without software shadow state.
2. **Optional 2-Cycle Input Glitch Filter / Majority Deglitcher (`OffMatchMode[4]`):** Per-engine optional synchronous voting filter on raw wire inputs (`inA`/`inB`) for noisy physical jumper/cable probing on breadboards.
3. **Hardware Event / Edge Transition Counter:** Expose a compact `ev_bus` hit counter or min/max latency watermark over Host SPI status registers for real-time photonic/protocol characterization without draining FIFO capacity.
4. **Explicitly Excluded ("Do NOT Build" Physical Guardrails):**
   * **Do NOT** return to `4×16` TCAM (`104.61%` `Metal3`), expand `E1..E3` FIFOs to depth 8, add parallel TCAM rule-readback muxes across all 48 rules, or add general-purpose ALU/RAM blocks.
   * **Hard Gate:** Any `v1.4` commit MUST achieve **`4/4` Green (`gds`, `precheck`, `gl_test`, `viewer`)**, `0` DRC/LVS/Antenna errors, and positive setup/hold slack across all corners **prior to January 13**, or it is immediately abandoned in favor of `tapeout-v1.3-frozen`.

---

## 5. Active Technical Risks & Mitigations

| Risk | Why It Matters | Concrete Mitigation |
| :--- | :--- | :--- |
| **Fast-Corner Hold vs. Slow-Corner Setup (`ihp-sg13cmos5l`)** | `dlygate4sd3_1` hold buffers (`~0.6 ns`) added at `nom_fast_1p32V_m40C` eat slow-corner (`nom_slow_1p08V_125C`) setup margin; v1.2 fast hold was already `+26.4 ps`. | Freeze silicon on `tapeout-v1.3-frozen` once `49449668686` passes 4-for-4 (`Track A`). |
| **`Metal3` Horizontal Routing Congestion** | `Metal3` is the sole fine-pitch horizontal signal layer; v1.0 (`55.64%`) → v1.2 (`62.55%`) climbed `+6.9%` with `OffMatchMode`. | Never add wide horizontal readback/FIFO buses (`Track B2` excludes depth-8 `E1..E3` and TCAM readback). |
| **Host SPI `clk/10` (`80` clks/byte) TX Bandwidth** | Fast wire protocols (`10BASE-T` `40` clks/byte, `JTAG` `65` clks/byte) underrun if `run_en` starts before bursts are pushed. | Pre-load TX FIFO (up to 8 bytes on `E0`) while halted, and document candidly in `report/main.pdf`. |
| **Simulation & Report Realism** | Unsubstantiated performance claims or missing negative-edge caveats hurt judge credibility. | Document fixed `0xEDB88320` `E0` CRC-32, asymmetric `2+3` `10BASE-T` (`0 ppm` period), `3`/`6`-cycle synchronizer latencies, and ECP5-25F vs iCE40UP5K (`198%`) numbers transparently. |
