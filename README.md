![](../../workflows/test/badge.svg) ![](../../workflows/formal/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/gds/badge.svg)

# MatchWire v1.1 — Programmable TCAM Protocol Emulator ASIC

> **Jane Street Protocol Emulator ASIC Competition** · **Tiny Tapeout IHP 130nm (`ihp-sg13cmos5l`)** · **Live 3D GDS Viewer:** https://ulriktj.github.io/matchwire-asic/

**MatchWire** is a tiled, dynamically gangable **TCAM match-action protocol emulator ASIC** designed in **Chisel 7**, paired with a **pure-Scala static rule verifier** and **unbypassable pad-edge hardware safety interlocks**. Rather than hardcoding dedicated UART/SPI/I²C blocks or squeezing a pipelined CPU onto tiny 130nm silicon, MatchWire compiles protocol state machines directly into 4 parallel ternary (`0`/`1`/`X`) rule banks with **1-cycle internal decision latency** (**3-cycle / 60 ns synchronized pin-to-pin latency** at 50 MHz).

---

## Architecture Highlights

- **Gangable `4×16 ↔ 2×32 ↔ 1×64` Topology:** Four 16-rule `TcamBank` blocks (64 rules total) decouple from four `EngineDatapath` engines (`E0..E3`), connected via dynamic key-input and action-output mux trees (`merge_01`, `merge_23`, `merge_all`) so users can run **4 concurrent protocols** (`4×16`), combine banks for complex packet/bus state machines (`2×32` / `1×64`), and live-reconfigure halted banks without disturbing active engines.
- **Balanced-Tree Priority Match (`O(log N)`):** Each `TcamBank` resolves all 16 ternary rules in 1 cycle using a 4-level left-biased binary reduction tree (`reduceTree`), eliminating linear priority-encoder critical paths on `sg13cmos5l`'s 4 thin metal routing layers.
- **Protocol-Agnostic Datapath Primitives:** Each engine provides a 5-bit FSM state, 16-bit saturating down-timer (`T0`/`T1`), 4-bit `bitcnt` (`N_cfg`), 4-bit `aux` counter (`AUX_cfg`), 8-bit bidirectional shifter (`sr`, `CONST_cfg`, `last_sampled_bit`/`same_bit`), shared 16-bit programmable LFSR CRC (`crc_poly`, `crc_init_ones`, `crc_xorout`), **8-byte TX/RX FIFOs**, cross-engine 8-bit event bus (`ev_bus[7:0]`), and an **atomic 16-bit free-running cycle timestamp counter** (`OffCtrlEv[6]` with tear-free `tsHiLatch`).
- **Hardware Pin Safety Interlocks (`PinCrossbarSafety`):** Flipped collision-free 14-pin output crossbar, unconditional 2-FF input synchronizers reading real external pad inputs (`uio_in`), unbypassable `od_mask[7:0]` open-drain enforcement, per-engine watchdog timeout -> safe-idle + `host_irq`, and run-mode rule write locking.
- **Compile-Time Static Rule Verifier ([MatchWireVerifier.scala](chisel/src/main/scala/matchwire/MatchWireVerifier.scala)):** Exact 20-bit ternary cube solver proving rule capacity, physical edge satisfiability, union-shadowing freedom, cross-cutting overlap warnings, BFS state reachability/deadlock freedom, 2-FF self-readback hazards, and bounded reaction latency before loading rules onto silicon.

```text
                       ┌──────────────────────────────┐
   Host SPI (5 pins) ─►│ Config, Staging Shift Reg    │ (writes gated by !run_en[bank])
   sclk,cs_n,mosi,     │ 1-Hot Rule Commit, Global    │
   miso, irq           │ 16-bit Cycle Timestamp       │
                       └──┬───────┬───────┬───────┬───┘
                          ▼       ▼       ▼       ▼
                      ┌───────┐┌───────┐┌───────┐┌───────┐
   Match Key Muxes ──►│Bank 0 ││Bank 1 ││Bank 2 ││Bank 3 │  ◄─ 4 × 16 ternary rules (0/1/X)
   (merge_01/23/all)  │16 rul ││16 rul ││16 rul ││16 rul │     Balanced-tree 1-cycle match
                      └───┬───┘└───┬───┘└───┬───┘└───┬───┘
                          └───┬────┘        └───┬────┘       ◄─ 4×16 | 2×32 | 1×32+2×16 | 1×64
                              ▼                 ▼
                      ┌──────────────────────────────────┐
                      │  EngineDatapath E0, E1, E2, E3   │
                      │  (state, timer, sr, aux, crc,    │
                      │   8-deep TX/RX FIFOs, tsHiLatch) │
                      └───────────────┬──────────────────┘
                                      ▼
                       Collision-Free Pin Crossbar + od_mask + Watchdog
                                      ▼
                 19 Free Pins: uio[7:0], ui_in[7:3], uo_out[7:2]
```

---

## Verified Protocols (13 Built-In Rule Programs)

All protocols live in [Protocols.scala](chisel/src/main/scala/matchwire/Protocols.scala), are statically checked by [MatchWireVerifier](chisel/src/main/scala/matchwire/MatchWireVerifier.scala), and are simulated cycle-by-cycle in [MatchWireProtocolSpec.scala](chisel/src/test/scala/matchwire/MatchWireProtocolSpec.scala) / [test.py](test/test.py):

| Protocol | Bank Mode | Rules | Key Primitives Exercised |
| :--- | :---: | :---: | :--- |
| **UART TX (8N1)** | `1×16` | 7 | Back-to-back exact `T0` baud timer, TX FIFO streaming |
| **UART RX (8N1 + Glitch Reject)** | `1×16` | 6 | `T1` half-bit start centering, noise rejection, tested at +2.5–3% drift |
| **SPI Master (Mode 0 & Mode 3)** | `1×16` | 6 | Full-duplex `DriveSrBit` + simultaneous `Shift` / `PushRx` |
| **I²C Master TX (Open-Drain)** | `1×16` | 14 | `od_mask` pad safety, external `uio_in` clock stretching, ACK capture |
| **WS2812B PWM TX** | `1×16` | 12 | `srBit`-selected complementary `T0`/`T1` pulse-width encoding |
| **IEEE 802.3 Manchester TX** | `1×16` | 6 | Single-cycle `OutOp.DriveInvSr` + `OutOp.DriveSrBit` mid-bit transitions |
| **1-Wire Open-Drain Master** | `1×16` | 12 | Multi-`T0` `aux` reset, presence sample capture, per-bit `SLOT_REC` recovery |
| **PS/2 Async External-Clock RX** | `1×16` | 5 | Variable-rate `inBFall` sampling with `TimerOp.Pause` |
| **USB-LS NRZI + Bit-Stuffing TX** | `1×16` | 11 | `OutOp.Toggle` NRZI + `aux` 6-consecutive-1s zero-insertion + EOP |
| **Photonic Coincidence Strobe** | `1×16` | 8 | Fast `inA`/`inB` coincidence window (`T0`) -> deterministic strobe (`T1`) + `Ev0` |
| **Photonic Coincidence + ΔT Timestamp** | `1×16` | 11 | Atomic 16-bit `ts_capture_mode` (`LoadTimerLo`/`Hi`) across rollover |
| **Framed Packet TX + CRC-16/CCITT** | `2×32` | 19 | Spans **Bank 0 + Bank 1**, `constCfg` SOF/EOF, `CrcOp.StepSrBit`, Host IRQ |
| **4-Engine Concurrent Demo** | `4×16` | 4 banks | UART TX (`E0`) + SPI Mode 0 (`E1`) + I²C (`E2`) + Photonic ΔT (`E3`) simultaneously |

---

## Silicon Calibration & Verification Status

### Measured LibreLane Hardening (`4×4` Tiles, `1×16` Calibration Baseline — Run `49194292759`)
Before scaling to the full 4-bank `8×4` chip (currently hardening in LibreLane run [`49203431773`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49203431773)), the complete `1×16` calibration build passed OpenROAD PnR, Tiny Tapeout precheck, Magic DRC, Netgen LVS, and Gate-Level Simulation:

- **Die / Core Area (`4×4`):** `854.40 × 710.64 µm` (`0.607 mm²`) / `596,661.81 µm²` core
- **Synthesized Cells:** `11,356` stdcells (`170,446.82 µm²`, `1,630` flip-flops)
- **Utilization:** `28.6%` initial → `31.22%` global placement → **`35.6%`** post-CTS & hold/slew repair
- **Post-PnR Timing (`50 MHz` / `20 ns` target):** **`58.74 MHz`** worst corner (`1.08 V / 125 °C`), **`140.50 MHz`** best corner (`1.32 V / -40 °C`) — **0 setup, hold, max-slew, or max-cap violations**
- **Signoff:** **0 DRT**, **0 Antenna**, **0 Lint warnings**, **Magic DRC clear**, **Netgen LVS clear**, `gl_test` **`3/3 PASS`**

### Verification Stack
1. **Static Rule Verification (`MatchWireVerifier`):** Algebraic cube solver checking every built-in protocol before execution.
2. **Cycle-Accurate Differential Fuzzing:** 10,000 randomized single-engine cycles (depth-8 FIFOs + timestamp) + 5,000 randomized 4-bank ganging cycles (`4×16`/`2×32`/`1×64`) matched cycle-by-cycle against [GoldenModel.scala](chisel/src/main/scala/matchwire/GoldenModel.scala).
3. **Dual-Simulator Protocol & Pin Suites:** ChiselSim + Verilator 5.055 (`-Wall`, 0 warnings), `cocotb` on Verilator, and `cocotb` + `cocotbext-{spi,uart}` on Icarus Verilog.
4. **SymbiYosys Unbounded Formal Proofs:** [sync_fifo.sby](formal/sync_fifo.sby) (depth 8), [tcam_bank.sby](formal/tcam_bank.sby) (`smtbmc bitwuzla`), and [safety_interlock.sby](formal/safety_interlock.sby) (4-engine pad-edge open-drain theorem).
5. **Gate-Level Simulation (`GATES=yes`) & Precheck:** Verified in Tiny Tapeout CI against the synthesized standard-cell netlist.

---

## Repository Structure & Quickstart

```text
├── chisel/src/main/scala/matchwire/   # Chisel 7 RTL, MatchWireDsl, Protocols, GoldenModel, Static Verifier
├── chisel/src/test/scala/matchwire/   # Unit + Fuzzing, Protocol, and Static Verifier test suites
├── formal/                            # SymbiYosys formal harnesses (SyncFifo, TcamBank, PinCrossbarSafety)
├── host/                              # Python / MicroPython host SDK (matchwire_sdk.py + pytest suite)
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
  cd ../formal && sby -f sync_fifo.sby && sby -f tcam_bank.sby && sby -f safety_interlock.sby
  ```
- **Trigger LibreLane `8×4` GDS build on GitHub Actions:** `gh workflow run gds.yaml --ref main` (or push a `gds-*` / `tapeout-*` tag).

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the complete ISA & bit-field spec, [docs/ROADMAP.md](docs/ROADMAP.md) for the 5-week milestone plan, and [docs/info.md](docs/info.md) for the Tiny Tapeout datasheet.

---

## AI Tooling Disclosure

Architecture design exploration, Chisel RTL prototyping, SymbiYosys formal harnesses, protocol rule authoring, and verification harness debugging were carried out iteratively with AI coding assistants under continuous human review, validated at every commit via cycle-accurate differential fuzzing against an independent reference model, formal SMT proofs, Verilator `-Wall` static linting, dual-simulator `cocotb` tests, and Tiny Tapeout / LibreLane physical signoff.
