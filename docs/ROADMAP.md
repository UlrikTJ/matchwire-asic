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
  - Pivoted to **`4×12 ↔ 2×24 ↔ 1×48`** (`48` total rules, depth-4 FIFOs) with `PL_TARGET_DENSITY_PCT: 68`, `MAX_FANOUT_CONSTRAINT: 20`, and `DESIGN_REPAIR_REMOVE_BUFFERS: true` (`61af7c7`) in `src/config.json`: cleared `Metal3` (`56.74%`, `0` overflow, `-48.3%` wirelength) and passed Magic DRC, LVS, Antennas, and Hold in `49279736501`; commit `19c589e` adds timing-driven placement and stronger post-CTS setup resizer margins (`49308955618` running) to close `50 MHz` in `nom_slow`.
- **Remaining Week 2 Exit Gate:**
  - Verify the fresh `8×4` `4×12` LibreLane run closes Detailed Routing quickly with `0` DRC/LVS/Antenna errors, `>= 50 MHz` post-PnR worst-corner Fmax, `precheck` green, and `gl_test` passing.

---

## Week 3 (Dec 28, 2026 – Jan 3, 2027 — Accelerated) — Deep Formal Equivalence, `cocotbext-i2c`, & `1×48` Protocols

- **Completed Early (While `8×4` `4×12` GDS Routes):**
  - **4th SymbiYosys Suite (`bank_ganging.sby`):** Extracted shared `BankGanging.connect` helper with **unbounded `prove`** (write-lock propagation, `liveKey` broadcast, frozen-partner isolation, and 2-level bank priority muxing), **depth-5 `bmc_equiv`** (equivalence against a monolithic 48-rule shadow TCAM model across `4×12`/`2×24`/`1×48`), and `cover` witnesses.
  - **`1×48` & `1×12` Protocol Additions (15 Verified Protocols):** Added 42-rule `1×48` Bidirectional I²C Master (multi-byte Write → Repeated-START → Read w/ Master ACK/NACK & clock stretching across all 4 banks / 32 states) and 10-rule Left-Justified I²S Stereo Audio TX, both strictly verified by `MatchWireVerifier` and simulated end-to-end.
  - **`cocotbext-i2c` Independent Slave Test:** Added `I2cMemory` EEPROM transaction verification with 20-cycle slave clock stretching (`test_i2c_bidir_with_cocotbext_memory`) across both Verilator and Icarus `cocotb` suites (plus `host/matchwire_sdk.py` 4-bank loader test).
  - **75,000-Cycle Differential Fuzzing:** Scaled `MatchWireUnitSpec` differential fuzzing to `50,000` single-bank cycles (randomized CRC polys, MSB/LSB, watchdog faults, FIFO pressure) + `25,000` 4-bank ganged cluster cycles (`evBus`, FIFOs, timestamps, all 5 merge configurations).
  - **Verified Scala → JSON Bitstream Exporter (`EmitBitstreams`):** Refactored a single `ProtocolCatalog` backing both `VerifyAllProtocols` and `EmitBitstreams`, enforcing strict-clean `MatchWireVerifier` certificates before emitting canonical 69-bit SPI staging bitstreams checked into `host/verified_bitstreams.json` (with CI `git diff` drift check) and cross-checked bit-for-bit against `host/matchwire_sdk.py`.
  - **MicroPython / RP2040 Tiny Tapeout Bring-Up Script:** Added `host/tt_rp2040_bringup.py` with `DemoBoardSpiTransport` (bit-banged Mode 0 on `ui_in[2:0]`/`uo_out[0]` preserving `ui_in[7:3]`), `MachineSpiTransport`, `bringup_check`, and `uart_tx` / `photonic_coincidence` / `i2c_master_bidir_1x48` demo helpers.

---

## Week 4 (Jan 4–10, 2027) — Full GLS Coverage, Signoff Tuning & Pre-Freeze Calibration

- **Targets:**
  - **Expanded `GATES=yes` GLS Regression (`7/7` `cocotb` / `gl_test`):** Added SPI Mode 0/3 master (`cocotb` + verified bitstreams) and Photonic Coincidence + 20 ns Timestamp (`11`-rule `photonic_timestamp` + anti-coincidence window rejection) to `test/test.py` alongside `cocotbext-{spi,uart,i2c}` so all core buses and the photonic trigger run in both RTL dual-sim CI and Tiny Tapeout `gl_test`.
  - **Competition Report ([report/main.tex](../report/main.tex)):** Draft full Jane Street write-up integrating final `8×4` LibreLane metrics, GDS renders, formal proofs, and protocol benchmarks.
  - **Physical Signoff Check:** Run a clean `tapeout-rc1` tagged GDS build (`gds.yaml`) after any timing/RTL refinements and verify 0 DRC/LVS/Antenna/Timing violations.

---

## Week 5 (Jan 11–18, 2027) — RTL Freeze & Submission

- **Jan 13, 2027:** Hard RTL freeze. Tag final `tapeout-v1.0` GDS build, archive final LibreLane metrics, post-PnR screenshots, and GLS artifacts.
- **Jan 14–17, 2027:** Finalize competition report (architecture rationale vs. soft CPUs, `MatchWireVerifier` formal-methods walkthrough, photonic quantum feed-forward + multi-protocol benchmarks, silicon area/timing analysis, AI disclosure).
- **By Jan 18, 2027 (11:59 pm AoE):** Verify GitHub Pages GDS viewer, commit final report/links, and submit to the Tiny Tapeout shuttle + Jane Street competition portal.
