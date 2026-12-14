# MatchWire — 5-Week Execution Roadmap & Milestone Tracker

* **Competition Deadline:** January 18, 2027 (11:59 pm AoE)
* **Target RTL Freeze:** January 13, 2027
* **Shuttle Target:** Tiny Tapeout IHP 130nm (`ihp-sg13cmos5l`, March 2027) · `8×4` tiles

---

## Week 1 (Dec 14–20, 2026) — Calibration & Foundations ✅ COMPLETE

- **Deliverables:**
  - Repository & cloud CI infrastructure (`test.yaml`, `formal.yaml`, `docs.yaml`, `gds.yaml`, devcontainer).
  - Parameterized 1-engine (`1×16` TCAM, depth-4 FIFOs) RTL: `HostSpiSlave`, `TcamBank`, `EngineDatapath`, `PinCrossbarSafety`, `SyncFifo`, `MatchWireTop`, `MatchWireDsl`.
  - Independent `GoldenModel` + 10k-cycle differential fuzzer + `cocotbext-{spi,uart}` dual-sim tests + 3 SymbiYosys formal harnesses.
- **Verified Exit Gate (Commit `833cd71`):**
  - `test` (`49194292746`): `10/10` ChiselSim tests, Verilator `-Wall` 0 warnings, `cocotb` Verilator + Icarus green.
  - `formal` (`49194292782`): all 3 SymbiYosys proofs passed.
  - `gds` (`49194292759`): `4×4` LibreLane calibration passed (`11,356` cells, `1,630` FFs, `35.6%` post-CTS utilization, `58.74 MHz` worst-corner Fmax vs `50 MHz` target, 0 DRC/LVS/Antenna/Setup/Hold errors, `precheck` green, `gl_test` `3/3 PASS`, live GDS viewer published).

---

## Week 2 (Dec 21–27, 2026 — Accelerated) — `8×4` Scaling, Physical Congestion Pivot & Static Verifier ✅ CORE COMPLETE

- **Completed:**
  - Switched `gds.yaml` to on-demand / tag-triggered execution (`gds-*`, `tapeout-*`) with concurrency cancellation so pushes finish CI in **~3–5 minutes**.
  - Added global free-running **16-bit cycle timestamp** (`OffCtrlEv[6]` atomic `tsHiLatch` snapshot + `StatusIdx 0x08/0x09`) and balanced binary reduction tree (`reduceTree`) in `TcamBank`.
  - Implemented pure-Scala **Static Rule Verifier** (`MatchWireVerifier`) checking capacity, physical edge satisfiability, multi-rule union shadowing, cross-cutting overlaps, BFS reachability/deadlock, 2-FF self-readback hazards, open-drain config, and latency certificates.
  - Expanded protocol library to **13 verified programs** (adding WS2812B PWM, IEEE 802.3 Manchester, 1-Wire Open-Drain Master, PS/2 Async RX, USB-LS NRZI + bit-stuffing, Photonic ΔT Timestamp, 19-rule `2×24` Framed Packet + CRC-16, and a 4-engine simultaneous concurrent test).
  - Built dependency-free Python / MicroPython **Host SDK** (`host/matchwire_sdk.py` + `pytest` suite).
- **Silicon-Driven Architecture Pivot (`49203431773` → `4×12` depth-4):**
  - First `8×4` run (`49203431773`, `4×16` depth-8 FIFOs) closed pre-PnR timing at `124.18 MHz` but synthesized `50,743` stdcells (`71.2%` post-CTS utilization) and saturated `Metal3` (`104.61%`, `35,572` overflow tracks) — the sole horizontal metal layer in `ihp-sg13cmos5l` — timing out at 6 hours in Detailed Routing.
  - Pivoted to **`4×12 ↔ 2×24 ↔ 1×48`** (`48` total rules, depth-4 FIFOs) with `"PL_TARGET_DENSITY_PCT": 50` in `src/config.json` to trim ~25% of CAM area and clear `Metal3` congestion while keeping all 4 concurrent engines.
- **Remaining Week 2 Exit Gate:**
  - Verify the fresh `8×4` `4×12` LibreLane run closes Detailed Routing quickly with `0` DRC/LVS/Antenna errors, `>= 50 MHz` post-PnR worst-corner Fmax, `precheck` green, and `gl_test` passing.

---

## Week 3 (Dec 28, 2026 – Jan 3, 2027) — Deep Formal Equivalence, I²C Verification & Bring-Up Tooling

- **Targets:**
  - **4th SymbiYosys Proof (`bank_ganging.sby`):** Formally prove equivalence across `4×12`, `2×24` (`merge01` / `merge23`), and `1×48` (`mergeAll`) configurations (lowest global rule index wins, write-lock propagates across merged partner banks, frozen banks hold state).
  - **`cocotbext-i2c` Independent Slave Test:** Add external `cocotbext-i2c` validation inside `test/test.py` alongside `cocotbext-spi` and `cocotbext-uart`.
  - **1–2 High-Value Protocol Additions:** Consider `I²S` stereo audio TX, `CAN` / `HDLC` bit-stuffed frame RX, or `1×48` mega-table protocol showcase (>24 rules across all 4 banks, such as full stateful I²C Master+Repeated-START TX/RX or USB-LS packet handshake).
  - **MicroPython / RP2040 Tiny Tapeout Bring-Up Script:** Wrap `host/matchwire_sdk.py` with TT demo board RP2040 `machine.SPI` adapter for Day-1 lab bring-up when chips return.

---

## Week 4 (Jan 4–10, 2027) — Stress Fuzzing, Full GLS Coverage & Pre-Freeze Calibration

- **Targets:**
  - **100k-Cycle Differential Fuzzing:** Extend `MatchWireUnitSpec` differential runs (covering concurrent `ev_bus` cross-triggers, CRC-16 variants, simultaneous FIFO push/pop bursts, watchdog recovery, and `1×48` ganging) to 100,000+ cycles in CI.
  - **Expanded `GATES=yes` GLS Regression:** Run multi-protocol Gate-Level Simulation (UART + SPI + I²C + Photonic Timestamp + Ganging + Mid-Frame `rst_n` recovery) on the routed `8×4` netlist.
  - **Physical Signoff Check:** Run a clean `tapeout-rc1` tagged GDS build (`gds.yaml`) after any timing/RTL refinements and verify 0 DRC/LVS/Antenna/Timing violations.

---

## Week 5 (Jan 11–18, 2027) — RTL Freeze & Submission

- **Jan 13, 2027:** Hard RTL freeze. Tag final `tapeout-v1.0` GDS build, archive final LibreLane metrics, post-PnR screenshots, and GLS artifacts.
- **Jan 14–17, 2027:** Finalize competition report (architecture rationale vs. soft CPUs, `MatchWireVerifier` formal-methods walkthrough, photonic quantum feed-forward + multi-protocol benchmarks, silicon area/timing analysis, AI disclosure).
- **By Jan 18, 2027 (11:59 pm AoE):** Verify GitHub Pages GDS viewer, commit final report/links, and submit to the Tiny Tapeout shuttle + Jane Street competition portal.
