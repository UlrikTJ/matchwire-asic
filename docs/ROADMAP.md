# MatchWire — Redefined 5-Week Execution Roadmap & Risk Register

* **Competition Deadline:** January 18, 2027 (11:59 pm AoE)
* **Target RTL Freeze:** January 13, 2027 (30 days remaining from Dec 14, 2026 baseline)
* **Shuttle Target:** Tiny Tapeout IHP 130nm (`ihp-sg13cmos5l`, March 2027) · `8×4` tiles (`4×12 ↔ 2×24 ↔ 1×48`)

---

## Day-1 Baseline Completed (Dec 14, 2026)

Because core RTL, static verification, formal ganging equivalence proofs, and `8×4` physical congestion calibration were front-loaded immediately on Day 1, the original Weeks 1–3 engineering milestones are **already built and green** on `main` (`2256421`):

- **Calibrated `4×4` & `8×4` Physical Design History:**
  - `4×4` baseline (`49194292759`): `58.74 MHz` worst corner, `35.6%` post-CTS, `0` DRC/LVS, `3/3` `gl_test` pass.
  - `8×4` `4×16` depth-8 probe (`49203431773`): `50,743` stdcells, `71.2%` post-CTS, **`104.61%` `Metal3` horizontal congestion** (6h DRT timeout).
  - `8×4` `4×12` depth-4 congestion fix (`49279736501`): dropped `Metal3` to **`56.74%` (`0` overflow, `-48.3%` wirelength)**, `0` DRC/LVS/Antenna/Hold, `35.61 MHz` slow corner.
  - Slow-corner slew/timing push (`49308955618` on `19c589e`): eliminated all `296` slew and `4` cap violations (`Metal3` `58.82%`, `0` overflow), reaching **`46.45 MHz`** (`-1.527 ns` setup WS, all `69` violating paths starting solely from `u_matchwire.merge01`).
  - Targeted `gAllReg` + `6.5 ns` setup margin fix (`eca0db7` / `2256421`): pre-registered `gAllReg := d(6) & d(4) & d(5)` (`0` extra FFs), checked in real CIRCT-elaborated `src/MatchWireTop.v` with CI `git diff` drift guard (`3ff68f9`), all `test`/`formal`/`docs` green, and **GDS build [`49346351516`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49346351516) PASSED all 4 signoff jobs** (`gds`, `gl_test`, `precheck`, `viewer`): **`50.47 MHz`** (`+0.185 ns` slow setup WS) / `80.74 MHz` nom / `122.42 MHz` fast, **`55.64%` `Metal3`** (`0` overflow), **`51.04%` core utilization** (`40,351` active stdcells, `4,622` FFs), `1,865,533 µm` routed wirelength, `19.09 mW` nominal power, `0` DRC/LVS/Antenna/Slew/Cap/Hold errors, `10/10` Precheck, and `7/7` Gate-Level Simulation!
- **Verification & Bring-Up Baseline Currently Green:**
  - `MatchWireVerifier.scala`: 15/15 built-in protocols `[PASS (STRICT)]`, including 2-FF 3-cycle self-readback hazard checks (`Option[Int]` + datapath `inA` consumers) and strict `EmitBitstreams` gate (`host/verified_bitstreams.json` + CI diff check).
  - `75,000`-cycle differential fuzzing (`50k` single-bank + `25k` 4-bank ganged vs. `GoldenModel.scala`).
  - Dual-simulator `cocotb` (`7/7` Verilator + Icarus, including `cocotbext-{uart,spi,i2c}` with 20-cycle slave clock stretching) and `9/9` Python SDK/RP2040 bring-up unit tests (`host/test_sdk.py`).
  - 11 SymbiYosys formal tasks (`4` unbounded `prove`, `3` bounded `bmc`, `4` `cover`) across `sync_fifo`, `tcam_bank`, `safety_interlock`, and `bank_ganging`.

---

## Redefined Weekly Master Plan (Dec 14, 2026 → Jan 18, 2027)

### Week 1 (Dec 14–20, 2026) — `50 MHz` `8×4` GDS Signoff & Full `gl_test` ✅ COMPLETE (`49346351516`)
- **Verified Results:**
  - `49346351516` (`gAllReg` + `PL_RESIZER_SETUP_SLACK_MARGIN: 6.5`) closed **`50.4671 MHz`** (`+0.1851 ns` setup WS, `+0.4933 ns` hold WS) in `nom_slow_1p08V_125C`, `80.74 MHz` in `nom_typ`, and `122.42 MHz` in `nom_fast`, with `0` hold, `0` slew, `0` cap, `0` Magic/KLayout DRC, `0` LVS, and `0` Antenna errors, `55.64%` `Metal3` (`0` overflow), and `51.04%` stdcell utilization.
  - Passed Tiny Tapeout `precheck` (`10/10`, including full KLayout SG13CMOS5L DRC), passed all `7/7` `cocotb` tests in Gate-Level Simulation (`gl_test`, `400.3 s`), and published the 3D GDS viewer (`https://ulriktj.github.io/matchwire-asic/`).
- **Remaining Check:** Open the live 3D GDS viewer in browser and review routing/pad layout.

### Week 2 (Dec 21–27, 2026) — Unbounded Formal Upgrades & Protocol Showcase (Zero Silicon Risk)
- **Goals:**
  - **Formal Proof Upgrade (`tcam_bank.sby` & `bank_ganging.sby`):** Add **1-cycle unbounded combinational `(* anyconst *)` equivalence tasks** initializing arbitrary symbolic 12-rule / 48-rule banks, proving priority resolution and `4×12 ↔ 2×24 ↔ 1×48` monolithic shadow equivalence for *all* rule programs (complementing the existing depth-5 sequential load BMC).
  - **Showcase Protocol Expansion (`Protocols.scala` + `test/test.py`):** Add and verify 4–5 new protocols using existing primitives without touching RTL:
    - **3-Engine Photonic Quantum Feed-Forward Router (`4×12`):** `E0` gates coincidence + captures $\Delta T$, fires `EV0`/`EV1` onto `evBus` to trigger an SPI Pockels-cell DAC command on `E1`, while `E2` streams telemetry over UART.
    - **SPI Slave (External `SCLK` on `inB`):** Proves synchronous external-clock slave emulation.
    - **NEC Infrared RX / DMX512 Lighting / JTAG TAP Master:** Real-world framing and pulse-distance protocols exercising `TimerOp.Pause`, `aux`, and `sr`.
- **Exit Gate:** `100%` unbounded equivalence proofs passing in `formal.yaml`; `19–20` strict-verified protocols passing dual-sim `cocotb`.

### Week 3 (Dec 28, 2026 – Jan 3, 2027) — Final Tiny RTL Polish (Conditional), 100k Fuzz & Verifier Mutations
- **Goals:**
  - **Conditional Tiny RTL Polish (ONLY if Week 1 GDS closed `>= 50 MHz` with comfortable margin):** Evaluate adding an 8-FF hardware `spiTsHiLatch` inside `MatchWireTop.scala` (upgrading Host SPI `read_timestamp()` from software `hi->lo->hi` retry to single-read hardware atomicity). Skip if slow-corner margin is tight.
  - **Scale Verification:** Increase differential fuzzing to `100,000+` cycles and add a **negative mutation test suite** to `MatchWireVerifierSpec` verifying deliberately poisoned rule tables (shadowed rules, impossible edge combinations, `<4`-cycle 2-FF readback races, open-drain shorts, deadlock sinks) are caught `100%` of the time.
  - **Optional FPGA Hardware-in-the-Loop Run:** Exercise `.github/workflows/fpga.yaml` and prepare host demo scripts for real hardware capture.
- **Exit Gate:** Finalized RTL candidate with zero regressions, `100k+` fuzz pass, and verifier mutation suite green.

### Week 4 (Jan 4–10, 2027) — `tapeout-rc1` Signoff & Full Report Drafting ([report/main.tex](../report/main.tex))
- **Goals:**
  - Tag `tapeout-rc1` to run an end-to-end tagged GDS, precheck, and full `gl_test` signoff build.
  - Generate real publication figures for `report/figures/`: die-layout/congestion visuals, post-PnR corner frequency histograms, `MatchWireVerifier` state-graph plots, and real `cocotb` waveforms exported from `tb.fst`.
  - Complete the full competition report inside `report/` (architecture vs. soft CPUs, `Metal3` physical pivot data, formal equivalence + verifier semantics, quantum photonic feed-forward + multi-protocol benchmarks, AI workflow disclosure).
- **Exit Gate:** Clean `tapeout-rc1` signoff build + complete readable PDF draft of `report/main.pdf`.

### Week 5 (Jan 11–18, 2027) — Hard RTL Freeze (`Jan 13`) & Competition Submission
- **Jan 13, 2027:** Hard RTL freeze. Tag final `tapeout-v1.0` GDS build if any post-`rc1` touch-ups were needed; verify `src/MatchWireTop.v`, `host/verified_bitstreams.json`, `info.yaml`, and GDS viewer links match `main`.
- **Jan 14–17, 2027:** Final proofreading of `README.md`, `report/main.pdf`, and RP2040 lab bring-up documentation.
- **By Jan 18, 2027 (11:59 pm AoE):** Submit final design to the Tiny Tapeout IHP shuttle and Jane Street competition portal.

---

## Cool Add-On Ideas (Ranked by Impact vs. Silicon Risk)

1. **[Tier A · Zero Silicon Risk] 1-Cycle Unbounded `(* anyconst *)` Formal Equivalence:** Turns depth-5 bounded rule proofs into universal proofs across all $2^{3312}$ possible 48-rule TCAM tables.
2. **[Tier A · Zero Silicon Risk] 3-Engine Photonic Feed-Forward Router (`evBus`):** Directly demonstrates single-cycle optical coincidence triggering an SPI switch DAC + UART readout concurrently in silicon.
3. **[Tier A · Zero Silicon Risk] SPI Slave / DMX512 / NEC IR / JTAG TAP Protocols:** Shows asynchronous, pulse-width, and external-clock synchronous protocols coexisting cleanly on one TCAM fabric.
4. **[Tier A · Zero Silicon Risk] Negative Mutation Verifier Suite:** Demonstrates empirically that `MatchWireVerifier` rejects dead/ambiguous/hazardous rule sets.
5. **[Tier B · Gate Behind `50 MHz` Margin] 8-FF Hardware `spiTsHiLatch` & FPGA Video Demo:** Hardware atomic Host SPI timestamp capture + live LED/oscilloscope FPGA video before chip fabrication returns.

---

## Expected Difficulties & Mitigations

| Risk | Why It Happens on `ihp-sg13cmos5l` / CI | Concrete Mitigation |
| :--- | :--- | :--- |
| **Setup vs.\ Hold Resizer Ping-Pong** | Fast-corner hold fixing inserts `dlygate4sd3_1` buffers (`~0.6 ns` each), consuming slow-corner setup budget (as seen on `_61698_/D` in `49308955618`). | Pre-register critical control combinations (`gAllReg`), track `buffers.rpt` + `frequencies.rpt`, and tune setup slack margin conservatively so `Metal3` stays `< 70%`. |
| **Formal Solver Explosion** | Unrolling SPI sequential loading to depth 48 scales exponentially in SMT solvers. | Quantify over initial TCAM rule FFs in 1 cycle using `(* anyconst *)` instead of deep sequential writes. |
| **`GATES=yes` GLS Slowdown** | Post-PnR gate-level netlist (`~45k` primitives) runs 20–50$\times$ slower than RTL in Icarus Verilog. | Use compact divider constants (`T0/T1`) inside `test/test.py` while keeping multi-frame protocol coverage intact. |
| **Pre-Freeze Scope Creep** | Late RTL changes in Week 4 can break timing/routing closure days before the Jan 13 freeze. | Lock RTL on Jan 13; restrict Weeks 4–5 strictly to Tier A formal/protocol/report work. |
| **Low-Disk Local Windows Host** | Limited `C:` free space prevents local WSL/OpenROAD installs or downloading 340 MB GDS archives. | Execute all heavy EDA/builds on GitHub Actions and inspect logs/reports via in-memory Python HTTP `Range` streaming. |
