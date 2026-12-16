# AGENTS.md — MatchWire Agent Operations & Silicon Engineering Guide

Practical operational rules, hardware constraints, CI tricks, and hard-won gotchas learned building **MatchWire** (`UlrikTJ/matchwire-asic`, Jane Street Protocol Emulator ASIC Competition on Tiny Tapeout `ihp-sg13cmos5l`). Read this before making edits or triggering workflows.

---

## 1. Host Environment & Disk Constraints (Windows PowerShell 5.1)

- **Shell syntax:** Commands run in **Windows PowerShell 5.1** (never use `&&`, `||`, `head`, `tail`, `grep`, or `rm -rf`). Use `;`, `Select-String`, and `Get-Content -TotalCount N` / `-Tail N`.
- **Always refresh `PATH` first** in fresh sessions before calling `git`, `gh`, or `pdflatex`:
  ```powershell
  $env:Path = [System.Environment]::GetEnvironmentVariable("Path","Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path","User")
  ```
- **Do NOT install WSL, Docker, LibreLane, sbt, Verilator, Icarus, or OSS CAD Suite locally.** This host has low free disk (~11–15 GB). Only `git`, `gh`, `python` (3.13 stdlib — no `pytest` or `cocotb`), and TinyTeX (`pdflatex`, `latexmk`, `xelatex`) exist locally. All RTL, formal, cocotb, and LibreLane GDS builds run in **GitHub Actions**.
- **Zero-disk GDS artifact inspection:** Never `gh run download` the 300+ MB `gds` zip onto `C:`. Use `gh api` + Python HTTP `Range` requests over the ZIP Central Directory to stream individual `.rpt` / `.log` reports strictly in RAM.
- **Keep local-only files untracked:** Never commit `personal_guide/` (gitignored local LaTeX study guide) or `matchwire_bundle.txt`.

---

## 2. GitHub Actions CI Hygiene & Quota Conservation

- **NEVER use `gh run watch` or shell `sleep` polling loops!** They burn GitHub API/terminal quota and hang on long jobs.
- **Use timers instead of polling:** Push commits, wait via an agent timer (**~3 minutes** for `test` / `formal`; `docs` takes ~30–45 s), then check **once** with:
  ```powershell
  gh run list --limit 5 --json databaseId,workflowName,status,conclusion,headSha,url
  ```
- **For `gds.yaml` (~2.5–3.5 h total: `gds` ~2.5 h, `precheck` ~1 h, `gl_test` ~7–12 min):** Keep `cancel-in-progress: false` in `.github/workflows/gds.yaml` so a newly dispatched GDS never aborts an active `precheck` or `gds` job. Dispatch with `gh workflow run gds.yaml --ref main`, verify its run ID/URL is queued/`in_progress`, report it to the user, and stop — never block waiting for a full GDS run.
- **Tag-trigger trap:** `.github/workflows/gds.yaml` triggers automatically on any `push` tag matching `gds-*` or `tapeout-*`. Whenever you push an archival baseline tag (e.g. `tapeout-v1.0-baseline`) for an already-hardened commit, immediately cancel the redundant auto-triggered run (`gh run cancel <id>`).
- **Batch commits:** Every push runs `test.yaml`, `formal.yaml`, and `docs.yaml`. Batch related fixes together instead of pushing one-line iterations.
- **CI sync guards (`test.yaml` & `fpga.yaml`):**
  - `test.yaml` re-runs `EmitBitstreams` and `EmitVerilog` and fails on `git diff --exit-code host/verified_bitstreams.json` or `git diff --exit-code src/MatchWireTop.v`. Keep both checked-in files **byte-for-byte synced** with Scala (Unix `\n` LF line endings + trailing newline).
  - `.github/workflows/fpga.yaml` synthesizes directly from checked-in `src/MatchWireTop.v` without running `sbt`.

---

## 3. Silicon & LibreLane Rules (`ihp-sg13cmos5l`, `8×4` Tiles)

- **`Metal3` is the sole fine-pitch horizontal signal routing layer** (`M1` intra-cell, `M2`/`M4` vertical, `TopMetal1` coarse PDN).
  - Our early `4×16` depth-8 attempt (`50,743` cells, `71.2%` util) saturated `Metal3` at **`104.61%`** and hit the 6-hour DRT timeout.
  - Current `4×12` depth-4 (`40,351` cells, `51.04%` util) sits comfortably at **`55.64%` `Metal3`** (`0` overflow). **Do not** revert to `4×16`, depth-8 FIFOs, chip-wide scan chains, or parallel TCAM readback muxes.
- **Why TCAM uses flip-flops instead of SRAM:** All 48 ternary `(val, mask, valid, action)` rules (`3,312` bits) must compare in parallel every single 20 ns cycle; open-PDK SRAM macros read 1 word/cycle and burn ~25% tile halo overhead.
- **Never edit `src/config.json` below `"!!! DO NOT CHANGE ANYTHING BELOW THIS POINT !!!"`** — Tiny Tapeout precheck rejects modifications below that banner.
- **Setup vs. Hold resizer tension:** Fast corner (`nom_fast_1p32V_m40C`) inserts ~4,500+ `dlygate4sd3_1` hold delay buffers (`~0.6 ns` each) that consume slow-corner (`nom_slow_1p08V_125C`) setup slack. Pre-registering critical control/zero signals (`gAllReg`, `timerZeroReg`, `cntZeroReg`, `auxZeroReg`) is cleaner than pushing pre-CTS `PL_RESIZER_SETUP_SLACK_MARGIN` excessively; when pre-route RC underestimates a routed path, enabling `"RUN_POST_GRT_RESIZER_TIMING": true` with `"PL_RESIZER_SETUP_SLACK_MARGIN": 6.5`, `"GRT_RESIZER_SETUP_SLACK_MARGIN": 1.0`, and `"GRT_RESIZER_SETUP_MAX_BUFFER_PCT": 5` cleanly closes slow setup (`+1.2209 ns` / `53.25 MHz`) with minimal `Metal3` impact.
- **Keep known OpenROAD/Yosys workarounds in `src/config.json`:** `YOSYS_LOG_LEVEL: "WARNING"` (prevents CI stdout buffer stalls), `GPL_CELL_PADDING: 2`, `GRT_OVERFLOW_ITERS: 100` (prevents `DRT-0218`), and `"EXTRA_EXCLUDED_CELLS": ["sg13cmos5l_IOPad*"]` (prevents Yosys/ABC from mapping internal high-fanout nets onto an `IOPadOut16mA` cell, which crashes OpenROAD `GlobalPlacement` with `[RSZ-2001] failed bnet construction`). Keep `PL_RESIZER_ALLOW_SETUP_VIOS: false` for signoff builds.
- **Locked tapeout checkpoints:** Keep `tapeout-v1.0-baseline` (`727c21c` / GDS `49346351516`, `50.47 MHz`, `10/10` Precheck, `7/7` GLS) and **`tapeout-v1.3-frozen`** (`fd9b3a5` / GDS `49520049410`, `53.25 MHz`, `Metal3 66.93%`, `10/10` Precheck, `15/15` GLS, `0` DRC/LVS) tagged; `v1.4` (`12a1ee9`, GDS `49903685532`) is currently running gated Track B2 signoff against `tapeout-v1.3-frozen`. Keep `src/` frozen unless `49903685532` requires a rollback to `tapeout-v1.3-frozen`.

---

## 4. MatchWire Architecture, Protocols & Testbench Traps

### Host SPI `clk/10` TX Underrun Trap (`80` Clocks/Byte!)
- Every `cocotb` and `ChiselSim` (`halfPeriod = 5`) SPI byte transfer takes **`80` system clock cycles**.
- If a protocol drains bytes faster than `80` cycles/byte while transmitting — e.g., **10BASE-T TX (`40` cycles/byte)** or **JTAG (`65` cycles/byte)** — and the test enables `CFG_RUN_MERGE` *before* pushing TX bytes, the engine transmits Byte 0 before Byte 1 finishes shifting over SPI, hits `txValid == 0`, exits to EOF/TP_IDL/Exit1, and fractures the packet!
- **Rule:** For fast TX protocols (up to `E0`'s **8-byte** TX FIFO depth / **4-byte** TX FIFO depth on `E1..E3`), **push TX bytes while `run_en == 0` (halted)**, start any `cocotb` receiver/TAP coroutines *before* enabling `run_en`, and then write `CFG_RUN_MERGE`.

### Other Critical Hardware & Verification Rules
- **Host SPI speed limit:** 2-FF sync + 1-FF edge detect shifts `host_miso` **3 `clk` cycles after `host_sclk` fall** → full-duplex reliable limit is **`clk/8`–`clk/10`** (never `clk/4`).
- **`1×48` ganging mask:** `BankGanging` requires `merge_01=1 && merge_23=1 && merge_all=1` (**`0x71`** for running `E0`, not `0x41`). `MatchWireHost.set_run_merge(merge_all=True)` enforces this automatically.
- **`tx_ready` semantics:** `tx_ready == 1` means `count != 4` (**at least 1** free TX slot, not 4 free slots). Never push multi-byte bursts on a single `tx_ready` poll.
- **Honest cycle-latency accounting:**
  - `1` cycle (`20 ns` @ 50 MHz): internal TCAM match → registered state/output update.
  - `3` cycles (`60 ns`): single-engine external pin-to-pin (`2` sync FFs + `1` registered engine cycle).
  - `5–6` cycles (`100–120 ns`): cross-engine `ev_bus` pin-to-pin (`2` sync + `1` `ev0Reg` + `1` `evBus` + `1–2` target engine cycles).
  - Bidirectional open-drain buses (`I²C`, `1-Wire`, `CAN`) must wait **`>= 4` cycles** (`T0/T1 >= 3`) between releasing a line and reading `inA`/`inB` back through the 2-FF synchronizer.
- **Timestamp compatibility note:** MatchWire v1.2 uses hardware-atomic `spiTsHiLatch` (`StatusIdx.TimestampLo` `0x08` latches `timestamp[15:8]` for `TimestampHi` `0x09`), requiring 2 reads; if ever reverting to `tapeout-v1.0-baseline` silicon, restore the `hi -> lo -> hi` software retry loop in `read_timestamp()`.
- **Local Python pre-push checks (before burning a 4-minute CI cycle):**
  1. Run `host/test_sdk.py` locally with a tiny `pytest.raises` stub in `python`.
  2. Verify `host/verified_bitstreams.json` matches `EmitBitstreams.renderJson()` formatting and `\n` endings.
  3. Run a quick Python cube check + **cycle-accurate rule simulation** (modeling 2-FF sync latency AND `80`-cycle/byte SPI transfers!) on any new protocols before committing.
- **Formal verification discipline:**
  - Expose internal formal-only wires via wrapper subclasses emitted in `EmitFormal` (e.g., `EngineDatapathProbe` in `MatchWireTop.scala`) so production silicon RTL stays untouched.
  - Avoid multi-cycle unrolling of 48-rule SPI loading in SMT; use Yosys two-step compositional `equiv_struct` → `equiv_simple` → `equiv_induct` (`formal/equiv_proofs.ys`: `TcamBank` `862/862` `$equiv` cells across all $2^{828}$ 12-rule tables + `BankGangingCluster` `3,530/3,530` `$equiv` cells over bank cutpoints).
  - Report unbounded `prove` vs. bounded `bmc` depths and compositional assumptions candidly in docs and papers.
- **GLS & Study Guide hygiene:**
  - Keep `T0`/`T1` divider constants compact in `test/test.py` so 40k-cell Icarus `GATES=yes` GLS completes quickly.
  - When updating `personal_guide/matchwire_guide.tex`, never use Markdown `**bold**`, and run `pdflatex -interaction=nonstopmode` 2–3 times until `Label(s) may have changed` and all `!` errors are gone.
