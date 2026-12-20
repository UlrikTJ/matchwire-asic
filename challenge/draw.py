#!/usr/bin/env python3
"""Draw the blind-challenge protocols from a public drand round.

Usage: python3 draw.py <round> <signature-hex> <randomness-hex>

drand "quicknet" (League of Entropy, chain 52db9ba7..., 3 s period, unchained BLS) publishes
round r at genesis + 3*(r-1). For this chain, randomness = sha256(signature); the script checks
that, checks the round is the one committed in TARGET_ROUND below, and then picks DRAW_COUNT
protocols from pool.json with a procedure anyone can rerun:

    remaining = pool ids in file order
    for i in 0..DRAW_COUNT-1:
        h = sha256(randomness_bytes || i as one byte)
        pick remaining[int(h) mod len(remaining)], remove it

Fetch the round from https://api.drand.sh/<chain>/public/<round>. The BLS signature can be checked
against the chain's public key with any drand client (e.g. `drand-client` or the drand CLI).
"""
import hashlib
import json
import os
import sys

CHAIN_HASH = "52db9ba70e0cc0f6eaf7803dd07447a1f5477735fd3f661792ba94600c84e971"
GENESIS = 1692803367
PERIOD = 3
TARGET_ROUND = 34996612          # 2026-12-20 19:00:00 UTC, fixed before that time
DRAW_COUNT = 6


def draw(randomness_hex, pool_ids, count=DRAW_COUNT):
    seed = bytes.fromhex(randomness_hex)
    remaining = list(pool_ids)
    picks = []
    for i in range(count):
        h = int(hashlib.sha256(seed + bytes([i])).hexdigest(), 16)
        picks.append(remaining.pop(h % len(remaining)))
    return picks


def main(round_no, signature_hex, randomness_hex):
    round_no = int(round_no)
    if round_no != TARGET_ROUND:
        raise SystemExit(f"round {round_no} is not the committed target {TARGET_ROUND}")
    if hashlib.sha256(bytes.fromhex(signature_hex)).hexdigest() != randomness_hex.lower():
        raise SystemExit("randomness != sha256(signature): wrong or mistyped round data")
    here = os.path.dirname(os.path.abspath(__file__))
    pool = [p["id"] for p in json.load(open(os.path.join(here, "pool.json")))["pool"]]
    picks = draw(randomness_hex, pool)
    result = {"chain": CHAIN_HASH, "round": round_no, "round_time_unix": GENESIS + PERIOD * (round_no - 1),
              "signature": signature_hex.lower(), "randomness": randomness_hex.lower(),
              "pool_size": len(pool), "picks": picks}
    with open(os.path.join(here, "draw.json"), "w") as fh:
        json.dump(result, fh, indent=2)
        fh.write("\n")
    print("Drawn:", ", ".join(picks))


if __name__ == "__main__":
    main(*sys.argv[1:4])
