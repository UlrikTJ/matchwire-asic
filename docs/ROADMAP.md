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

## Week 2 (Dec 21–27, 2026 — Accelerated) — Full `4×16` Scaling, Static Verifier & Protocol Suite ✅ CORE COMPLETE (`⏳ 8×4 GDS Running`)

- **Completed:**
  - Switched `gds.yaml` to on-demand / tag-triggered execution (`gds-*`, `tapeout-*`) with concurrency cancellation so pushes finish CI in **~3–4 minutes**.
  - Scaled `MatchWireTop` to `numBanks = 4`, `rulesPerBank = 16`, `fifoDepth = 8` on `tiles: "8x4"`.
  - Replaced linear `PriorityEncoder` in `TcamBank` with a 4-level balanced binary reduction tree (`reduceTree`).
  - Added global free-running **16-bit cycle timestamp** (`OffCtrlEv[6]` atomic `tsHiLatch` snapshot + `StatusIdx 0x08/0x09`).
  - Implemented pure-Scala **Static Rule Verifier** (`MatchWireVerifier`) checking capacity, physical edge satisfiability, multi-rule union shadowing, cross-cutting overlaps, BFS reachability/deadlock, 2-FF self-readback hazards, open-drain config, and latency certificates.
  - Expanded protocol library to **13 verified programs** (adding WS2812B PWM, IEEE 802.3 Manchester, 1-Wire Open-Drain Master, PS/2 Async RX, USB-LS NRZI + bit-stuffing, Photonic ΔT Timestamp, 19-rule `2×32` Framed Packet + CRC-16, and a 4-engine simultaneous concurrent test).
  - Updated SymbiYosys formal proofs for depth-8 `SyncFifo` and 4-engine `PinCrossbarSafety`.
  - Built dependency-free Python / MicroPython **Host SDK** (`host/matchwire_sdk.py` + `pytest` suite).
- **Remaining Week 2 Exit Gate:**
  - Inspect completed `8×4` LibreLane run [`49203431773`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49203431773): verify utilization, post-PnR worst-corner Fmax (`>= 50 MHz`), DRC/LVS, precheck, and `gl_test`. If OpenROAD hits placement/routing congestion or timing pressure, tune `PL_TARGET_DENSITY_PCT` or optimize crossbar/routing margins before moving to Week 3.

---

## Week 3 (Dec 28, 2026 – Jan 3, 2027) — Deep Formal Equivalence, I²C Verification & Bring-Up Tooling

- **Targets:**
  - **4th SymbiYosys Proof (`bank_ganging.sby`):** Formally prove equivalence across `4×16`, `2×32` (`merge01` / `merge23`), and `1×64` (`mergeAll`) configurations (lowest global rule index wins, write-lock propagates across merged partner banks, frozen banks hold state).
  - **`cocotbext-i2c` Independent Slave Test:** Add external `cocotbext-i2c` validation inside `test/test.py` alongside `cocotbext-spi` and `cocotbext-uart`.
  - **1–2 High-Value Protocol Additions:** Consider `I²S` stereo audio TX, `CAN` / `HDLC` bit-stuffed frame RX, or `1×64` mega-table protocol showcase (>32 rules across all 4 banks, such as full stateful I²C Master+Repeated-START TX/RX or USB-LS packet handshake).
  - **MicroPython / RP2040 Tiny Tapeout Bring-Up Script:** Wrap `host/matchwire_sdk.py` with TT demo board RP2040 `machine.SPI` adapter for Day-1 lab bring-up when chips return.

---

## Week 4 (Jan 4–10, 2027) — Stress Fuzzing, Full GLS Coverage & Pre-Freeze Calibration

- **Targets:**
  - **100k-Cycle Differential Fuzzing:** Extend `MatchWireUnitSpec` differential runs (covering concurrent `ev_bus` cross-triggers, CRC-16 variants, simultaneous FIFO push/pop bursts, watchdog recovery, and `1×64` ganging) to 100,000+ cycles in CI.
  - **Expanded `GATES=yes` GLS Regression:** Run multi-protocol Gate-Level Simulation (UART + SPI + I²C + Photonic Timestamp + Ganging + Mid-Frame `rst_n` recovery) on the routed `8×4` netlist.
  - **Physical Signoff Check:** Run a clean `tapeout-rc1` tagged GDS build (`gds.yaml`) after any timing/RTL refinements and verify 0 DRC/LVS/Antenna/Timing violations.

---

## Week 5 (Jan 11–18, 2027) — RTL Freeze & Submission

- **Jan 13, 2027:** Hard RTL freeze. Tag final `tapeout-v1.0` GDS build, archive final LibreLane metrics, post-PnR screenshots, and GLS artifacts.
- **Jan 14–17, 2027:** Finalize competition report (architecture rationale vs. soft CPUs, `MatchWireVerifier` formal-methods walkthrough, photonic quantum feed-forward + multi-protocol benchmarks, silicon area/timing analysis, AI disclosure).
- **By Jan 18, 2027 (11:59 pm AoE):** Verify GitHub Pages GDS viewer, commit final report/links, and submit to the Tiny Tapeout shuttle + Jane Street competition portal.
