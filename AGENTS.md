# AGENTS.md

Working notes for anyone, human or AI agent, making changes to MatchWire (`UlrikTJ/matchwire-asic`), our Jane Street Protocol Emulator ASIC Competition entry on Tiny Tapeout (`ihp-sg13cmos5l`, 8×4 tiles). Read this before editing files or starting workflows.

## Current status

- **v1.4 is the final silicon**: commit `cd407b0`, GDS run `51288619504`, all four jobs green (68.77 MHz slow corner, +0.082 ns hold, Metal3 72.38%, precheck pass). All 66 cocotb tests and 15 `sigrok-cli` decodes pass at gate level on that netlist.
- **The RTL is done.** Don't change `chisel/src/main` hardware, `src/MatchWireTop.v` or `src/config.json`. Changes to rule programs, tests, the host toolchain and docs are fine.
- **v1.4 is deliberately not tagged.** Don't push `tapeout-*` or `gds-*` tags. They start a GDS run, and cancelling it leaves a red or grey run on the board.
- Fallbacks:
  - v1.4, earlier build (not tagged): `3071644`, GDS `49941230664`, 54.45 MHz, Metal3 72.10%. Same RTL; only four margins in `src/config.json` differ.
  - `tapeout-v1.0-baseline`: `727c21c`, GDS `49346351516`, 50.47 MHz
  - `tapeout-v1.2-frozen`: `1d1b8d1`, GDS `49416236513`, 51.04 MHz
  - `tapeout-v1.3-frozen`: `fd9b3a5`, GDS `49520049410`, 53.25 MHz, Metal3 66.93%

## 1. Local machine (Windows PowerShell 5.1)

- Commands run in Windows PowerShell 5.1. Don't use `&&`, `||`, `head`, `tail`, `grep` or `rm -rf`. Use `;`, `Select-String`, and `Get-Content -TotalCount N` / `-Tail N` instead.
- In a fresh session, refresh `PATH` before calling `git`, `gh` or `pdflatex`:
  ```powershell
  $env:Path = [System.Environment]::GetEnvironmentVariable("Path","Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path","User")
  ```
- Free disk is low (about 11–15 GB). Don't install WSL, Docker, LibreLane, sbt, Verilator, Icarus or the OSS CAD Suite. Locally there's only `git`, `gh`, Python 3.13 (standard library only, no `pytest` or `cocotb`) and TinyTeX. All RTL, formal, cocotb and GDS work runs in GitHub Actions.
- Don't `gh run download` the 300+ MB `gds` artifact. Use `gh api` plus HTTP `Range` requests on the zip's central directory to pull individual `.rpt` and `.log` files into memory.
- Commit as the repo owner: `git config user.name "UlrikTJ"`, `git config user.email "71982954+UlrikTJ@users.noreply.github.com"`. For changes made away from this PC, push a branch, let `test`, `formal` and `docs` go green, then fast-forward `main`.
- The docs describe the project as it is now. Don't add dated change logs or review notes to them; history that's still interesting goes in the "Things worth remembering" section of `docs/ROADMAP.md`.
- Never commit `personal_guide/` (a local LaTeX study guide, gitignored) or `matchwire_bundle.txt`.

## 2. GitHub Actions

- Don't use `gh run watch` or `sleep` polling loops. They waste API quota and hang on long jobs. Push, wait about 10–13 minutes for `test` and `formal` (`docs` takes ~1 minute), then check once:
  ```powershell
  gh run list --limit 5 --json databaseId,workflowName,status,conclusion,headSha,url
  ```
- Every push runs `test.yaml`, `formal.yaml` and `docs.yaml`, so batch related changes into one push.
- `gds.yaml` takes about 3–3.5 hours: `gds` about 2.5 hours, then `precheck` (about 1 hour) and `gl_test` (about 1 h 50 min for 61 tests) in parallel. It runs only on manual dispatch or a `gds-*`/`tapeout-*` tag. `cancel-in-progress` is `false`, so a new dispatch waits for the running one instead of killing it. If you start one, report the run ID and stop; don't wait for it.
- `test.yaml` regenerates `host/verified_bitstreams.json` and `src/MatchWireTop.v` from Scala and fails on any diff. Keep both checked-in files byte-for-byte in sync, with LF line endings and a trailing newline.
- `fpga.yaml` synthesizes straight from the checked-in `src/MatchWireTop.v` without running sbt.

## 3. Silicon and LibreLane (`ihp-sg13cmos5l`, 8×4 tiles)

- **Metal3 is the bottleneck.** It's the only fine-pitch horizontal routing layer (Metal1 is inside cells, Metal2 and Metal4 are vertical, TopMetal1 carries power). History:
  - The early 4×16-rule, 8-deep-FIFO attempt reached 104.61% and timed out in detailed routing.
  - v1.0 (40,351 cells) used 55.64%.
  - v1.3 used 66.93%.
  - v1.4 (44,828 cells, 55.0% utilization) uses 72.38%, with zero overflow.
  
  There's almost no headroom. Don't go back to 4×16 rules, 8-deep FIFOs everywhere, chip-wide scan chains or parallel rule readback.
- **Why the rules are flip-flops, not SRAM.** All 48 rules (3,312 bits) have to be compared in parallel every 20 ns cycle. SRAM macros read one word per cycle and cost about 25% of a tile in halo.
- **Never edit `src/config.json` below** `"!!! DO NOT CHANGE ANYTHING BELOW THIS POINT !!!"`. Precheck rejects it.
- **Setup and hold pull against each other.** The fast corner (`nom_fast_1p32V_m40C`) adds about 5,000 `dlygate4sd3_1` hold buffers (about 0.6 ns each), which eat setup slack at the slow corner (`nom_slow_1p08V_125C`). What fixed it:
  - pre-registering critical control signals (`gAllReg`, `timerZeroReg`, `cntZeroReg`, `auxZeroReg`)
  - post-global-route timing repair: `"RUN_POST_GRT_RESIZER_TIMING": true`, `"PL_RESIZER_SETUP_SLACK_MARGIN": 9.5`, `"GRT_RESIZER_SETUP_SLACK_MARGIN": 8.5`, `"GRT_RESIZER_SETUP_MAX_BUFFER_PCT": 5`

  - both hold margins (`PL_` and `GRT_RESIZER_HOLD_SLACK_MARGIN`) at 0.10

  With setup margins of 6.5 and 1.0 and hold margins of 0.05, v1.4 closed at +1.63 ns (54.45 MHz) and +0.004 ns hold. With these it closes at +5.46 ns (68.77 MHz) and +0.082 ns.
- **Keep these workarounds in `src/config.json`:**
  - `YOSYS_LOG_LEVEL: "WARNING"` stops CI stdout from stalling.
  - `GPL_CELL_PADDING: 2` helps placement.
  - `GRT_OVERFLOW_ITERS: 100` avoids `DRT-0218`.
  - `"EXTRA_EXCLUDED_CELLS": ["sg13cmos5l_IOPad*"]` stops Yosys/ABC from mapping internal nets onto an I/O pad cell, which crashes global placement with `[RSZ-2001] failed bnet construction`.
  - Keep `PL_RESIZER_ALLOW_SETUP_VIOS: false` for signoff builds.

## 4. Architecture and testbench traps

**Host SPI is slow compared with fast protocols.** Each host SPI byte takes 80 system clocks in cocotb and ChiselSim (`halfPeriod = 5`). 10BASE-T TX consumes a byte every 40 clocks and JTAG every 65. If a test starts the engine and then pushes bytes, the engine sends byte 0, finds the FIFO empty and ends the frame early. Instead:

1. Push TX bytes while the engine is halted (E0 holds up to 8 bytes, E1–E3 hold 4).
2. Start any cocotb receiver or TAP model.
3. Write `RunMerge`.

Whole Ethernet frames (`eth_10baset_frame_tx`) don't fit in the FIFO, so they do stream. Use `push_frame` from `test/test_ethernet.py`, which sends one byte every 40 clocks; cocotbext-spi can't go that fast.

**Host SPI speed.** The two-flop sync plus edge detect puts MISO 3 clocks after each SCLK falling edge. Full duplex is reliable at `clk/8` to `clk/10`, never `clk/4`.

**48-rule mode** needs `merge_01`, `merge_23` and `merge_all` all set: write `0x71` to run E0, not `0x41`. `MatchWireHost.set_run_merge(merge_all=True)` does this for you.

**Merge write-lock.** A `RunMerge` write that changes merges under a running engine is rejected as a whole, and so is setting a merge bit while the absorbed engine is still running. Halt first, change merges, then start.

**`tx_ready`** means the TX FIFO has at least one free slot, not that it's empty. Don't push a multi-byte burst on a single `tx_ready` poll.

**Output pins:**
- The output crossbar mux is combinational. Changing a pin's source can glitch, and in zero-delay gate-level simulation it shows up as a zero-width pulse that cocotbext receivers decode as a start bit. Attach receiver models (`UartSink` and friends) only after the pin is routed and idling.
- `uo_out` pins drive 0 when unrouted or when their engine is halted, including after a watchdog trip.

**Latencies to quote:**
- 1 cycle (20 ns at 50 MHz): rule match to registered update.
- 3 cycles (60 ns): pin to pin within one engine (two sync flops plus one engine cycle).
- 5 cycles (100 ns): pin to pin through the event bus to another engine.
- Add about 10 ns of pad delay outside the chip.

**Open-drain buses** (I²C, 1-Wire, CAN): wait at least 4 cycles (`T0`/`T1` ≥ 3) between releasing a line and reading it back, because of the two-flop synchronizer.

**Timestamps.** Since v1.2, reading `TimestampLo` (`0x08`) latches the high byte for `TimestampHi` (`0x09`), so two reads are enough. If you ever fall back to `tapeout-v1.0-baseline` silicon, restore the hi → lo → hi retry loop in `read_timestamp()`.

**Before pushing** (to avoid wasting a CI cycle):
1. Run `host/test_sdk.py` locally with a small `pytest.raises` stub.
2. Check that `host/verified_bitstreams.json` matches `EmitBitstreams.renderJson()` formatting, with LF endings. That includes each program's `setup` block, which comes from `ProtocolSetup.scala`; a new catalog program needs an entry there too.
3. For new protocols, do a quick Python cube check and a cycle-accurate rule simulation that models both the two-flop sync delay and the 80-clocks-per-byte SPI transfers.

**Formal:**
- Expose formal-only internal wires through wrapper subclasses emitted by `EmitFormal` (for example `EngineDatapathProbe`), so the production RTL stays untouched.
- Proofs in `formal/silicon/` read the frozen `src/MatchWireTop.v` directly and use the Yosys `expose` and `cutpoint` passes instead of probe modules (`fifo`, `host_spi`, `crossbar`, `crc`, `control` on `yices`, `tcam`, `engine_core`, `wiring` on `yices`, plus `tcam_equiv.ys`). They need no sbt. After changing one, run `python3 run_mutants.py` there (CI's `mutants` job also does) to check that the proofs still catch all 83 planted bugs (81 from reset, 2 `DEEP_ONLY`). A catch is a failing trace from reset in a bounded check, not just an induction step that stops closing; the two deep exceptions are listed in `DEEP_ONLY` with the reason.
- Don't unroll 48-rule SPI loading in SMT. Use the two-step Yosys flow in `formal/equiv_proofs.ys` (`equiv_struct`, `equiv_simple`, `equiv_induct`). It proves `TcamBank` (862/862 cells, all 2^828 12-rule tables) and `BankGangingCluster` (3,684/3,684 cells, banks as cut points).
- When writing about it, say clearly which results are unbounded `prove`, which are bounded `bmc` (and to what depth), and what the compositional assumptions are.

**Fuzzing:**
- `test/test_fuzz.py` runs in CI at `FUZZ_SCALE=1`, which adds about a minute. Keep it that way; long campaigns go through `test/run_fuzz_campaign.py` on a bigger machine (see `docs/LONG_RUNS.md`, which also has the latest results).
- When a fuzzer fails, decide whether the model or the program is wrong before changing either. Fix programs in `Protocols.scala`, the bundle and, for `i2c_master_bidir_1x48`, the Python copy in `host/matchwire_sdk.py`.

**Clock:** `CLK_MHZ=60` runs the cocotb suite with a 60 MHz clock; the default is 50. CI's Icarus job runs both. In new tests, take real-time timer values and limits from `CLK_MHZ`, `CLK_HZ` and `ns()` in `test/test.py` so that they pass at both.

**Third-party decoding and the blind challenge:**
- `test/check_sigrok.py` runs after the cocotb suite in the Icarus job. A capture's `.json` lists the exact annotations sigrok must print; an `ignore` list drops labels that only some decoder versions print (I²C's R/W bit). CI uses Ubuntu's `sigrok-cli` (libsigrokdecode 0.5.3), whose decoders for the drawn protocols match the pinned pool commit except for cosmetic annotation names.
- `challenge/` is closed: `pool.json`, `draw.py` and `draw.json` must not change after the draw. Programs for the drawn protocols live in `challenge/programs.py`; every builder strict-verifies as it compiles, and `host/test_compiler.py` builds them all at 50 MHz.

**Gate-level sim and the study guide:**
- Keep `T0`/`T1` small in `test/test.py`, so the 44k-cell Icarus gate-level run finishes in reasonable time.
- In `personal_guide/matchwire_guide.tex`, don't use Markdown `**bold**`. Run `pdflatex -interaction=nonstopmode` two or three times, until "Label(s) may have changed" and all `!` errors are gone.
