![](../../workflows/test/badge.svg) ![](../../workflows/formal/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/gds/badge.svg)

# MatchWire v1.4 — Programmable TCAM Protocol Emulator ASIC

> **Jane Street Protocol Emulator ASIC Competition** · **Tiny Tapeout IHP 130nm (`ihp-sg13cmos5l`)** · **Live 3D GDS Viewer:** https://ulriktj.github.io/matchwire-asic/

**MatchWire** is a tiled, dynamically gangable **TCAM match-action protocol emulator ASIC** designed in **Chisel 7**, paired with a **pure-Scala static rule verifier**, **unbounded formal proofs**, and **unbypassable pad-edge hardware safety interlocks**. Rather than hardcoding dedicated UART/SPI/I²C blocks or squeezing a pipelined CPU onto tiny 130nm silicon, MatchWire compiles protocol state machines directly into 4 parallel ternary (`0`/`1`/`X`) rule banks (48 total rules) with **1-cycle internal decision latency** (**3-cycle / 60 ns internal digital pin-to-pin latency** at 50 MHz; ~70 ns external including ~10 ns pad round-trip).

---

## Architecture Highlights

- **Gangable `4×12 ↔ 2×24 ↔ 1×48` Topology:** Four 12-rule `TcamBank` blocks (48 rules total) decouple from four `EngineDatapath` engines (`E0..E3`), connected via dynamic key-input and action-output mux trees (`merge_01`, `merge_23`, `merge_all` / pre-registered `gAllReg`) so users can run **4 concurrent protocols** (`4×12`), combine banks for complex packet/bus state machines (`2×24` / `1×48`), and live-reconfigure halted banks without disturbing active engines (protected by run-mode & merge write-lock checks).
- **`v1.4` Pin-Selectable 4-Input Event Matching + Control Plane (`0x14`):** Per-engine `OffEvPinSel` (`0x0B`) lets `ev_in[1:0]` select any external synchronized pad (`0..12`) in addition to `inA`/`inB` (enabling `CS_N`-gated `spi_slave_cs_mode0` and 3-wire `i2s_stereo_rx` via `evBus` default `13`), paired with W1C per-engine sticky IRQs (`ClearIrq 0x07` / `IrqSticky 0x0A`), explicit TX/RX FIFO flushing (`FlushFifo 0x08`), `UioIn` (`0x0C`) pin readback, 16-bit `ev_bus` pulse counter (`EvCntCtrl 0x09` / `EvCntLo,Hi 0x0D..0x0E`), and read-only silicon `Version` (`0x0B = 0x14`).
- **Balanced-Tree Priority Match (`O(log N)`) + Pre-Registered Zero Flags (`v1.2`):** Each `TcamBank` resolves all 12 ternary rules in 1 cycle using a 4-level left-biased binary reduction tree (`reduceTree`), while `EngineDatapath` pre-registers `timerZeroReg`, `cntZeroReg`, and `auxZeroReg` to remove wide combinational NOR trees from the slow-corner TCAM path on `sg13cmos5l`'s sole horizontal routing layer (`Metal3`).
- **Protocol-Agnostic Datapath Primitives + `OffMatchMode` (`0x0a`) + `CrcCtrl` (`0x04`, `v1.3`):** Each engine provides a 5-bit FSM state (with per-bit **`stateMask` wildcard matching** across rules), 16-bit saturating down-timer (`T0`/`T1`), 4-bit `bitcnt` (`N_cfg`), 4-bit `aux` counter (`AUX_cfg`), 8-bit bidirectional shifter (`sr`, `CONST_cfg`, `last_sampled_bit`/`same_bit`), shared programmable 16-bit LFSR CRC (`crc_poly`, `crc_init_ones`, `crc_xorout`, **`v1.3` LSB-first `crc_reflect` (`CrcCtrl[2]`)**, e.g. `0x0001` for 32-bit SWD even parity, plus **optional fixed IEEE 802.3 / Zlib / PKZIP 32-bit `CRC-32` (`0xEDB88320`, `CrcCtrl[3]`) on `E0` only** (+16 FFs) with auto-byte-shift on `LoadCrcLo`), **8-deep `E0` TX FIFO / 4-deep FIFOs elsewhere** + **streaming multi-byte Host SPI `POP_RX`**, cross-engine 8-bit event bus (`ev_bus[7:0]`), and **hardware-atomic 16-bit timestamp capture** (`spiTsHiLatch` on Host SPI `TimestampLo` reads + `tsHiLatch` inside engines via `OffCtrlEv[6]`). `OffMatchMode` adds zero extra TCAM flip-flops while enabling hardware byte / 7-bit address matching on Key bit 14 (`sr_eq_mode`, `sr_eq_7bit`), 1-cycle differential NRZI RX decoding (`nrzi_rx_mode`), and **`phase_key_mode` (`OffMatchMode[3]`, muxing `outC` onto Key bit 16 for compact subroutines)**.
- **Hardware Pin Safety Interlocks (`PinCrossbarSafety`):** Flipped collision-free 14-pin output crossbar, unconditional 2-FF input synchronizers reading real external pad inputs (`uio_in`), unbypassable `od_mask[7:0]` open-drain enforcement, per-engine watchdog timeout (outside `state == 0`) -> safe-idle + `host_irq`, and run-mode / merge rule write locking.
- **Compile-Time Static Rule Verifier ([MatchWireVerifier.scala](chisel/src/main/scala/matchwire/MatchWireVerifier.scala)):** Exact 20-bit ternary cube solver proving rule capacity, physical edge satisfiability, union-shadowing freedom, cross-cutting overlap warnings (noting lower index / higher priority wins), control-state BFS reachability/deadlock freedom (over-approximating timer/counter/FIFO predicates), 2-FF self-readback hazards, and 3-cycle pin-to-pin synchronizer latency checks before loading rules onto silicon.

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

## Verified Protocols (39 Built-In Rule Programs)

All 39 protocols live in [Protocols.scala](chisel/src/main/scala/matchwire/Protocols.scala), pass strict static verification (`[PASS (STRICT)]` in [MatchWireVerifier.scala](chisel/src/main/scala/matchwire/MatchWireVerifier.scala)), and are simulated cycle-by-cycle in [MatchWireProtocolSpec.scala](chisel/src/test/scala/matchwire/MatchWireProtocolSpec.scala) / [test.py](test/test.py):

| Protocol | Bank Mode | Rules | States | Key Primitives Exercised |
| :--- | :---: | :---: | :---: | :--- |
| **UART TX (8N1)** | `1×12` | 7 | 4 | Back-to-back exact `T0` baud timer, TX FIFO streaming (tested up to `115200` baud) |
| **UART RX (8N1 + Glitch Filter)** | `1×12` | 8 | 5 | `T1` half-bit centering, stop-bit check -> `BREAK_WAIT` + `FireHostIrq` (`115200` + ±2.5–3% drift) |
| **SPI Master (Modes `0, 1, 2, 3`)** | `1×12` | 6 | 4 | Full-duplex `DriveSrBit` + `Shift` across all 4 `(CPOL, CPHA)` modes |
| **SPI Slave Mode 0 / `+ CS_N` (`v1.4`)** | `1×12` | 7 / 11 | 4 / 4 | External `SCLK`; `spi_slave_cs_mode0` gates Hi-Z MISO via `OffEvPinSel` (`cocotbext-spi`) |
| **I²C Master TX (Open-Drain)** | `2×24` | 14 | 12 | `od_mask` pad safety, external `uio_in` clock stretching, ACK capture |
| **I²C Bidir Master (W + R + RSTART)** | `1×48` | 34 | 25 | `phase_key_mode` (`OffMatchMode[3]`) + `MACK_WAIT_SCL` stretching (`100`/`400 kHz` vs `I2cMemory`) |
| **I²C Bidir Target/Slave (Open-Drain)** | `2×24` | 24 | 13 | Hardware 7-bit address filter (`sr_eq_mode` + `sr_eq_7bit`), verified vs `cocotbext-i2c` `I2cMaster` |
| **SPI Bus Snooper + Match Trigger** | `1×12` | 10 | 5 | Passive `sr_eq_mode` byte match -> `ev_bus` trigger on live target command |
| **Event-Triggered Fault Injector** | `1×12` | 4 | 3 | Listens on `ev_bus`, injects 120 ns (6-cycle) open-drain glitch at exact 120 ns snoop latency |
| **WS2812B PWM TX** | `1×12` | 12 | 5 | `srBit`-selected complementary `T0`/`T1` pulse-width encoding |
| **IEEE 802.3 Manchester TX / RX** | `1×12` | 6 / 8 | 3 / 4 | Single-cycle `DriveInvSr`/`DriveSrBit` TX + edge clock-recovering RX |
| **10BASE-T Ethernet `2+3` TX / `0xD5` SFD RX / `16 ms` NLP** | `1×12` | 8 / 12 / 4 | 4 / 5 / 3 | `2+3` (`40/60 ns`, exact-divider `10.000 Mbps` at 50 MHz) TX, SFD snooper, `15.73 ms` NLP |
| **10BASE-T Ethernet TX + Hardware FCS-32 (`CRC-32`)** | `2×24` | 15 | 8 | **`v1.3` (`E0` `CrcCtrl[3]`):** `0xD5` SFD, payload, 4-byte `0xEDB88320` FCS-32, `TP_IDL` (no `0x55` preamble) |
| **Modbus RTU 8N1 TX + Reflected `CRC-16`** | `1×12` | 12 | 7 | **`v1.3` (`CrcCtrl[2]`):** `0xA001` LSB-first hardware CRC-16 appended (`Lo`, `Hi`) after UART frame |
| **1-Wire Open-Drain Master** | `1×12` | 12 | 7 | True open-drain `OutOp.HiZ` release, multi-`T0` `aux` reset, presence capture, recovery slots |
| **PS/2 Async External-Clock RX** | `1×12` | 6 | 4 | Variable-rate `inBFall` sampling with stop-bit check -> `FireHostIrq` |
| **USB-LS NRZI + Bit-Stuffing TX / RX** | `2×24` | 16 / 14 | 9 / 6 | `OutOp.Toggle` NRZI / `nrzi_rx_mode` + 6-ones stuffing & unstuffing across bytes |
| **USB-LS `DATA` TX + Reflected `CRC-16/USB`** | `2×24` | 24 | 11 | **`v1.3` (`CrcCtrl=0x07`):** `SYNC+PID+Payload` + reflected `CRC-16` (`0xA001`) + stuffing + `SE0` |
| **USB-LS Differential DPLL RX / Event TX** | `2×24` | 24 / 16 | 8 / 9 | Edge-resynced `33.33` cyc/bit DPLL + `SE0` detect -> `ev_bus` -> `80–120 ns` (`4–6` cyc) ACK |
| **CAN 2.0A Open-Drain TX + Arb** | `1×48` | 31 | 16 | `12`-bit recessive bus-idle monitor, `5`-bit stuffing, arbitration loss -> `ARB_DRAIN` + `FireHostIrq` |
| **ARM SWD ADIv5 Master (`v1.4` compiler demo)** | `1×48` | 31 | 22 | 32-bit Read/Write (`TRN1`, 3-bit `ACK`, `TRN2`) + HW even parity via `crcPoly=0x0001` (`CrcCtrl=0x04`) |
| **IEEE 1149.1 JTAG TAP Master** | `2×24` | 16 | 12 | Programmable `TMS` prefix (`Shift-IR`/`Shift-DR`), 4-bit ARM IR + 32-bit `IDCODE` scan |
| **Framed Packet TX + CRC-16/CCITT** | `2×24` | 19 | 12 | Spans **Bank 0 + Bank 1**, `constCfg` SOF/EOF, `CrcOp.StepSrBit`, Host IRQ |
| **Left-Justified I²S Stereo TX / RX (`v1.4`)** | `1×12` | 10 / 8 | 5 / 4 | Left-justified `SD`/`BCLK`/`LRCLK` TX & `OffEvPinSel` RX (MSB at `LRCLK` edge) |
| **DMX512 Stage-Lighting TX / NEC IR RX** | `1×12` | 10 / 12 | 6 / 6 | 250 kbps break + MAB TX, pulse-distance IR width decode |
| **Photonic Coincidence / ΔT Timestamp / SPI DAC** | `1×12` | 8 / 11 / 7 | 4 / 8 / 4 | Coincidence strobe, 20 ns `tsHiLatch` ΔT (2-cyc single floor / zero-deadtime 2-engine), Pockels DAC |

Multi-engine hardware demonstrations verified end-to-end: **4-Engine Concurrent SoC** (`4×12`: UART TX + SPI Mode 0 + 1-Wire + Photonic ΔT), **3-Engine Photonic Quantum Feed-Forward Router** (`E0` Coincidence+ΔT → `ev_bus` → `E1` SPI DAC + `E2` UART telemetry), **Zero-Deadtime 2-Engine Photonic ΔT** (`E0+E1`), **4-Bank USB-LS DPLL RX → `ev_bus` → Differential ACK TX** (`33.33` cyc/bit), **3-Engine 10BASE-T Ethernet (`2+3` TX + `0xD5` SFD RX + NLP)**, **CAN 2.0A `1×48` Idle+Arb Drain**, **ARM SWD 32-bit R/W**, **JTAG 4-bit IR + 32-bit `IDCODE`**, **SPI Snooper → `ev_bus` → 120 ns Fault Injector**, and **Glitch-Free Live Bank 2 Hot-Swapping**.

---

## Known Limitations & Silicon Timing Notes

- **Photonic single-engine ΔT floor vs. 2-engine workaround:** Because `photonic_timestamp` pushes sequential 8-bit `Lo`/`Hi` timestamp bytes onto `E0`'s single RX FIFO, `ΔT` values of `0`, `1`, or `2` cycles all report `2` cycles in 1-engine mode. Pairing `E0` + `E1` (`test_review_probes_and_hw_rollover`) removes the dead-time across signed gaps (`-3..+7`) at native 1-clock (`20 ns` @ 50 MHz) resolution (+2–3 cycles strobe latency if routed over `ev_bus`).
- **Shared CRC configuration:** `crc_poly` and `CrcCtrl` (`0x02..0x04`) are global registers shared by all four engines (`crc_32_mode` applies to `E0` only).
- **Partial protocol scopes:** `can_20a_tx_arb` implements 12-bit bus-idle monitoring, 5-same-bit stuffing, and multi-byte arbitration drain, without CAN CRC-15, unstuffed ACK slot, or 7-bit EOF framing. `i2s_stereo_tx`/`rx` use Left-Justified framing (MSB aligned with `LRCLK` edge, rather than 1-BCLK-delayed Philips I²S).
- **Board clock, crystal ppm & external pad delays:** `60 ns` (`3` cycles @ 50 MHz) and `120 ns` (`6` cycles) are internal digital latencies from pad input to pad output register; add **~10 ns physical Tiny Tapeout pad round-trip** externally. Protocol timing accuracy (`10BASE-T`, UART baud, I²C) tracks the board clock crystal (e.g. a +92 ppm crystal adds +92 ppm to `10BASE-T`). Note the RP2350 demo board's default `60 MHz` clock (`120 MHz / 2`) sits above the `nom_slow_1p08V_125C` worst-corner signoff (`53.25 MHz` on `v1.3`), though well below nominal (`84.54 MHz`).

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
- **Locked MatchWire v1.3 (`tapeout-v1.3-frozen` at `fd9b3a5` / GDS [`49520049410`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49520049410)) — 4/4 Green Signoff Fallback:** Adds `crc_reflect`, `E0` `CRC-32`, **`E0` 8-deep TX FIFO**, **streaming multi-byte `POP_RX`**, **`OffMatchMode[3]` `phase_key_mode`**, **`stateMask` DSL**, **`host/matchwire_compiler.py`**, `"EXTRA_EXCLUDED_CELLS": ["sg13cmos5l_IOPad*"]`, and `"RUN_POST_GRT_RESIZER_TIMING": true`:
  - **Post-PnR Timing:** **`53.25 MHz`** (`+1.2209 ns` setup WS, `+0.5094 ns` hold WS) in `nom_slow_1p08V_125C`, **`84.54 MHz`** in `nom_typ_1p20V_25C` (`+8.1711 ns` setup WS), and **`128.04 MHz`** in `nom_fast_1p32V_m40C` (`+0.0598 ns` hold WS; `0` setup/hold/slew/cap violations).
  - **Area, Routing & 4/4 Signoff:** `42,856` stdcells (`4,711` FFs, `52.61%` util), `Metal2 56.51%` / **`Metal3 66.93%`** / `Metal4 4.75%` (`0` overflow), `2,237,991 µm` wirelength, `19.43 mW` nominal power, `0` DRC / Magic DRC / LVS / Antenna errors, **`10/10` Tiny Tapeout Precheck**, **`15/15` `gl_test` Gate-Level Simulation (`1,352.7 s`)**, and **`viewer` pass**. *(Also mapped to Lattice **ECP5-25F** in [`49456583849`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49456583849): `8,996 / 24,288` `TRELLIS_COMB` (`37%`), `4,711 / 24,288` `TRELLIS_FF` (`19%`), `39.91 MHz` post-route vs. `198%` overflow on `iCE40UP5K`.)*
- **MatchWire v1.4 Candidate (`0x14` at `12a1ee9` / Active GDS [`49903685532`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49903685532)):** Adds `OffEvPinSel` (`0x0B`), W1C `IrqSticky` (`0x0A`) / `ClearIrq` (`0x07`), `FlushFifo` (`0x08`), `UioIn` (`0x0C`), `EvCnt` (`0x09`/`0x0D..0x0E`), `Version` (`0x0B=0x14`), and merge write-lock enforcement on `RunMerge` (`0x00`), unlocking 5 new zero-RTL protocols (`39` total). Held to strict pre-Jan-13 Track B2 signoff gates (`tapeout-v1.3-frozen` stays tagged as fallback). See [docs/ROADMAP.md](docs/ROADMAP.md).

### Verification Stack (MatchWire v1.4 CI Green)
1. **Static Rule Verification (`MatchWireVerifier` + Compiler + Mutation Suite):** Algebraic 20-bit cube solver passing **`39/39`** `[PASS (STRICT)]` across both Scala and Python ([matchwire_compiler.py](host/matchwire_compiler.py) with fail-closed `od_mask_enabled` & `wdog_limit` bundle checks), plus `stateMask` checks and a programmatic mutation sweep across all 39 protocols ([MatchWireVerifierSpec.scala](chisel/src/test/scala/matchwire/MatchWireVerifierSpec.scala)).
2. **Cycle-Accurate Differential Fuzzing (`60` Scala Specs):** **`100,000` randomized cycles** (`60,000` single-bank `1×12` + `40,000` 4-bank ganged `4×12`/`2×24`/`1×48`, covering full 5-bit states `0..31`, multi-bit masks, randomized `t0/t1/nCfg/auxCfg/wdog`, `phaseKeyMode`, `E0` 8-deep TX FIFO, `crcReflect`, and `crc32Mode`) matched cycle-by-cycle against [GoldenModel.scala](chisel/src/main/scala/matchwire/GoldenModel.scala), plus standalone `HostSpiSlave`, SWD parity (`0x0001`), and randomized wire-level protocol fuzzing.
3. **Dual-Simulator Protocol & Pin Suites:** `verilator --lint-only -Wall` (0 warnings), **`15/15` `pytest`** Host SDK + Compiler + RP2040 bring-up unit tests ([test_sdk.py](host/test_sdk.py), [test_compiler.py](host/test_compiler.py)), and **`20/20` `cocotb`** tests (Verilator & Icarus Verilog) including `cocotbext-spi` `SpiMaster` vs `spi_slave_cs_mode0`, `cocotbext-uart` @ `115200` baud, `cocotbext-i2c` `I2cMemory` (@ `100/400 kHz` + stretching) & `I2cMaster`, `i2s_stereo_rx`, `swd_master_1x48`, live `spiTsHiLatch` rollover, Host SPI phase sweep (`clk/8`, `clk/10`), photonic 2-engine zero-deadtime ΔT, 120 ns snoop-to-glitch, Glitch-Free hot-swap, and CAN `1×48`.
4. **Formal Verification:**
   - **16 SymbiYosys Tasks (6 Unbounded `prove`, 4 Bounded `bmc`, 6 `cover`):** [sync_fifo.sby](formal/sync_fifo.sby) (depth 4), [sync_fifo8.sby](formal/sync_fifo8.sby) (`E0` depth-8 TX FIFO), [tcam_bank.sby](formal/tcam_bank.sby), [safety_interlock.sby](formal/safety_interlock.sby), [bank_ganging.sby](formal/bank_ganging.sby), and [engine_datapath.sby](formal/engine_datapath.sby) (unbounded `timerZeroReg`/`cntZeroReg`/`auxZeroReg` + watchdog safe-idle proof).
   - **2-Step Compositional Yosys Unbounded `equiv_*` Proofs ([equiv_proofs.ys](formal/equiv_proofs.ys)):** Proves `TcamBank` (**`862/862` `$equiv` cells** across all $2^{828}$ 12-rule tables) and `BankGangingCluster` (**`3,530/3,530` `$equiv` cells** over 4 bank cutpoints, implying full 48-rule cluster equivalence by congruence).
5. **Gate-Level Simulation (`GATES=yes`) & Precheck:** Verified `15/15 PASS` (`1,352.7 s`) + `10/10` Tiny Tapeout Precheck + `0` DRC/LVS/Antenna errors on `tapeout-v1.3-frozen` ([`49520049410`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49520049410)); `v1.4` GDS [`49903685532`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49903685532) currently running in CI.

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

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the complete MatchWire v1.4 bit-field spec, [docs/ROADMAP.md](docs/ROADMAP.md) for the dual-track roadmap (**Track A Frozen Fallback** vs. **Track B2 `v1.4` Gated Polish**), and [docs/info.md](docs/info.md) for the Tiny Tapeout datasheet.

---

## AI Tooling Disclosure

Architecture design exploration, Chisel RTL prototyping, SymbiYosys formal harnesses, protocol rule authoring, and verification harness debugging were carried out iteratively with AI coding assistants under continuous human review, validated at every commit via cycle-accurate differential fuzzing against an independent reference model, formal SMT proofs, Verilator `-Wall` static linting, dual-simulator `cocotb` tests, and Tiny Tapeout / LibreLane physical signoff.
