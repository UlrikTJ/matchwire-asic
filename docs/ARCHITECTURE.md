# MatchWire v1.3 — Architecture Specification

**Tiled, Gangable TCAM Match-Action Protocol Engine with Static Verification & Hardware Pin Safety**

* **Competition:** Jane Street Protocol Emulator ASIC Competition (Tiny Tapeout)
* **Submission Deadline:** January 18, 2027 (11:59 pm AoE) · **RTL Freeze:** January 13, 2027
* **Silicon Target:** IHP 130nm `sg13cmos5l` · **Max Area:** `8×4` tiles (~1.225 mm² die / ~1.208 mm² core, 4 thin routing layers `M1–M4` + `TopMetal1`)
* **Target Clock:** 50 MHz (`PL_RESIZER_ALLOW_SETUP_VIOS: false` strict signoff)
* **Latency:** **1-cycle internal decision latency / 3-cycle synchronized pin-to-pin latency** (60 ns at 50 MHz, due to unconditional 2-FF input synchronizers)
* **HDL & Flow:** Chisel 7.17.0 (Scala 2.13.18 + CIRCT `firtool`) → Yosys/Icarus/Verilator-clean Verilog (`src/MatchWireTop.v`) → LibreLane (`TinyTapeout/ttihp-verilog-template` + `tt-gds-action` CI)
* **Preserved Silicon Baselines:** [`tapeout-v1.0-baseline`](https://github.com/UlrikTJ/matchwire-asic/releases/tag/tapeout-v1.0-baseline) (`727c21c` / GDS [`49346351516`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49346351516), `50.47 MHz`, `10/10` Precheck, `7/7` GLS) and [`tapeout-v1.2-frozen`](https://github.com/UlrikTJ/matchwire-asic/releases/tag/tapeout-v1.2-frozen) (`1d1b8d1` / GDS [`49416236513`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49416236513), `51.04 MHz`, `10/10` GLS, `0` DRC/LVS)

---

## 1. High-Level Topology: Decoupled & Gangable `4×12 ↔ 2×24 ↔ 1×48` Architecture

Instead of a monolithic 48-rule CAM with wide routing and a 48-to-1 priority encoder on `sg13cmos5l`'s 4 thin metal layers, MatchWire tiles **4 identical 12-rule `TcamBank` blocks** decoupled from **4 identical `EngineDatapath` blocks (`E0..E3`)**, connected through a dynamic ganging network:

```text
                       ┌──────────────────────────────┐
   Host SPI (5 pins) ─►│ Config, 72-bit Staging Shift │ (writes gated by !run_en[bank])
   sclk,cs_n,mosi,     │ Reg, 1-Hot Rule Commit,      │
   miso, irq           │ & Byte FIFO Controller       │
                       └──┬───────┬───────┬───────┬───┘
                          ▼       ▼       ▼       ▼
                      ┌───────┐┌───────┐┌───────┐┌───────┐
   Match Key Muxes ──►│Bank 0 ││Bank 1 ││Bank 2 ││Bank 3 │  ◄─ 4 × 12 ternary rules (0/1/X)
   (merge_01/23/all)  │12 rul ││12 rul ││12 rul ││12 rul │     1-cycle parallel match
                      └───┬───┘└───┬───┘└───┬───┘└───┬───┘
                          └───┬────┘        └───┬────┘       ◄─ 2-level priority mux tree:
                              ▼                 ▼               4×12 | 2×24 | 1×24+2×12 | 1×48
                      ┌──────────────────────────────────┐
                      │  EngineDatapath E0, E1, E2, E3   │
                      │  (state, timer, sr, aux, crc,    │
                      │   4-deep TX/RX FIFOs, timestamp) │
                      └───────────────┬──────────────────┘
                                      │
          ┌───────────────────────────┴───────────────────────────┐
          ▼                                                       ▼
  1-Cycle Registered Cross-Engine                      Flipped Collision-Free
  Event Bus: ev_bus[7:0] (2 bits/engine)               Output Pin Crossbar (14 pins)
                                                                  │
                                                                  ▼
                                                       Hardware Safety Interlocks
                                                       (od_mask[7:0], wdog_limit)
                                                                  │
                                                                  ▼
                                               19 Free Protocol Pins:
                                               uio[7:0], ui_in[7:3], uo_out[7:2]
```

### Dynamic Bank Ganging (`merge_01`, `merge_23`, `merge_all`)
Because `TcamBank` (pure combinational matcher + rule storage) is decoupled in Chisel from `EngineDatapath`, ganging routes **both** the 20-bit Match Key inputs and the resolved 28-bit Action Vector outputs:

* **`4×12` (`merge_01 = 0, merge_23 = 0, merge_all = 0`):** `Bank i` receives `E i`'s 20-bit Match Key and drives `E i` independently. Four concurrent protocols run in parallel.
* **`2×24` or `1×24 + 2×12` (`merge_01 = 1` and/or `merge_23 = 1`):**
  * When `merge_01 = 1`, `Bank 1` receives **`E0`'s** live 20-bit Match Key (not `E1`'s).
  * `E0` receives `bank0_hit ? bank0_act : (bank1_hit ? bank1_act : NOP)` (`Bank 0` has priority over `Bank 1`).
  * `E1` receives `hit = 0` (datapath stays frozen).
  * `merge_23 = 1` works symmetrically for `E2` + `Bank 3` (`E3` frozen).
* **`1×48` (`merge_all = 1`, requires `merge_01 = 1, merge_23 = 1`):**
  * `Bank 1..3` all receive `E0`'s live 20-bit Match Key.
  * Resolved actions merge through a 2-level priority tree `(Bank0 | Bank1) | (Bank2 | Bank3)` into `E0`; `E1..E3` stay frozen.

### Live Partial Reconfiguration
Each engine has an independent `run_en[3:0]` bit. Active banks (`run_en == 1`, or any partner bank ganged onto a running engine) are hardware write-locked. Halted banks can be reprogrammed over Host SPI while active engines continue running live protocols uninterrupted.

---

## 2. Pinout & Collision-Free Crossbars (24 Tiny Tapeout Pins)

### Host Control Port (5 Dedicated Pins — Always Live)
| Pin | Signal | Direction | Details |
| :--- | :--- | :---: | :--- |
| `ui_in[0]` | `host_sclk` | In | SPI Mode 0 Slave clock, 2-FF synced & edge-sampled by system `clk` (full-duplex up to `clk/8`, zero CDC; 2-FF sync + edge detect shifts `miso` 3 `clk` cycles after `sclk` fall; CI tests run at `clk/10`) |
| `ui_in[1]` | `host_cs_n` | In | Active-low chip select, 2-FF synced |
| `ui_in[2]` | `host_mosi` | In | SPI data in, 2-FF synced |
| `uo_out[0]` | `host_miso` | Out | SPI data out (registered) |
| `uo_out[1]` | `host_irq` | Out | OR of enabled RX-non-empty, engine `FIRE_HOST_IRQ` events, and safety watchdog faults |

### Protocol I/O Pool (19 Free Pins)
* `uio[7:0]`: 8 bidirectional / true open-drain pins (`uio_in`, `uio_out`, `uio_oe`)
* `ui_in[7:3]`: 5 dedicated inputs
* `uo_out[7:2]`: 6 dedicated registered outputs

### Input Crossbar
* All 13 external protocol inputs (`uio_in[7:0]` + `ui_in[7:3]`) pass through unconditional **2-FF synchronizers** followed by **1-FF edge detectors** (`rise`, `fall`).
* **Critical rule:** Bidirectional inputs strictly read the external pad input **`uio_in[7:0]`**, never internal `uio_out[7:0]`, so open-drain I²C ACK/NACK and clock-stretching observe the real wire.
* Each engine `E0..E3` has two 4-bit input muxes for `inA` and `inB`:
  * `0..7` → synced `uio_in[0..7]`
  * `8..12` → synced `ui_in[3..7]`
  * `13` → `CONST_0`
  * `14` → `CONST_1`
  * `15` → reserved (`CONST_0`)

### Flipped Output Crossbar (Collision-Free by Construction)
Instead of engines selecting pins (which would require runtime collision arbitration), each of the **14 physical output pins** (`uio[7:0]` + `uo_out[7:2]`) owns a **4-bit source-select mux** choosing one of 15 sources:
* `0..11` → `{E0.outA, E0.outB, E0.outC, E1.outA, ..., E3.outC}`
* `12` → `CONST_0`
* `13` → `CONST_1`
* `14..15` → `HI-Z`
* **Pin-type semantics:** All outputs are registered. On `uio[7:0]`, `HI-Z` sets `uio_oe = 0` (subject to `od_mask[7:0]` in Section 6). On `uo_out[7:2]` (dedicated push-pull outputs with no `oe`), `HI-Z` safely drives `0`.

---

## 3. Host SPI Loader (72-Bit Staging Shift Register + 1-Hot Write Strobe)

To avoid both a routing-heavy 64×69-bit parallel write/readback bus and a 4,416-bit chip-wide scan chain (which slows Gate-Level Simulation boot, risks LibreLane hold-buffer bloat, and prevents live partial reconfiguration), TCAM programming uses a single **72-bit (9-byte) staging shift register** and a **64-bit 1-hot commit strobe**:

* Loading a 5-rule protocol takes only **45 SPI bytes** (~2,880 system clocks at `clk/8`, or ~3,600 at `clk/10`).
* `key_val[19:0]` (bits `19:0`), `key_mask[19:0]` (bits `39:20`), `valid` (bit `40`), and `action[27:0]` (bits `68:41`) pack into 69 bits (bits `71:69` ignored) inside the 9-byte staging register.
* **No parallel TCAM readback mux:** Verification against expected rule images is handled by the Scala golden model + verified JSON bitstreams; a compact `WhoAmI` register (`0xA5`) verifies Host SPI bring-up.
* **Hardware-atomic Host SPI timestamp capture (`spiTsHiLatch`):** Reading `StatusIdx.TimestampLo` (`0x08`) via `READ_STATUS` raises `statusRdEn` in `HostSpiSlave` and atomically latches `timestamp[15:8]` into `spiTsHiLatch` inside `MatchWireTop.scala`. Subsequent `TimestampHi` (`0x09`) reads return `spiTsHiLatch`, eliminating `0x00FF -> 0x0100` rollover tearing across SPI transactions without software retry loops.

### Host SPI Command Table
| Opcode | Command | Payload / Frame | Behavior |
| :---: | :--- | :--- | :--- |
| `0x01` | `WRITE_STAGING` | 1–9 bytes | Shifts bytes into the 72-bit staging register |
| `0x02` | `COMMIT_RULE` | `[rule_idx[5:0]]` | 1-hot writes staging register into rule `rule_idx` (`bank = rule_idx[5:4]`), gated by `!bank_locked[bank]` |
| `0x03` | `WRITE_CFG` | `[addr, data_bytes...]` | Writes global (`run_en`, `merge_*`, `od_mask`, pin muxes, `crc_poly[15:0]`, `CrcCtrl` `0x04`: `[0]=crc_init_ones`, `[1]=crc_xorout`, `[2]=crc_reflect`, `[3]=crc_32_mode`) or per-engine (`T0`, `T1`, `N_cfg`, `AUX_cfg`, `CONST_cfg`, `msb_first`, `ev_in_sel`, `wdog_limit`, `OffMatchMode`) registers |
| `0x04` | `READ_STATUS` | `[status_addr] → byte` | Reads `RunWdog` (`0x00`), `FifoFlags` (`0x01`), `StickyErr` (`0x02`), `Eng0..3State` (`0x03`, `0x05..0x07`), `WhoAmI` (`0x04`=`0xA5`), `TimestampLo/Hi` (`0x08/0x09`, atomic latch) |
| `0x05` | `PUSH_TX` | `[engine_id[1:0]], bytes...` | Streaming burst push into `E[engine_id]` TX FIFO (`8` deep on `E0`, `4` deep on `E1..E3`) |
| `0x06` | `POP_RX` | `[engine_id[1:0], cont...] → bytes` | Pops 1st byte on byte 1; streaming mode pops on subsequent bytes while `mosi[0]==1` (`cs_n` low) |

### Per-Engine Register Offsets (`EngBase = 0x40 + e * 0x10`, Auto-Incrementing)
| Offset | Name | Fields |
| :---: | :--- | :--- |
| `0x00..0x01` | `OffT0Lo/Hi` | 16-bit primary timer reload `T0` |
| `0x02..0x03` | `OffT1Lo/Hi` | 16-bit secondary timer reload `T1` |
| `0x04` | `OffCntAuxCfg` | `[3:0]=N_cfg`, `[7:4]=AUX_cfg` |
| `0x05` | `OffConstCfg` | `[7:0]=CONST_cfg` (byte constant / target address / SOF/EOF) |
| `0x06` | `OffInMux` | `[3:0]=inA_sel`, `[7:4]=inB_sel` |
| `0x07` | `OffCtrlEv` | `[2:0]=ev_in0_sel`, `[5:3]=ev_in1_sel`, `[6]=ts_capture_mode`, `[7]=msb_first` |
| `0x08..0x09` | `OffWdogLo/Hi` | 16-bit watchdog timeout `wdog_limit` |
| `0x0a` | `OffMatchMode` | `[0]=sr_eq_mode` (Key[14]=`sr==constCfg`), `[1]=sr_eq_7bit`, `[2]=nrzi_rx_mode`, `[3]=phase_key_mode` (Key[16]=`outC`) |

---

## 4. Per-Engine Datapath Primitives (Protocol-Agnostic)

Each engine `E0..E3` contains strictly general, protocol-agnostic primitives:
* **`state[4:0]`:** 5-bit FSM state (resets to `0 = IDLE`).
* **Pre-registered zero flags (`timerZeroReg`, `cntZeroReg`, `auxZeroReg`):** Computed on the update cycle (`timer <= 1`, `t0 == 0`, etc.) and latched into dedicated 1-bit flip-flops inside `EngineDatapath.scala`, removing 16-bit and 4-bit combinational NOR trees from the slow-corner TCAM match path.
* **`timer[15:0]` + `T0[15:0]`, `T1[15:0]`:** 16-bit saturating down-counter (`T0 = period_cycles - 1`).
  * **No-match rule behavior:** When no rule in the assigned bank(s) matches, `timer` **auto-decrements toward `0`** (saturating at `0`), and all other engine state holds.
* **`bitcnt[3:0]` + `N_cfg[3:0]`:** 4-bit counter with dedicated reload preset.
* **`aux[3:0]` + `AUX_cfg[3:0]`:** Separate 4-bit auxiliary counter with its own dedicated reload preset `AUX_cfg` (e.g., bit-stuffing run-length tracking independent of `bitcnt`).
* **`sr[7:0]` + `CONST_cfg[7:0]` + `last_sampled_bit` + `OffMatchMode` (`0x0a`):**
  * 8-bit shift register (configurable `msb_first`) and 1-bit `same_bit = (inA == last_sampled_bit)` comparator.
  * **`sr_eq_mode` (`OffMatchMode[0]`) + `sr_eq_7bit` (`OffMatchMode[1]`):** Re-purposes Match Key bit `14` (without adding any TCAM flip-flops) to equal `sr_eq_match = (sr[7:1] == CONST_cfg[7:1]) && (sr_eq_7bit || (sr[0] == CONST_cfg[0]))`, enabling 1-cycle hardware I²C 7-bit address matching (`sr_eq_7bit = 1`) and SPI/packet opcode snooping (`sr_eq_7bit = 0`).
  * **`nrzi_rx_mode` (`OffMatchMode[2]`):** Shifts `(inA == last_sampled_bit)` directly into `sr` during `SrOp.Shift` (1-cycle hardware USB-LS NRZI differential decoding) and captures `inA` into `last_sampled_bit` on both `SrOp.Shift` and `AuxOp.LoadAuxCfg`.
  * **`phase_key_mode` (`OffMatchMode[3]`, `v1.3`):** Muxes `outCValReg` onto Key bit 16 (replacing `same_bit`), turning dedicated output bit `outC` into a 1-bit readable subroutine/phase flag with zero added TCAM flip-flops (compacting `i2c_master_bidir_1x48` from 42/32 down to 34/25 with full `MACK_WAIT_SCL` stretching).
* **Programmable Hardware CRC (`crc` + `CrcCtrl` `0x04`):** `16`-bit programmable polynomial LFSR (`crc_poly`) on `E1..E3` and **dual-mode `16`-bit programmable / fixed `32`-bit IEEE 802.3 LFSR on `E0` only** (`hasCrc32 = true`, +16 FFs, saving area/routing on `E1..E3`):
  * **`CrcCtrl[0]` (`crc_init_ones`):** Seeds `0xFFFFFFFF` (`crc_32_mode && E0`) or `0xFFFF` on `CrcOp.Reset` (`0` otherwise).
  * **`CrcCtrl[1]` (`crc_xorout`):** Bitwise inverts CRC output bytes on `SrOp.LoadCrcLo` / `LoadCrcHi`.
  * **`CrcCtrl[2]` (`crc_reflect`, `v1.3`):** Switches from MSB-first left-shift LFSR to **LSB-first right-shift** (`crc >> 1 ^ (lsb ^ bitIn ? poly : 0)`), enabling native reflected CRC-8/15/16/32 (Modbus `0xA001`, USB `0xA001`/`0x14`, 1-Wire `0x8C`, Ethernet `0xEDB88320`).
  * **`CrcCtrl[3]` (`crc_32_mode`, `E0` only, `v1.3`):** Fixed standard IEEE 802.3 / Zlib / PKZIP CRC-32 (`0xEDB88320` LSB-first, unlike programmable 16-bit `crc_poly`); combined with `SrOp.LoadCrcLo` (`CrcOp.Hold`), `E0` auto-shifts `crc := crc >> 8` so successive `LoadCrcLo` actions stream all 4 FCS bytes cleanly (`crc[7:0]`, `[15:8]`, `[23:16]`, `[31:24]`).
* **TX / RX FIFOs (`8`-deep `E0` TX FIFO / `4`-deep elsewhere):** `8`-byte `E0` TX buffer for longer wire bursts (`10BASE-T`/`CAN`/`SPI`/`I²C`) + `4`-byte FIFOs elsewhere with sticky overflow/underflow status flags.
* **Atomic 16-bit Global Cycle Timestamp (`timestamp[15:0]`):** Free-running 50 MHz (20 ns) counter readable atomically over Host SPI via `spiTsHiLatch` (`0x08` snapshots `timestamp[15:8]` for `0x09`) or inside any engine when `OffCtrlEv[6]` (`ts_capture_mode`) is set (`LOAD_TIMER_LO` samples `timestamp[7:0]` and atomically snapshots `timestamp[15:8]` in `tsHiLatch` for tear-free `LOAD_TIMER_HI`).
* **Cross-Engine Event Bus (`ev_bus[7:0]`):** Each engine outputs **2 registered 1-cycle pulse bits** (`ev0_out`, `ev1_out`) onto the 8-wire `ev_bus[7:0]`. Each engine selects its `ev_in[1:0]` using two 3-bit config muxes (`ev_bus[0..7]`), preventing unintended self-triggering while allowing 2-bit feed-forward decisions (e.g., `START`/`STOP` or `PATH_0`/`PATH_1`).

---

## 5. Exact Bit Formats & Intra-Cycle Semantics

### 20-Bit Match Key
Each TCAM rule stores `(key_val[19:0], key_mask[19:0], valid, action[27:0])` = **69 flip-flops/rule**.
A rule matches iff `valid && (((live_key ^ key_val) & key_mask) == 0)`.

| Bits | Field | Width | Description |
| :---: | :--- | :---: | :--- |
| `4:0` | `state` | 5 | Current FSM state |
| `5` | `inA` | 1 | Synchronized mapped Input A level |
| `6` | `inA_rise` | 1 | Synchronized Input A rising edge (`inA && !inA_prev`) |
| `7` | `inA_fall` | 1 | Synchronized Input A falling edge (`!inA && inA_prev`) |
| `8` | `inB` | 1 | Synchronized mapped Input B level |
| `9` | `inB_rise` | 1 | Synchronized Input B rising edge |
| `10` | `inB_fall` | 1 | Synchronized Input B falling edge |
| `11` | `timer_zero` | 1 | Pre-registered `timerZeroReg` (`timer == 0`) |
| `12` | `cnt_zero` | 1 | Pre-registered `cntZeroReg` (`bitcnt == 0`) |
| `13` | `tx_valid` | 1 | TX FIFO not empty |
| `14` | `rx_ready / sr_eq` | 1 | `rx_ready` (`sr_eq_mode=0`) or `(sr[7:1]==CONST_cfg[7:1]) && (sr_eq_7bit \|\| sr[0]==CONST_cfg[0])` (`sr_eq_mode=1`) |
| `15` | `sr_bit` | 1 | Outgoing bit of registered `sr` (`msb_first ? sr[7] : sr[0]`) |
| `16` | `same_bit / phase` | 1 | `inA == last_sampled_bit` (`phase_key_mode=0`) or `outCValReg` (`phase_key_mode=1`) |
| `17` | `aux_zero` | 1 | Pre-registered `auxZeroReg` (`aux == 0`) |
| `19:18` | `ev_in` | 2 | Registered 1-cycle triggers selected from `ev_bus[7:0]` |

### 28-Bit Action Vector
| Bits | Field | Width | Encoding |
| :---: | :--- | :---: | :--- |
| `4:0` | `next_state` | 5 | Next FSM state |
| `7:5` | `outA_op` | 3 | `000=HOLD`, `001=DRIVE_0`, `010=DRIVE_1`, `011=HI-Z`, `100=DRIVE_SR_BIT`, `101=DRIVE_INV_SR`, `110=TOGGLE`, `111=DRIVE_IN_A` |
| `10:8` | `outB_op` | 3 | Same 8 encodings as `outA_op` |
| `12:11` | `outC_op` | 2 | `00=HOLD`, `01=DRIVE_0`, `10=DRIVE_1`, `11=HI-Z` |
| `14:13` | `timer_op` | 2 | `00=AUTO_DEC`, `01=LOAD_T0`, `10=LOAD_T1`, `11=PAUSE/HOLD` |
| `16:15` | `cnt_op` | 2 | `00=HOLD`, `01=DEC`, `10=LOAD_N_CFG`, `11=CLEAR` |
| `19:17` | `sr_op` | 3 | `000=HOLD`, `001=SHIFT` (shifts `nrzi_rx_mode ? same_bit : inA` into vacated end), `010=LOAD_TX`, `011=LOAD_CONST`, `100=LOAD_TIMER_LO`, `101=LOAD_TIMER_HI`, `110=LOAD_CRC_LO`, `111=LOAD_CRC_HI` |
| `21:20` | `fifo_op` | 2 | `00=NONE`, `01=POP_TX`, `10=PUSH_RX`, `11=POP_AND_PUSH` |
| `23:22` | `aux_op` | 2 | `00=HOLD`, `01=DEC`, `10=LOAD_AUX_CFG`, `11=INC` |
| `25:24` | `crc_op` | 2 | `00=HOLD`, `01=STEP(inA)`, `10=STEP(sr_next_bit)`, `11=RESET` |
| `27:26` | `ev_out` | 2 | `00=NONE`, `01=FIRE_EV0`, `10=FIRE_EV1`, `11=FIRE_HOST_IRQ` |

### Intra-Cycle Dataflow Semantics (RTL & Golden Model Contract)
Both the Chisel RTL and the Scala Golden Simulator must obey these exact ordering rules:
1. **`sr_next` combinational evaluation:** `sr_next` is computed combinationally from `sr_op` (reading the TX FIFO head *before* `POP_TX` advances the read pointer, and shifting `nrzi_rx_mode ? (inA == last_sampled_bit) : inA` when `sr_op == SHIFT`).
2. **Atomic RX capture:** `fifo_op = PUSH_RX` / `POP_AND_PUSH` pushes **`sr_next`**, enabling single-cycle bit-8 shift + push without losing a bit or a cycle.
3. **Atomic TX drive:** `out*_op = DRIVE_SR_BIT` / `DRIVE_INV_SR` drives **`sr_next`'s outgoing bit** (`msb_first ? sr_next[7] : sr_next[0]`), enabling single-cycle `LOAD_TX` + first-bit drive. (Match Key's `sr_bit` reads the *registered* `sr` from the start of the cycle.)
4. **CRC & seed/xorout:** `crc_op = STEP(sr_next_bit)` feeds `sr_next`'s outgoing bit (left-shift when `crc_reflect=0`, right-shift when `crc_reflect=1`; 32-bit `0xEDB88320` on `E0` when `crc_32_mode=1`); `RESET` loads `crc_init_ones ? all_ones : 0`; `LOAD_CRC_LO/HI` applies `crc_xorout ? ~crc : crc` (and on `E0` with `crc_32_mode=1` + `crc_op == HOLD`, `LOAD_CRC_LO` shifts `crc := crc >> 8` so sequential reads emit all 4 FCS-32 bytes).
5. **NRZI / bit-stuffing tracking:** `last_sampled_bit` updates to `inA` whenever `sr_op == SHIFT` **or** `(nrzi_rx_mode && aux_op == LOAD_AUX_CFG)`.
6. **Atomic 16-bit timer capture:** Setting `timer_op = PAUSE/HOLD` freezes `timer` across cycles for glitch-free `LOAD_TIMER_LO` + `LOAD_TIMER_HI` timestamp reads and I²C clock-stretching.
7. **Synchronous reset (`!rst_n`):** Clears all registers, `valid` bits, and `run_en`, initializes `timerZeroReg`/`cntZeroReg`/`auxZeroReg` to `1`, and forces `uio_oe = 0` (safe idle, zero `X` propagation in Gate-Level Simulation).

---

## 6. Safety Interlocks & Scala Static Rule Verifier (N5 Layer)

### Hardware Pad-Edge Safety Interlocks (Unbypassable in Silicon)
1. **`od_mask[7:0]` (True Open-Drain Guard):** At the `uio[7:0]` pad edge, if `od_mask[p] == 1`, any output state attempting to drive `1` (`out_val == 1`) is forced to `uio_oe[p] = 0` (`HI-Z`), eliminating bus contention on I²C / 1-Wire.
2. **`wdog_limit` (Max-Active / Bus-Hang Watchdog):** Per-engine watchdog counts continuous cycles spent outside `state == 0` (or continuous active drive). Exceeding `wdog_limit` forces the engine to `state = 0`, drops its outputs to safe idle, sets sticky `wdog_fault[e]`, and asserts `host_irq`.
3. **Run-Mode Write Lock:** `COMMIT_RULE` is ignored (and flags `write_locked_err`) if the target bank or its ganged master engine has `run_en == 1`.

### Scala Static Rule Verifier (Host Toolchain)
Before emitting a rule bitstream, the Scala compiler/verifier checks:
* **Dead / shadowed rules:** Rule $j > i$ whose match space is a subset of higher-priority rule $i$.
* **Priority overlap diagnostics:** Overlapping wildcard rules flagged for explicit designer sign-off.
* **State-graph reachability & deadlock BFS (control-state projection):** Over-approximates timer/counter/FIFO predicates as nondeterministic and verifies no unintended control-state sinks or unreachable rules.
* **Open-drain contract check:** Ensures pins configured as open-drain never emit active `DRIVE_1` / `TOGGLE` unless masked by `od_mask`.
* **3-cycle bidirectional pin self-readback hazard check:** Warns if a rule transitions from driving `out*` on a bidirectional pin to immediately sampling `inA`/`inB` on that same pin within `< 3` cycles (catching 2-FF synchronizer readback hazards on I²C clock-stretching).
* **Exact cycle-latency / WCET bounds:** Computes guaranteed worst-case path latency in clock cycles for feed-forward and protocol loops.

---

## 7. Verified Protocol Reference (34 Built-In Programs), Silicon Metrics & Verification

### Verified Protocol Catalog (All 34 Strict-Checked in `VerifyAllProtocols`)
| Protocol ID | Mode | Rules | States | Notes |
| :--- | :---: | :---: | :---: | :--- |
| `uart_tx` (8N1) | `1×12` | 7/12 | 4 | Back-to-back `T0` baud timer, `LOAD_TX`, start/data/stop |
| `uart_rx` (8N1 + Glitch Filter) | `1×12` | 6/12 | 4 | `T1 = 0.5T` start centering + `T0 = 1.0T`, tested at +2.5–3% drift |
| `spi_master_mode0` / `mode3` | `1×12` | 6/12 | 4 | Single `SHIFT` handles full-duplex TX/RX |
| `spi_slave_mode0` | `1×12` | 7/12 | 4 | External `SCLK` (`inB`) / `CS_N` slave emulation |
| `i2c_master_tx` | `2×24` | 14/24 | 12 | Open-drain `od_mask`, clock stretching, ACK capture |
| `i2c_master_bidir_1x48` | `1×48` | 34/48 | 25 | Uses **`phase_key_mode`** (`OffMatchMode[3]`) to merge TX & RADDR subroutines + `MACK_WAIT_SCL` stretching (down from `42/32`), `cocotbext-i2c` `I2cMemory` |
| `i2c_target_slave` | `2×24` | 24/24 | 13 | Uses `sr_eq_mode` + `sr_eq_7bit` hardware 7-bit address filter (`cocotbext-i2c` `I2cMaster`) |
| `spi_snoop_trigger` + `fault_injector` | `2× 1×12` | 10+4 | 5+3 | Passive `sr_eq_mode` byte match → `ev_bus` → 60 ns deterministic bus glitch/trigger |
| `ws2812b_tx` | `1×12` | 12/12 | 5 | Asymmetric `T0`/`T1` duty-cycle PWM |
| `manchester_tx` / `manchester_rx` | `1×12` | 6 / 8 | 3 / 4 | IEEE 802.3 TX (`DriveInvSr`/`DriveSrBit`) + clock-recovering RX |
| `eth_10baset_tx` / `eth_10baset_nlp` / `eth_10baset_sfd_rx` | `1×12` | 8/4/12 | 4/3/5 | `2+3` (`40/60 ns` = `10.000 Mbps`, `0 ppm`) TX + `15.73 ms` NLP + `0xD5` SFD snooper |
| `eth_10baset_fcs32_tx` (`v1.3`) | `2×24` | 15/24 | 8 | `E0` `CrcCtrl[3]` IEEE 802.3 FCS-32 (`0xEDB88320`) + `0x55`/`0xD5` + `TP_IDL` |
| `modbus_crc16_tx` (`v1.3`) | `1×12` | 12/12 | 7 | `CrcCtrl[2]` reflected CRC-16 (`0xA001`) UART TX (`Lo` then `Hi` bytes) |
| `onewire_master_tx` | `1×12` | 12/12 | 7 | Multi-`T0` reset via `aux`, presence capture, recovery slots |
| `ps2_rx` | `1×12` | 5/12 | 4 | Variable external clock (`inBFall`) + `TimerOp.Pause` |
| `usb_nrzi_stuff_tx` / `usb_nrzi_unstuff_rx` | `2×24` | 16 / 14 | 9 / 6 | NRZI `Toggle` / `nrzi_rx_mode` + 6-ones bit-stuffing / unstuffing across bytes |
| `usb_ls_dpll_rx` / `usb_ls_diff_tx` | `2×24` | 24 / 16 | 8 / 9 | Edge-resynced `33.33` cyc/bit differential DPLL RX + `SE0` -> `ev_bus` -> differential `ACK` TX |
| `usb_ls_data_crc16_tx` (`v1.3`) | `2×24` | 24/24 | 11 | `CrcCtrl=0x07` reflected `CRC-16/USB` (`0xA001`) `DATA` packet (`SYNC+PID+Payload+CRC16+SE0`) verified into `usb_ls_dpll_rx` |
| `can_20a_tx_arb` | `2×24` | 23/24 | 11 | Open-drain `od_mask`, 5-same-bit stuffing (`nrziRxMode`), bitwise arbitration loss -> `Ev0` |
| `jtag_tap_master` | `2×24` | 16/24 | 12 | Programmable `TMS` prefix (`Shift-IR`/`Shift-DR`) + full-duplex 32-bit `IDCODE` scan |
| `framed_crc16_tx` | `2×24` | 19/24 | 12 | `constCfg` SOF/EOF + shared CRC-16/CCITT (`0x1021`) |
| `i2s_stereo_tx` / `dmx512_tx` / `nec_ir_rx` | `1×12` | 10/10/12 | 5/6/6 | Left-justified stereo audio, 250 kbps lighting frame, NEC IR pulse-distance decode |
| `photonic_coincidence` / `photonic_timestamp` / `event_spi_dac_tx` | `1×12` | 8/11/7 | 4/8/4 | Optical coincidence window + 20 ns `tsHiLatch` ΔT + `ev_bus` SPI Pockels DAC router |

### Silicon Area & Signoff Record (`ihp-sg13cmos5l`, `8×4` Tiles = `1.225 mm²` Die / `1.208 mm²` Core)
* **Locked Baseline (`tapeout-v1.0-baseline` / GDS [`49346351516`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49346351516)):** `40,351` active stdcells (`4,622` FFs, `51.04%` core utilization), **`50.4671 MHz`** worst slow corner (`+0.1851 ns` setup WS, `+0.4933 ns` hold WS), `80.7389 MHz` nom, `122.4203 MHz` fast (`+0.0594 ns` hold WS), `Metal2 49.55%` / **`Metal3 55.64%`** / `Metal4 1.84%` (`0` overflow), `1,865,533 µm` routed wirelength, `19.09 mW` nominal power, `0` DRC/LVS/Antenna/Slew/Cap/Hold errors, **`10/10` Precheck**, **`7/7` `gl_test` (`400.3 s`)**.
* **Frozen MatchWire v1.2 (`tapeout-v1.2-frozen` / GDS [`49416236513`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49416236513)):** `42,143` stdcells (`4,654` FFs, `51.83%` core utilization), **`51.0406 MHz`** worst slow corner (`+0.4077 ns` setup WS, `+0.5001 ns` hold WS), `81.4885 MHz` nom, `124.6751 MHz` fast (`+0.0264 ns` hold WS), `Metal2 55.18%` / **`Metal3 62.55%`** / `Metal4 3.92%` (`0` overflow), `2,116,462 µm` routed wirelength, `19.22 mW` nominal power, `0` DRC/Magic DRC/LVS/Antenna errors, **`10/10` `gl_test`**, `viewer` pass, strict `"PL_RESIZER_ALLOW_SETUP_VIOS": false` + zero-flag pre-registration.
* **Locked MatchWire v1.3 (`tapeout-v1.3-frozen` at `fd9b3a5` / GDS [`49520049410`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49520049410)) — 4/4 Green Signoff:** Adds `crc_reflect` (`CrcCtrl[2]`), optional `E0`-only fixed IEEE 802.3 / Zlib / PKZIP `crc_32_mode` (`0xEDB88320`, `CrcCtrl[3]`), **`E0` 8-deep TX FIFO**, **streaming `POP_RX`**, **`phase_key_mode` (`OffMatchMode[3]`)**, **`stateMask` DSL**, **`host/matchwire_compiler.py`**, `eth_10baset_fcs32_tx`, `modbus_crc16_tx`, `usb_ls_data_crc16_tx`, `MACK_WAIT_SCL`, `EXTRA_EXCLUDED_CELLS: ["sg13cmos5l_IOPad*"]`, and `RUN_POST_GRT_RESIZER_TIMING: true` (`GRT_RESIZER_SETUP_MAX_BUFFER_PCT: 5`, `PL_RESIZER_SETUP_SLACK_MARGIN: 6.5`): **`53.25 MHz`** worst slow corner (`+1.2209 ns` setup WS, `+0.5094 ns` hold WS), **`84.54 MHz`** nom (`+8.1711 ns` setup WS), **`128.04 MHz`** fast (`+0.0598 ns` hold WS), `42,856` stdcells (`4,711` FFs, `52.61%` core utilization), `Metal2 56.51%` / **`Metal3 66.93%`** / `Metal4 4.75%` (`0` overflow), `2,237,991 µm` routed wirelength, `19.43 mW` nominal power, `0` DRC/Magic DRC/LVS/Antenna/Slew/Cap/Hold/Setup violations, **`10/10` Precheck**, **`15/15` `gl_test` (`1,352.7 s`)**, and **`viewer` pass**. *(Also mapped to Lattice ECP5-25F in [`49456583849`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49456583849): `8,996/24,288` `TRELLIS_COMB` (`37%`), `4,711/24,288` `TRELLIS_FF` (`19%`), `39.91 MHz` post-route vs. `198%` overflow on `iCE40UP5K`.)*

### Layered Verification Suite (MatchWire v1.3)
1. **Static Rule Verifier (`MatchWireVerifier` + Compiler + Mutation Suite):** Exact 20-bit ternary cube solver (**`34/34`** `[PASS (STRICT)]` across both Scala and [host/matchwire_compiler.py](host/matchwire_compiler.py)) plus automated `stateMask` & negative mutation tests (`MatchWireVerifierSpec`) planting dead rules, missing 2-FF waits, open-drain hazards, deadlock sinks, and watchdog traps.
2. **Differential Fuzzing (`ChiselSim` + Verilator, `50` Scala specs):** Independent Scala Golden Simulator vs. RTL over **`100,000` randomized cycles** (`60,000` single-bank `1×12` + `40,000` ganged `4×12`/`2×24`/`1×48`, including `phaseKeyMode`, `E0` 8-deep TX FIFO, `crcReflect`, and `crc32Mode`) plus `verilator --lint-only -Wall` and end-to-end USB-LS DPLL + reflected `CRC-16/USB` `DATA` transaction, 10BASE-T + FCS-32, Modbus CRC-16, CAN 2.0A, JTAG, and `E0` 8-deep FIFO / streaming `POP_RX` specs.
3. **Dual-Simulator Protocol Suites (`15` `cocotb` suites on Verilator & Icarus Verilog + `pytest` SDK & Compiler):** `cocotbext-uart`, `cocotbext-spi`, `cocotbext-i2c` (`I2cMemory` EEPROM + `I2cMaster` driving `i2c_target_slave`), SPI bus snooper + 60 ns fault injector, live Bank 2 hot-swapping, 10BASE-T + FCS-32, Modbus CRC-16, JTAG, USB-LS DPLL + reflected `CRC-16/USB`, CAN 2.0A, and streaming `POP_RX` / `E0` 8-deep TX suites, plus [test_sdk.py](host/test_sdk.py) and [test_compiler.py](host/test_compiler.py).
4. **Formal Verification (16 SymbiYosys Tasks + 2 Yosys Unbounded Equivalence Proofs):**
   * **SymbiYosys (`sync_fifo`, `sync_fifo8`, `tcam_bank`, `safety_interlock`, `bank_ganging`, `engine_datapath`):** `6` unbounded `prove` tasks, `4` bounded `bmc` tasks (`d=16` ZipCPU depth-4 FIFO ordering, `d=20` depth-8 `E0` FIFO ordering, `d=5` priority/equiv), and `6` `cover` tasks (`engine_datapath` proves `timerZeroReg`/`cntZeroReg`/`auxZeroReg` and watchdog safe-idle unboundedly).
   * **Yosys `equiv_*` (`formal/equiv_proofs.ys`):** Proves `TcamBank` (`862/862` `$equiv` cells across all $2^{828}$ 12-rule tables) and `BankGangingCluster` (`3,684/3,684` `$equiv` cells across all $2^{3312}$ 48-rule tables) equivalent to monolithic linear-scan golden specs for all inputs and all rule images.
5. **Gate-Level Simulation (`GATES=yes`) & Precheck:** Verified `15/15 PASS` (`1,352.7 s`) + `10/10` Precheck + `0` DRC/LVS/Antenna errors on `tapeout-v1.3-frozen` ([`49520049410`](https://github.com/UlrikTJ/matchwire-asic/actions/runs/49520049410)).

---

## 8. Two-Track Execution Plan (Dec 14, 2026 → Jan 18, 2027)

See [ROADMAP.md](ROADMAP.md) for the full dual-track plan covering **Track A (Safe / Frozen-Silicon once v1.2 GDS hardens)** and **Track B (Ambitious / Stretch-Goal Expansion for USB-LS, 10BASE-T Ethernet, CAN, and JTAG/SWD before the Jan 13 RTL Freeze)**.
