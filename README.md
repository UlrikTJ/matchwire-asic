![](../../workflows/test/badge.svg) ![](../../workflows/formal/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/gds/badge.svg)

# MatchWire v1.1 — Programmable TCAM Protocol Emulator ASIC

> **Jane Street Protocol Emulator ASIC Competition** · **Tiny Tapeout IHP 130nm (`ihp-sg13cmos5l`)** · **Live 3D GDS Viewer:** https://ulriktj.github.io/matchwire-asic/

**MatchWire** is a tiled, dynamically gangable **TCAM match-action protocol emulator ASIC** designed in **Chisel 7**, paired with a **pure-Scala static rule verifier** and **unbypassable pad-edge hardware safety interlocks**. Rather than hardcoding dedicated UART/SPI/I²C blocks or squeezing a pipelined CPU onto tiny 130nm silicon, MatchWire compiles protocol state machines directly into 4 parallel ternary (`0`/`1`/`X`) rule banks (48 total rules) with **1-cycle internal decision latency** (**3-cycle / 60 ns synchronized pin-to-pin latency** at 50 MHz).

---

## Architecture Highlights

- **Gangable `4×12 ↔ 2×24 ↔ 1×48` Topology:** Four 12-rule `TcamBank` blocks (48 rules total) decouple from four `EngineDatapath` engines (`E0..E3`), connected via dynamic key-input and action-output mux trees (`merge_01`, `merge_23`, `merge_all`) so users can run **4 concurrent protocols** (`4×12`), combine banks for complex packet/bus state machines (`2×24` / `1×48`), and live-reconfigure halted banks without disturbing active engines.
- **Balanced-Tree Priority Match (`O(log N)`):** Each `TcamBank` resolves all 12 ternary rules in 1 cycle using a 4-level left-biased binary reduction tree (`reduceTree`), eliminating linear priority-encoder critical paths on `sg13cmos5l`'s 4 thin metal routing layers (`Metal3` is the sole horizontal routing layer).
- **Protocol-Agnostic Datapath Primitives:** Each engine provides a 5-bit FSM state, 16-bit saturating down-timer (`T0`/`T1`), 4-bit `bitcnt` (`N_cfg`), 4-bit `aux` counter (`AUX_cfg`), 8-bit bidirectional shifter (`sr`, `CONST_cfg`, `last_sampled_bit`/`same_bit`), shared 16-bit programmable LFSR CRC (`crc_poly`, `crc_init_ones`, `crc_xorout`), **4-byte TX/RX FIFOs**, cross-engine 8-bit event bus (`ev_bus[7:0]`), and an **atomic 16-bit free-running cycle timestamp counter** (`OffCtrlEv[6]` with tear-free `tsHiLatch`).
- **Hardware Pin Safety Interlocks (`PinCrossbarSafety`):** Flipped collision-free 14-pin output crossbar, unconditional 2-FF input synchronizers reading real external pad inputs (`uio_in`), unbypassable `od_mask[7:0]` open-drain enforcement, per-engine watchdog timeout -> safe-idle + `host_irq`, and run-mode rule write locking.
- **Compile-Time Static Rule Verifier ([MatchWireVerifier.scala](chisel/src/main/scala/matchwire/MatchWireVerifier.scala)):** Exact 20-bit ternary cube solver proving rule capacity, physical edge satisfiability, union-shadowing freedom, cross-cutting overlap warnings, control-state BFS reachability/deadlock freedom (over-approximating timer/counter/FIFO predicates), 2-FF self-readback hazards, and bounded reaction latency before loading rules onto silicon.

```text
                       ┌──────────────────────────────┐
   Host SPI (5 pins) ─►│ Config, Staging Shift Reg    │ (writes gated by !run_en[bank])
   sclk,cs_n,mosi,     │ 1-Hot Rule Commit, Global    │
   miso, irq           │ 16-bit Cycle Timestamp       │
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
                      │  (state, timer, sr, aux, crc,    │
                      │   4-deep TX/RX FIFOs, tsHiLatch) │
                      └───────────────┬──────────────────┘
                                      ▼
                       Collision-Free Pin Crossbar + od_mask + Watchdog
                                      ▼
                 19 Free Pins: uio[7:0], ui_in[7:3], uo_out[7:2]
```

---

## Verified Protocols (15 Built-In Rule Programs)

All protocols live in [Protocols.scala](chisel/src/main/scala/matchwire/Protocols.scala), are statically checked by [MatchWireVerifier](chisel/src/main/scala/matchwire/MatchWireVerifier.scala), and are simulated cycle-by-cycle in [MatchWireProtocolSpec.scala](chisel/src/test/scala/matchwire/MatchWireProtocolSpec.scala) / [test.py](test/test.py):

| Protocol | Bank Mode | Rules | Key Primitives Exercised |
| :--- | :---: | :---: | :--- |
| **UART TX (8N1)** | `1×12` | 7 | Back-to-back exact `T0` baud timer, TX FIFO streaming |
| **UART RX (8N1 + Glitch Reject)** | `1×12` | 6 | `T1` half-bit start centering, noise rejection, tested at +2.5–3% drift |
| **SPI Master (Mode 0 & Mode 3)** | `1×12` | 6 | Full-duplex `DriveSrBit` + simultaneous `Shift` / `PushRx` |
| **I²C Master TX (Open-Drain)** | `2×24` | 14 | `od_mask` pad safety, external `uio_in` clock stretching, ACK capture |
| **WS2812B PWM TX** | `1×12` | 12 | `srBit`-selected complementary `T0`/`T1` pulse-width encoding |
| **IEEE 802.3 Manchester TX** | `1×12` | 6 | Single-cycle `OutOp.DriveInvSr` + `OutOp.DriveSrBit` mid-bit transitions |
| **1-Wire Open-Drain Master** | `1×12` | 12 | Multi-`T0` `aux` reset, presence sample capture, per-bit `SLOT_REC` recovery |
| **PS/2 Async External-Clock RX** | `1×12` | 5 | Variable-rate `inBFall` sampling with `TimerOp.Pause` |
| **USB-LS NRZI + Bit-Stuffing TX** | `2×24` | 16 | `OutOp.Toggle` NRZI + `aux` 6-consecutive-1s zero-insertion + EOP |
| **Photonic Coincidence Strobe** | `1×12` | 8 | Fast `inA`/`inB` coincidence window (`T0`) -> deterministic strobe (`T1`) + `Ev0` |
| **Photonic Coincidence + ΔT Timestamp** | `1×12` | 11 | Atomic 16-bit `ts_capture_mode` (`LoadTimerLo`/`Hi`) across rollover |
| **Framed Packet TX + CRC-16/CCITT** | `2×24` | 19 | Spans **Bank 0 + Bank 1**, `constCfg` SOF/EOF, `CrcOp.StepSrBit`, Host IRQ |
| **I²C Bidir Master (W + R + RSTART)** | `1×48` | 42 | Spans **all 4 banks (32 states)**, Repeated-START, Master ACK/NACK, stretch, verified vs `cocotbext-i2c` `I2cMemory` |
| **I²S Stereo Audio TX (Left-Justified)** | `1×12` | 10 | `SD`/`BCLK`/`LRCLK` streaming, back-to-back zero-gap alternating Left/Right samples |
| **4-Engine Concurrent Demo** | `4×12` | 4 banks | UART TX (`E0`) + SPI Mode 0 (`E1`) + 1-Wire Open-Drain (`E2`) + Photonic ΔT (`E3`) |

---

## Silicon Calibration & Verification Status

### Measured LibreLane Hardening & `sg13cmos5l` Congestion Calibration
- **Week 1 `4×4` (`1×16` depth-4, Run `49194292759`):** Passed full OpenROAD PnR, precheck, Magic DRC, Netgen LVS, and GLS — `11,356` cells (`1,630` FFs), **`35.6%`** post-CTS utilization, **`58.74 MHz`** worst-corner Fmax (`140.50 MHz` best corner), `0` DRC/LVS/Antenna/Setup/Hold/Lint errors, and `3/3 PASS` `gl_test`.
- **Week 2 `8×4` `4×16` depth-8 Experiment (Run `49203431773`):** Synthesized to `50,743` stdcells (`124.18 MHz` pre-PnR worst corner), confirming balanced-tree TCAM timing headroom, but hit `71.2%` post-CTS utilization and **`104.61%` congestion on `Metal3`** (the sole horizontal routing layer in `ihp-sg13cmos5l`), timing out at 6 hours in Detailed Routing.
- **Current `8×4` Architecture (`4×12 ↔ 2×24 ↔ 1×48`, depth-4 FIFOs):** Trimming ~25% of CAM cells/nets (`PL_TARGET_DENSITY_PCT: 68`, `MAX_FANOUT_CONSTRAINT: 20`, `DESIGN_REPAIR_REMOVE_BUFFERS: true`) cut total wirelength to `2,577,686 µm` and dropped `Metal3` to `56.74%` (`0` overflow) in `49279736501` (`35.61 MHz` slow corner); adding timing-driven placement and `50%` slew/cap constraints eliminated all slew/cap violations in `49308955618` (`46.45 MHz`, `-1.527 ns` from `merge01`). Pre-registering `gAllReg` in [`MatchWireTop.scala`](chisel/src/main/scala/matchwire/MatchWireTop.scala) with `PL_RESIZER_SETUP_SLACK_MARGIN: 6.5` in [`config.json`](src/config.json) closed **`50 MHz` signoff cleanly in [`49346351516`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49346351516):**
  - **Post-PnR Timing:** **`50.4671 MHz`** (`+0.1851 ns` setup WS, `+0.4933 ns` hold WS) in `nom_slow_1p08V_125C`, **`80.7389 MHz`** in `nom_typ_1p20V_25C`, and **`122.4203 MHz`** in `nom_fast_1p32V_m40C` (`0` setup/hold/slew/cap violations).
  - **Area, Routing & Signoff:** `40,351` active stdcells (`4,622` FFs, `51.04%` core utilization across `1.225 mm²` die / `1.208 mm²` core), `Metal2` `49.55%` / `Metal3` **`55.64%`** / `Metal4` `1.84%` (`0` overflow), `1,865,533 µm` routed wirelength, `19.09 mW` nominal power, `0` DRC / Magic DRC / LVS / Antenna errors, **`10/10` Tiny Tapeout Precheck**, and **`7/7` `gl_test` Gate-Level Simulation (`400.3 s`)**.

### Verification Stack
1. **Static Rule Verification (`MatchWireVerifier`):** Algebraic cube solver checking every built-in protocol before execution.
2. **Cycle-Accurate Differential Fuzzing:** 50,000 randomized single-engine cycles (depth-4 FIFOs + timestamp + randomized CRC polynomials + watchdog) + 25,000 randomized 4-bank ganging cycles (`4×12`/`2×24`/`1×48`, cross-engine `evBus`, FIFOs, and timestamps) matched cycle-by-cycle against [GoldenModel.scala](chisel/src/main/scala/matchwire/GoldenModel.scala).
3. **Dual-Simulator Protocol & Pin Suites:** ChiselSim + Verilator 5.055 (`-Wall`, 0 warnings), `cocotb` on Verilator, and `cocotb` + `cocotbext-{spi,uart,i2c}` (including stretching `I2cMemory` EEPROM) on Icarus Verilog.
4. **SymbiYosys Formal Verification (11 Tasks — 4 Unbounded `prove`, 3 Bounded `bmc`, 4 `cover`):** [sync_fifo.sby](formal/sync_fifo.sby) (depth-4 FIFO: unbounded pointer/count `prove` + ZipCPU depth-16 two-element `bmc_order`), [tcam_bank.sby](formal/tcam_bank.sby) (12-rule `bitwuzla`: unbounded reset/write-lock/bounds `prove` + depth-5 shadow priority `bmc_prio`), [safety_interlock.sby](formal/safety_interlock.sby) (unbounded 4-engine pad-edge open-drain `prove`), and [bank_ganging.sby](formal/bank_ganging.sby) (unbounded lock/broadcast/2-level-mux `prove` + depth-5 monolithic 48-rule shadow `bmc_equiv`), each with explicit `cover` witnesses.
5. **Gate-Level Simulation (`GATES=yes`) & Precheck:** Verified in Tiny Tapeout CI against the synthesized standard-cell netlist.

---

## Repository Structure & Quickstart

```text
├── chisel/src/main/scala/matchwire/   # Chisel 7 RTL, BankGanging, MatchWireDsl, Protocols, GoldenModel, Verifier
├── chisel/src/test/scala/matchwire/   # Unit + 75k Fuzzing, Protocol, and Static Verifier test suites
├── formal/                            # SymbiYosys formal harnesses (SyncFifo, TcamBank, SafetyInterlock, BankGanging)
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
  pytest host/test_sdk.py
  cd test && make SIM=verilator   # or SIM=icarus, or GATES=yes
  ```
- **Run SymbiYosys formal proofs:**
  ```sh
  cd chisel && sbt --batch "runMain matchwire.EmitFormal"
  cd ../formal && sby -f sync_fifo.sby && sby -f tcam_bank.sby && sby -f safety_interlock.sby && sby -f bank_ganging.sby
  ```
- **Trigger LibreLane `8×4` GDS build on GitHub Actions:** `gh workflow run gds.yaml --ref main` (or push a `gds-*` / `tapeout-*` tag).

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the complete ISA & bit-field spec, [docs/ROADMAP.md](docs/ROADMAP.md) for the 5-week milestone plan, and [docs/info.md](docs/info.md) for the Tiny Tapeout datasheet.

---

## AI Tooling Disclosure

Architecture design exploration, Chisel RTL prototyping, SymbiYosys formal harnesses, protocol rule authoring, and verification harness debugging were carried out iteratively with AI coding assistants under continuous human review, validated at every commit via cycle-accurate differential fuzzing against an independent reference model, formal SMT proofs, Verilator `-Wall` static linting, dual-simulator `cocotb` tests, and Tiny Tapeout / LibreLane physical signoff.
