# MatchWire architecture

This is the reference for how MatchWire v1.4 works: the bank and engine structure, the pins, the host SPI interface and register map, the rule format, and the safety logic. For a shorter introduction, results and known limitations, start with the [README](../README.md).

| | |
| :--- | :--- |
| Competition | Jane Street Protocol Emulator ASIC Competition, submissions due January 18, 2027 (11:59 pm AoE) |
| Process | IHP 130 nm `sg13cmos5l` on Tiny Tapeout, 8×4 tiles (about 1.225 mm² die, 1.208 mm² core) |
| Routing layers | Metal1 inside cells, Metal2 and Metal4 vertical, Metal3 horizontal (the only fine-pitch horizontal layer), TopMetal1 for power |
| Clock | Designed for 50 MHz; signoff allows no setup violations |
| Source | Chisel 7.17.0 (Scala 2.13.18, CIRCT `firtool`) generates `src/MatchWireTop.v`; LibreLane builds the GDS through the Tiny Tapeout template and `tt-gds-action` |
| Final silicon | v1.4, commit `cd407b0`, GDS run [51288619504](https://github.com/UlrikTJ/matchwire-asic/actions/runs/51288619504) (all four jobs green) |
| Earlier tagged versions | [`tapeout-v1.0-baseline`](https://github.com/UlrikTJ/matchwire-asic/releases/tag/tapeout-v1.0-baseline), [`tapeout-v1.2-frozen`](https://github.com/UlrikTJ/matchwire-asic/releases/tag/tapeout-v1.2-frozen), [`tapeout-v1.3-frozen`](https://github.com/UlrikTJ/matchwire-asic/releases/tag/tapeout-v1.3-frozen) |

## 1. Overview

A single 48-rule CAM would need wide routing and a 48-to-1 priority encoder, which is hard to fit on this process's thin metal stack. MatchWire instead tiles four identical 12-rule rule banks (`TcamBank`) and four identical engines (`EngineDatapath`, E0–E3), connected through a ganging network.

```text
                       ┌──────────────────────────────┐
  Host SPI (5 pins) ──►│ Config registers, 72-bit     │  rule writes are blocked
  sclk cs_n mosi       │ staging register, one-hot    │  while a bank is in use
  miso irq             │ rule commit, FIFO push/pop   │
                       └──┬───────┬───────┬───────┬───┘
                          ▼       ▼       ▼       ▼
                      ┌───────┐┌───────┐┌───────┐┌───────┐
  match keys ────────►│Bank 0 ││Bank 1 ││Bank 2 ││Bank 3 │  4 × 12 ternary rules (0/1/X),
  (ganging muxes)     │12 rule││12 rule││12 rule││12 rule│  all matched in one cycle
                      └───┬───┘└───┬───┘└───┬───┘└───┬───┘
                          └───┬────┘        └───┬────┘      two-level priority tree:
                              ▼                 ▼            4×12, 2×24, 1×24 + 2×12, 1×48
                      ┌──────────────────────────────────┐
                      │  Engines E0–E3: state, timer,    │
                      │  counters, shift reg, CRC,       │
                      │  FIFOs, timestamp                │
                      └───────────────┬──────────────────┘
                                      │
              ┌───────────────────────┴───────────────────────┐
              ▼                                               ▼
     Event bus ev_bus[7:0]                         Output crossbar (14 pins)
     (2 bits per engine, registered)                          │
                                                              ▼
                                                  Open-drain mask, watchdogs
                                                              │
                                                              ▼
                                              19 protocol pins: uio[7:0],
                                              ui_in[7:3], uo_out[7:2]
```

Each cycle, every rule in the banks assigned to an engine is compared against that engine's 20-bit match key. The highest-priority match produces a 28-bit action that the engine executes at the next clock edge. That gives one cycle from decision to effect. From a pin changing to an output responding takes three cycles (60 ns at 50 MHz): two synchronizer flops, then one engine cycle. The pads add about 10 ns.

## 2. Rule banks and ganging

The banks are separate from the engines in the Chisel design. Ganging therefore routes both directions: an engine's 20-bit match key goes out to extra banks, and their 28-bit actions come back.

| `merge_01` | `merge_23` | `merge_all` | Layout | What happens |
| :---: | :---: | :---: | :--- | :--- |
| 0 | 0 | 0 | 4×12 | Bank *i* matches engine *i*'s key and drives engine *i*. Four protocols run independently. |
| 1 | 0 | 0 | 1×24 + 2×12 | Bank 1 matches E0's key instead of E1's. E0 takes Bank 0's action if Bank 0 hits, otherwise Bank 1's. E1 gets no hits and should stay halted. E2 and E3 run normally. |
| 0 | 1 | 0 | 2×12 + 1×24 | The same for E2 and Bank 3; E3 gets no hits. |
| 1 | 1 | 0 | 2×24 | Both pairs ganged: E0 runs on Banks 0–1, E2 on Banks 2–3. |
| 1 | 1 | 1 | 1×48 | Banks 1–3 all match E0's key. Actions merge as (Bank 0 over Bank 1) over (Bank 2 over Bank 3). E1–E3 get no hits. |

`merge_all` only works with `merge_01` and `merge_23` also set. Writing `0x71` to `RunMerge` gives a 48-rule E0 that's running; `0x41` doesn't.

Within a bank, a lower-numbered rule beats a higher-numbered one. Each bank resolves its 12 rules in one cycle with a four-level balanced reduction tree.

**Live reconfiguration.** Each engine has its own run bit (`run_en[3:0]`). A bank that's in use, because its engine is running or it's ganged onto a running engine, is write-locked. Halted banks can be reprogrammed over SPI while the other engines keep running.

## 3. Pins

### Host port (5 pins, always active)

| Pin | Signal | Dir | Notes |
| :--- | :--- | :---: | :--- |
| `ui_in[0]` | `host_sclk` | in | SPI mode 0 clock. Synchronized and edge-detected on the system clock, so there's no separate clock domain. |
| `ui_in[1]` | `host_cs_n` | in | Active-low chip select, synchronized |
| `ui_in[2]` | `host_mosi` | in | Data in, synchronized |
| `uo_out[0]` | `host_miso` | out | Data out, registered |
| `uo_out[1]` | `host_irq` | out | Registered OR of the enabled interrupt sources (see `IrqEn`) |

Because SCLK is sampled by the system clock, MISO changes three system clocks after each SCLK falling edge. Full duplex is reliable up to `clk/8`; CI runs at `clk/10`.

### Protocol pins (19)

- `uio[7:0]`: 8 bidirectional pins with output enable, usable as true open-drain
- `ui_in[7:3]`: 5 inputs
- `uo_out[7:2]`: 6 push-pull outputs

### Inputs

All 13 protocol inputs (`uio_in[7:0]` and `ui_in[7:3]`) pass through two-flop synchronizers and then a one-flop edge detector that produces rise and fall flags. Bidirectional pins always read the pad (`uio_in`), never the chip's own `uio_out`. That way open-drain ACKs and clock stretching see what's really on the wire.

Each engine has two 4-bit input selects, `inA_sel` and `inB_sel`:

| Value | Source |
| :---: | :--- |
| 0–7 | `uio_in[0..7]` |
| 8–12 | `ui_in[3..7]` |
| 13 | constant 0 |
| 14 | constant 1 |
| 15 | reserved (reads 0) |

### Outputs

Each of the 14 output pins (`uio[7:0]` and `uo_out[7:2]`) has its own 4-bit source select. Pins choose engines, rather than engines choosing pins, so two engines can never drive the same pin.

| Value | Source |
| :---: | :--- |
| 0–11 | E0.outA, E0.outB, E0.outC, E1.outA, … E3.outC |
| 12 | constant 0 |
| 13 | constant 1 |
| 14–15 | Hi-Z (reset value) |

How the pins behave:

- The engine outputs and the select registers are flops, but the crossbar mux between them and the pads is combinational. Changing a pin's source can produce a brief glitch, so reroute pins only while nothing is listening on them.
- On `uio` pins, Hi-Z means `uio_oe = 0`. The open-drain mask can also force this (Section 7).
- `uo_out[7:2]` have no output enable. Hi-Z drives 0 on them, and so does a halted engine. An output that should idle high, like UART TX, therefore sits low from reset until its engine runs, and drops low again whenever the engine is halted or its watchdog trips.

## 4. Host SPI interface

### Loading rules

Rules are loaded through a single 72-bit (9-byte) staging shift register, then committed to one rule slot with a one-hot write strobe. This avoids two expensive alternatives: a 48 × 69-bit parallel write and readback bus, and a 3,312-bit chip-wide scan chain. The scan chain would slow gate-level simulation, add hold buffers, and make live reconfiguration impossible. Each rule takes 12 SPI bytes (a 10-byte `WRITE_STAGING` and a 2-byte `COMMIT_RULE`), so loading a 5-rule protocol takes 60 bytes, roughly 3,840 system clocks at `clk/8` or 4,800 at `clk/10`.

Bytes shift in at the bottom of the register, so send the 9 bytes of a rule most significant first: the first byte ends up in bits 71:64. The staging register packs a rule like this (bits 71:69 are ignored):

| Bits | Field |
| :---: | :--- |
| 19:0 | `key_val` |
| 39:20 | `key_mask` |
| 40 | `valid` |
| 68:41 | `action` |

There's no rule readback. Rule images are checked against the Scala model and the verified JSON bitstreams instead. The `WhoAmI` register (`0xA5`) confirms the SPI link works. MISO drives 0 while CS is high rather than floating, so MatchWire can't share an SPI bus with other devices.

### Commands

| Opcode | Command | Frame | What it does |
| :---: | :--- | :--- | :--- |
| `0x01` | `WRITE_STAGING` | 1–9 data bytes | Shifts bytes into the staging register |
| `0x02` | `COMMIT_RULE` | `rule_idx[5:0]` | Writes the staging register into rule `rule_idx` (bank = `rule_idx[5:4]`). Ignored, with `write_locked_err` set, if the bank is in use or the slot (`rule_idx[3:0]`) is above 11. |
| `0x03` | `WRITE_CFG` | address, then data bytes | Writes configuration registers. The address auto-increments. |
| `0x04` | `READ_STATUS` | address, then one byte back | Reads a status register |
| `0x05` | `PUSH_TX` | engine id, then data bytes | Pushes bytes into an engine's TX FIFO |
| `0x06` | `POP_RX` | engine id, then continue bytes | Pops one byte from an engine's RX FIFO when the engine id completes, and returns it on MISO during the *next* byte. Each following byte with `mosi[0] = 1` pops another, returned during the byte after it. So a frame of 2 + n bytes returns n bytes: send n − 1 continue bytes with bit 0 set and a last byte with bit 0 clear. A last byte with bit 0 set pops one more byte that is never returned, and no flag shows it. |

### Global configuration registers

| Address | Name | Fields |
| :---: | :--- | :--- |
| `0x00` | `RunMerge` | `[3:0]` run bits for E0–E3, `[4]` `merge_01`, `[5]` `merge_23`, `[6]` `merge_all`. Protected by the merge write-lock (Section 7). |
| `0x01` | `OdMask` | `[7:0]` open-drain enforcement per `uio` pin |
| `0x02`–`0x03` | `CrcPolyLo/Hi` | 16-bit CRC polynomial, shared by all engines. Resets to `0x1021`. |
| `0x04` | `CrcCtrl` | `[0]` init to all ones, `[1]` invert output, `[2]` reflect (LSB first), `[3]` CRC-32 mode (E0 only) |
| `0x05` | `IrqEn` | `[0]` any RX FIFO not empty, `[1]` engine interrupts, `[2]` watchdog faults. Resets to `0x07`, so `host_irq` rises as soon as any RX FIFO has data. |
| `0x06` | `ClearSticky` | Any write clears the watchdog faults (releasing every engine its watchdog stopped), all FIFO overflow and underflow flags and `write_locked_err`, for all engines at once. It doesn't clear engine interrupts. |
| `0x07` | `ClearIrq` | Write 1 to clear: `[3:0]` sticky engine interrupt bits |
| `0x08` | `FlushFifo` | `[3:0]` empty TX FIFOs, `[7:4]` empty RX FIFOs (one-cycle pulse) |
| `0x09` | `EvCntCtrl` | `[2:0]` event-bus channel, `[3]` enable, `[7]` clear the counter. Channel 2e is engine e's event 0 and channel 2e + 1 its event 1. |
| `0x10`–`0x17` | `UioOutSel` | Source select for `uio[0..7]` |
| `0x18`–`0x1D` | `UoOutSel` | Source select for `uo_out[2..7]` |
| `0x40`–`0x7B` | per engine | See below |

### Per-engine registers

Engine *e* starts at `0x40 + 0x10·e`. So E0 is at `0x40`, E1 at `0x50`, E2 at `0x60` and E3 at `0x70`.

| Offset | Name | Fields |
| :---: | :--- | :--- |
| `0x00`–`0x01` | `T0Lo/Hi` | 16-bit primary timer reload |
| `0x02`–`0x03` | `T1Lo/Hi` | 16-bit secondary timer reload |
| `0x04` | `CntAuxCfg` | `[3:0]` bit-counter reload `N_cfg`, `[7:4]` aux-counter reload `AUX_cfg` |
| `0x05` | `ConstCfg` | `[7:0]` constant byte: an address to match, a start or end marker, a fallback byte |
| `0x06` | `InMux` | `[3:0]` `inA` select, `[7:4]` `inB` select. Resets to `0xDD` (both constant 0). |
| `0x07` | `CtrlEv` | `[2:0]` event input 0 bus channel, `[5:3]` event input 1 bus channel (channel 2e = engine e's event 0, 2e + 1 = its event 1; both default to channel 0), `[6]` timestamp capture mode, `[7]` shift MSB first |
| `0x08`–`0x09` | `WdogLo/Hi` | 16-bit watchdog limit (0 disables it) |
| `0x0A` | `MatchMode` | `[0]` byte compare on key bit 14, `[1]` compare only the top 7 bits, `[2]` NRZI receive, `[3]` phase flag on key bit 16 |
| `0x0B` | `EvPinSel` | `[3:0]` source for event input 0, `[7:4]` source for event input 1. 0–12 is an external pin (same numbering as the input select); 13–15 uses the event bus as set in `CtrlEv`. Resets to `0xDD`. New in v1.4. |

### Status registers

| Address | Name | Contents |
| :---: | :--- | :--- |
| `0x00` | `RunWdog` | `[7:4]` watchdog fault per engine, `[3:0]` run bits |
| `0x01` | `FifoFlags` | `[7:4]` RX FIFO not empty, `[3:0]` TX FIFO not full. Not-full means at least one free slot. |
| `0x02` | `StickyErr` | `[7]` `write_locked_err`, `[3:0]` FIFO overflow or underflow per engine |
| `0x03`, `0x05`–`0x07` | `Eng0State`–`Eng3State` | Current 5-bit state of each engine |
| `0x04` | `WhoAmI` | Always `0xA5` |
| `0x08` | `TimestampLo` | `timestamp[7:0]`. Reading it also latches `timestamp[15:8]` for the next read. |
| `0x09` | `TimestampHi` | The latched `timestamp[15:8]`, so a `0x00FF` to `0x0100` rollover never tears |
| `0x0A` | `IrqSticky` | `[3:0]` sticky engine interrupt bits |
| `0x0B` | `Version` | `0x14` on v1.4 (v1.3 returns `0x00`) |
| `0x0C` | `UioIn` | Live synchronized `uio_in[7:0]` |
| `0x0D` | `EvCntLo` | Event counter `[7:0]`. Reading it latches `[15:8]`. |
| `0x0E` | `EvCntHi` | The latched event counter `[15:8]` |

## 5. Engine datapath

Every engine has the same protocol-agnostic parts.

**State.** A 5-bit state, reset to 0 (idle). Rules can wildcard individual state bits, so one rule can cover several states.

**Timer.** A 16-bit saturating down-counter with two reload values, `T0` and `T1`. Set `T0` to the period in cycles minus one. When no rule matches, the timer keeps counting down toward 0 and everything else holds.

**Counters.** A 4-bit bit counter (`bitcnt`, reloads from `N_cfg`) and a separate 4-bit aux counter (`aux`, reloads from `AUX_cfg`). The aux counter is handy for things like bit-stuffing run lengths, independent of the bit count.

**Zero flags.** The match key's timer-zero, count-zero and aux-zero bits come from dedicated flops that are updated in the same cycle as the counter. This keeps 16-bit and 4-bit zero-detect logic off the critical rule-matching path.

**Shift register.** An 8-bit shift register, LSB or MSB first. Next to it is a `same_bit` flag that's true when `inA` equals the last sampled bit. Four match modes reuse key bits without adding any rule storage:

- **Byte compare** (`MatchMode[0]`): key bit 14 becomes "shift register equals `ConstCfg`". With `MatchMode[1]` set, bit 0 is ignored, which gives a one-cycle I²C 7-bit address match. Without it, it's a full byte match, used for SPI command snooping.
- **NRZI receive** (`MatchMode[2]`): a shift pushes in "`inA` equals the last sampled bit" instead of `inA`, which decodes USB NRZI in one cycle. The last-sampled bit updates on every shift, and also on an aux reload in this mode.
- **Phase flag** (`MatchMode[3]`): key bit 16 shows output C's current value instead of `same_bit`. Output C then works as a one-bit subroutine or phase flag. The I²C and SWD masters use it to share one set of rules between two similar jobs.

**CRC.** Each engine has a 16-bit LFSR with a programmable polynomial (`CrcPolyLo/Hi`). E0 also has a fixed 32-bit IEEE 802.3 CRC (`0xEDB88320`); keeping it on E0 only saves area on the other three. The `CrcCtrl` bits:

- `[0]` reset seeds all ones (`0xFFFF`, or `0xFFFFFFFF` in CRC-32 mode), otherwise 0
- `[1]` invert the CRC when it's loaded into the shift register
- `[2]` reflect: shift LSB first (`crc >> 1 ^ (lsb ^ bitIn ? poly : 0)`). This covers reflected CRCs such as Modbus and USB (`0xA001`), 1-Wire (`0x8C`), and even parity with polynomial `0x0001` (used for SWD).
- `[3]` CRC-32 mode on E0. Each `LOAD_CRC_LO` while the CRC is holding also shifts the CRC right by 8, so four loads in a row stream out all four FCS bytes.

**FIFOs.** E0 has an 8-byte TX FIFO; every other FIFO is 4 bytes. Overflow and underflow set sticky flags.

**Timestamp.** A free-running 16-bit counter at the system clock (20 ns per tick at 50 MHz). The host reads it without tearing (see `TimestampLo`). An engine can capture it too: with `CtrlEv[6]` set, `LOAD_TIMER_LO` takes `timestamp[7:0]` and latches `timestamp[15:8]` for a following `LOAD_TIMER_HI`.

**Event bus.** Each engine drives two bits of the shared 8-bit event bus with one-cycle registered pulses. By default (`EvPinSel = 0xDD`), an engine's two event inputs pick bus bits using the channel fields in `CtrlEv`. Since v1.4, `EvPinSel` can instead connect either event input straight to a synchronized external pin. That gives an engine four inputs: `inA`, `inB` and two event pins. Examples are an SPI slave with CS, SCLK and MOSI, or I²S receive with LRCLK, BCLK and SD.

**Interrupts, flush and event counter** (v1.4):

- An engine action can fire a host interrupt. Since v1.4 that sets a sticky bit in `IrqSticky`, which holds `host_irq` until the host clears it through `ClearIrq`. If a new interrupt and a clear land in the same cycle, the new interrupt wins.
- `FlushFifo` empties chosen FIFOs on demand. Halting an engine doesn't empty its FIFOs.
- The event counter adds one for every cycle that its chosen event-bus bit is high, and saturates at `0xFFFF`. Event pulses are one cycle long, so in practice it counts events.

## 6. Rule format

A rule is `key_val[19:0]`, `key_mask[19:0]`, `valid` and `action[27:0]`: 69 flip-flops. It matches when `valid` is set and `((key ^ key_val) & key_mask) == 0`. A mask bit of 0 means "don't care".

### Match key (20 bits)

| Bits | Field | Meaning |
| :---: | :--- | :--- |
| 4:0 | `state` | Current state |
| 5 | `inA` | Selected input A, synchronized |
| 6 | `inA_rise` | Input A rose this cycle |
| 7 | `inA_fall` | Input A fell this cycle |
| 8 | `inB` | Selected input B, synchronized |
| 9 | `inB_rise` | Input B rose this cycle |
| 10 | `inB_fall` | Input B fell this cycle |
| 11 | `timer_zero` | Timer is 0 |
| 12 | `cnt_zero` | Bit counter is 0 |
| 13 | `tx_valid` | TX FIFO not empty |
| 14 | `rx_ready` / `sr_eq` | RX FIFO not full; or, in byte-compare mode, shift register equals `ConstCfg` |
| 15 | `sr_bit` | Outgoing bit of the shift register (MSB or LSB depending on order) |
| 16 | `same_bit` / `phase` | `inA` equals last sampled bit; or, in phase mode, output C |
| 17 | `aux_zero` | Aux counter is 0 |
| 19:18 | `ev_in` | The two event inputs |

### Action (28 bits)

| Bits | Field | Encoding |
| :---: | :--- | :--- |
| 4:0 | `next_state` | State for the next cycle |
| 7:5 | `outA_op` | `0` hold, `1` drive 0, `2` drive 1, `3` Hi-Z, `4` drive shift-register bit, `5` drive inverted shift-register bit, `6` toggle, `7` copy `inA` |
| 10:8 | `outB_op` | Same as `outA_op` |
| 12:11 | `outC_op` | `0` hold, `1` drive 0, `2` drive 1, `3` Hi-Z |
| 14:13 | `timer_op` | `0` count down, `1` load `T0`, `2` load `T1`, `3` pause |
| 16:15 | `cnt_op` | `0` hold, `1` decrement, `2` load `N_cfg`, `3` clear |
| 19:17 | `sr_op` | `0` hold, `1` shift in (`inA`, or the NRZI bit in NRZI mode), `2` load TX FIFO head, `3` load `ConstCfg`, `4` load timer low byte, `5` load timer high byte, `6` load CRC low byte, `7` load CRC high byte |
| 21:20 | `fifo_op` | `0` none, `1` pop TX, `2` push RX, `3` both |
| 23:22 | `aux_op` | `0` hold, `1` decrement, `2` load `AUX_cfg`, `3` increment |
| 25:24 | `crc_op` | `0` hold, `1` step with `inA`, `2` step with the outgoing shift-register bit, `3` reset |
| 27:26 | `ev_out` | `0` none, `1` fire event 0, `2` fire event 1, `3` fire host interrupt |

### What happens within one cycle

The RTL and the Scala reference model both follow these rules:

1. **The new shift-register value is worked out first.** It's computed combinationally from `sr_op`. `LOAD_TX` reads the FIFO head before a `POP_TX` in the same action advances it.
2. **A push captures the new value.** `PUSH_RX` pushes the shift register after this cycle's shift, so the eighth bit can be shifted in and the byte pushed in one cycle.
3. **Output drives use the new value too.** "Drive shift-register bit" drives the outgoing bit after this cycle's load or shift, so a byte can be loaded and its first bit driven in the same cycle. The match key's `sr_bit`, by contrast, shows the register as it was at the start of the cycle.
4. **CRC.** "Step with the outgoing bit" uses the new value's outgoing bit. Shifts go left normally and right when reflected, and E0 uses the 32-bit polynomial in CRC-32 mode. Reset loads all ones or zero depending on `CrcCtrl[0]`. Loading a CRC byte applies the output inversion if `CrcCtrl[1]` is set. On E0 in CRC-32 mode with the CRC holding, loading the low byte also shifts the CRC right by 8.
5. **Last sampled bit.** It updates to `inA` on every shift, and also on an aux reload when NRZI mode is on.
6. **Timer pause.** Pausing holds the timer exactly. That makes two-byte timestamp reads consistent and supports I²C clock stretching.
7. **Reset.** The synchronous reset clears every register, rule valid bit and run bit, and sets the three zero flags to 1, except for a few registers with other reset values: `IrqEn` = `0x07`, `CrcPoly` = `0x1021`, `InMux` = `0xDD`, the output selects = `0xE` (undriven) and `EvPinSel` = `0xDD`. It also forces `uio_oe` low, so the pins start safe and nothing starts out unknown in gate-level simulation.

## 7. Safety

These are enforced in hardware at the pins and the config interface. No rule program can get around them.

**Open-drain mask.** If `OdMask[p]` is set, `uio[p]` can only pull low or float. Any attempt to drive it high turns into `uio_oe = 0`. This prevents bus fights on I²C, 1-Wire and CAN.

**Watchdog.** Each engine counts consecutive cycles spent outside state 0. If the count exceeds its `Wdog` limit, the engine is forced back to state 0 with its outputs released, its sticky `wdog_fault` bit is set, and `host_irq` is raised if `IrqEn[2]` is on. Time spent in state 0 doesn't count, even if the engine is driving pins there.

A tripped engine then stays stopped: it executes no rules and moves no FIFO data until the host writes `ClearSticky`. Halting and restarting it doesn't clear the fault. `ClearSticky` is global, so it also releases any other faulted engine whose run bit is set and clears every FIFO error flag and `write_locked_err`. To recover one engine: clear its run bit, write `ClearSticky`, then start it again. Halting resets the state, timer, counters and outputs, but not the shift register, CRC, FIFOs or the last-sampled bit.

**Rule write lock.** `COMMIT_RULE` is ignored, and `write_locked_err` set, if the target bank belongs to a running engine or the slot is above 11.

**Merge write lock** (v1.4). A `RunMerge` write that changes any merge bit is rejected as a whole, and sets `write_locked_err`, if it would change the bank layout under a running engine. Specifically, it's rejected when:

- an engine affected by that merge bit is running both before and after the write, or
- a merge bit is being set while the engine being absorbed is running beforehand, even if the same write halts it.

Halting and unmerging in one write is allowed (for example `0x11` to `0x00`). The simple safe order is: halt, change merges, then start.

## 8. Static rule verifier

Before a rule program is turned into a bitstream, [MatchWireVerifier.scala](../chisel/src/main/scala/matchwire/MatchWireVerifier.scala) and the Python [matchwire_compiler.py](../host/matchwire_compiler.py) check it. The checks work on exact 20-bit ternary cubes:

- **Fit.** The program fits the chosen bank layout.
- **Dead rules.** No rule is completely covered by higher-priority rules, which would mean it can never fire.
- **Overlaps.** Partially overlapping rules are reported for review. The lower-numbered rule wins.
- **Reachability.** A breadth-first search over states finds unreachable rules and unintended dead ends. Timer, counter and FIFO conditions are treated as "could be either", so this over-approximates.
- **Open drain.** A pin marked open-drain must never be driven high or toggled unless the program is meant to run with the open-drain mask on. That setting is recorded in `verified_bitstreams.json`, and the host compiler refuses programs where it's missing.
- **Read-back hazards.** Warns when a rule stops driving a bidirectional pin and then reads it back too soon for the two-flop synchronizer to have caught up. This matters for I²C clock stretching, CAN and 1-Wire.
- **Latency.** Reports the three-cycle pin-to-pin latency (two synchronizer flops plus one engine cycle).

## 9. Protocol programs

All 43 programs pass the strict verifier in `VerifyAllProtocols`. The IDs match the keys in [host/verified_bitstreams.json](../host/verified_bitstreams.json).

Each entry in that file also has a `setup` block with the engine settings the program expects: `n_cfg`, `aux_cfg`, `msb_first`, `const_cfg`, `crc_poly`, `crc_ctrl` and `ts_capture`. A `null` means the program doesn't use the setting or the value is up to you (an I²C address, a byte count), and `notes` explains which. The CRC settings are global, so they apply to every engine. `MatchWireHost.apply_verified_setup()` writes the block and the match mode. Pass `T0` and `T1` for the bit rate you want; if you leave them out it uses the values the verifier checked, and raises an error if the program reloads a timer the bundle leaves open.

| Program ID | Layout | Rules | States | Notes |
| :--- | :---: | :---: | :---: | :--- |
| `uart_tx` | 1×12 | 7/12 | 4 | 8N1, back-to-back bytes from the TX FIFO, tested to 115200 baud |
| `uart_rx` | 1×12 | 8/12 | 5 | Half-bit centring with `T1`, then `T0` per bit; a bad stop bit waits for line release and raises an IRQ |
| `spi_master_mode0` – `mode3` | 1×12 | 7/12 | 4 | Full duplex with a single shift action in all four modes. CS_N stays low while the TX FIFO has bytes, with one idle half period of SCLK between bytes, so a multi-byte command is one frame |
| `spi_slave_mode0` / `spi_slave_cs_mode0` | 1×12 | 7 / 12 | 4 / 6 | External SCLK on `inB`; the CS version uses an event pin for CS, tri-states MISO and keeps a queued reply for the next frame |
| `i2c_master_tx` | 2×24 | 24/24 | 16 | Writes the whole TX FIFO as one transaction (START, bytes, STOP); checks every ACK, and on a NACK raises the IRQ, drops the rest and sends STOP. Same bit, START, STOP and bus-free timing as the 1×48 master; needs match mode `0x08` |
| `i2c_master_bidir_1x48` | 1×48 | 44/48 | 29 | Write, read and repeated start using the phase flag; on a NACK it raises the IRQ, drops everything left in the TX FIFO and sends STOP. START hold, repeated-START setup, STOP setup and bus-free time are each 2(T0+1) cycles, which meets UM10204 whenever `tLOW` does; tested in standard mode and at the 400 kHz setting (`T0 = 32`, `T1 = 29`, about 388 kHz) |
| `i2c_target_slave` | 2×24 | 24/24 | 13 | Hardware 7-bit address match |
| `spi_snoop_trigger` + `fault_injector` | 2 × 1×12 | 10 + 4 | 5 + 3 | Byte match on a live bus fires an event; the injector pulls the line low for T1+1 cycles, T0+1 cycles after the trigger (the trigger lands 120 ns after the matching byte; with T0 = 1 the glitch starts at 160 ns) |
| `ws2812b_tx` | 1×12 | 12/12 | 5 | Pulse-width encoding with `T0`/`T1` |
| `manchester_tx` / `manchester_rx` | 1×12 | 6 / 8 | 3 / 4 | IEEE 802.3 Manchester; RX recovers the clock from edges |
| `eth_10baset_tx` / `eth_10baset_nlp` / `eth_10baset_sfd_rx` | 1×12 | 8 / 4 / 12 | 4 / 3 / 5 | 2 + 3 cycle half-bits (exactly 10 Mbit/s at 50 MHz), link pulses every 15.73 ms, `0xD5` start-of-frame detect |
| `eth_10baset_fcs32_tx` | 2×24 | 15/24 | 8 | Start-of-frame, payload and Ethernet FCS-32 from E0's CRC-32; no `0x55` preamble |
| `eth_10baset_frame_tx` + `eth_10baset_frame_clock` | 2×24 + 1×12 | 24 + 10 | 11 + 4 | Whole Ethernet frames from E0, timed by E2: preamble, padding, FCS-32, 280 ns TP_IDL, 13-byte gap, link pulses every 19.8 ms ([details](#sending-ethernet-frames)) |
| `modbus_crc16_tx` | 1×12 | 12/12 | 7 | UART frame followed by reflected CRC-16 (`0xA001`), low byte first; the stop bits last T1+1 cycles, so 8N2 (Modbus RTU without parity) or 8N1 |
| `onewire_master_tx` | 1×12 | 12/12 | 8 | Each batch of TX bytes is one transaction: 490 µs reset, presence sampled at 70 µs (pushed as `0x00` or `0x80`), then a write or read slot per bit; every byte is pushed back as sampled, so reads are writes of `0xFF` |
| `ps2_rx` | 1×12 | 12/12 | 4 | Samples on the device's falling clock edge; checks odd parity (kept in `outC`, match mode `0x08`) and the stop bit; a bad frame or a T0+1 cycle gap mid-frame drops the byte and raises the IRQ |
| `usb_nrzi_stuff_tx` / `usb_nrzi_unstuff_rx` | 2×24 | 16 / 16 | 9 / 7 | NRZI with toggle / NRZI receive mode, six-ones bit stuffing across bytes; the receiver holds a byte that ends on a sixth 1 until it sees whether a stuff bit or the end of packet follows. One line only, with a 1-bit end of packet, so the two work with each other and not with standard USB (see below) |
| `usb_ls_dpll_rx` / `usb_ls_diff_tx` | 2×24 | 24 / 18 | 8 / 11 | Edge-resynchronized receive at 33.33 cycles per bit (keyed on D- alone, so D+/D- skew is harmless), end-of-packet detect; the TX waits T1+1 cycles (2 bit times) after the trigger, sends, drives J for a bit after the EOP and releases both lines |
| `usb_ls_data_crc16_tx` | 2×24 | 24/24 | 10 | DATA packet with reflected CRC-16/USB, checked by `usb_ls_dpll_rx`; every bit is T0+2 = T1+1 cycles (33 at 50 MHz), except the last CRC bit, which is one cycle shorter |
| `can_20a_tx_arb` | 1×48 | 37/48 | 19 | Waits for 12 recessive bits before each start of frame, bit stuffing (including a stuff bit after the last bit), arbitration; on loss it drains the TX FIFO and raises an IRQ |
| `swd_master_1x48` | 1×48 | 48/48 | 27 | ADIv5 timing (samples SWDIO just before the SWCLK rise). Checks the ACK; WAIT or FAULT pushes the ACK to RX and raises an IRQ. The read/write bit is kept in `outC` with the phase flag, so SWDIO is never driven during turnaround. Reads count their 4 bytes with `aux`; parity comes from the CRC unit (polynomial `0x0001`). `0x00` sends a line reset. OK writes push nothing to RX. |
| `jtag_tap_master` | 2×24 | 16/24 | 12 | Programmable TMS prefix, 4-bit IR, 32-bit IDCODE scan |
| `framed_crc16_tx` | 2×24 | 19/24 | 12 | Start and end bytes from `ConstCfg`, CRC-16/CCITT (`0x1021`) |
| `i2s_stereo_tx` / `i2s_stereo_rx` | 1×12 | 10 / 8 | 5 / 4 | Left-justified (MSB at the LRCLK edge); RX takes LRCLK on an event pin |
| `dmx512_tx` | 1×12 | 11/12 | 7 | 250 kbit/s lighting frames with a 96 µs break and 12 µs mark-after-break |
| `nec_ir_rx` | 2×24 | 21/24 | 9 | NEC IR pulse-distance decode; a repeat code raises the IRQ with no data; a mark, space or leader space that runs too long drops back to idle |
| `photonic_coincidence` / `photonic_timestamp` / `event_spi_dac_tx` | 1×12 | 8 / 11 / 7 | 4 / 8 / 4 | Coincidence strobe, 20 ns ΔT timestamps, SPI DAC driven from the event bus |
| `photonic_dt_primary` + `photonic_dt_secondary` | 2 × 1×12 | 11 + 2 | 6 + 2 | Two-engine ΔT tagger (E0 and E1, both capturing timestamps); measures signed gaps. E1 (the B side) has no dead time; E0 ignores new A edges during readout, and its strobe (`outA`) and `Ev0` fire for every pair with `\|dT\| <= T0` (including `+1` and negative `dT`) |

### Timer values at 50 and 60 MHz

The rules don't depend on the clock, but the timer values do. The tests use these:

| Program | Speed or timing | 50 MHz `T0` / `T1` | 60 MHz `T0` / `T1` |
| :--- | :--- | :---: | :---: |
| `uart_tx` / `uart_rx` | 115,200 baud (`T1` is for the receiver) | 433 / 216 | 520 / 259 |
| `i2c_master_bidir_1x48` | Fast mode: 388 kHz at 50 MHz, 400 kHz at 60 MHz | 32 / 29 | 38 / 32 |
| `i2c_master_bidir_1x48` | Standard mode, 83 kHz ([why not 100](../README.md#known-limitations)) | 197 / 4 | 237 / 4 |
| `ws2812b_tx` | 0.8 µs and 0.4 µs pulses | 39 / 19 | 47 / 23 |
| `dmx512_tx` | 250 kbaud | 199 / 399 | 239 / 479 |
| `can_20a_tx_arb` | 250 kbit/s, sampled at 75% | 149 / 49 | 179 / 59 |
| `usb_ls_dpll_rx` | 1.5 Mbit/s | 32 / 15 | 39 / 18 |
| `usb_ls_diff_tx` | 1.515 Mbit/s at 50 MHz, 1.5 at 60 MHz | 31 / 65 | 38 / 79 |
| `usb_ls_data_crc16_tx` | 1.515 Mbit/s at 50 MHz, 1.5 at 60 MHz | 31 / 32 | 38 / 39 |
| `eth_10baset_tx` / `eth_10baset_fcs32_tx` | 10 Mbit/s | 1 / 2 | 2 / 2 |
| `eth_10baset_sfd_rx` | 10 Mbit/s | 2 / 4 | 3 / 5 |
| `onewire_master_tx` | Standard speed (simulated 5–6 times faster) | 299 / 3499 | 359 / 4199 |
| `nec_ir_rx` | 1.2 ms / 1.125 ms at 50 MHz, 1.092 ms for both at 60 MHz (simulated 50–60 times faster) | 59999 / 56249 | 65535 / 65535 |

At 60 MHz the 16-bit timer ends at 1.092 ms instead of 1.311 ms, which is why `nec_ir_rx` can't keep its 50 MHz times there. [matchwire_timing.py](../host/matchwire_timing.py) works out the values for UART, SPI, I²C and WS2812B at any clock.

### Sending Ethernet frames

`eth_10baset_frame_tx` on E0 and `eth_10baset_frame_clock` on E2 send standard 10BASE-T frames. The host supplies the frame from the destination address to the end of the data, 1 to 1,514 bytes. The chip does the rest:

- seven `0x55` preamble bytes and the `0xD5` start-of-frame delimiter
- zeros up to 60 bytes if the frame is shorter, so it meets the 64-byte minimum with its FCS
- the FCS, from E0's CRC-32
- the end-of-frame pulse (TP_IDL), a gap of at least 96 bit times, and then the host interrupt
- a 100 ns link pulse every 19.8 ms while idle, so the other end sees a link

E0 has too few counters to count bits, bytes and the length of the frame at once, so E2 keeps the time. Its events mark the byte boundary where a minimum-size frame may end, every byte boundary after that, the end of the FCS and the end of the gap. E3 stays free.

`setup_eth_frame_tx()` in [tt_rp2040_bringup.py](../host/tt_rp2040_bringup.py) loads and configures both engines. After that, sending a frame is one `push_tx(0, frame)`. Wait for the interrupt before pushing the next frame.

| Register | 50 MHz | 60 MHz |
| :--- | :---: | :---: |
| E0 `T0` / `T1` | 1 / 2 | 2 / 2 |
| E2 `T0` / `T1` | 2715 / 39 | 3259 / 47 |
| Clocks per byte on the wire | 40 | 48 |

**The host has to keep up.** The frame starts when its first byte arrives, and the FIFO holds 8 bytes. The numbers here are for 50 MHz:

- For any length: use an SCLK of `clk/4`, send four bytes, pause for four byte times, then send one byte every 40 clocks. That keeps the FIFO half full, which leaves room for the host to drift by about four bytes in either direction over the frame. At this speed the port is write-only, since MISO needs `clk/8` or slower.
- Without the pause, a host that needs `P` clocks per byte (42 or more) can send `1 + 320 / (P − 40)` bytes: 161 at 42 clocks, 65 at 45, 33 at 50 and 14 at 64 (`clk/8` with no gaps).

The demo board's RP2350 generates the chip's clock, so firmware can lock its byte rate to the wire. That needs PIO or paced DMA; bit-banging from MicroPython is far too slow. We haven't written that firmware. The timing above comes from simulation.

**If the host falls behind**, the frame is cut off without an FCS as soon as a late byte turns up, so receivers drop it. Past 60 bytes the chip can't tell a late byte from the end of the frame, so there the frame ends early with a valid FCS, and only the leftover bytes give the problem away. Either way the line then stays silent, and within 1.3 ms E0's watchdog fault raises `host_irq` in place of the normal interrupt. Call `setup_eth_frame_tx()` again to recover. At 60 MHz the watchdog's 16 bits cover frames up to about 1,340 bytes; for longer ones, turn it off and use a timeout in the host.

### Known program limits

What each program leaves out, or needs the host to do:

- **`i2c_master_bidir_1x48`**: reads of more than 4 bytes need the host to pop the RX FIFO while they run.
- **`i2c_target_slave`**: NACKs a read when its TX FIFO is empty, and ACKs writes even when its RX FIFO is full (the byte is lost and only the sticky overflow flag shows it).
- **`spi_master_mode0`–`3`**: CS_N rises whenever the TX FIFO runs empty, so a command longer than the FIFO needs the host to keep it fed. Modes 1 and 3 sample MISO T0−2 cycles after the edge that launches it, so a slow slave needs a larger T0.
- **`spi_slave_mode0`** (no CS): only receives while a reply byte is queued; use `spi_slave_cs_mode0`.
- **`onewire_master_tx`**: standard speed only; a batch is whatever is queued when its reset starts, so queue the next batch once the engine is back in state 0. The RX FIFO holds 4 bytes, so pop while a long read runs.
- **`manchester_rx`**: the first bit of every burst must be 1. **`i2s_stereo_tx`**: 8-bit words; after a TX underrun the next word always goes out as Left.
- **`usb_nrzi_stuff_tx`** / **`usb_nrzi_unstuff_rx`**: made for each other. The transmitter's end of packet is one bit of SE0 where USB uses two, and the receiver relies on that: it sees one line, on which a real 2-bit SE0 looks like more data, so it usually adds a stray byte (mostly `0xFB`) after the packet. For standard low-speed USB use `usb_ls_data_crc16_tx` and `usb_ls_dpll_rx`.
- **`usb_ls_diff_tx`**: idles with both lines released, so on push-pull `uo_out` pins it shows SE0 between packets; use `uio` pins. **`usb_ls_data_crc16_tx`**: drives J while idle, and its last CRC bit is one cycle short (20 ns at 50 MHz). **`usb_ls_dpll_rx`**: doesn't flag bit-stuff errors.
- **`eth_10baset_tx`** and **`eth_10baset_fcs32_tx`** send exactly what's in the FIFO: no preamble or padding, and with FCS-32 a frame cut short by an empty FIFO still gets a valid FCS. For standard frames use `eth_10baset_frame_tx`. `eth_10baset_fcs32_tx`'s TP_IDL is 240 ns (200 ns at 60 MHz), under the 250 ns minimum, because its aux count also sets the 4 FCS bytes.
- **`swd_master_1x48`**: queue a write's 4 data bytes before the engine reaches the data phase. Bytes that arrive late are sent as the wrong word or run as line resets. All 48 rules are in use, so there's no room to wait for them.
- **`modbus_crc16_tx`**: no parity bit (8E1); 8N2 is the Modbus RTU framing without parity.
- **`jtag_tap_master`**: with `n_cfg` below 7, the captured TDO bits land in the top bits of the RX byte.
- **`can_20a_tx_arb`**: sends SOF by itself; the host pushes the bits after it, MSB first, CRC-15 included. That is always 8k + 1 bits, so pad the last byte with ones and write `n_cfg = 0` (`CntAuxCfg = 0x30`) while the byte before it is on the wire, then set it back to 7 for the next frame. Without that step the seven padding ones count as frame bits on every frame: an acknowledge from another node looks like lost arbitration (event 0 fires), and without an acknowledge those seven ones trigger a spurious stuff bit inside the end of frame (or earlier, in the ACK slot, when the CRC ends in four ones). The IRQ marks the end of the frame in both cases. The program doesn't read the ACK slot. `sigrok_can_frame` in `test/test_sigrok.py` does all of this at 250 kbit/s.
- **Photonic**: the coincidence window is T0+1 cycles and the strobe T1+1.

## 10. Results and verification

v1.4 signed off at 68.77 MHz in the slow corner and 108 MHz typical, with 44,828 cells and 72.4% Metal3 usage. Tiny Tapeout's precheck passed, and all 66 cocotb tests pass on the final routed netlist. Worst hold slack is +0.082 ns in the fast corner, after LibreLane's 0.25 ns clock uncertainty and 5% derate.

- [README](../README.md#silicon-status): the full comparison with earlier builds, the verification layers and the known limitations
- [formal/silicon/](../formal/silicon/README.md): the proofs on the final Verilog
- [ROADMAP.md](ROADMAP.md): version history and what we learned
