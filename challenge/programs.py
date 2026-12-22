"""Rule programs for the protocols drawn in the blind challenge (see README.md and draw.json).

Everything here runs on the frozen v1.4 silicon: it's rules plus configuration writes, nothing else.
Each builder returns a dict:

    banks   : {bank index: list of 9-byte rules}
    setup   : [(cfg address, [bytes...])] written before the program starts
    run     : value for RunMerge (0x00) that starts it
    clock_hz: the clock the timer values were picked for (the program itself is clock-agnostic)

and every rule list is compiled with ProtocolBuilder, which runs the strict static verifier.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from host.matchwire_compiler import ProtocolBuilder, VerifyConfig  # noqa: E402
from host.matchwire_sdk import (  # noqa: E402
    AuxOp, CfgAddr, CntOp, EvOutOp, FifoOp, OutOp, SrOp, TimerOp,
)

E = CfgAddr.eng
D0, D1, HIZ, TOG, SRBIT = OutOp.DRIVE_0, OutOp.DRIVE_1, OutOp.HI_Z, OutOp.TOGGLE, OutOp.DRIVE_SR_BIT


def _u16(v):
    if not 0 <= v <= 0xFFFF:
        raise ValueError(f"timer value {v} does not fit 16 bits")
    return [v & 0xFF, v >> 8]


# --------------------------------------------------------------------------------------------
# Morse: E0 keys the line from bytes, E1 is a prescaler that sets the Morse unit.
# --------------------------------------------------------------------------------------------

MORSE = {
    "A": ".-", "B": "-...", "C": "-.-.", "D": "-..", "E": ".", "F": "..-.", "G": "--.", "H": "....",
    "I": "..", "J": ".---", "K": "-.-", "L": ".-..", "M": "--", "N": "-.", "O": "---", "P": ".--.",
    "Q": "--.-", "R": ".-.", "S": "...", "T": "-", "U": "..-", "V": "...-", "W": ".--", "X": "-..-",
    "Y": "-.--", "Z": "--..", "0": "-----", "1": ".----", "2": "..---", "3": "...--", "4": "....-",
    "5": ".....", "6": "-....", "7": "--...", "8": "---..", "9": "----.", ".": ".-.-.-", ",": "--..--",
    "?": "..--..", "/": "-..-.", "=": "-...-", "+": ".-.-.",
}


def morse_bytes(text):
    """One byte per character: elements LSB first (0 = dit, 1 = dah), then a 1 as end marker.
    A space is the bare marker 0x01, which stretches the letter gap to a word gap."""
    out = []
    for ch in text.upper():
        if ch == " ":
            out.append(0x01)
            continue
        code = MORSE[ch]
        if len(code) > 7:
            raise ValueError(f"{ch!r} has more than 7 elements")
        b = 0
        for i, el in enumerate(code):
            b |= (1 if el == "-" else 0) << i
        out.append(b | (1 << len(code)))
    return out


def morse_keyer_rules():
    """E0. Every wait is counted in ticks from the prescaler on event input 0: a dit or the gap
    inside a letter is 1 tick (counter cleared), a dah or a letter gap 3 ticks (counter loaded
    with N = 2). The shift register runs LSB first with zeros shifted in, and sr_eq mode compares
    it with const 0x01, so rx_ready in the key means "only the end marker is left"."""
    tick = dict(ev_in=1, ev_in_mask=1)
    b = ProtocolBuilder("morse_keyer")
    # a full 3-tick gap before the first element, so a character pushed just after the previous
    # one finished still gets a proper letter gap
    b.on("IDLE", tx_valid=1).do(out_a=D0, sr=SrOp.LOAD_TX, fifo=FifoOp.POP_TX, cnt=CntOp.LOAD_N_CFG).goto("GAP", "load_first")
    b.on("IDLE").do(out_a=D0).goto("IDLE", "idle")
    b.on("GAP", **tick, cnt_zero=0).do(cnt=CntOp.DEC).goto("GAP", "gap_count")
    b.on("GAP", **tick, cnt_zero=1, rx_ready=1).do(cnt=CntOp.LOAD_N_CFG).goto("WORD", "word_gap")
    b.on("GAP", **tick, cnt_zero=1, rx_ready=0, sr_bit=0).do(out_a=D1, sr=SrOp.SHIFT, cnt=CntOp.CLEAR).goto("ON", "dit")
    b.on("GAP", **tick, cnt_zero=1, rx_ready=0, sr_bit=1).do(out_a=D1, sr=SrOp.SHIFT, cnt=CntOp.LOAD_N_CFG).goto("ON", "dah")
    b.on("ON", **tick, cnt_zero=0).do(cnt=CntOp.DEC).goto("ON", "on_count")
    b.on("ON", **tick, cnt_zero=1, rx_ready=0).do(out_a=D0, cnt=CntOp.CLEAR).goto("GAP", "element_gap")
    b.on("ON", **tick, cnt_zero=1, rx_ready=1, tx_valid=1).do(
        out_a=D0, sr=SrOp.LOAD_TX, fifo=FifoOp.POP_TX, cnt=CntOp.LOAD_N_CFG).goto("GAP", "letter_gap")
    b.on("WORD", **tick, cnt_zero=0).do(cnt=CntOp.DEC).goto("WORD", "word_count")
    b.on("WORD", **tick, cnt_zero=1, tx_valid=1).do(sr=SrOp.LOAD_TX, fifo=FifoOp.POP_TX, cnt=CntOp.CLEAR).goto("GAP", "word_next")
    b.on_any(["ON", "WORD"], **tick, cnt_zero=1, rx_ready=1, tx_valid=0).do(out_a=D0).goto("IDLE", "done")
    return b.compile()


def prescaler_rules():
    """Fires event 0 every (T0+1)(AUX+1)(N+1) cycles, up to 2^24 cycles (335 ms at 50 MHz)."""
    b = ProtocolBuilder("tick_prescaler")
    b.on("IDLE", timer_zero=1, aux_zero=0).do(timer=TimerOp.LOAD_T0, aux=AuxOp.DEC).goto("IDLE", "inner")
    b.on("IDLE", timer_zero=1, aux_zero=1, cnt_zero=0).do(
        timer=TimerOp.LOAD_T0, aux=AuxOp.LOAD_AUX_CFG, cnt=CntOp.DEC).goto("IDLE", "middle")
    b.on("IDLE", timer_zero=1, aux_zero=1, cnt_zero=1).do(
        timer=TimerOp.LOAD_T0, aux=AuxOp.LOAD_AUX_CFG, cnt=CntOp.LOAD_N_CFG, ev_out=EvOutOp.FIRE_EV0).goto("IDLE", "tick")
    return b.compile()


def prescaler_split(cycles):
    """(T0, AUX, N) with (T0+1)(AUX+1)(N+1) == cycles, preferring the largest AUX and N."""
    for n in range(15, -1, -1):
        for a in range(15, -1, -1):
            d = (a + 1) * (n + 1)
            if cycles % d == 0 and 1 <= cycles // d <= 0x10000:
                return cycles // d - 1, a, n
    raise ValueError(f"no exact prescaler split for {cycles} cycles")


def morse(unit_cycles, clock_hz=50_000_000):
    """Morse keyer on uo_out[2]. unit_cycles is the dit length in clock cycles
    (20 WPM is a 60 ms unit, 3,000,000 cycles at 50 MHz)."""
    t0, a, n = prescaler_split(unit_cycles)
    return {
        "banks": {0: morse_keyer_rules().rules, 1: prescaler_rules().rules},
        "setup": [
            (CfgAddr.UO_OUT_SEL0, [0x00]),            # uo_out[2] = E0 outA
            (E(0, CfgAddr.OFF_IN_MUX), [0xDD]),       # shift in constant 0s (the reset value, set anyway)
            (E(0, CfgAddr.OFF_CNT_AUX_CFG), [0x02]),  # N = 2: dah and letter gap are 3 ticks
            (E(0, CfgAddr.OFF_CONST_CFG), [0x01]),    # end marker
            (E(0, CfgAddr.OFF_CTRL_EV), [0x02]),      # ev_in0 = event channel 2 (E1 ev0), LSB first
            (E(0, CfgAddr.OFF_MATCH_MODE), [0x01]),   # sr_eq mode
            (E(1, CfgAddr.OFF_T0_LO), _u16(t0)),
            (E(1, CfgAddr.OFF_CNT_AUX_CFG), [(a << 4) | n]),
        ],
        "run": 0x03,
        "clock_hz": clock_hz,
        "unit_cycles": unit_cycles,
    }


# --------------------------------------------------------------------------------------------
# IR RC-6 transmitter (demodulated envelope, mark = 1)
# --------------------------------------------------------------------------------------------

def pack_marked_bits(bits):
    """Bits to bytes for programs that run LSB first in sr_eq 7-bit mode with const 0x02: up to 7
    bits per byte, then a 1 as end marker, so the key's rx_ready bit reads 1 on the last bit."""
    out = []
    for i in range(0, len(bits), 7):
        chunk = bits[i:i + 7]
        b = 0
        for j, bit in enumerate(chunk):
            b |= (bit & 1) << j
        out.append(b | (1 << len(chunk)))
    return out


def rc6_bytes(mode, toggle, address, data, data_bits=8, address_bits=8):
    """Header (start bit and 3 mode bits), trailer (toggle) and the rest, each MSB first on air."""
    msb = lambda v, n: [(v >> (n - 1 - i)) & 1 for i in range(n)]
    header = [1] + msb(mode, 3)
    rest = msb(address, address_bits) + msb(data, data_bits)
    return pack_marked_bits(header) + pack_marked_bits([toggle]) + pack_marked_bits(rest)


def rc6_rules():
    """E0 with banks 0+1 (14 rules). T0 is one half bit t, T1 is 2t. Leader: 3 x 2t mark, 2t
    space. Normal bits are Manchester (1 = mark then space) at t per half; the trailer bit uses 2t
    per half. aux is 1 while the header byte is going out, so running out of header bits leads to
    the trailer; after it, running out of bits loads the next byte or ends the frame with 6t of
    silence (3 x 2t)."""
    last = dict(rx_ready=1)   # sr_eq 7-bit with const 0x02: this is the byte's last data bit
    b = ProtocolBuilder("ir_rc6_tx", bank_capacity=24)
    b.on("IDLE", tx_valid=1).do(out_a=D1, timer=TimerOp.LOAD_T1, cnt=CntOp.LOAD_N_CFG, aux=AuxOp.LOAD_AUX_CFG,
                                sr=SrOp.LOAD_TX, fifo=FifoOp.POP_TX).goto("LEAD", "leader_mark")
    b.on("IDLE").do(out_a=D0).goto("IDLE", "idle_space")
    b.on("LEAD", timer_zero=1, cnt_zero=0).do(timer=TimerOp.LOAD_T1, cnt=CntOp.DEC).goto("LEAD", "leader_count")
    b.on("LEAD", timer_zero=1, cnt_zero=1).do(out_a=D0, timer=TimerOp.LOAD_T1).goto("LSPACE", "leader_space")
    b.on("LSPACE", timer_zero=1).do(out_a=SRBIT, timer=TimerOp.LOAD_T0).goto("H1", "start_bit")
    b.on("H1", timer_zero=1).do(out_a=OutOp.DRIVE_INV_SR, timer=TimerOp.LOAD_T0).goto("H2", "second_half")
    b.on("H2", timer_zero=1, rx_ready=0).do(out_a=SRBIT, sr=SrOp.SHIFT, timer=TimerOp.LOAD_T0).goto("H1", "next_bit")
    b.on("H2", timer_zero=1, **last, aux_zero=0).do(out_a=SRBIT, sr=SrOp.LOAD_TX, fifo=FifoOp.POP_TX,
                                                    timer=TimerOp.LOAD_T1, aux=AuxOp.DEC).goto("T1H", "trailer")
    b.on("T1H", timer_zero=1).do(out_a=OutOp.DRIVE_INV_SR, timer=TimerOp.LOAD_T1).goto("T2H", "trailer_half")
    b.on("T2H", timer_zero=1).do(out_a=SRBIT, sr=SrOp.LOAD_TX, fifo=FifoOp.POP_TX,
                                 timer=TimerOp.LOAD_T0).goto("H1", "after_trailer")
    b.on("H2", timer_zero=1, **last, aux_zero=1, tx_valid=1).do(out_a=SRBIT, sr=SrOp.LOAD_TX, fifo=FifoOp.POP_TX,
                                                               timer=TimerOp.LOAD_T0).goto("H1", "next_byte")
    b.on("H2", timer_zero=1, **last, aux_zero=1, tx_valid=0).do(out_a=D0, timer=TimerOp.LOAD_T1,
                                                               cnt=CntOp.LOAD_N_CFG).goto("TAIL", "end_space")
    b.on("TAIL", timer_zero=1, cnt_zero=0).do(timer=TimerOp.LOAD_T1, cnt=CntOp.DEC).goto("TAIL", "tail_count")
    b.on("TAIL", timer_zero=1, cnt_zero=1).do(out_a=D0).goto("IDLE", "done")
    return b.compile()


def ir_rc6(half_bit_cycles, clock_hz=50_000_000):
    """RC-6 envelope on uo_out[2]. A half bit is 444.4 us: 22222 cycles at 50 MHz."""
    return {
        "banks": {0: rc6_rules().rules},
        "setup": [
            (CfgAddr.UO_OUT_SEL0, [0x00]),
            (E(0, CfgAddr.OFF_IN_MUX), [0xDD]),                  # shift in constant 0s
            (E(0, CfgAddr.OFF_T0_LO), _u16(half_bit_cycles - 1) + _u16(2 * half_bit_cycles - 1)),
            (E(0, CfgAddr.OFF_CNT_AUX_CFG), [(1 << 4) | 2]),  # N = 2 (3 x 2t), AUX = 1 (header flag)
            (E(0, CfgAddr.OFF_CONST_CFG), [0x02]),
            (E(0, CfgAddr.OFF_CTRL_EV), [0x00]),               # LSB first
            (E(0, CfgAddr.OFF_MATCH_MODE), [0x03]),            # sr_eq, 7-bit compare
        ],
        "run": 0x11,                                           # E0 with banks 0+1
        "clock_hz": clock_hz,
    }


# --------------------------------------------------------------------------------------------
# SEGA Maple Bus transmitter (SDCKA = outA, SDCKB = outB)
# --------------------------------------------------------------------------------------------

def maple_rules():
    """E0, 12 rules. Each bit takes two slots of T0+1 cycles: set the data line and raise the
    clock line, then drop the clock line. Bits alternate between "A clocks, B carries data" and
    "B clocks, A carries data", MSB first, 4 pairs per byte (N = 3). Start pattern: A low, B
    toggles 8 times (AUX = 8), A rises. End pattern: B low, A falls, rises, falls, then both rise."""
    b = ProtocolBuilder("maple_bus_tx")
    b.on("IDLE", tx_valid=1).do(out_a=D0, out_b=D1, timer=TimerOp.LOAD_T0, aux=AuxOp.LOAD_AUX_CFG).goto("START", "start_a_low")
    b.on("IDLE").do(out_a=D1, out_b=D1).goto("IDLE", "idle_high")
    b.on("START", timer_zero=1, aux_zero=0).do(out_b=TOG, timer=TimerOp.LOAD_T0, aux=AuxOp.DEC).goto("START", "start_b_pulses")
    b.on("START", timer_zero=1, aux_zero=1).do(out_a=D1, timer=TimerOp.LOAD_T0, cnt=CntOp.CLEAR).goto("PREP_A", "start_a_rise")
    b.on("PREP_A", timer_zero=1, cnt_zero=0).do(out_a=D1, out_b=SRBIT, sr=SrOp.SHIFT, cnt=CntOp.DEC,
                                                timer=TimerOp.LOAD_T0).goto("CLK_A", "b_data")
    b.on("PREP_A", timer_zero=1, cnt_zero=1, tx_valid=1).do(out_a=D1, out_b=SRBIT, sr=SrOp.LOAD_TX, fifo=FifoOp.POP_TX,
                                                            cnt=CntOp.LOAD_N_CFG, timer=TimerOp.LOAD_T0).goto("CLK_A", "next_byte")
    b.on("PREP_A", timer_zero=1, cnt_zero=1, tx_valid=0).do(out_a=D1, out_b=D0, cnt=CntOp.LOAD_N_CFG,
                                                            timer=TimerOp.LOAD_T0).goto("END", "end_pattern")
    b.on("CLK_A", timer_zero=1).do(out_a=D0, timer=TimerOp.LOAD_T0).goto("PREP_B", "a_clock")
    b.on("PREP_B", timer_zero=1).do(out_a=SRBIT, out_b=D1, sr=SrOp.SHIFT, timer=TimerOp.LOAD_T0).goto("CLK_B", "a_data")
    b.on("CLK_B", timer_zero=1).do(out_b=D0, timer=TimerOp.LOAD_T0).goto("PREP_A", "b_clock")
    b.on("END", timer_zero=1, cnt_zero=0).do(out_a=TOG, cnt=CntOp.DEC, timer=TimerOp.LOAD_T0).goto("END", "end_a_pulses")
    b.on("END", timer_zero=1, cnt_zero=1).do(out_a=D1, out_b=D1).goto("IDLE", "end_both_high")
    return b.compile()


def maple_frame(command, dest, src, words):
    """Bytes in wire order as the decoder reads them: size, src AP, dst AP, command (as named
    by libsigrokdecode's maple_bus), the data words, then the XOR checksum of all of them."""
    body = [len(words), src, dest, command]
    for w in words:
        body += list(w.to_bytes(4, "big"))
    ck = 0
    for x in body:
        ck ^= x
    return body + [ck]


def maple_bus(slot_cycles=12, clock_hz=50_000_000):
    """SDCKA on uio[0], SDCKB on uio[1]. Both lines are driven push-pull, high while idle, so halt
    the engine (which releases uio) before a peripheral answers on the same wires. (Releasing them
    in IDLE instead would make every frame start with a Hi-Z -> driven-high switch, which can
    glitch the line low for an instant.) 12-cycle slots at 50 MHz give 480 ns per bit, about
    2 Mbit/s like the Dreamcast."""
    return {
        "banks": {0: maple_rules().rules},
        "setup": [
            (CfgAddr.UIO_OUT_SEL0, [0x00, 0x01]),
            (E(0, CfgAddr.OFF_T0_LO), _u16(slot_cycles - 1)),
            (E(0, CfgAddr.OFF_CNT_AUX_CFG), [(8 << 4) | 3]),  # AUX = 8 B toggles, N = 3 (4 pairs)
            (E(0, CfgAddr.OFF_CTRL_EV), [0x80]),               # MSB first
        ],
        "run": 0x01,
        "clock_hz": clock_hz,
    }


# --------------------------------------------------------------------------------------------
# T55xx RFID reader downlink (125 kHz carrier with write gaps)
# --------------------------------------------------------------------------------------------

def t55xx_rules():
    """E0, 12 rules. The carrier toggles every T0+1 cycles (half a field clock). A command bit is
    a run of carrier followed by a gap of T1+1 cycles. The run is counted in half periods by two
    nested counters: N+1 half periods per segment, and AUX counts segments, up for a 0 (16-AUX more
    segments) and down for a 1 (AUX more). With N = 8 and AUX = 11 that's 54 and 108 half periods:
    27 and 54 field clocks, inside the T5577's 16-31 and 48-63 windows. Bytes run LSB first, 7 bits
    and an end marker each (sr_eq 7-bit mode, const 0x02); after the last bit and its gap the
    carrier keeps running."""
    last = dict(rx_ready=1)
    b = ProtocolBuilder("t55xx_reader_tx")
    b.on("IDLE", timer_zero=1, tx_valid=1).do(out_a=D0, timer=TimerOp.LOAD_T1, sr=SrOp.LOAD_TX,
                                              fifo=FifoOp.POP_TX).goto("GAP", "start_gap")
    b.on("IDLE", timer_zero=1).do(out_a=TOG, timer=TimerOp.LOAD_T0).goto("IDLE", "carrier")
    b.on("GAP", timer_zero=1, sr_bit=0).do(out_a=D1, timer=TimerOp.LOAD_T0, cnt=CntOp.LOAD_N_CFG,
                                          aux=AuxOp.LOAD_AUX_CFG).goto("ZERO", "bit0")
    b.on("GAP", timer_zero=1, sr_bit=1).do(out_a=D1, timer=TimerOp.LOAD_T0, cnt=CntOp.LOAD_N_CFG,
                                          aux=AuxOp.LOAD_AUX_CFG).goto("ONE", "bit1")
    b.on("ZERO", timer_zero=1, cnt_zero=0).do(out_a=TOG, timer=TimerOp.LOAD_T0, cnt=CntOp.DEC).goto("ZERO", "zero_hp")
    b.on("ONE", timer_zero=1, cnt_zero=0).do(out_a=TOG, timer=TimerOp.LOAD_T0, cnt=CntOp.DEC).goto("ONE", "one_hp")
    b.on("ZERO", timer_zero=1, cnt_zero=1, aux_zero=0).do(out_a=TOG, timer=TimerOp.LOAD_T0, cnt=CntOp.LOAD_N_CFG,
                                                         aux=AuxOp.INC).goto("ZERO", "zero_segment")
    b.on("ONE", timer_zero=1, cnt_zero=1, aux_zero=0).do(out_a=TOG, timer=TimerOp.LOAD_T0, cnt=CntOp.LOAD_N_CFG,
                                                        aux=AuxOp.DEC).goto("ONE", "one_segment")
    done = dict(timer_zero=1, cnt_zero=1, aux_zero=1)
    b.on_any(["ZERO", "ONE"], **done, rx_ready=0).do(out_a=D0, timer=TimerOp.LOAD_T1, sr=SrOp.SHIFT).goto("GAP", "write_gap")
    b.on_any(["ZERO", "ONE"], **done, **last, tx_valid=1).do(out_a=D0, timer=TimerOp.LOAD_T1, sr=SrOp.LOAD_TX,
                                                            fifo=FifoOp.POP_TX).goto("GAP", "gap_next_byte")
    b.on_any(["ZERO", "ONE"], **done, **last, tx_valid=0).do(out_a=D0, timer=TimerOp.LOAD_T1).goto("END", "last_gap")
    b.on("END", timer_zero=1).do(out_a=D1, timer=TimerOp.LOAD_T0).goto("IDLE", "carrier_on")
    return b.compile()


def t55xx_bytes(opcode, data, addr, lock=0, password=None):
    """Standard write: opcode (2 bits), [password (32)], lock (1), data (32), block address (3)."""
    msb = lambda v, n: [(v >> (n - 1 - i)) & 1 for i in range(n)]
    bits = msb(opcode, 2) + (msb(password, 32) if password is not None else []) + [lock] + msb(data, 32) + msb(addr, 3)
    return pack_marked_bits(bits)


def t55xx(half_period_cycles=200, gap_fc=24, clock_hz=50_000_000):
    """Carrier on uo_out[2]. 200-cycle half periods give 125 kHz at 50 MHz."""
    return {
        "banks": {0: t55xx_rules().rules},
        "setup": [
            (CfgAddr.UO_OUT_SEL0, [0x00]),
            (E(0, CfgAddr.OFF_IN_MUX), [0xDD]),                  # shift in constant 0s
            (E(0, CfgAddr.OFF_T0_LO), _u16(half_period_cycles - 1) + _u16(gap_fc * 2 * half_period_cycles - 1)),
            (E(0, CfgAddr.OFF_CNT_AUX_CFG), [(11 << 4) | 8]),
            (E(0, CfgAddr.OFF_CONST_CFG), [0x02]),
            (E(0, CfgAddr.OFF_CTRL_EV), [0x00]),
            (E(0, CfgAddr.OFF_MATCH_MODE), [0x03]),
        ],
        "run": 0x01,
        "clock_hz": clock_hz,
    }


# --------------------------------------------------------------------------------------------
# AM2302 / DHT22 / DHT11 single-wire sensor: both ends of the wire
# --------------------------------------------------------------------------------------------

def am230x_sensor_rules():
    """E0 with banks 0+1 (22 rules): the chip pretends to be the sensor. It answers a host start
    pulse of at least (AUX+1)(T1+1) cycles with the 5 bytes queued in its TX FIFO, MSB first.
    Everything is built from two times, T0 = 26 us and T1 = 70 us, to match the DHT22/AM2302
    datasheet: wait T0 after the host lets go, response 3 x T0 low (78 us) and 3 x T0 high, each
    bit 2 x T0 low (52 us) then T0 high for a 0 or T1 high for a 1, and a 2 x T0 end pulse. The
    line is only ever pulled low or released."""
    b = ProtocolBuilder("am230x_sensor", bank_capacity=24)
    nr = dict(in_a_rise=0)
    b.on("IDLE", in_a_fall=1).do(timer=TimerOp.LOAD_T1, aux=AuxOp.LOAD_AUX_CFG).goto("START", "host_pulls_low")
    b.on("START", in_a_rise=1).do().goto("IDLE", "too_short")
    b.on("START", **nr, timer_zero=1, aux_zero=0).do(timer=TimerOp.LOAD_T1, aux=AuxOp.DEC).goto("START", "start_count")
    b.on("START", **nr, timer_zero=1, aux_zero=1).do().goto("ARMED", "start_long_enough")
    b.on("ARMED", in_a_rise=1, tx_valid=1).do(timer=TimerOp.LOAD_T0).goto("DELAY", "host_released")
    b.on("ARMED", in_a_rise=1, tx_valid=0).do().goto("IDLE", "nothing_to_send")
    b.on("DELAY", timer_zero=1).do(out_a=D0, timer=TimerOp.LOAD_T0, sr=SrOp.LOAD_TX, fifo=FifoOp.POP_TX,
                                   cnt=CntOp.LOAD_N_CFG).goto("RL1", "response_low")
    b.on("RL1", timer_zero=1).do(timer=TimerOp.LOAD_T0).goto("RL2", "response_low_2")
    b.on("RL2", timer_zero=1).do(timer=TimerOp.LOAD_T0).goto("RL3", "response_low_3")
    b.on("RL3", timer_zero=1).do(out_a=HIZ, timer=TimerOp.LOAD_T0).goto("RH1", "response_high")
    b.on("RH1", timer_zero=1).do(timer=TimerOp.LOAD_T0).goto("RH2", "response_high_2")
    b.on("RH2", timer_zero=1).do(timer=TimerOp.LOAD_T0).goto("RH3", "response_high_3")
    b.on("RH3", timer_zero=1).do(out_a=D0, timer=TimerOp.LOAD_T0).goto("BL1", "first_bit_low")
    b.on("BL1", timer_zero=1).do(timer=TimerOp.LOAD_T0).goto("BL2", "bit_low_2")
    b.on("BL2", timer_zero=1, sr_bit=0).do(out_a=HIZ, timer=TimerOp.LOAD_T0).goto("BH", "zero_high")
    b.on("BL2", timer_zero=1, sr_bit=1).do(out_a=HIZ, timer=TimerOp.LOAD_T1).goto("BH", "one_high")
    b.on("BH", timer_zero=1, cnt_zero=0).do(out_a=D0, timer=TimerOp.LOAD_T0, sr=SrOp.SHIFT, cnt=CntOp.DEC).goto("BL1", "next_bit")
    b.on("BH", timer_zero=1, cnt_zero=1, tx_valid=1).do(out_a=D0, timer=TimerOp.LOAD_T0, sr=SrOp.LOAD_TX,
                                                       fifo=FifoOp.POP_TX, cnt=CntOp.LOAD_N_CFG).goto("BL1", "next_byte")
    b.on("BH", timer_zero=1, cnt_zero=1, tx_valid=0).do(out_a=D0, timer=TimerOp.LOAD_T0).goto("END1", "end_pulse")
    b.on("END1", timer_zero=1).do(timer=TimerOp.LOAD_T0).goto("END2", "end_pulse_2")
    b.on("END2", timer_zero=1).do(out_a=HIZ, timer=TimerOp.LOAD_T0).goto("SETTLE", "release")
    b.on("SETTLE", timer_zero=1).do().goto("IDLE", "settled")
    return b.compile(verify_cfg=VerifyConfig(bank_capacity=24, bidir_pin_a=True, open_drain_a=True, t0=1299, t1=3499))


def am230x_host_rules():
    """E0, 12 rules: the chip reads the sensor. A byte pushed to TX starts a reading: pull the
    line low for (AUX+1)(T1+1) cycles, release, give the line T0 to settle, then wait up to T1 for
    the sensor to pull it low (the datasheet allows 20-200 us before it answers; one that answered
    sooner is still low). Then for each bit wait for the rising edge and sample T0
    later (high = 1). Bytes go to the RX FIFO, MSB first. The host IRQ fires when the line has been
    quiet for T1 (done) or the sensor didn't answer. With T0 = 45 us and T1 = 1 ms: AUX = 0 for
    AM2302/DHT22, AUX = 15 and T1 = 1.2 ms for DHT11's 18 ms start."""
    b = ProtocolBuilder("am230x_host")
    b.on("IDLE", tx_valid=1).do(out_a=D0, fifo=FifoOp.POP_TX, timer=TimerOp.LOAD_T1, aux=AuxOp.LOAD_AUX_CFG).goto("START", "start_low")
    b.on("START", timer_zero=1, aux_zero=0).do(timer=TimerOp.LOAD_T1, aux=AuxOp.DEC).goto("START", "start_count")
    b.on("START", timer_zero=1, aux_zero=1).do(out_a=HIZ, timer=TimerOp.LOAD_T0).goto("CHECK", "release")
    b.on("CHECK", timer_zero=1).do(timer=TimerOp.LOAD_T1).goto("WAIT", "line_settled")
    b.on("WAIT", in_a=0).do(timer=TimerOp.LOAD_T1).goto("RESP", "sensor_answers")
    b.on("WAIT", in_a=1, timer_zero=1).do(ev_out=EvOutOp.FIRE_HOST_IRQ).goto("IDLE", "no_sensor")
    b.on("RESP", in_a_fall=1).do(timer=TimerOp.LOAD_T1, cnt=CntOp.LOAD_N_CFG).goto("BLOW", "first_bit")
    b.on("RESP", in_a_fall=0, timer_zero=1).do(ev_out=EvOutOp.FIRE_HOST_IRQ).goto("IDLE", "response_timeout")
    b.on("BLOW", in_a_rise=1).do(timer=TimerOp.LOAD_T0).goto("BHIGH", "bit_rise")
    b.on("BLOW", in_a_rise=0, timer_zero=1).do(ev_out=EvOutOp.FIRE_HOST_IRQ).goto("IDLE", "quiet_done")
    b.on("BHIGH", timer_zero=1, cnt_zero=0).do(sr=SrOp.SHIFT, cnt=CntOp.DEC, timer=TimerOp.LOAD_T1).goto("BLOW", "sample")
    b.on("BHIGH", timer_zero=1, cnt_zero=1).do(sr=SrOp.SHIFT, fifo=FifoOp.PUSH_RX, cnt=CntOp.LOAD_N_CFG,
                                               timer=TimerOp.LOAD_T1).goto("BLOW", "sample_push")
    return b.compile(verify_cfg=VerifyConfig(bidir_pin_a=True, open_drain_a=True, t0=2249, t1=49999))


def am230x_frame(humidity_x10, temp_x10):
    """AM2302 data: humidity and temperature x10 (sign in bit 15), then the 8-bit sum."""
    t = (abs(temp_x10) & 0x7FFF) | (0x8000 if temp_x10 < 0 else 0)
    body = [humidity_x10 >> 8, humidity_x10 & 0xFF, t >> 8, t & 0xFF]
    return body + [sum(body) & 0xFF]


def _am230x_common(clock_hz):
    return [
        (CfgAddr.UIO_OUT_SEL0, [0x00]),        # uio[0] = E0 outA
        (CfgAddr.OD_MASK, [0x01]),             # uio[0] open drain
        (E(0, CfgAddr.OFF_IN_MUX), [0x00]),    # inA = uio[0]
        (E(0, CfgAddr.OFF_CTRL_EV), [0x80]),   # MSB first
    ]


def am230x_sensor(clock_hz=50_000_000, min_start_us=560):
    us = clock_hz // 1_000_000
    aux = -(-min_start_us // 70) - 1
    if not (0 <= aux <= 15):
        raise ValueError(f"min_start_us={min_start_us} produces aux={aux} outside 4-bit range (0..15)")
    return {
        "banks": {0: am230x_sensor_rules().rules},
        "setup": _am230x_common(clock_hz) + [
            (E(0, CfgAddr.OFF_T0_LO), _u16(26 * us - 1) + _u16(70 * us - 1)),
            (E(0, CfgAddr.OFF_CNT_AUX_CFG), [(aux << 4) | 7]),
        ],
        "run": 0x11,
        "clock_hz": clock_hz,
    }


def am230x_host(clock_hz=50_000_000, start_us=1000):
    us = clock_hz // 1_000_000
    return {
        "banks": {0: am230x_host_rules().rules},
        "setup": _am230x_common(clock_hz) + [
            (E(0, CfgAddr.OFF_T0_LO), _u16(45 * us - 1) + _u16(start_us * us - 1)),
            (E(0, CfgAddr.OFF_CNT_AUX_CFG), [0x07]),   # AUX = 0: one T1 of start low; N = 7
        ],
        "run": 0x01,
        "clock_hz": clock_hz,
    }


# --------------------------------------------------------------------------------------------

def catalog():
    """Every drawn protocol that fits, configured for a 50 MHz clock."""
    return {
        "ir_rc6": ir_rc6(22222),                    # 444.4 us half bit
        "t55xx": t55xx(200),                        # 125 kHz carrier, 24-field-clock gaps
        "maple_bus": maple_bus(12),                 # 480 ns per bit, about 2 Mbit/s
        "am230x (chip as sensor)": am230x_sensor(),
        "am230x (chip as host)": am230x_host(),
        "morse": morse(3_000_000),                  # 20 WPM: 60 ms unit
    }


if __name__ == "__main__":
    for name, prog in catalog().items():
        rules = sum(len(r) for r in prog["banks"].values())
        setup = ", ".join(f"{a:#04x}={'/'.join(f'{v:02x}' for v in vals)}" for a, vals in prog["setup"])
        print(f"{name:26s} {rules:2d} rules, RunMerge {prog['run']:#04x}; {setup}")
