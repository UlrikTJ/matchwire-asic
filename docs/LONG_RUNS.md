# Long runs on a bigger machine

CI runs every test once per push, with small fuzz counts so it stays fast. This page covers the
jobs that need more time or more cores: long fuzz campaigns, long differential fuzzing in Scala,
the slow formal covers, the mutation check, and gate-level simulation against the frozen netlist.
It's written for a Linux box with 6 or more cores (Ubuntu 24.04 or newer), run by a person or
by an agent.

## Ground rules

- The silicon is frozen. Don't change `src/`, `src/config.json` or the hardware under
  `chisel/src/main`. Rule programs, tests, tools and docs can change.
- Don't push `gds-*` or `tapeout-*` tags and don't dispatch `gds.yaml`.
- Commit as the repo owner (`git config user.name "UlrikTJ"`,
  `git config user.email "71982954+UlrikTJ@users.noreply.github.com"`). Push to a branch, let
  `test`, `formal` and `docs` go green, then fast-forward `main`.
- Campaign output stays out of git (`test/fuzz_campaign/` is ignored). Report results as a short
  summary instead.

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

## 1. Fuzz campaigns (most useful first)

`test/test_fuzz.py` holds 16 randomized fuzzers. `FUZZ_SEED` picks the random stream and
`FUZZ_SCALE` multiplies the number of cases. `test/run_fuzz_campaign.py` runs many seeds in
parallel, one worker per core, each in its own directory:

```sh
cd test
python3 run_fuzz_campaign.py --seeds 1-200 --scale 3        # first pass
python3 run_fuzz_campaign.py --seeds 201-2200 --scale 3     # overnight
python3 run_fuzz_campaign.py --seeds 1-500 --scale 10 --tests 'fuzz_(swd_master|i2c_master|control_plane)'
```

At scale 1 one seed of all 16 fuzzers takes about a minute of CPU with Icarus, so scale 3 is
about 3 minutes per seed per core. `--sim verilator` also works.

Each failing (seed, test) pair is printed with the exact command that reproduces it, and its log
is kept in `test/fuzz_campaign/workerN/log_<seed>.txt`. `summary.json` lists every run.

When something fails, work out which side is wrong before changing anything:
- **The fuzzer's model is wrong** (it assumed something the docs don't promise): fix the model
  and say so in the commit message.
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

All 61 post-freeze cocotb tests passed at gate level (`GATES=yes`, Tiny Tapeout Icarus 13.0) on December 22, 2026 against the routed netlist from GDS run 49941230664 (13 parallel shards, `1h32m33s`, 0 failures, 15/15 gate-level `sigrok-cli` decodes; supersedes the earlier December 21 59/59 run on `34cc8aa`). To reproduce:

1. Download the netlist artifact (needs `gh auth login` with access to the repo):
   ```sh
   gh run download 49941230664 -n tt_submission -D /tmp/tt
   cp /tmp/tt/tt_submission/tt_um_matchwire.v test/gate_level_netlist.v
   ```
2. Install the IHP PDK version that the GDS run used, with `pip install ciel` and
   `ciel enable --pdk-family ihp-sg13cmos5l <version>`. The Tiny Tapeout action reads the
   version from `tt_submission/pdk.json`; if that file isn't in the artifact, the version is in the `gds` job
   log of run 49941230664.
3. Run the suite at gate level (`test/gate_level_netlist.v` is gitignored):
   ```sh
   cd test && PDK_ROOT=$HOME/.ciel GATES=yes make -B
   ```
   The fuzzers run a quarter of their cases at gate level. Expect this to take an hour or more
   with Icarus.

The December 21, 2026 gate-level pass is recorded in the README's verification section.
