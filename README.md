![](../../workflows/test/badge.svg) ![](../../workflows/formal/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/gds/badge.svg)

# MatchWire v1.3 — Programmable TCAM Protocol Emulator ASIC

> **Jane Street Protocol Emulator ASIC Competition** · **Tiny Tapeout IHP 130nm (`ihp-sg13cmos5l`)** · **Live 3D GDS Viewer:** https://ulriktj.github.io/matchwire-asic/

**MatchWire** is a tiled, dynamically gangable **TCAM match-action protocol emulator ASIC** designed in **Chisel 7**, paired with a **pure-Scala static rule verifier**, **unbounded formal proofs**, and **unbypassable pad-edge hardware safety interlocks**. Rather than hardcoding dedicated UART/SPI/I²C blocks or squeezing a pipelined CPU onto tiny 130nm silicon, MatchWire compiles protocol state machines directly into 4 parallel ternary (`0`/`1`/`X`) rule banks (48 total rules) with **1-cycle internal decision latency** (**3-cycle / 60 ns synchronized pin-to-pin latency** at 50 MHz).

---

## Architecture Highlights

- **Gangable `4×12 ↔ 2×24 ↔ 1×48` Topology:** Four 12-rule `TcamBank` blocks (48 rules total) decouple from four `EngineDatapath` engines (`E0..E3`), connected via dynamic key-input and action-output mux trees (`merge_01`, `merge_23`, `merge_all` / pre-registered `gAllReg`) so users can run **4 concurrent protocols** (`4×12`), combine banks for complex packet/bus state machines (`2×24` / `1×48`), and live-reconfigure halted banks without disturbing active engines.
- **Balanced-Tree Priority Match (`O(log N)`) + Pre-Registered Zero Flags (`v1.2`):** Each `TcamBank` resolves all 12 ternary rules in 1 cycle using a 4-level left-biased binary reduction tree (`reduceTree`), while `EngineDatapath` pre-registers `timerZeroReg`, `cntZeroReg`, and `auxZeroReg` to remove wide combinational NOR trees from the slow-corner TCAM path on `sg13cmos5l`'s sole horizontal routing layer (`Metal3`).
- **Protocol-Agnostic Datapath Primitives + `OffMatchMode` (`0x0a`) + `CrcCtrl` (`0x04`, `v1.3`):** Each engine provides a 5-bit FSM state (with per-bit **`stateMask` wildcard matching** across rules), 16-bit saturating down-timer (`T0`/`T1`), 4-bit `bitcnt` (`N_cfg`), 4-bit `aux` counter (`AUX_cfg`), 8-bit bidirectional shifter (`sr`, `CONST_cfg`, `last_sampled_bit`/`same_bit`), shared programmable 16-bit LFSR CRC (`crc_poly`, `crc_init_ones`, `crc_xorout`, **`v1.3` LSB-first `crc_reflect` (`CrcCtrl[2]`)**, plus **optional fixed IEEE 802.3 / Zlib / PKZIP 32-bit `CRC-32` (`0xEDB88320`, `CrcCtrl[3]`) on `E0` only** (+16 FFs) with auto-byte-shift on `LoadCrcLo`), **8-deep `E0` TX FIFO / 4-deep FIFOs elsewhere** + **streaming multi-byte Host SPI `POP_RX`**, cross-engine 8-bit event bus (`ev_bus[7:0]`), and **hardware-atomic 16-bit timestamp capture** (`spiTsHiLatch` on Host SPI `TimestampLo` reads + `tsHiLatch` inside engines via `OffCtrlEv[6]`). `OffMatchMode` adds zero extra TCAM flip-flops while enabling hardware byte / 7-bit address matching on Key bit 14 (`sr_eq_mode`, `sr_eq_7bit`), 1-cycle differential NRZI RX decoding (`nrzi_rx_mode`), and **`phase_key_mode` (`OffMatchMode[3]`, muxing `outC` onto Key bit 16 for compact subroutines)**.
- **Hardware Pin Safety Interlocks (`PinCrossbarSafety`):** Flipped collision-free 14-pin output crossbar, unconditional 2-FF input synchronizers reading real external pad inputs (`uio_in`), unbypassable `od_mask[7:0]` open-drain enforcement, per-engine watchdog timeout -> safe-idle + `host_irq`, and run-mode rule write locking.
- **Compile-Time Static Rule Verifier ([MatchWireVerifier.scala](chisel/src/main/scala/matchwire/MatchWireVerifier.scala)):** Exact 20-bit ternary cube solver proving rule capacity, physical edge satisfiability, union-shadowing freedom, cross-cutting overlap warnings, control-state BFS reachability/deadlock freedom (over-approximating timer/counter/FIFO predicates), 2-FF self-readback hazards, and bounded reaction latency before loading rules onto silicon.

```text
                       ┌──────────────────────────────┐
   Host SPI (5 pins) ─►│ Config, Staging Shift Reg    │ (writes gated by !run_en[bank])
   sclk,cs_n,mosi,     │ 1-Hot Rule Commit, Atomic    │
   miso, irq           │ spiTsHiLatch + Byte FIFOs    │
                       └──┬───────┬───────┬───────┬───┘
                          ▼       ▼       ▼       ▼
                      ┌───────┐┌───────┐┌───────┐┌───────┐
   Match Key Muxes ──►│Bank 0 ││Bank 1 ││Bank 2 ││Bank 3 │  ◄─ 4 × 12 ternary rules (0/1/X)
   (merge_01/23/all)  │12 rul ││12 rul ││12 rul ││12 rul │     Balanced-tree 1-cycle match
                      └───┬───┘└───┬───┘└───┬───┘└───┬───┘
                          └───┬────┘        └───┬────┘       ◄─ 4×12 | 2×24 | 1×24+2×12 | 1×48
                              ▼                 ▼
                      ┌──────────────────────────────────┐
                      │  EngineDatapath E0, E1, E2, E3   │
                      │  (state, timerZero/cntZero regs, │
                      │   sr/srEq/NRZI-RX, crc, FIFOs)   │
                      └───────────────┬──────────────────┘
                                      ▼
                       Collision-Free Pin Crossbar + od_mask + Watchdog
                                      ▼
                 19 Free Pins: uio[7:0], ui_in[7:3], uo_out[7:2]
```

---

## Verified Protocols (34 Built-In Rule Programs)

All 34 protocols live in [Protocols.scala](chisel/src/main/scala/matchwire/Protocols.scala), pass strict static verification (`[PASS (STRICT)]` in [MatchWireVerifier.scala](chisel/src/main/scala/matchwire/MatchWireVerifier.scala)), and are simulated cycle-by-cycle in [MatchWireProtocolSpec.scala](chisel/src/test/scala/matchwire/MatchWireProtocolSpec.scala) / [test.py](test/test.py):

| Protocol | Bank Mode | Rules | States | Key Primitives Exercised |
| :--- | :---: | :---: | :---: | :--- |
| **UART TX (8N1)** | `1×12` | 7 | 4 | Back-to-back exact `T0` baud timer, TX FIFO streaming |
| **UART RX (8N1 + Glitch Filter)** | `1×12` | 6 | 4 | `T1` half-bit start centering, noise rejection, tested at +2.5–3% drift |
| **SPI Master (Mode 0 & Mode 3)** | `1×12` | 6 | 4 | Full-duplex `DriveSrBit` + simultaneous `Shift` / `PushRx` |
| **SPI Slave Mode 0** | `1×12` | 7 | 4 | External `SCLK` (`inB`) / `CS_N` slave response |
| **I²C Master TX (Open-Drain)** | `2×24` | 14 | 12 | `od_mask` pad safety, external `uio_in` clock stretching, ACK capture |
| **I²C Bidir Master (W + R + RSTART)** | `1×48` | 34 | 25 | Uses **`phase_key_mode` (`OffMatchMode[3]`)** to merge TX & RADDR subroutines + full `MACK_WAIT_SCL` stretching (down from `42/32`!), `cocotbext-i2c` `I2cMemory` |
| **I²C Bidir Target/Slave (Open-Drain)** | `2×24` | 24 | 13 | Hardware 7-bit address filter (`sr_eq_mode` + `sr_eq_7bit`), verified vs `cocotbext-i2c` `I2cMaster` |
| **SPI Bus Snooper + Match Trigger** | `1×12` | 10 | 5 | Passive `sr_eq_mode` byte match -> `ev_bus` trigger on live target command |
| **Event-Triggered Fault Injector** | `1×12` | 4 | 3 | Listens on `ev_bus`, injects 60 ns deterministic open-drain bus stretch/glitch |
| **WS2812B PWM TX** | `1×12` | 12 | 5 | `srBit`-selected complementary `T0`/`T1` pulse-width encoding |
| **IEEE 802.3 Manchester TX / RX** | `1×12` | 6 / 8 | 3 / 4 | Single-cycle `DriveInvSr`/`DriveSrBit` TX + edge clock-recovering RX |
| **10BASE-T Ethernet `2+3` TX / `0xD5` SFD RX / `16 ms` NLP** | `1×12` | 8 / 12 / 4 | 4 / 5 / 3 | Exact `40/60 ns` (`10.000 Mbps`, `0 ppm`) TX, SFD `ev_bus` snooper, `15.73 ms` NLP keepalive |
| **10BASE-T Ethernet TX + Hardware FCS-32 (`CRC-32`)** | `2×24` | 15 | 8 | **`v1.3` (`E0` `CrcCtrl[3]`):** `0x55`/`0xD5` preamble+SFD, payload, 4-byte `0xEDB88320` FCS-32, `TP_IDL` |
| **Modbus RTU 8N1 TX + Reflected `CRC-16`** | `1×12` | 12 | 7 | **`v1.3` (`CrcCtrl[2]`):** `0xA001` LSB-first hardware CRC-16 appended (`Lo`, `Hi`) after UART frame |
| **1-Wire Open-Drain Master** | `1×12` | 12 | 7 | Multi-`T0` `aux` reset, presence sample capture, per-bit recovery slots |
| **PS/2 Async External-Clock RX** | `1×12` | 5 | 4 | Variable-rate `inBFall` sampling with `TimerOp.Pause` |
| **USB-LS NRZI + Bit-Stuffing TX** | `2×24` | 16 | 9 | `OutOp.Toggle` NRZI + `aux` 6-consecutive-1s zero-insertion + EOP |
| **USB-LS NRZI + Bit-Unstuff RX** | `2×24` | 14 | 6 | Hardware `nrzi_rx_mode` decode + cross-byte 6-ones bit-unstuffing |
| **USB-LS `DATA` TX + Reflected `CRC-16/USB`** | `2×24` | 24 | 11 | **`v1.3` (`CrcCtrl=0x07`):** `SYNC+PID+Payload` + reflected `CRC-16` (`0xA001`) + 6-ones stuffing + `SE0` -> verified into `usb_ls_dpll_rx` |
| **USB-LS Differential DPLL RX / Event TX** | `2×24` | 24 / 16 | 8 / 9 | Edge-resynced `33.33` cyc/bit DPLL + `SE0` detect -> `ev_bus` -> `100–120 ns` (`≤ 6` cyc pin-to-pin) differential ACK |
| **CAN 2.0A Open-Drain TX + Arb** | `2×24` | 23 | 11 | `od_mask` wired-AND bus, 5-same-bit stuffing (`nrziRxMode`), bitwise arbitration loss -> `Ev0` |
| **IEEE 1149.1 JTAG TAP Master** | `2×24` | 16 | 12 | Programmable `TMS` prefix (`Shift-IR`/`Shift-DR`), full-duplex `TDI`/`TDO` 32-bit `IDCODE` scan |
| **Framed Packet TX + CRC-16/CCITT** | `2×24` | 19 | 12 | Spans **Bank 0 + Bank 1**, `constCfg` SOF/EOF, `CrcOp.StepSrBit`, Host IRQ |
| **I²S Stereo Audio TX** | `1×12` | 10 | 5 | `SD`/`BCLK`/`LRCLK` zero-gap Left/Right stereo streaming |
| **DMX512 Stage-Lighting TX** | `1×12` | 10 | 6 | 250 kbps break + MAB + multi-slot DMX frame TX |
| **NEC Infrared Pulse-Distance RX** | `1×12` | 12 | 6 | Pulse-distance width discrimination into 8-bit decoded RX bytes |
| **Photonic Coincidence Strobe** | `1×12` | 8 | 4 | Fast `inA`/`inB` coincidence window (`T0`) -> deterministic strobe (`T1`) + `Ev0` |
| **Photonic Coincidence + ΔT Timestamp** | `1×12` | 11 | 8 | Atomic 16-bit `ts_capture_mode` (`LoadTimerLo`/`Hi`) across rollover |
| **Event-Triggered SPI DAC TX** | `1×12` | 7 | 4 | Fires SPI DAC payload on incoming `ev_bus` trigger (Pockels feed-forward router) |

Multi-engine hardware demonstrations verified end-to-end: **4-Engine Concurrent SoC** (`4×12`: UART TX + SPI Mode 0 + 1-Wire + Photonic ΔT), **3-Engine Photonic Quantum Feed-Forward Router** (`E0` Coincidence+ΔT → `ev_bus` → `E1` SPI DAC + `E2` UART telemetry), **4-Bank USB-LS DPLL RX → `ev_bus` → Differential ACK TX** (`33.33` cyc/bit), **3-Engine 10BASE-T Ethernet (`10.000 Mbps` TX + `0xD5` SFD RX + NLP)**, **CAN 2.0A Bit-Stuffing + Arbitration**, **JTAG 32-bit `IDCODE` Scan**, **SPI Snooper → `ev_bus` → 60 ns Fault Injector**, and **Glitch-Free Live Bank 2 Hot-Swapping**.

---

## Silicon Calibration & Verification Status

### Measured LibreLane Hardening & `sg13cmos5l` Congestion Calibration
- **Week 1 `4×4` (`1×16` depth-4, Run `49194292759`):** Passed full OpenROAD PnR, precheck, Magic DRC, Netgen LVS, and GLS — `11,356` cells (`1,630` FFs), **`35.6%`** post-CTS utilization, **`58.74 MHz`** worst-corner Fmax (`140.50 MHz` best corner), `0` DRC/LVS/Antenna/Setup/Hold/Lint errors, and `3/3 PASS` `gl_test`.
- **Week 2 `8×4` `4×16` depth-8 Experiment (Run `49203431773`):** Synthesized to `50,743` stdcells (`124.18 MHz` pre-PnR worst corner), hitting `71.2%` post-CTS utilization and **`104.61%` congestion on `Metal3`** (the sole horizontal routing layer in `ihp-sg13cmos5l`), timing out in Detailed Routing.
- **Locked Silicon Baseline (`tapeout-v1.0-baseline` at `727c21c` / GDS [`49346351516`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49346351516)):** Trimming to `4×12` depth-4 (`PL_TARGET_DENSITY_PCT: 68`), adding timing-driven placement, pre-registering `gAllReg`, and closing pre-RCX margin in [`config.json`](src/config.json) passed all 4 signoff jobs cleanly:
  - **Post-PnR Timing:** **`50.4671 MHz`** (`+0.1851 ns` setup WS, `+0.4933 ns` hold WS) in `nom_slow_1p08V_125C`, **`80.7389 MHz`** in `nom_typ_1p20V_25C`, and **`122.4203 MHz`** in `nom_fast_1p32V_m40C` (`+0.0594 ns` hold WS; `0` setup/hold/slew/cap violations).
  - **Area, Routing & Signoff:** `40,351` active stdcells (`4,622` FFs, `51.04%` core utilization across `1.225 mm²` die / `1.208 mm²` core), `Metal2` `49.55%` / `Metal3` **`55.64%`** / `Metal4` `1.84%` (`0` overflow), `1,865,533 µm` routed wirelength, `19.09 mW` nominal power, `0` DRC / Magic DRC / LVS / Antenna errors, **`10/10` Tiny Tapeout Precheck**, and **`7/7` `gl_test` Gate-Level Simulation (`400.3 s`)**.
- **Frozen MatchWire v1.2 (`tapeout-v1.2-frozen` at `1d1b8d1` / GDS [`49416236513`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49416236513)):** Added pre-registered zero flags (`timerZeroReg`/`cntZeroReg`/`auxZeroReg`), `OffMatchMode`, `spiTsHiLatch`, and strict `"PL_RESIZER_ALLOW_SETUP_VIOS": false`:
  - **Hardened PnR & GLS:** **`51.0406 MHz`** (`+0.4077 ns` setup WS, `+0.5001 ns` hold WS) in `nom_slow_1p08V_125C`, **`81.4885 MHz`** in `nom_typ_1p20V_25C`, and **`124.6751 MHz`** in `nom_fast_1p32V_m40C` (`+0.0264 ns` hold WS); `42,143` stdcells (`4,654` FFs, `51.83%` util), `Metal2 55.18%` / `Metal3 62.55%` / `Metal4 3.92%` (`0` overflow), `2,116,462 µm` wirelength, `19.22 mW`, `0` DRC / Magic DRC / LVS / Antenna errors, **`10/10` `gl_test`**, and `viewer` pass (`precheck` in progress when Track B branched).
- **MatchWire v1.3 (`tapeout-v1.3-frozen` at `fd9b3a5` / GDS [`49520049410`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49520049410)) — 4/4 Green Signoff Candidate:** Adds LSB-first `crc_reflect` (`CrcCtrl[2]`), optional `E0`-only fixed 32-bit IEEE 802.3 / Zlib / PKZIP `CRC-32` (`0xEDB88320`, `CrcCtrl[3]`, +16 FFs) with auto-byte-shift on `LoadCrcLo`, **`E0` 8-deep TX FIFO**, **streaming multi-byte `POP_RX`**, **`OffMatchMode[3]` `phase_key_mode`**, **`stateMask` DSL support** (compacting `i2c_master_bidir_1x48` from `42/32` to `34/25` with full `MACK_WAIT_SCL` stretching), **`host/matchwire_compiler.py`** declarative Protocol Compiler + mode-aware Disassembler + pruned Mermaid exporter, **`eth_10baset_fcs32_tx`**, **`modbus_crc16_tx`**, and **`usb_ls_data_crc16_tx`** (`34` strict protocols). Also added `"EXTRA_EXCLUDED_CELLS": ["sg13cmos5l_IOPad*"]` (preventing OpenROAD `RSZ-2001`), `"RUN_POST_GRT_RESIZER_TIMING": true` (capped at `GRT_RESIZER_SETUP_MAX_BUFFER_PCT: 5`, turning an initial `-0.328 ns` post-GRT slow setup path in [`49449668686`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49449668686) into `+1.2209 ns`), and `cancel-in-progress: false` in [`gds.yaml`](.github/workflows/gds.yaml):
  - **Post-PnR Timing:** **`53.25 MHz`** (`+1.2209 ns` setup WS, `+0.5094 ns` hold WS) in `nom_slow_1p08V_125C`, **`84.54 MHz`** in `nom_typ_1p20V_25C` (`+8.1711 ns` setup WS), and **`128.04 MHz`** in `nom_fast_1p32V_m40C` (`+0.0598 ns` hold WS; `0` setup/hold/slew/cap violations).
  - **Area, Routing & 4/4 Signoff:** `42,856` stdcells (`4,711` FFs, `52.61%` util), `Metal2 56.51%` / **`Metal3 66.93%`** / `Metal4 4.75%` (`0` overflow), `2,237,991 µm` wirelength, `19.43 mW` nominal power, `0` DRC / Magic DRC / LVS / Antenna errors, **`10/10` Tiny Tapeout Precheck**, **`15/15` `gl_test` Gate-Level Simulation (`1,352.7 s`)**, and **`viewer` pass**. *(Also mapped cleanly to Lattice **ECP5-25F** in [`49456583849`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49456583849): `8,996 / 24,288` `TRELLIS_COMB` (`37%`), `4,711 / 24,288` `TRELLIS_FF` (`19%`), `39.91 MHz` post-route vs. `198%` overflow on `iCE40UP5K`.)* See [docs/ROADMAP.md](docs/ROADMAP.md).

### Verification Stack (MatchWire v1.3 CI Green)
1. **Static Rule Verification (`MatchWireVerifier` + Compiler + Mutation Suite):** Algebraic 20-bit cube solver passing **`34/34`** `[PASS (STRICT)]` across both Scala and Python ([matchwire_compiler.py](host/matchwire_compiler.py)) plus automated negative mutation & `stateMask` checks ([MatchWireVerifierSpec.scala](chisel/src/test/scala/matchwire/MatchWireVerifierSpec.scala)).
2. **Cycle-Accurate Differential Fuzzing:** **`100,000` randomized cycles** (`60,000` single-bank `1×12` + `40,000` 4-bank ganged `4×12`/`2×24`/`1×48`, including `phaseKeyMode`, `E0` 8-deep TX FIFO, `crcReflect`, and `crc32Mode`) matched cycle-by-cycle against [GoldenModel.scala](chisel/src/main/scala/matchwire/GoldenModel.scala) across **`50` Scala specs**.
3. **Dual-Simulator Protocol & Pin Suites:** `verilator --lint-only -Wall` (0 warnings), `pytest` Host SDK + Compiler + RP2040 bring-up unit tests ([test_sdk.py](host/test_sdk.py), [test_compiler.py](host/test_compiler.py)), and **`15/15` `cocotb`** tests (Verilator & Icarus Verilog) including `cocotbext-i2c` `I2cMemory` & `I2cMaster`, `E0` 8-deep FIFO + streaming `POP_RX` bursts, bus snooper + 60 ns fault injector, live Bank 2 hot-swap, 10BASE-T + FCS-32, Modbus CRC-16, JTAG `IDCODE`, USB-LS DPLL + reflected `CRC-16/USB` `DATA` transaction, and CAN 2.0A arbitration.
4. **Formal Verification:**
   - **16 SymbiYosys Tasks (6 Unbounded `prove`, 4 Bounded `bmc`, 6 `cover`):** [sync_fifo.sby](formal/sync_fifo.sby) (depth 4), [sync_fifo8.sby](formal/sync_fifo8.sby) (`E0` depth-8 TX FIFO), [tcam_bank.sby](formal/tcam_bank.sby), [safety_interlock.sby](formal/safety_interlock.sby), [bank_ganging.sby](formal/bank_ganging.sby), and [engine_datapath.sby](formal/engine_datapath.sby) (unbounded `timerZeroReg`/`cntZeroReg`/`auxZeroReg` + watchdog safe-idle proof, including v1.3 CRC ports).
   - **2 Yosys Unbounded `equiv_*` Proofs ([equiv_proofs.ys](formal/equiv_proofs.ys)):** Proves `TcamBank` (**`862/862` `$equiv` cells**) and `BankGangingCluster` (**`3,684/3,684` `$equiv` cells**) mathematically equivalent to monolithic linear-scan golden specs across *all* $2^{828}$ 12-rule and $2^{3312}$ 48-rule TCAM tables.
5. **Gate-Level Simulation (`GATES=yes`) & Precheck:** Verified `15/15 PASS` (`1,352.7 s`) + `10/10` Tiny Tapeout Precheck + `0` DRC/LVS/Antenna errors on `tapeout-v1.3-frozen` ([`49520049410`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49520049410)).

---

## Repository Structure & Quickstart

```text
├── chisel/src/main/scala/matchwire/   # Chisel 7 RTL, BankGanging, MatchWireDsl, Protocols, GoldenModel, Verifier
├── chisel/src/test/scala/matchwire/   # Unit + 100k Fuzzing, Protocol, and Static Verifier test suites
├── formal/                            # SymbiYosys formal harnesses (SyncFifo, TcamBank, SafetyInterlock, BankGanging, EngineDatapath)
├── host/                              # Python / MicroPython SDK (matchwire_sdk.py), RP2040 bring-up, verified_bitstreams.json
├── report/                            # LaTeX competition report scaffold (main.tex, sections/, figures/)
├── src/                               # Generated Verilog (MatchWireTop.v), TT wrapper (project.v), LibreLane config
├── test/                              # Dual-simulator cocotb / cocotbext tests + Gate-Level Simulation harness
├── docs/                              # ARCHITECTURE.md spec, ROADMAP.md tracker, and Tiny Tapeout info.md
└── .github/workflows/                 # Fast push CI (test, formal, docs) + on-demand / tag-triggered GDS CI
```

- **Run Chisel unit/protocol/verifier specs & emit Verilog:**
  ```sh
  cd chisel && sbt --batch test "runMain matchwire.VerifyAllProtocols" "runMain matchwire.EmitVerilog"
  ```
- **Run Verilator lint, Host SDK tests & cocotb:**
  ```sh
  verilator --lint-only -Wall -Wno-DECLFILENAME --top-module tt_um_matchwire src/project.v src/MatchWireTop.v
  pytest host/test_sdk.py host/test_compiler.py
  cd test && make SIM=verilator   # or SIM=icarus, or GATES=yes
  ```
- **Run SymbiYosys formal proofs:**
  ```sh
  cd chisel && sbt --batch "runMain matchwire.EmitFormal"
  cd ../formal && sby -f sync_fifo.sby && sby -f sync_fifo8.sby && sby -f tcam_bank.sby && sby -f safety_interlock.sby && sby -f bank_ganging.sby && sby -f engine_datapath.sby && yosys -s equiv_proofs.ys
  ```
- **Trigger LibreLane `8×4` GDS build on GitHub Actions:** `gh workflow run gds.yaml --ref main` (or push a `gds-*` / `tapeout-*` tag).

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the complete MatchWire v1.3 bit-field spec, [docs/ROADMAP.md](docs/ROADMAP.md) for the dual-track roadmap (**Track A Safe Frozen-Silicon** vs. **Track B Stretch-Goal Expansion**), and [docs/info.md](docs/info.md) for the Tiny Tapeout datasheet.

---

## AI Tooling Disclosure

Architecture design exploration, Chisel RTL prototyping, SymbiYosys formal harnesses, protocol rule authoring, and verification harness debugging were carried out iteratively with AI coding assistants under continuous human review, validated at every commit via cycle-accurate differential fuzzing against an independent reference model, formal SMT proofs, Verilator `-Wall` static linting, dual-simulator `cocotb` tests, and Tiny Tapeout / LibreLane physical signoff.
