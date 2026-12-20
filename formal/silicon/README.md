# Proofs on the taped-out Verilog

The proofs one level up (`formal/*.sby`) run on modules that `sbt "runMain matchwire.EmitFormal"`
generates from the Chisel source, some through formal-only probe wrappers. The proofs in this
folder read `src/MatchWireTop.v` directly, the file that went to the fab at `3071644`, so they say
something about the chip itself rather than a regenerated copy. They need no Scala toolchain, only
Yosys, SymbiYosys and z3.

To look inside a module, the scripts use the Yosys `expose` pass, which turns named internal
registers into extra output ports without changing any logic. To check the top level without
the engines, `control.sby` uses `cutpoint`, which replaces a submodule with outputs that can take
any value on any cycle. Any assertion that holds with a submodule cut out also holds with the
real one in place.

Each harness contains its own spec model, written from the documented behaviour, and compares
every output port against it on every cycle. Internal registers appear only in strengthening
invariants that k-induction needs; they are marked as proof aids in the sources.

## What is proved

All proofs are unbounded (k-induction, or Yosys equivalence checking for the TCAM lookup).

| Script | Module(s) | What it shows |
| :--- | :--- | :--- |
| `fifo.sby` | `SyncFifo` (8 deep, E0 TX), `SyncFifo_1` (4 deep, all others) | The FIFO behaves exactly like an ideal queue: data order, pop data (0 when empty), valid, ready, push-when-full-with-pop, flush, and sticky overflow/underflow with clear priority. |
| `host_spi.sby` | `HostSpiSlave` | The SPI command decoder matches a transaction-level model of all six commands: two-flop synchronizers, MISO low while deselected and bit-exact during a response byte, one `COMMIT_RULE` strobe per frame with the right index, `WRITE_CFG` auto-increment, `READ_STATUS`/`POP_RX` strobes and continuation, `PUSH_TX`, and a 69-bit staging register that only `WRITE_STAGING` data bytes change. Strobes are single-cycle and mutually exclusive. |
| `crossbar.sby` | `PinCrossbarSafety` | Every output pin (8 `uio`, 6 `uo_out`) and every engine input (A and B, 4 engines) follows its select table for all select values. With `od_mask[p]` set, `uio[p]` never drives high. `uo_out` outputs 0 when its source is undriven. Inputs pass through exactly two flops. |
| `crc.sby` | `EngineDatapath` (E0), `EngineDatapath_1` (E1–E3) | The CRC register matches a bit-serial CRC spec for every polynomial, both bit orders and the E0 CRC-32 mode. It only changes when the engine executes a rule, and readback honours xorout. **SWD parity theorem:** with polynomial `0x0001`, reflect on and init 0 (the SWD program's settings), the CRC register is exactly the parity of every bit stepped since the last CRC reset. |
| `control.sby` | `MatchWireTop` (SPI decoder, crossbar and engines cut out) | While an engine keeps running, the set of banks it owns never changes. A `RunMerge` write is applied exactly as written or rejected with no change and the lock flag raised. It is never rejected when no engine is running, when the topology stays the same, or when everything halts while banks split. It is always rejected when it would absorb a running engine (`merge_01` while E1 runs, `merge_23` while E3 runs, `merge_all` while E2 or E3 runs), even if the same write halts that engine. A rule write is rejected exactly when its bank's engine is running or the slot is above 11. The write-lock flag, per-engine IRQ bits (write 1 to clear, a new IRQ wins) and the host IRQ pin follow their spec. The event counter stops at 0xFFFF instead of wrapping, and reading `TimestampLo` or `EvCntLo` latches the high byte of that same cycle's value. |
| `tcam.sby` | `TcamBank` | A rule write is rejected exactly when the bank is locked or the slot is above 11. A rejected write changes nothing, and an accepted one changes only the addressed rule. |
| `tcam_equiv.ys` | `TcamBank` | For every rule table and every key, hit and action equal a linear priority scan (lowest-numbered matching rule wins). |

`control.sby` assumes the SPI decoder never issues a config write and a rule write on the same
cycle. `host_spi.sby` proves that.

## Checking the proofs can fail

`run_mutants.py` makes 47 small changes to copies of `src/MatchWireTop.v`, one at a time: a wrong
constant, a dropped guard, an off-by-one select. Each change targets one proof, and that proof must
fail with a real counterexample; a solver error or a mutant that doesn't parse is reported as an
error, not as caught. All 47 are caught.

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
sby -f host_spi.sby prove cover   # cover_deep (3-byte frames) takes about 11 minutes, run by hand
sby -f crossbar.sby
sby -f crc.sby
sby -f control.sby
sby -f tcam.sby
yosys -q -s tcam_equiv.ys
python3 run_mutants.py            # optional, a few minutes
```

`crossbar_formal.sv`, `crc_formal.sv` and `tcam_formal.sv` are generated by the `gen_*.py`
scripts next to them, because their port lists are long. Edit the generator, not the `.sv`.
CI runs all of the above except `cover_deep` and the mutants, in the `formal` workflow.
