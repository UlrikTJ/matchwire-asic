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

## Status

Filled in after the draw.
