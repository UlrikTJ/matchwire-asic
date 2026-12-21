# Blind protocol challenge

The competition asks whether frozen silicon can run protocols it wasn't designed for. To test
that without picking easy cases ourselves, we let a public random beacon choose six protocols
from a fixed pool, after the silicon was frozen, and report what happens with each one.

## Rules (committed before the draw)

1. **The pool** is every decoder in [libsigrokdecode](https://github.com/sigrokproject/libsigrokdecode)
   (commit `71f4514`) that reads raw logic signals, minus the ones tagged `Util` (measurement
   tools like `counter` and `timing`, not protocols) and minus the 12 protocols MatchWire already
   ships. That leaves 49. [make_pool.py](make_pool.py) builds [pool.json](pool.json) mechanically;
   nothing was removed by hand. Protocols that clearly need more pins or speed than the chip has
   (Z80, LPC, seven-segment displays) stay in the pool on purpose.
2. **The draw** uses drand quicknet round **34996612**, published at 2026-12-20 19:00:00 UTC. This
   commit was pushed before that time. [draw.py](draw.py) checks the round data and picks six
   protocols with a fixed procedure, so anyone can rerun it.
3. **What counts.** For each drawn protocol we try to build a MatchWire program, in whichever
   direction an emulator would naturally use (transmit, receive, or both), using only rule
   programs, the frozen silicon (`3071644`) and the existing host tools. A protocol counts as
   done when the program passes the strict rule verifier and a simulation test against an
   independent model of the other end, and, where sigrok has a decoder for that direction,
   sigrok's own decoder reads our output correctly.
4. **Honesty.** Every drawn protocol is reported, including partial fits (a subset of the
   protocol, or several engines) and ones that don't fit, with the reason: too many rules,
   pins, speed, or something the silicon can't do.

## Result

drand round 34996612 ([draw.json](draw.json); `randomness` = sha256(`signature`), checked by
`draw.py`) picked **ir_rc6, t55xx, maple_bus, am230x, morse, mcs48**. Five of the six fit with
rule programs alone; MCS-48 doesn't. The programs are in [programs.py](programs.py), the tests in
[test/test_challenge.py](../test/test_challenge.py), and CI runs sigrok's decoders over the
captures with the rest (`test/check_sigrok.py`).

| Drawn | Result | What the chip does | Engines and rules | At 50 MHz |
| :--- | :--- | :--- | :--- | :--- |
| `ir_rc6` | Done | Sends RC-6 frames (mode 0 and mode 6): leader, start bit, mode, double-width toggle bit, Manchester data, 6t of silence | E0 with banks 0+1, 14 rules | T0 = 22221, T1 = 44443 (t = 444.4 µs) |
| `t55xx` | Done | Reader side: a 125 kHz carrier with write gaps carrying T5577 commands (with or without password) | E0, 12 rules | T0 = 199, T1 = 9599 |
| `maple_bus` | Done, transmit | Sends Maple Bus frames on SDCKA/SDCKB: start pattern, bits on alternating clock lines, end pattern | E0, 12 rules | T0 = 11 (480 ns per bit, about 2 Mbit/s) |
| `am230x` | Done, both ends | As the sensor: answers a host start with a reading. As the host: sends the start pulse and reads the 40 bits into the RX FIFO | Sensor: E0 with banks 0+1, 22 rules. Host: E0, 12 rules | Sensor: T0 = 1299, T1 = 3499. Host: T0 = 2249, T1 = 49999 |
| `morse` | Done | Keys Morse from one byte per character: dits, dahs and the 1, 3 and 7 unit gaps are timed on chip | E0, 12 rules, plus a 3-rule prescaler on E1 | 20 WPM: E1 T0 = 12499, AUX = 14, N = 15 (60 ms unit) |
| `mcs48` | Doesn't fit | — | — | — |

What each test checks, besides the strict verifier (every program passes it as it's built):

- **ir_rc6**: three frames against an RC-6 model in the test (half-bit timing exact to the
  cycle, leader, Manchester, trailer), then sigrok's `ir_rc6` reads the address and data back.
- **t55xx**: two write commands (one with a password) against a downlink model that checks the
  carrier period, the gap lengths (24 field clocks) and that every bit's carrier time sits inside
  the T5577's 16–31 or 48–63 field-clock window. sigrok's `t55xx` reads opcode, password, lock
  bit, data and block address back.
- **maple_bus**: three frames (0, 1 and 2 data words) against a model of the bus rules, including
  the checksum and size field; sigrok's `maple_bus` reads every field and reports no frame,
  size or checksum errors.
- **am230x**: the chip as sensor answers a host model (and ignores a 300 µs glitch); the chip as
  host reads a sensor model and raises the IRQ, and gives up cleanly with no sensor. Every pulse
  is checked against the AM2302 datasheet windows, and sigrok's `am230x` decodes humidity,
  temperature and checksum from both captures.
- **morse**: "SOS MATCHWIRE 73" against a model that checks every key-down and key-up is exactly
  1, 3 or 7 units; sigrok's `morse` reads the letters and words back.

The simulations use slower timer values where the real ones would make CI slow: RC-6 runs at a
1 MHz clock, AM2302 at 5 MHz (the captures are written with matching timing, so sigrok sees real
microseconds), and T55xx and Morse run faster with sigrok's `coilfreq` and `timeunit` options set
to match. The programs don't change, only T0/T1. The 50 MHz values in the table all fit the
16-bit timers; `host/test_compiler.py` builds every program at 50 MHz to check that.

### Limits we hit

- **mcs48 doesn't fit.** The MCS-48 external program memory bus moves a byte on eight data lines
  at once, next to ALE, /PSEN and A8–A11. An engine has three outputs, and only one of them can
  carry data (outA and outB can show the shift register's bit or its inverse, outC only
  constants), so all four engines together can present four independent bits at a time, and each
  engine reads two input pins. Neither end of the bus (the CPU or the ROM) can be emulated.
- **Checksums are computed by the host** for Maple Bus (XOR of all bytes) and the AM2302 (8-bit
  sum). The CRC unit only does CRCs, and there's no adder.
- **Host bandwidth.** Morse and T55xx are slow enough that the host tops up the FIFO while they
  run. A Maple Bus byte takes 3.84 µs at 2 Mbit/s, so frames longer than the 8-byte FIFO need the
  host to push in one burst or keep pace (the test's 13-byte frame goes out as one burst).
- **Time ranges.** The 16-bit timer tops out at 1.31 ms at 50 MHz. RC-6 builds its 2.67 ms leader
  from three timer periods, and Morse uses a second engine as a prescaler (event bus), which
  reaches 335 ms per unit.
- **Not built:** RC-6's 36 kHz carrier (the program sends the envelope that an IR LED driver with
  its own carrier, or a second engine, would modulate), the T55xx tag-to-reader uplink, and Maple
  Bus receive (the data bit alternates between the two wires, but an engine only shifts in its
  inA, so it would take two engines each catching every other bit).

### Limits found in the December 2026 review

The deep review (see the ROADMAP) went through these programs too. One bug is fixed; the rest are
limits to know about.

- **Morse letter gap (fixed).** A character pushed after the keyer went idle used to start with a
  1-tick gap, so if it arrived just as the previous one finished the two letters ran together. The
  first element now always waits a full 3-tick letter gap.
- **AM2302 host: sensor response time (fixed in round 2).** The host used to check the line once,
  45 µs after letting go, and reported a sensor that answered later as missing. It now waits up to
  T1 (1 ms) for the sensor to pull the line low, so the datasheet's full 20–200 µs is covered; the
  test reads a sensor that answers after 190 µs.
- **AM2302 host: 5 bytes, 4-deep RX FIFO.** A reading is 5 bytes and E0's RX FIFO holds 4, so the
  host has to pop at least one byte during the 4 ms reading, or the checksum byte is lost (the
  sticky overflow flag shows it).
- **AM2302 sensor: sends whatever is queued.** It sends every byte in its TX FIFO, not exactly 5:
  queue exactly one reading before each host start.
- **Maple Bus: lines driven high while idle.** The transmitter drives both lines high between
  frames rather than releasing them (releasing caused a glitch on SDCKB at the start pattern), so
  the host should halt the engine before a peripheral answers.

### Tricks that made them fit

- **Bit strings of any length.** Bytes carry up to 7 bits plus a 1 as an end marker. With the
  shift register running LSB first and `sr_eq` mode comparing it to a constant, one key bit says
  "this is the last bit of the byte". RC-6, T55xx and Morse all use it (Morse letters are 1–6
  elements, T55xx commands 38 or 70 bits).
- **Two lengths from one counter.** T55xx needs carrier bursts of about 27 and 54 field clocks
  from one AUX value: a 0 counts AUX up to the wrap (16 − AUX more segments), a 1 counts it down
  (AUX more).
- **Composing times from T0 and T1.** The AM2302 sensor builds its 78, 52, 26 and 70 µs pulses
  from just two timer values.
