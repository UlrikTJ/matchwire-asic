# Long runs on a bigger machine

CI runs every test once per push, with small fuzz counts so it stays fast. This page covers the
jobs that need more time or more cores. They were last run on a 12-thread Ubuntu server:

| Job | Size | Result | Date |
| :--- | :--- | :--- | :--- |
| Fuzz campaigns, Verilator | 200 seeds × scale 3 × 16 fuzzers, and 300 seeds × scale 10 × 5 hard fuzzers | 4,700 runs, 0 failures | December 21, 2026 |
| Fuzz campaign, Icarus 13.0 | 30 seeds × scale 2 × 16 fuzzers | 480 runs, 0 failures | December 21, 2026 |
| Scala differential fuzzing | 50 seeds × scale 10 (50,000,000 cycles) | 0 failures | December 21, 2026 |
| `host_spi.sby cover_deep` | Three-byte SPI frames, to step 51 | 7 / 7 traces, 17.5 minutes | December 21, 2026 |
| Gate-level simulation, earlier v1.4 build | All 61 cocotb tests of that day, in 13 parallel shards | 61 / 61, and 15 / 15 sigrok decodes, 1 h 33 min | December 22, 2026 |
| Gate-level simulation, final v1.4 build | The same 61 tests, seven at a time | 61 / 61, and 15 / 15 sigrok decodes, 1 h 23 min | December 23, 2026 |
| Gate-level simulation, Ethernet frames | The 5 tests added since, on both builds | 5 / 5 on each | December 23, 2026 |
| Fuzz campaign, Ethernet frames, Icarus 13.0 | 8 seeds × scale 6 of `fuzz_eth_frame_tx` | 384 random frames, 0 failures | December 23, 2026 |
| Whole suite with a 60 MHz clock (`CLK_MHZ=60`) | All 66 cocotb tests on the Verilog, on Verilator and on Icarus | 66 / 66 on each, and 15 / 15 sigrok decodes | December 23, 2026 |
| Fuzz campaign at 60 MHz, Verilator | 20 seeds × scale 1 × 17 fuzzers | 340 runs, 0 failures | December 23, 2026 |

The silicon is frozen, so nothing found here can change `src/`, `src/config.json` or the hardware in
`chisel/src/main`. Fixes go into rule programs, tests, tools and docs. Campaign output stays out of
git (`test/fuzz_campaign/` is ignored).

## Setup

```sh
sudo apt-get install -y git make jq curl python3-venv iverilog verilator openjdk-21-jdk-headless
git clone https://github.com/UlrikTJ/matchwire-asic.git && cd matchwire-asic
python3 -m venv ~/mw-venv && . ~/mw-venv/bin/activate
pip install -r test/requirements.txt

# sbt, for the Scala tests (through coursier)
curl -fL https://github.com/coursier/coursier/releases/latest/download/cs-x86_64-pc-linux.gz | gzip -d > ~/cs
chmod +x ~/cs && ~/cs setup --yes --apps sbt

# Yosys, SymbiYosys and solvers, for formal: the OSS CAD Suite release tarball from
# https://github.com/YosysHQ/oss-cad-suite-build/releases, unpacked and put on PATH
```

Check the toolchain with the normal suite first: `cd test && make` (about 3 minutes).

## 1. Fuzz campaigns

`test/test_fuzz.py` holds 17 randomized fuzzers. `FUZZ_SEED` picks the random stream and
`FUZZ_SCALE` multiplies the number of cases. `test/run_fuzz_campaign.py` runs many seeds in
parallel, one worker per core, each in its own directory:

```sh
cd test
python3 run_fuzz_campaign.py --seeds 1-200 --scale 3        # first pass
python3 run_fuzz_campaign.py --seeds 201-2200 --scale 3     # overnight
python3 run_fuzz_campaign.py --seeds 1-500 --scale 10 --tests 'fuzz_(swd_master|i2c_master|control_plane)'
```

At scale 1 one seed of all 17 fuzzers takes about a minute of CPU with Icarus, so scale 3 is
about 3 minutes per seed per core. `--sim verilator` also works.

Each failing (seed, test) pair is printed with the exact command that reproduces it, and its log
is kept in `test/fuzz_campaign/workerN/log_<seed>.txt`. `summary.json` lists every run.

When something fails, work out which side is wrong before changing anything:

- **The fuzzer's model is wrong** (it assumed something the docs don't promise): fix the model.
- **The program is wrong**: fix the rules in `chisel/src/main/scala/matchwire/Protocols.scala`,
  then `host/verified_bitstreams.json` (regenerate with `sbt "runMain matchwire.EmitBitstreams"`),
  and the Python copy in `host/matchwire_sdk.py` if the program has one (`i2c_master_bidir_1x48`
  does). Add the failing case as a fixed regression test.
- **The silicon is wrong**: it can't be fixed. Find a rule-level workaround if there is one and
  document it under Known limitations in the README.

## 2. Long differential fuzzing in Scala

`MatchWireUnitSpec` compares the engine against `GoldenModel` cycle by cycle on random rule
programs (60,000 + 40,000 cycles in CI). Two environment variables scale it:

```sh
cd chisel
for s in $(seq 1 50); do
  MW_FUZZ_SCALE=10 MW_FUZZ_SEED=$s sbt --batch "testOnly matchwire.MatchWireUnitSpec -- -z GoldenModel" || echo "seed $s FAILED"
done
```

## 3. Formal jobs that are too slow for CI

```sh
cd formal/silicon
sby -f host_spi.sby cover_deep     # three-byte SPI frames, about 17.5 minutes
python3 run_mutants.py -j 8        # 83 planted bugs (CI runs this too); slow with only z3
python3 random_mutants.py -n 100   # 800 random bugs, about an hour on two cores
```

## 4. Gate-level simulation against the frozen netlist

The netlist is the routed one from GDS run 51288619504.

1. Download the netlist artifact (needs `gh auth login` with access to the repo):
   ```sh
   gh run download 51288619504 -n tt_submission -D /tmp/tt
   cp /tmp/tt/tt_submission/tt_um_matchwire.v test/gate_level_netlist.v
   ```
2. Install the IHP PDK version that the GDS run used, with `pip install ciel` and
   `ciel enable --pdk-family ihp-sg13cmos5l <version>`. The Tiny Tapeout action reads the
   version from `tt_submission/pdk.json`; if that file isn't in the artifact, the version is in the `gds` job
   log of run 51288619504.
3. Run the suite at gate level (`test/gate_level_netlist.v` is gitignored):
   ```sh
   cd test && PDK_ROOT=$HOME/.ciel GATES=yes make -B
   ```
   The fuzzers run a quarter of their cases at gate level. Even so, expect hours on one core. To
   split the suite across several, run parts of it with `COCOTB_TEST_FILTER`, each in its own copy of
   `test/`.
