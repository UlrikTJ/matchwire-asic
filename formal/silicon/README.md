# Proofs on the taped-out Verilog

The proofs one level up (`formal/*.sby`) run on modules that `sbt "runMain matchwire.EmitFormal"`
generates from the Chisel source, some through formal-only probe wrappers. The proofs in this
folder read `src/MatchWireTop.v` directly, the file that went to the fab at `3071644`, so they say
something about the chip itself rather than a regenerated copy. They need no Scala toolchain, only
Yosys, SymbiYosys, yices and z3.

To look inside a module, the scripts use the Yosys `expose` pass, which turns named internal
registers into extra output ports without changing any logic. To check the top level without
the engines, `control.sby` uses `cutpoint`, which replaces a submodule with outputs that can take
any value on any cycle. Any assertion that holds with a submodule cut out also holds with the
real one in place.

Each harness contains its own spec model, written from the documented behaviour, and compares
every output port against it on every cycle. Internal registers otherwise appear only in
strengthening invariants that k-induction needs, marked as proof aids in the sources. The one
exception is `crc.sby`: the CRC never reaches a port directly (only through the shift
register), so it checks the internal CRC register and the bit fed into it.

## What is proved

All proofs are unbounded (k-induction, or Yosys equivalence checking for the TCAM lookup).

| Script | Module(s) | What it shows |
| :--- | :--- | :--- |
| `fifo.sby` | `SyncFifo` (8 deep, E0 TX), `SyncFifo_1` (4 deep, all others) | The FIFO behaves exactly like an ideal queue: data order, pop data (0 when empty), valid, ready, push-when-full-with-pop, flush, and sticky overflow/underflow with clear priority. |
| `host_spi.sby` | `HostSpiSlave` | The SPI command decoder matches a transaction-level model of all six commands: two-flop synchronizers, MISO low while deselected and bit-exact during a response byte, one `COMMIT_RULE` strobe per frame with the right index, `WRITE_CFG` auto-increment, `READ_STATUS`/`POP_RX` strobes and continuation, `PUSH_TX`, and a 69-bit staging register that only `WRITE_STAGING` data bytes change. Strobes are single-cycle and mutually exclusive. |
| `crossbar.sby` | `PinCrossbarSafety` | Every output pin (8 `uio`, 6 `uo_out`) and every engine input (A and B, 4 engines) follows its select table for all select values. With `od_mask[p]` set, `uio[p]` never drives high. `uo_out` outputs 0 when its source is undriven. Inputs pass through exactly two flops. |
| `crc.sby` | `EngineDatapath` (E0), `EngineDatapath_1` (E1–E3) | The CRC register matches a bit-serial CRC spec for every polynomial, both bit orders and the E0 CRC-32 mode. It only changes when the engine executes a rule, and readback honours xorout. **SWD parity theorem:** with polynomial `0x0001`, reflect on and init 0 (the SWD program's settings), the CRC register is exactly the parity of every bit stepped since the last CRC reset. The bit each step feeds in is pinned too: the input pin for StepInA, and for StepSrBit the shift register's outgoing bit after that cycle's shift (an outside review found this path unchecked: an inverted bit still proved). Since the CRC only reaches a port through the shift register, this harness checks the internal CRC register directly. |
| `control.sby` | `MatchWireTop` (SPI decoder, crossbar and engines cut out) | While an engine keeps running, the set of banks it owns never changes. A `RunMerge` write is applied exactly as written or rejected with no change and the lock flag raised. It is never rejected when no engine is running, when the topology stays the same, or when everything halts while banks split. It is always rejected when it would absorb a running engine (`merge_01` while E1 runs, `merge_23` while E3 runs, `merge_all` while E2 or E3 runs), even if the same write halts that engine. A rule write is rejected exactly when its bank's engine is running or the slot is above 11. The write-lock flag, per-engine IRQ bits (write 1 to clear, a new IRQ wins) and the host IRQ pin follow their spec. The event counter stops at 0xFFFF instead of wrapping, and reading `TimestampLo` or `EvCntLo` latches the high byte of that same cycle's value. Also proves the `FlushFifo` strobe (`0x08`) and `OffEvPinSel` (`0x4B/5B/6B/7B`) reset, writes and event/pin routing muxes (`smtbmc yices`). |
| `tcam.sby` | `TcamBank` | A rule write is rejected exactly when the bank is locked or the slot is above 11. A rejected write changes nothing, and an accepted one changes only the addressed rule. |
| `tcam_equiv.ys` | `TcamBank` | For every rule table and every key, hit and action equal a linear priority scan (lowest-numbered matching rule wins). |
| `engine_core.sby` | `EngineDatapath` (E0), `EngineDatapath_1` (E1–E3) | Cuts out `txFifo`/`rxFifo` (proved in `fifo.sby`) and exposes `crc` (proved in `crc.sby`) to prove unboundedly: halt/watchdog safe-idle, pre-registered zero flags (`timerZeroReg`/`cntZeroReg`/`auxZeroReg`), exact `io_liveKey[19:0]` across all match modes (`srEq`, `srEq7Bit`, `nrziRx`, `phaseKey`), and exact next-cycle `state`, `timer`, `bitcnt`, `aux`, `sr`/`srNext` forwarding, `outA/B/C`, `ev0/ev1/irq`, `lastSampledBit`, `tsHiLatch`, `wdogCnt`, and `wdogFaultReg`. |

`control.sby` assumes the SPI decoder never issues a config write and a rule write on the same
cycle. `host_spi.sby` proves that.

## Checking the proofs can fail

`run_mutants.py` makes 59 small changes to copies of `src/MatchWireTop.v`, one at a time: a wrong
constant, a dropped guard, an off-by-one select. Each change targets one harness, and that harness
has to catch it.

"Caught" means a trace from reset in which one of the harness's assertions fails, found by
running the same harness as a bounded check (sby `bmc` mode) a few cycles deep, or up to 280
cycles for the SPI bugs that need long frames. A k-induction proof that merely stops closing
doesn't count, because a mutant can break a strengthening invariant without the bug being
reachable. For three mutants the bounded check gets search hints: extra assumptions that only
narrow where it looks (fixed crossbar selects; one SPI frame clocked as fast as the synchronizers
allow), so what it finds is still a real trace.

Results (the `mutants` job in the formal workflow runs this on every push):

- **57 of 59** give a failing trace from reset.
- **2 are too deep for a bounded check**, and for them the evidence is that the unbounded proof
  fails: the event counter wrapping at 0xFFFF needs 65,535 counted events, and the timestamp
  latch firing on the wrong read only shows once the timestamp's high byte is non-zero, 256
  cycles after reset.

An earlier version of the script counted any proof that didn't pass as caught. Under the stricter
rule, 43 of the original 44 had only been breaking the induction step: the proofs' own base case
is one or two cycles deep, too shallow to reach most bugs. With deeper bounded checks and the
hints above, all of them now give real traces except the two deep ones.

During development, three other changes went uncaught. In each case the code they touched was
redundant: two `!= 13` guards in the crossbar that the case table already covers, and one
`RunMerge` lock term that another term already implies. Those changes don't alter behaviour, so
they aren't in the list. An outside review later found a real gap: nothing asserted that a merge
absorbing a running engine (`merge_01` while E1 runs, `merge_23` while E3 runs, `merge_all` while
E2 or E3 runs) is refused, and removing those lock terms went unnoticed. `control_formal.sv` now
asserts it (theorem 3b), and the three mutants that remove the terms are in the list.

## Running

```sh
cd formal/silicon
sby -f fifo.sby
sby -f host_spi.sby prove cover   # cover_deep (3-byte frames): 7/7 traces passed through step 51 in 17m36s
sby -f crossbar.sby
sby -f crc.sby
sby -f control.sby
sby -f tcam.sby
sby -f engine_core.sby
yosys -q -s tcam_equiv.ys
python3 run_mutants.py -j 8       # about 1-2 minutes with yices (CI); much slower with only z3
```

`crossbar_formal.sv`, `crc_formal.sv`, `tcam_formal.sv` and `engine_core_formal.sv` are generated by the `gen_*.py`
scripts next to them, because their port lists are long. Edit the generator, not the `.sv`.
CI runs all of the above except `cover_deep` in the `formal` workflow, the mutants in a separate job.
