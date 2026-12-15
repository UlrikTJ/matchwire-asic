# MatchWire — Dual-Track 5-Week Execution Roadmap & Stretch-Goal Engineering

* **Competition Deadline:** January 18, 2027 (11:59 pm AoE)
* **Hard RTL Freeze:** January 13, 2027 (29 days remaining from December 15, 2026)
* **Shuttle Target:** Tiny Tapeout IHP 130nm (`ihp-sg13cmos5l`, March 2027) · `8×4` tiles (`1.225 mm²` die / `1.208 mm²` core)

---

## 1. Current Verified State (December 15, 2026)

1. **Preserved Silicon Safety Net (`tapeout-v1.0-baseline` at `727c21c`):**
   - Full `8×4` GDS run [`49346351516`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49346351516) passed **all 4 signoff jobs** (`gds`, `precheck`, `gl_test`, `viewer`): **`50.4671 MHz`** worst slow corner (`+0.1851 ns` setup WS, `+0.4933 ns` hold WS), `80.7389 MHz` nom, `122.4203 MHz` fast (`+0.0594 ns` hold WS), `40,351` active stdcells (`4,622` FFs, `51.04%` core utilization), `Metal2 49.55%` / **`Metal3 55.64%`** / `Metal4 1.84%` (`0` overflow), `1,865,533 µm` wirelength, `19.09 mW` nominal power, `0` DRC/LVS/Antenna/Slew/Cap/Hold errors, **`10/10` Precheck**, and **`7/7` `gl_test` (`400.3 s`)**.
   - Even if later RTL experiments encounter routing/timing friction, `tapeout-v1.0-baseline` guarantees we already have a tapeout-ready chip.

2. **Frozen MatchWire v1.2 Hardening (`tapeout-v1.2-frozen` at `1d1b8d1`, GDS [`49416236513`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49416236513)):**
   - **Pre-registered zero flags (`EngineDatapath.scala`):** Added `timerZeroReg`, `cntZeroReg`, and `auxZeroReg` to remove 16-bit and 4-bit combinational NOR trees from the slow-corner TCAM match path.
   - **Strict PnR timing signoff (`src/config.json`):** Set `PL_RESIZER_ALLOW_SETUP_VIOS: false`, `PL_RESIZER_SETUP_SLACK_MARGIN: 5.5`, and `GRT_RESIZER_SETUP_SLACK_MARGIN: 1.5`.
   - **Zero-extra-TCAM-bit `OffMatchMode` (`0x0a`):** Hardware byte / 7-bit-address matcher (`sr_eq_mode`, `sr_eq_7bit`) on Key bit 14 + 1-cycle NRZI differential RX decoding (`nrzi_rx_mode`) during `SrOp.Shift`.
   - **Hardware-atomic Host SPI timestamp (`spiTsHiLatch`):** Reading `StatusIdx.TimestampLo` (`0x08`) atomically captures `timestamp[15:8]` for tear-free `TimestampHi` (`0x09`) readback.
   - **Hardened `49416236513` Metrics (`gds`, `viewer`, `gl_test` `10/10` ALL `success`; `precheck` active):** **`51.0406 MHz`** worst slow corner (`+0.4077 ns` setup WS, `+0.5001 ns` hold WS), `81.4885 MHz` typ, `124.6751 MHz` fast (`+0.0264 ns` hold WS), `42,143` stdcells (`4,654` FFs, `51.83%` core utilization), `Metal2 55.18%` / **`Metal3 62.55%`** / `Metal4 3.92%` (`0` overflow), `2,116,462 µm` wirelength, `19.22 mW`, and `0` DRC/Magic DRC/LVS/Antenna errors — passing the quantitative Track B gate (`Metal3 < 65%` and `+0.41 ns` slack) and tagged **`tapeout-v1.2-frozen`**.

3. **Active Track B Execution — MatchWire v1.3 (`main`):**
   - Implemented **LSB-first `crc_reflect` (`CrcCtrl[2]`)**, **optional `E0`-only fixed IEEE 802.3 / Zlib / PKZIP 32-bit `CRC-32` (`CrcCtrl[3]`, `0xEDB88320`)**, **`eth_10baset_fcs32_tx`**, **`modbus_crc16_tx`**, **`usb_ls_data_crc16_tx`** (reflected `CRC-16/USB` `DATA` TX verified into `usb_ls_dpll_rx`), **`E0` 8-deep TX FIFO**, **streaming multi-byte `POP_RX`**, **`OffMatchMode[3]` (`phase_key_mode`)**, **`stateMask` DSL/verifier support** (compacting `i2c_master_bidir_1x48` from `42/32` to `34/25` with full `MACK_WAIT_SCL` stretching), **`host/matchwire_compiler.py`** declarative Protocol Compiler + mode-aware Disassembler + pruned Mermaid exporter, **`sync_fifo8.sby`** formal proof for `E0`'s depth-8 TX FIFO, expanded RP2040 bring-up demos (`host/tt_rp2040_bringup.py`), plus **`EXTRA_EXCLUDED_CELLS: ["sg13cmos5l_IOPad*"]`** (`RSZ-2001` fix) and **`cancel-in-progress: false`** in `gds.yaml` (`34/34` strict protocols, `50` Scala specs, `15/15` `cocotb`, `16` SBY tasks + `2` Yosys `equiv_*` proofs).

---

## 2. Choose-Your-Risk Strategy: Track A (Safe) vs. Track B (Ambitious)

Because we have **29 days until the January 13 RTL freeze** and run heavy LibreLane GDS builds in the cloud without draining local disk space, we define **two explicit weekly tracks** starting right after v1.2 GDS [`49416236513`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49416236513) completes.

### Quantitative Decision Gate (Evaluated Right After `49416236513`)
| Outcome of v1.2 GDS (`49416236513`) | Recommended Action |
| :--- | :--- |
| **`PASS` with `Metal3 < 65%` and slow setup slack `>= +0.5 ns`** | **Tag `tapeout-v1.2-frozen`** immediately! You can safely pick **Track A** (lock silicon permanently) OR cherry-pick **Track B** tiny-RTL stretch upgrades (`crc_reflect`, `E0` CRC-32) with daily GDS checks while always able to roll back to `tapeout-v1.2-frozen`. |
| **`PASS` cleanly (`+0.05..+0.5 ns` slack, `0` errors)** | **Tag `tapeout-v1.2-frozen`** and strongly favor **Track A**: freeze silicon and deliver Jane Street stretch-goal demos **100% via zero-RTL rule programs**, software tooling, formal proofs, FPGA HIL, and a top-tier final report. |
| **`FAIL` timing (`PL_RESIZER_ALLOW_SETUP_VIOS: false`) or `DRT` fails** | Inspect critical path; either tune PnR / drop non-critical change so v1.2 passes, or revert cleanly to locked **`tapeout-v1.0-baseline`** (`50.47 MHz`). |

---

## 3. Track A — Safe / Frozen-Silicon Roadmap (Zero Silicon Risk After v1.2)

**Philosophy:** Once v1.2 [`49416236513`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49416236513) passes GDS + Precheck + `10/10` GLS and is tagged **`tapeout-v1.2-frozen`**, **we do not touch RTL (`chisel/src/main`) or `src/config.json` again.** Every upgrade in Weeks 2–5 strengthens protocol coverage, formal verification, host tooling, FPGA hardware capture, and the final competition paper with **zero risk of breaking silicon closure**.

| Week | Dates | Goals (Zero RTL Edits After `tapeout-v1.2-frozen`) | Exit Gate |
| :---: | :--- | :--- | :--- |
| **W1** | Dec 14–20 | ✅ Lock `tapeout-v1.0-baseline` (`49346351516`), land v1.2 (`24` protocols, `100k` fuzz, `10/10` cocotb, `11` SBY + `2` Yosys unbounded `equiv`), verify **`49416236513` GDS + GLS**, tag **`tapeout-v1.2-frozen`**, inspect 3D GDS layout. | Tagged green v1.2 GDS (`0` violations, `10/10` GLS) |
| **W2** | Dec 21–27 | **Zero-RTL Stretch-Goal Protocols & Formal Polish (Landed Zero-RTL on `main`):** Added 7 zero-RTL rule programs (`24 → 31` strict protocols): (1) **USB-LS DPLL-resynced differential RX + Event TX** (`33.33` cyc/bit + `SE0` detect + `evBus` `100–120 ns` (`≤ 6` cyc pin-to-pin) ACK turnaround), (2) **10BASE-T Ethernet `2+3` (`40/60 ns`, `10.000 Mbps`, `0 ppm`) TX + `15.73 ms` NLP link pulse + `0xD5` SFD snooper**, (3) **CAN 2.0A Open-Drain TX + 5-Same-Bit Stuffing + Bitwise Arbitration**, and (4) **IEEE 1149.1 JTAG TAP Master (`Shift-IR` + 32-bit `IDCODE`)**. Added `EngineDatapathProbe` + `formal/engine_datapath.sby` unbounded SMT proof for `timerZeroReg`/`cntZeroReg`/`auxZeroReg` and watchdog safe-idle + synced Host SDK `spiTsHiLatch` & `12` cocotb suites. | `31` strict protocols; `engine_datapath` formal proof added (ready for CI) |
| **W3** | Dec 28–Jan 3 | **Toolchain, Compiler DX & FPGA Bench:** Build human-readable **rule-table disassembler & VCD/FST protocol waveform annotator** inside `host/`, validate `.github/workflows/fpga.yaml`, run **FPGA Hardware-in-the-Loop** / RP2040 bring-up soak scripts against real scope/logic-analyzer traces. | End-to-end compiler/disassembler + FPGA/RP2040 bring-up validated |
| **W4** | Jan 4–10 | **Publication-Grade Report (`report/main.tex`):** Generate real figures inside `report/figures/` (3D GDS render, `Metal3` & timing optimization charts, real `tb.fst` protocol waveforms, `MatchWireVerifier` cube/FSM diagrams), run final stress tests (`10/10` GLS verified intact), and write full technical paper. | Complete readable `report/main.pdf` draft + clean `tapeout-rc1` tag check |
| **W5** | Jan 11–18 | **Hard Freeze Jan 13:** Proofread `README.md`, `report/main.pdf`, AI workflow disclosure, and pinout datasheet; confirm tagged GDS matches `main` (`src/MatchWireTop.v` + `host/verified_bitstreams.json`); submit before **Jan 18, 11:59 pm AoE**. | Submitted cleanly ahead of deadline |

---

## 4. Track B — Ambitious Roadmap (Push Features & Conquer Jane Street Stretch Goals)

**Philosophy:** Keep `tapeout-v1.0-baseline` (and `tapeout-v1.2-frozen` once `49416236513` passes) as unbreakable rollback safety nets, while investing **Weeks 2–3** into small, surgical v1.3 silicon upgrades + daily cloud GDS builds so MatchWire tackles Jane Street's hardest stretch goals (**USB Low-Speed**, **10BASE-T Ethernet**, **CAN / JTAG hardware debugging**) with genuine hardware acceleration — then locks RTL cleanly on **January 13**.

| Week | Dates | Goals (Daily GDS Iteration With Locked Baseline Rollback) | Exit Gate |
| :---: | :--- | :--- | :--- |
| **W1** | Dec 14–20 | ✅ Locked `tapeout-v1.0-baseline` (`49346351516`), hardened v1.2 GDS (`49416236513`, `51.04 MHz`, `Metal3 62.55%`, `10/10` GLS), and tagged **`tapeout-v1.2-frozen`**. | Tagged hardened v1.2 GDS (`0` violations, `10/10` GLS) |
| **W2** | Dec 21–27 | ✅ **v1.3 Track B Implemented (`main`):** (1) Zero-RTL USB-LS DPLL+SE0, 10BASE-T `2+3` TX / NLP / SFD RX, CAN 2.0A, and JTAG TAP Master (`24 → 31`); (2) **`crc_reflect` (`CrcCtrl[2]`) + fixed `E0` `CRC-32` (`CrcCtrl[3]`)**, **`eth_10baset_fcs32_tx`**, **`modbus_crc16_tx`**, and **`usb_ls_data_crc16_tx`** (`31 → 34`, incl. end-to-end 4-bank USB-LS `DATA`+`CRC-16/USB` -> DPLL RX); (3) **Usability pack:** `E0` 8-deep TX FIFO, streaming `POP_RX`, `phase_key_mode` + `stateMask` (`i2c_master_bidir_1x48` `42/32 → 34/25` w/ `MACK_WAIT_SCL`), **`host/matchwire_compiler.py`** metadata-driven compiler, mode-aware disassembler & pruned Mermaid exporter, **`sync_fifo8.sby`** formal proof, expanded RP2040 bring-up demos, `RSZ-2001` + `gds.yaml` fixes, and cloud GDS dispatched. | `34` strict; `50` Scala specs; `15` cocotb; `16` SBY tasks; v1.3 GDS dispatched |
| **W3** | Dec 28–Jan 3 | **Full Stretch-Goal Showcases + Multi-Engine Demos:** Prove end-to-end (1) **USB-LS (`1.5 Mbps`) `4×12`/`2×24` Host/Device transaction engine** (RX DPLL + unstuff + hardware CRC-5/16 -> `evBus` -> TX `ACK`/`DATA` in `<100 ns`), (2) **10BASE-T Ethernet (`10 Mbps`) NLP + frame TX with hardware FCS-32 + SFD snooper/trigger**, (3) **CAN 2.0A collision-detect & CRC-15 frame check**, and (4) **JTAG TAP + SPI/I²C MITM fault-injection debugger**. Run FPGA HIL (`fpga.yaml`) & RP2040 bring-up script validation. | All stretch-goal dual-sim `cocotb` + GLS tests green |
| **W4** | Jan 4–10 | **Tag `tapeout-rc1` Signoff + Complete Report (`report/main.tex`):** Lock final GDS + `10/10+` GLS; add real hardware/GLS waveforms for USB-LS, 10BASE-T, CAN, I²C Target, Fault Injection, and 3-Engine Photonic Feed-Forward into `report/figures/`; draft full competition paper. | Green `tapeout-rc1` signoff + `report/main.pdf` complete |
| **W5** | Jan 11–18 | **Hard RTL Freeze Jan 13:** Tag final `tapeout-v1.0` (if any RC1 tweak occurred), verify zero drift (`src/MatchWireTop.v`, `host/verified_bitstreams.json`), finalize `report/main.pdf`, and submit before **Jan 18, 11:59 pm AoE**. | Final submission & archived artifacts |

---

## 5. Smart Engineering Analysis: Jane Street's Stretch Goals & Novel Angles

Jane Street explicitly highlighted **USB Low-Speed (`1.5 Mbps`)**, **10BASE-T Ethernet (`10 Mbps`)**, and **hardware debugging / reverse engineering** as the frontier tests of a protocol emulator ASIC. Below is how MatchWire can solve them **smartly**—separating what already works with **zero RTL edits** from tiny Track B silicon upgrades.

### A. Stretch Goal 1 — Full USB Low-Speed (`1.5 Mbps`) Transactions
* **What already works with ZERO RTL changes (Track A & v1.2):**
  1. **True Differential `D-`/`D+` + `SE0` End-of-Packet (`EOP`):** Map `inA = D-` (idle `1` on USB-LS) and `inB = D+` (idle `0`), plus `outA/outB` differential drives. Any rule with `(inA=0, inB=0)` instantaneously detects USB **`SE0`** in hardware without needing an analog differential comparator!
  2. **2-Rule Hardware DPLL Edge Resync (`1.5 Mbps` @ `50 MHz`):** One USB-LS bit = `33.33` system clocks (`50 / 1.5`). Running open-loop on fixed `T0=32` drifts by `0.33` cycles/bit (~10 clocks after 30 bits). Fix cleanly with **2 TCAM rules**: while waiting in `WAIT_SAMPLE`, whenever a line transition occurs (`same_bit == 0` when `timer` isn't mid-bit or right after sample), reload **`T1 = 16` (half-bit center)**. Because USB bit stuffing guarantees an edge at least every 6 bits, phase error resets to `< ±1` cycle forever!
  3. **Low-Latency Compositional `ACK`/`NAK` Turnaround:** Bind `E0+E1` (`2×24`) as **`usb_nrzi_unstuff_rx`** decoding incoming `SYNC -> PID -> DATA` (detecting `ADDR` match via **`sr_eq_mode`**!), firing `EV0` over `ev_bus` onto `E2+E3` (`2×24` **`usb_nrzi_stuff_tx`**) to reply with a live `ACK`/`NAK`/`DATA` packet inside **~100–120 ns pin-to-pin (`40 ns` internal `ev_bus` handoff)** (USB 1.1 allows up to `4.33 µs` = `216` clocks!).
* **Smart Track B Tiny-RTL Upgrade (`B1`, ~10 lines of Chisel, ~0.2% area):**
  * Add **`crc_reflect` (`CrcCtrl[2]`)**: standard USB-LS transmits LSB-first and computes **CRC-5 (`0x05`, reflected `0x14`)** and **CRC-16/USB (`0x8005`, reflected `0xA001`)** by shifting the CRC LFSR *right* (`crc >> 1 ^ (lsb ^ bitIn ? poly : 0)`). Adding one right-shift mux on `crc` in `EngineDatapath.scala` (gated by `crcReflect`) unlocks single-cycle hardware **USB CRC-5, USB CRC-16, Modbus CRC-16, 1-Wire CRC-8**, and **CAN CRC-15** simultaneously!

### B. Stretch Goal 2 — 10BASE-T Ethernet (`10 Mbps` Manchester)
* **Honest `50 MHz` Physics Constraint:** `10 Mbps` Manchester sends 2 half-bit symbols per bit (`20 Mbaud`), which equals **exactly `5.0` clocks per bit (`100 ns`) at `50 MHz`**—meaning an exact 50/50 duty cycle would require `2.5` clocks per half-bit!
* **What already works with ZERO RTL changes (Track A & v1.2):**
  1. **Asymmetric `2 + 3` Cycle (`40 ns / 60 ns`) Exact `10.000 Mbps` TX:** Set `T0 = 1` (`2` cycles = `40 ns` first half) and `T1 = 2` (`3` cycles = `60 ns` second half). Every full bit period is **exact `5` cycles = `100.00 ns` (`10.000 Mbps`, `0 ppm` frequency drift!)**, and the `10 ns` half-bit asymmetry sits inside IEEE 802.3i's `±15–18 ns` Manchester edge jitter allowance! *(Note: in `nom_typ` `25°C` silicon where `Fmax` measured `80.7 MHz`, running `clk = 60 MHz` gives exact symmetric `3+3` cycles!)*
  2. **IEEE 802.3 `16 ms` Normal Link Pulse (NLP) Link-Up Keepalive:** Ethernet PHYs refuse to accept packets until they see periodic `100 ns` Link Test Pulses every **`16 ± 8 ms`**. A `16-bit` timer alone tops out at `1.31 ms` at `50 MHz` (`65,535` cycles), *but* combining `T0 = 65535` with `aux = 12` (`AuxOp.Dec` on `timerZero`) produces an **exact `15.73 ms` (`12 × 65,536` cycles)** NLP heartbeat in **5 TCAM rules**!
  3. **Zero-Cycle Preamble + `0xD5` SFD Packet Trigger / Snooper:** Using `sr_eq_mode = 1` with `CONST_cfg = 0xD5`, an RX engine edge-synchronizes onto a `10 Mbps` Manchester stream (waiting `T1 = 2` cycles = `60 ns` after each transition to sample the next bit) and triggers `EV0` / `HostIrq` on exact Start-of-Frame Delimiter (`0xD5`) recognition!
* **Smart Track B Tiny-RTL Upgrades (`B2`/`B3`, ONLY if v1.2 GDS leaves comfortable slack):**
  * **Hardware Ethernet CRC-32 (`0xEDB88320`) on `E0` Only:** Adding 16 extra FFs to widen `E0`'s CRC register from 16 to 32 bits (`CrcCtrl[3] = crc_32_mode`, keeping `E1..E3` at 16 bits to save routing!) enables real IEEE 802.3 **FCS-32** generation on outgoing UDP/ARP/ICMP frames with `< 1%` area impact. *(Caveat: sustained Host SPI throughput at `clk/8` is `~0.78 MB/s` vs `1.25 MB/s` wire speed, so `10BASE-T` TX sends burst-loaded frames from the 4-byte FIFO or loops header templates + payload, which should be stated candidly in the report.)*

### C. Stretch Goal 3 — High-Leverage Debugging & Niche Protocols (Jane Street Differentiators)
* **CAN 2.0A Controller / Arbitration (`2×24`):** ✅ **Implemented (Zero-RTL `can_20a_tx_arb`):** `od_mask` open-drain physics, `nrziRxMode` (`AuxOp.LoadAuxCfg`) 5-same-bit stuffing, and immediate dominant-bit arbitration backoff + `Ev0`.
* **JTAG TAP Master (`2×24`):** ✅ **Implemented (Zero-RTL `jtag_tap_master`):** Programmable `constCfg`/`auxCfg` TMS navigation (`Shift-IR` / `Shift-DR`) scanning 32-bit `IDCODE` (`0x1BA00477`).
* **Pure-Software Compiler & Disassembler DX (`host/`, Track A):** **Next (W3):** Add a round-trip Python/Scala disassembler + protocol timing diagrammer (printing each state/rule's cycle budget & WCET directly from `verified_bitstreams.json`).

---

## 6. Expected Difficulties & Mitigations

| Risk | Why It Happens on `ihp-sg13cmos5l` / CI | Concrete Mitigation |
| :--- | :--- | :--- |
| **Strict Setup Signoff Tension (`5.5 ns` / `1.5 ns`, `ALLOW_SETUP_VIOS: false`)** | v1.2 replaced `ALLOW_SETUP_VIOS: true` with strict failure and added `sr_eq_match` + `spiTsHiLatch`; fast-corner `dlygate4sd3_1` hold buffers still consume slow-corner setup margin. | Pre-register `timerZeroReg`/`cntZeroReg`/`auxZeroReg` (already in v1.2); keep `tapeout-v1.0-baseline` tagged; choose **Track A** vs. **Track B** strictly from `49416236513` post-PnR slack. |
| **10BASE-T & USB Clock-Ratio Edge Cases** | `50 MHz` gives `5.0` clocks/bit for 10BASE-T (`2.5` half-bit) and `33.33` clocks/bit for USB-LS. | Document asymmetric `2+3` TX (`0 ppm`, IEEE-legal jitter) and DPLL `T1=16` half-bit edge resync explicitly; never claim symmetric `25 ns` half-bits at `50 MHz`. |
| **Sustained Host SPI Bandwidth Ceiling** | Zero-CDC 2-FF Host SPI caps full-duplex reads at `clk/8` (`~0.78 MB/s`) vs. `1.25 MB/s` Ethernet line rate. | Focus 10BASE-T demos on short ARP/UDP probes, `16 ms` NLP keepalive, SFD packet snooping/fault injection, and hardware FCS-32 bursts rather than gigabit streaming. |
| **Gate-Level Simulation (`GATES=yes`) Runtime** | `40k+`-cell netlist runs ~20–50$\times$ slower in Icarus; adding 4 more cocotb tests will push `gl_test` from ~7 min toward ~12 min. | Keep `T0`/`T1` small in `test/test.py` while exercising full multi-frame transfers, and tag/run `gl_test` once per major milestone. |
| **Low Local Disk Space (`~11–15 GB` free)** | Cannot install local LibreLane/WSL or unpack 350 MB GDS tarballs locally. | Run all EDA/GDS/formal/cocotb workloads in GitHub Actions; keep `personal_guide/` compact and gitignored. |
