# SPDX-FileCopyrightText: © 2026 Ulrik
# SPDX-License-Identifier: Apache-2.0
"""
MatchWire v1.4 Python / MicroPython Host SDK.

Provides dependency-free bit-exact rule packing, verified JSON bitstream
loading, SPI host command helpers, and reference protocol rule tables matching
MatchWireSpec / MatchWireDsl.
"""

import json


class SpiCmd:
    WRITE_STAGING = 0x01
    COMMIT_RULE   = 0x02
    WRITE_CFG     = 0x03
    READ_STATUS   = 0x04
    PUSH_TX       = 0x05
    POP_RX        = 0x06


class CfgAddr:
    RUN_MERGE    = 0x00  # [3:0]=run_en, [4]=merge_01, [5]=merge_23, [6]=merge_all
    OD_MASK      = 0x01  # [7:0]=od_mask
    CRC_POLY_LO  = 0x02
    CRC_POLY_HI  = 0x03
    CRC_CTRL     = 0x04  # [0]=crc_init_ones, [1]=crc_xorout, [2]=crc_reflect, [3]=crc_32_mode (E0 only)
    IRQ_EN       = 0x05  # [0]=rx_irq_en, [1]=eng_irq_en, [2]=wdog_irq_en
    CLEAR_STICKY = 0x06
    CLEAR_IRQ    = 0x07  # W1C [3:0]: clear sticky engine IRQ bits
    FLUSH_FIFO   = 0x08  # [3:0]=flush TX FIFO, [7:4]=flush RX FIFO
    EV_CNT_CTRL  = 0x09  # [2:0]=evBus ch, [3]=enable, [7]=clear counter
    UIO_OUT_SEL0 = 0x10  # 0x10..0x17: uio[0..7] source select
    UO_OUT_SEL0  = 0x18  # 0x18..0x1D: uo_out[2..7] source select
    ENG_BASE     = 0x40
    ENG_STRIDE   = 0x10

    OFF_T0_LO       = 0x00
    OFF_T0_HI       = 0x01
    OFF_T1_LO       = 0x02
    OFF_T1_HI       = 0x03
    OFF_CNT_AUX_CFG = 0x04  # [3:0]=N_cfg, [7:4]=AUX_cfg
    OFF_CONST_CFG   = 0x05
    OFF_IN_MUX      = 0x06  # [3:0]=inA_sel, [7:4]=inB_sel
    OFF_CTRL_EV     = 0x07  # [2:0]=ev_in0, [5:3]=ev_in1, [6]=ts_capture_mode, [7]=msb_first
    OFF_WDOG_LO     = 0x08
    OFF_WDOG_HI     = 0x09
    OFF_MATCH_MODE  = 0x0A  # [0]=sr_eq_mode, [1]=sr_eq_7bit, [2]=nrzi_rx_mode, [3]=phase_key_mode
    OFF_EV_PIN_SEL  = 0x0B  # [3:0]=ev_in0 pin sel (0..12=ext pin, 13..15=evBus), [7:4]=ev_in1 pin sel

    @staticmethod
    def eng(engine_idx, offset):
        if not (0 <= engine_idx < 4):
            raise ValueError("engine_idx must be 0..3")
        if not (0 <= offset < 16):
            raise ValueError("engine register offset must be 0..15")
        return CfgAddr.ENG_BASE + engine_idx * CfgAddr.ENG_STRIDE + offset


class StatusIdx:
    RUN_WDOG     = 0x00  # {wdog_fault[3:0], run_en[3:0]}
    FIFO_FLAGS   = 0x01  # {rx_valid[3:0], tx_ready[3:0]}
    STICKY_ERR   = 0x02  # {write_locked_err, 3'b0, fifo_err[3:0]}
    ENG0_STATE   = 0x03
    WHOAMI       = 0x04  # 0xA5
    ENG1_STATE   = 0x05
    ENG2_STATE   = 0x06
    ENG3_STATE   = 0x07
    TIMESTAMP_LO = 0x08
    TIMESTAMP_HI = 0x09
    IRQ_STICKY   = 0x0A  # {4'b0, eng_irq_sticky[3:0]}
    VERSION      = 0x0B  # 0x14 (MatchWire v1.4; v1.3 returns 0x00)
    UIO_IN       = 0x0C  # live 2-FF synchronized uio_in[7:0]
    EV_CNT_LO    = 0x0D  # hardware ev_bus counter[7:0] (latches [15:8])
    EV_CNT_HI    = 0x0E  # latched hardware ev_bus counter[15:8]


class OutOp:
    HOLD         = 0
    DRIVE_0      = 1
    DRIVE_1      = 2
    HI_Z         = 3
    DRIVE_SR_BIT = 4
    DRIVE_INV_SR = 5
    TOGGLE       = 6
    DRIVE_IN_A   = 7


class OutCOp:
    HOLD    = 0
    DRIVE_0 = 1
    DRIVE_1 = 2
    HI_Z    = 3


class TimerOp:
    AUTO_DEC = 0
    LOAD_T0  = 1
    LOAD_T1  = 2
    PAUSE    = 3


class CntOp:
    HOLD       = 0
    DEC        = 1
    LOAD_N_CFG = 2
    CLEAR      = 3


class SrOp:
    HOLD          = 0
    SHIFT         = 1
    LOAD_TX       = 2
    LOAD_CONST    = 3
    LOAD_TIMER_LO = 4
    LOAD_TIMER_HI = 5
    LOAD_CRC_LO   = 6
    LOAD_CRC_HI   = 7


class FifoOp:
    NONE         = 0
    POP_TX       = 1
    PUSH_RX      = 2
    POP_AND_PUSH = 3


class AuxOp:
    HOLD         = 0
    DEC          = 1
    LOAD_AUX_CFG = 2
    INC          = 3


class CrcOp:
    HOLD        = 0
    STEP_IN_A   = 1
    STEP_SR_BIT = 2
    RESET       = 3


class EvOutOp:
    NONE          = 0
    FIRE_EV0      = 1
    FIRE_EV1      = 2
    FIRE_HOST_IRQ = 3


WHOAMI_MAGIC = 0xA5
VERSION_V14  = 0x14


def pack_key(
    state=None,
    state_mask=None,
    in_a=None,
    in_a_rise=None,
    in_a_fall=None,
    in_b=None,
    in_b_rise=None,
    in_b_fall=None,
    timer_zero=None,
    cnt_zero=None,
    tx_valid=None,
    rx_ready=None,
    sr_bit=None,
    same_bit=None,
    aux_zero=None,
    ev_in=None,
    ev_in_mask=None,
):
    """Return (key_val, key_mask) matching MatchWireDsl.Key.encode."""
    key_val = 0
    key_mask = 0
    if state is None and state_mask is not None:
        raise ValueError("state_mask requires state to be set")
    if state is not None:
        sm = 0x1F if state_mask is None else state_mask
        if state & ~0x1F:
            raise ValueError(f"Field state value {state} out of range for 5 bits")
        if sm & ~0x1F:
            raise ValueError(f"Field state_mask value {sm} out of range for 5 bits")
        key_val |= state & sm
        key_mask |= sm

    fields = (
        (5, 1, in_a),
        (6, 1, in_a_rise),
        (7, 1, in_a_fall),
        (8, 1, in_b),
        (9, 1, in_b_rise),
        (10, 1, in_b_fall),
        (11, 1, timer_zero),
        (12, 1, cnt_zero),
        (13, 1, tx_valid),
        (14, 1, rx_ready),
        (15, 1, sr_bit),
        (16, 1, same_bit),
        (17, 1, aux_zero),
        (18, 2, ev_in),
    )
    if ev_in is None and ev_in_mask is not None:
        raise ValueError("ev_in_mask requires ev_in to be set")
    for shift, width, val in fields:
        if val is not None:
            mask = (1 << width) - 1
            if val & ~mask:
                raise ValueError(f"Field at bit {shift} value {val} out of range for {width} bits")
            if shift == 18 and ev_in_mask is not None:
                if ev_in_mask & ~mask:
                    raise ValueError(f"Field ev_in_mask value {ev_in_mask} out of range for 2 bits")
                key_val |= (val & ev_in_mask) << shift
                key_mask |= ev_in_mask << shift
            else:
                key_val |= (val & mask) << shift
                key_mask |= mask << shift
    return key_val, key_mask


def pack_action(
    next_state,
    out_a=OutOp.HOLD,
    out_b=OutOp.HOLD,
    out_c=OutCOp.HOLD,
    timer=TimerOp.AUTO_DEC,
    cnt=CntOp.HOLD,
    sr=SrOp.HOLD,
    fifo=FifoOp.NONE,
    aux=AuxOp.HOLD,
    crc=CrcOp.HOLD,
    ev_out=EvOutOp.NONE,
):
    """Return 28-bit integer action vector matching MatchWireDsl.Act.encode (which rejects out-of-range
    fields, so this does too instead of silently truncating them)."""
    if not (0 <= next_state < 32):
        raise ValueError("next_state must be 0..31")
    for name, val, width in (("out_a", out_a, 3), ("out_b", out_b, 3), ("out_c", out_c, 2), ("timer", timer, 2),
                             ("cnt", cnt, 2), ("sr", sr, 3), ("fifo", fifo, 2), ("aux", aux, 2), ("crc", crc, 2),
                             ("ev_out", ev_out, 2)):
        if not (0 <= val < (1 << width)):
            raise ValueError(f"{name} value {val} out of range for {width} bits")
    return (
        (next_state & 0x1F)
        | ((out_a & 0x7) << 5)
        | ((out_b & 0x7) << 8)
        | ((out_c & 0x3) << 11)
        | ((timer & 0x3) << 13)
        | ((cnt & 0x3) << 15)
        | ((sr & 0x7) << 17)
        | ((fifo & 0x3) << 20)
        | ((aux & 0x3) << 22)
        | ((crc & 0x3) << 24)
        | ((ev_out & 0x3) << 26)
    )


def pack_rule(key_val=0, key_mask=0, valid=True, **action_kwargs):
    """Return 9 big-endian staging bytes for Host SPI 0x01 WRITE_STAGING."""
    act = pack_action(**action_kwargs)
    v_bit = 1 if valid else 0
    packed = (
        (key_val & 0xFFFFF)
        | ((key_mask & 0xFFFFF) << 20)
        | (v_bit << 40)
        | ((act & 0xFFFFFFF) << 41)
    )
    return [(packed >> (b * 8)) & 0xFF for b in range(8, -1, -1)]


_HEX_CHARS = "0123456789abcdefABCDEF"


def decode_rule_hex(hex_str):
    """Decode an 18-hex-char rule string into 9 big-endian Host SPI staging bytes."""
    if not isinstance(hex_str, str) or len(hex_str) != 18 or any(ch not in _HEX_CHARS for ch in hex_str):
        raise ValueError("Rule hex string must be exactly 18 hex characters (9 bytes)")
    return [int(hex_str[i : i + 2], 16) for i in range(0, 18, 2)]


def load_bitstream_bundle(path="host/verified_bitstreams.json"):
    """Load and validate a verified bitstream bundle emitted by EmitBitstreams."""
    try:
        fh = open(path, "r", encoding="utf-8")
    except TypeError:
        fh = open(path, "r")
    with fh:
        bundle = json.load(fh)
    if bundle.get("schema_version") != 1 or "protocols" not in bundle:
        raise ValueError("Unsupported or malformed MatchWire bitstream bundle")
    return bundle


def extract_protocol_rules(bundle, protocol_id, allow_unverified=False):
    """Return (rules_bytes_list, metadata_dict) for a protocol in a loaded bundle."""
    protocols = bundle.get("protocols", {})
    if protocol_id not in protocols:
        raise KeyError(f"Protocol '{protocol_id}' not found in bitstream bundle")
    meta = protocols[protocol_id]
    if not allow_unverified and not meta.get("verified_strict", False):
        raise ValueError(f"Refusing to load unverified protocol '{protocol_id}'")
    rules = [decode_rule_hex(h) for h in meta["rules_hex"]]
    if len(rules) != meta.get("rule_count"):
        raise ValueError(f"Rule count mismatch for '{protocol_id}'")
    return rules, meta


def uart_tx_rules():
    """7-rule 8N1 UART TX table matching Protocols.uartTxRules()."""
    IDLE, START, DATA, STOP = 0, 1, 2, 3
    return [
        pack_rule(*pack_key(state=IDLE, tx_valid=1), next_state=START, out_a=OutOp.DRIVE_0, timer=TimerOp.LOAD_T0, sr=SrOp.LOAD_TX, fifo=FifoOp.POP_TX, cnt=CntOp.LOAD_N_CFG),
        pack_rule(*pack_key(state=IDLE), next_state=IDLE, out_a=OutOp.DRIVE_1),
        pack_rule(*pack_key(state=START, timer_zero=1), next_state=DATA, out_a=OutOp.DRIVE_SR_BIT, timer=TimerOp.LOAD_T0),
        pack_rule(*pack_key(state=DATA, timer_zero=1, cnt_zero=0), next_state=DATA, out_a=OutOp.DRIVE_SR_BIT, timer=TimerOp.LOAD_T0, cnt=CntOp.DEC, sr=SrOp.SHIFT),
        pack_rule(*pack_key(state=DATA, timer_zero=1, cnt_zero=1), next_state=STOP, out_a=OutOp.DRIVE_1, timer=TimerOp.LOAD_T0),
        pack_rule(*pack_key(state=STOP, timer_zero=1, tx_valid=1), next_state=START, out_a=OutOp.DRIVE_0, timer=TimerOp.LOAD_T0, sr=SrOp.LOAD_TX, fifo=FifoOp.POP_TX, cnt=CntOp.LOAD_N_CFG),
        pack_rule(*pack_key(state=STOP, timer_zero=1), next_state=IDLE, out_a=OutOp.DRIVE_1),
    ]


def spi_mode0_rules():
    """7-rule SPI Mode 0 Master table matching Protocols.spiMasterRules(false). CS_N stays low while
    the TX FIFO has bytes."""
    IDLE, SCLK_LO, SCLK_HI, CS_HOLD = 0, 1, 2, 3
    return [
        pack_rule(*pack_key(state=IDLE, tx_valid=1), next_state=SCLK_LO, out_a=OutOp.DRIVE_SR_BIT, out_b=OutOp.DRIVE_0, out_c=OutCOp.DRIVE_0, timer=TimerOp.LOAD_T0, cnt=CntOp.LOAD_N_CFG, sr=SrOp.LOAD_TX, fifo=FifoOp.POP_TX),
        pack_rule(*pack_key(state=IDLE), next_state=IDLE, out_b=OutOp.DRIVE_0, out_c=OutCOp.DRIVE_1),
        pack_rule(*pack_key(state=SCLK_LO, timer_zero=1), next_state=SCLK_HI, out_b=OutOp.DRIVE_1, timer=TimerOp.LOAD_T0),
        pack_rule(*pack_key(state=SCLK_HI, timer_zero=1, cnt_zero=0), next_state=SCLK_LO, out_a=OutOp.DRIVE_SR_BIT, out_b=OutOp.DRIVE_0, timer=TimerOp.LOAD_T0, cnt=CntOp.DEC, sr=SrOp.SHIFT),
        pack_rule(*pack_key(state=SCLK_HI, timer_zero=1, cnt_zero=1), next_state=CS_HOLD, out_b=OutOp.DRIVE_0, timer=TimerOp.LOAD_T0, sr=SrOp.SHIFT, fifo=FifoOp.PUSH_RX),
        pack_rule(*pack_key(state=CS_HOLD, timer_zero=1, tx_valid=1), next_state=SCLK_LO, out_a=OutOp.DRIVE_SR_BIT, timer=TimerOp.LOAD_T0, cnt=CntOp.LOAD_N_CFG, sr=SrOp.LOAD_TX, fifo=FifoOp.POP_TX),
        pack_rule(*pack_key(state=CS_HOLD, timer_zero=1, tx_valid=0), next_state=IDLE, out_c=OutCOp.DRIVE_1),
    ]


def i2c_master_bidir_1x48_rules():
    """44-rule bidirectional 1x48 I2C Master table matching Protocols.i2cMasterBidir1x48Rules().
    On a NACK it raises the IRQ, drops everything left in the TX FIFO (including any transfer queued after
    this one) and sends STOP. START hold, repeated-START setup, STOP setup and the bus-free time after
    STOP are each 2 * (T0 + 1) cycles, counted with outC as a phase bit."""
    IDLE, START_HOLD = 0, 1
    TX_SCL_LO, TX_BIT_LOW, TX_BIT_WAIT_SCL, TX_BIT_HIGH = 2, 3, 4, 5
    TX_ACK_SCL_LO, TX_ACK_LOW, TX_ACK_WAIT_SCL, TX_ACK_HIGH = 6, 7, 8, 9
    RSTART_SCL_LO, RSTART_LOW, RSTART_WAIT_SCL, RSTART_HOLD = 10, 11, 12, 13
    RX_SCL_LO, RX_BIT_LOW, RX_BIT_WAIT_SCL, RX_BIT_HIGH = 14, 15, 16, 17
    MACK_SCL_LO, MACK_LOW, MACK_WAIT_SCL, MACK_HIGH = 18, 19, 20, 21
    STOP_0, STOP_1, STOP_WAIT_SCL = 22, 23, 24
    NACK_DRAIN = 25
    RSTART_SETUP, STOP_SETUP, BUS_FREE = 26, 27, 28

    return [
        pack_rule(*pack_key(state=IDLE, tx_valid=1), next_state=START_HOLD, out_a=OutOp.DRIVE_0, out_b=OutOp.HI_Z, out_c=OutCOp.DRIVE_0, timer=TimerOp.LOAD_T0, cnt=CntOp.LOAD_N_CFG, sr=SrOp.LOAD_TX, fifo=FifoOp.POP_TX, aux=AuxOp.LOAD_AUX_CFG),
        pack_rule(*pack_key(state=IDLE), next_state=IDLE, out_a=OutOp.HI_Z, out_b=OutOp.HI_Z, out_c=OutCOp.DRIVE_0),
        pack_rule(*pack_key(state=START_HOLD, timer_zero=1, same_bit=0), next_state=START_HOLD, out_c=OutCOp.DRIVE_1, timer=TimerOp.LOAD_T0),
        pack_rule(*pack_key(state=START_HOLD, timer_zero=1, same_bit=1), next_state=TX_SCL_LO, out_a=OutOp.HOLD, out_b=OutOp.DRIVE_0, out_c=OutCOp.DRIVE_0, timer=TimerOp.LOAD_T0),
        pack_rule(*pack_key(state=TX_SCL_LO, timer_zero=1), next_state=TX_BIT_LOW, out_a=OutOp.DRIVE_SR_BIT, timer=TimerOp.LOAD_T0),
        pack_rule(*pack_key(state=TX_BIT_LOW, timer_zero=1), next_state=TX_BIT_WAIT_SCL, out_b=OutOp.HI_Z, timer=TimerOp.LOAD_T1),
        pack_rule(*pack_key(state=TX_BIT_WAIT_SCL, timer_zero=1, in_b=1), next_state=TX_BIT_HIGH, timer=TimerOp.LOAD_T0),
        pack_rule(*pack_key(state=TX_BIT_HIGH, timer_zero=1, cnt_zero=0), next_state=TX_SCL_LO, out_a=OutOp.HOLD, out_b=OutOp.DRIVE_0, timer=TimerOp.LOAD_T0, cnt=CntOp.DEC, sr=SrOp.SHIFT),
        pack_rule(*pack_key(state=TX_BIT_HIGH, timer_zero=1, cnt_zero=1), next_state=TX_ACK_SCL_LO, out_a=OutOp.HOLD, out_b=OutOp.DRIVE_0, timer=TimerOp.LOAD_T0),
        pack_rule(*pack_key(state=TX_ACK_SCL_LO, timer_zero=1), next_state=TX_ACK_LOW, out_a=OutOp.HI_Z, timer=TimerOp.LOAD_T0),
        pack_rule(*pack_key(state=TX_ACK_LOW, timer_zero=1), next_state=TX_ACK_WAIT_SCL, out_b=OutOp.HI_Z, timer=TimerOp.LOAD_T1),
        pack_rule(*pack_key(state=TX_ACK_WAIT_SCL, timer_zero=1, in_b=1), next_state=TX_ACK_HIGH, timer=TimerOp.LOAD_T0),
        pack_rule(*pack_key(state=TX_ACK_HIGH, timer_zero=1, in_a=0, same_bit=0, tx_valid=1), next_state=TX_SCL_LO, out_a=OutOp.HOLD, out_b=OutOp.DRIVE_0, timer=TimerOp.LOAD_T0, cnt=CntOp.LOAD_N_CFG, sr=SrOp.LOAD_TX, fifo=FifoOp.POP_TX),
        pack_rule(*pack_key(state=TX_ACK_HIGH, timer_zero=1, in_a=0, same_bit=0, tx_valid=0, aux_zero=0), next_state=RSTART_SCL_LO, out_a=OutOp.HOLD, out_b=OutOp.DRIVE_0, timer=TimerOp.LOAD_T0),
        pack_rule(*pack_key(state=TX_ACK_HIGH, timer_zero=1, in_a=0, same_bit=0, tx_valid=0, aux_zero=1), next_state=STOP_0, out_a=OutOp.HOLD, out_b=OutOp.DRIVE_0, timer=TimerOp.LOAD_T0),
        pack_rule(*pack_key(state=TX_ACK_HIGH, timer_zero=1, in_a=0, same_bit=1), next_state=RX_SCL_LO, out_a=OutOp.HOLD, out_b=OutOp.DRIVE_0, timer=TimerOp.LOAD_T0, cnt=CntOp.LOAD_N_CFG),
        pack_rule(*pack_key(state=TX_ACK_HIGH, timer_zero=1, in_a=1), next_state=NACK_DRAIN, out_a=OutOp.HOLD, out_b=OutOp.DRIVE_0, timer=TimerOp.LOAD_T0, ev_out=EvOutOp.FIRE_HOST_IRQ),
        pack_rule(*pack_key(state=RSTART_SCL_LO, timer_zero=1), next_state=RSTART_LOW, out_a=OutOp.HI_Z, timer=TimerOp.LOAD_T0),
        pack_rule(*pack_key(state=RSTART_LOW, timer_zero=1), next_state=RSTART_WAIT_SCL, out_b=OutOp.HI_Z, timer=TimerOp.LOAD_T1),
        pack_rule(*pack_key(state=RSTART_WAIT_SCL, timer_zero=1, in_b=1), next_state=RSTART_SETUP, out_c=OutCOp.DRIVE_0, timer=TimerOp.LOAD_T0),
        pack_rule(*pack_key(state=RSTART_SETUP, timer_zero=1, same_bit=0), next_state=RSTART_SETUP, out_c=OutCOp.DRIVE_1, timer=TimerOp.LOAD_T0),
        pack_rule(*pack_key(state=RSTART_SETUP, timer_zero=1, same_bit=1), next_state=RSTART_HOLD, out_a=OutOp.DRIVE_0, out_c=OutCOp.DRIVE_0, timer=TimerOp.LOAD_T0, cnt=CntOp.LOAD_N_CFG, sr=SrOp.LOAD_CONST, aux=AuxOp.DEC),
        pack_rule(*pack_key(state=RSTART_HOLD, timer_zero=1, same_bit=0), next_state=RSTART_HOLD, out_c=OutCOp.DRIVE_1, timer=TimerOp.LOAD_T0),
        pack_rule(*pack_key(state=RSTART_HOLD, timer_zero=1, same_bit=1), next_state=TX_SCL_LO, out_a=OutOp.HOLD, out_b=OutOp.DRIVE_0, timer=TimerOp.LOAD_T0),
        pack_rule(*pack_key(state=RX_SCL_LO, timer_zero=1), next_state=RX_BIT_LOW, out_a=OutOp.HI_Z, timer=TimerOp.LOAD_T0),
        pack_rule(*pack_key(state=RX_BIT_LOW, timer_zero=1), next_state=RX_BIT_WAIT_SCL, out_b=OutOp.HI_Z, timer=TimerOp.LOAD_T1),
        pack_rule(*pack_key(state=RX_BIT_WAIT_SCL, timer_zero=1, in_b=1), next_state=RX_BIT_HIGH, timer=TimerOp.LOAD_T0),
        pack_rule(*pack_key(state=RX_BIT_HIGH, timer_zero=1, cnt_zero=0), next_state=RX_SCL_LO, out_a=OutOp.HI_Z, out_b=OutOp.DRIVE_0, timer=TimerOp.LOAD_T0, cnt=CntOp.DEC, sr=SrOp.SHIFT),
        pack_rule(*pack_key(state=RX_BIT_HIGH, timer_zero=1, cnt_zero=1), next_state=MACK_SCL_LO, out_a=OutOp.HOLD, out_b=OutOp.DRIVE_0, timer=TimerOp.LOAD_T0, sr=SrOp.SHIFT, fifo=FifoOp.PUSH_RX),
        pack_rule(*pack_key(state=MACK_SCL_LO, timer_zero=1, aux_zero=0), next_state=MACK_LOW, out_a=OutOp.DRIVE_0, timer=TimerOp.LOAD_T0),
        pack_rule(*pack_key(state=MACK_SCL_LO, timer_zero=1, aux_zero=1), next_state=MACK_LOW, out_a=OutOp.HI_Z, timer=TimerOp.LOAD_T0),
        pack_rule(*pack_key(state=MACK_LOW, timer_zero=1), next_state=MACK_WAIT_SCL, out_b=OutOp.HI_Z, timer=TimerOp.LOAD_T1),
        pack_rule(*pack_key(state=MACK_WAIT_SCL, timer_zero=1, in_b=1), next_state=MACK_HIGH, timer=TimerOp.LOAD_T0),
        pack_rule(*pack_key(state=MACK_HIGH, timer_zero=1, aux_zero=0), next_state=RX_SCL_LO, out_a=OutOp.HOLD, out_b=OutOp.DRIVE_0, timer=TimerOp.LOAD_T0, cnt=CntOp.LOAD_N_CFG, aux=AuxOp.DEC),
        pack_rule(*pack_key(state=MACK_HIGH, timer_zero=1, aux_zero=1), next_state=STOP_0, out_a=OutOp.HOLD, out_b=OutOp.DRIVE_0, timer=TimerOp.LOAD_T0),
        pack_rule(*pack_key(state=STOP_0, timer_zero=1), next_state=STOP_1, out_a=OutOp.DRIVE_0, timer=TimerOp.LOAD_T0),
        pack_rule(*pack_key(state=STOP_1, timer_zero=1), next_state=STOP_WAIT_SCL, out_b=OutOp.HI_Z, timer=TimerOp.LOAD_T1),
        pack_rule(*pack_key(state=STOP_WAIT_SCL, timer_zero=1, in_b=1), next_state=STOP_SETUP, out_c=OutCOp.DRIVE_0, timer=TimerOp.LOAD_T0),
        pack_rule(*pack_key(state=STOP_SETUP, timer_zero=1, same_bit=0), next_state=STOP_SETUP, out_c=OutCOp.DRIVE_1, timer=TimerOp.LOAD_T0),
        pack_rule(*pack_key(state=STOP_SETUP, timer_zero=1, same_bit=1), next_state=BUS_FREE, out_a=OutOp.HI_Z, out_b=OutOp.HI_Z, out_c=OutCOp.DRIVE_0, timer=TimerOp.LOAD_T0),
        pack_rule(*pack_key(state=BUS_FREE, timer_zero=1, same_bit=0), next_state=BUS_FREE, out_c=OutCOp.DRIVE_1, timer=TimerOp.LOAD_T0),
        pack_rule(*pack_key(state=BUS_FREE, timer_zero=1, same_bit=1), next_state=IDLE, out_a=OutOp.HI_Z, out_b=OutOp.HI_Z, out_c=OutCOp.DRIVE_0),
        # NACK: drop the rest of this transfer (SCL held low), then STOP
        pack_rule(*pack_key(state=NACK_DRAIN, tx_valid=1), next_state=NACK_DRAIN, fifo=FifoOp.POP_TX),
        pack_rule(*pack_key(state=NACK_DRAIN, tx_valid=0), next_state=STOP_0, timer=TimerOp.LOAD_T0),
    ]


class MatchWireHost:
    """Thin synchronous Host SPI controller wrapper for RP2040 / FT232H / mock tests."""

    def __init__(self, spi_xfer):
        self._xfer = spi_xfer

    def write_cfg(self, addr, *values):
        return self._xfer([SpiCmd.WRITE_CFG, addr & 0xFF] + [v & 0xFF for v in values])

    def read_status(self, idx):
        return self._xfer([SpiCmd.READ_STATUS, idx & 0xFF, 0x00])[-1]

    def whoami(self):
        return self.read_status(StatusIdx.WHOAMI)

    def read_timestamp(self):
        """Hardware-atomic 16-bit timestamp read via MatchWire v1.2 spiTsHiLatch.

        Reading StatusIdx.TIMESTAMP_LO (0x08) raises statusRdEn in HostSpiSlave and
        atomically latches timestamp[15:8] into spiTsHiLatch inside MatchWireTop.
        Reading StatusIdx.TIMESTAMP_HI (0x09) returns that latched upper byte,
        eliminating 0x..FF -> 0x..00 rollover tearing in exactly 2 SPI reads.
        Note: reverting to tapeout-v1.0-baseline silicon (without spiTsHiLatch)
        requires a software hi -> lo -> hi retry loop.
        """
        lo = self.read_status(StatusIdx.TIMESTAMP_LO) & 0xFF
        hi = self.read_status(StatusIdx.TIMESTAMP_HI) & 0xFF
        return (hi << 8) | lo

    def set_run_merge(self, run_mask=0, merge_01=False, merge_23=False, merge_all=False):
        """Write RUN_MERGE. Hardware only enables 1x48 when merge_01, merge_23 AND merge_all
        are all set (BankGanging: gAll = mergeAll && merge01 && merge23), so merge_all=True
        implies both pair merges."""
        if merge_all:
            merge_01 = True
            merge_23 = True
        val = (
            (run_mask & 0x0F)
            | ((1 if merge_01 else 0) << 4)
            | ((1 if merge_23 else 0) << 5)
            | ((1 if merge_all else 0) << 6)
        )
        self.write_cfg(CfgAddr.RUN_MERGE, val)

    def commit_rule(self, rule_idx, rule_bytes):
        if not (0 <= rule_idx <= 0x3F):
            raise ValueError("rule_idx must be 0..63")
        if len(rule_bytes) != 9:
            raise ValueError("rule_bytes must be 9 bytes")
        self._xfer([SpiCmd.WRITE_STAGING] + list(rule_bytes))
        self._xfer([SpiCmd.COMMIT_RULE, rule_idx])

    def load_program(self, bank, rules, rules_per_bank=12, min_banks=None):
        if not (1 <= rules_per_bank <= 16):
            raise ValueError("rules_per_bank must be 1..16")
        if min_banks not in (None, 1, 2, 4):
            raise ValueError("min_banks must be None, 1, 2, or 4")
        if len(rules) > 4 * rules_per_bank:
            raise ValueError(f"Program has {len(rules)} rules, exceeding max chip capacity {4 * rules_per_bank}")
        raw_banks = (max(1, len(rules)) + rules_per_bank - 1) // rules_per_bank
        num_banks = 4 if raw_banks == 3 else raw_banks
        if min_banks is not None and min_banks > num_banks:
            num_banks = min_banks
        if num_banks == 1 and bank not in (0, 1, 2, 3):
            raise ValueError("1-bank program requires starting bank in {0, 1, 2, 3}")
        if num_banks == 2 and bank not in (0, 2):
            raise ValueError("2-bank ganged program requires starting bank 0 or 2")
        if num_banks == 4 and bank != 0:
            raise ValueError("4-bank ganged program requires starting bank 0")
        for i, r in enumerate(rules):
            target_bank = bank + (i // rules_per_bank)
            slot = i % rules_per_bank
            self.commit_rule((target_bank << 4) | slot, r)
        blank = pack_rule(valid=False, next_state=0)
        for i in range(len(rules), num_banks * rules_per_bank):
            target_bank = bank + (i // rules_per_bank)
            slot = i % rules_per_bank
            self.commit_rule((target_bank << 4) | slot, blank)

    def load_verified_protocol(self, bank, bundle, protocol_id, rules_per_bank=12):
        """Load a strict-verified protocol bitstream with bank-ganging alignment checks."""
        rules, meta = extract_protocol_rules(bundle, protocol_id)
        banks_req = meta["banks_required"]
        if banks_req not in (1, 2, 4):
            raise ValueError(f"Invalid banks_required={banks_req} for protocol '{protocol_id}'")
        if banks_req == 1 and bank not in (0, 1, 2, 3):
            raise ValueError("1-bank protocol requires starting bank in {0, 1, 2, 3}")
        if banks_req == 2 and bank not in (0, 2):
            raise ValueError("2-bank ganged protocol requires starting bank 0 or 2")
        if banks_req == 4 and bank != 0:
            raise ValueError("4-bank ganged protocol requires starting bank 0")
        self.load_program(bank, rules, rules_per_bank=rules_per_bank, min_banks=banks_req)
        return meta

    def configure_engine(
        self,
        engine_idx,
        t0=0,
        t1=0,
        n_cfg=7,
        aux_cfg=0,
        const_cfg=0,
        in_a_sel=13,
        in_b_sel=13,
        ev_in0=0,
        ev_in1=0,
        ts_capture=False,
        msb_first=False,
        wdog_limit=0,
    ):
        """Burst-write all 10 configuration bytes for an engine (OFF_T0_LO..OFF_WDOG_HI)."""
        if not (0 <= t0 <= 0xFFFF):
            raise ValueError("t0 must be 0..65535")
        if not (0 <= t1 <= 0xFFFF):
            raise ValueError("t1 must be 0..65535")
        if not (0 <= wdog_limit <= 0xFFFF):
            raise ValueError("wdog_limit must be 0..65535")
        payload = [
            t0 & 0xFF,
            (t0 >> 8) & 0xFF,
            t1 & 0xFF,
            (t1 >> 8) & 0xFF,
            (n_cfg & 0x0F) | ((aux_cfg & 0x0F) << 4),
            const_cfg & 0xFF,
            (in_a_sel & 0x0F) | ((in_b_sel & 0x0F) << 4),
            (ev_in0 & 0x07)
            | ((ev_in1 & 0x07) << 3)
            | ((1 if ts_capture else 0) << 6)
            | ((1 if msb_first else 0) << 7),
            wdog_limit & 0xFF,
            (wdog_limit >> 8) & 0xFF,
        ]
        self.write_cfg(CfgAddr.eng(engine_idx, CfgAddr.OFF_T0_LO), *payload)

    def apply_verified_setup(
        self,
        engine_idx,
        meta,
        t0=None,
        t1=None,
        n_cfg=None,
        aux_cfg=None,
        const_cfg=None,
        msb_first=None,
        in_a_sel=13,
        in_b_sel=13,
        ev_in0=0,
        ev_in1=0,
        wdog_limit=None,
        write_crc=True,
    ):
        """Write the engine registers a bundle program expects, from its "setup" block.

        `meta` is the metadata dict returned by extract_protocol_rules / load_verified_protocol.
        Arguments left as None fall back to the bundle: t0/t1 to the timer values the verifier checked
        (a ValueError if the program reloads that timer and the bundle leaves it open; pass your own
        for a real bit rate), the rest to the setup block (0 / False if it leaves them open).
        Values the bundle marks as the user's choice (see setup["notes"]) should be passed in.
        Writes all ten engine config bytes, MATCH_MODE, and the global CRC registers when the
        program uses the CRC unit (write_crc=False skips that, since the CRC is shared by all engines).
        Does not touch pin routing, EV_PIN_SEL or the open-drain mask.
        """
        setup = meta.get("setup")
        if setup is None:
            raise ValueError("Bundle entry has no 'setup' block (emitted by an older EmitBitstreams)")

        crc_ctrl = setup.get("crc_ctrl")
        if crc_ctrl is not None and (crc_ctrl & 0x08) and engine_idx != 0:
            raise ValueError("CRC-32 mode (crc_ctrl bit 3) is only implemented on Engine 0")

        def pick(arg, key):
            if arg is not None:
                return arg
            value = setup.get(key)
            return 0 if value is None else value

        # A program that reloads a timer needs a real T0/T1: the bundle only has them when the
        # verifier checked fixed values, and writing 0 silently breaks timed programs.
        loads = {
            (val >> (41 + 13)) & 0x3
            for h in meta.get("rules_hex", [])
            for val in (int(h, 16),)
            if ((val >> 40) & 1) == 1
        } if "rules_hex" in meta else set()
        for name, arg, key, op in (("t0", t0, "t0", 1), ("t1", t1, "t1", 2)):
            if arg is None and meta.get(key) is None and op in loads:
                raise ValueError(
                    f"this program reloads {name.upper()} but the bundle has no value for it: pass {name}= (see setup['notes'] for what it sets)"
                )
        wdog = wdog_limit if wdog_limit is not None else int(meta.get("wdog_limit") or 0)
        self.configure_engine(
            engine_idx,
            t0=t0 if t0 is not None else (meta.get("t0") or 0),
            t1=t1 if t1 is not None else (meta.get("t1") or 0),
            n_cfg=pick(n_cfg, "n_cfg"),
            aux_cfg=pick(aux_cfg, "aux_cfg"),
            const_cfg=pick(const_cfg, "const_cfg"),
            in_a_sel=in_a_sel,
            in_b_sel=in_b_sel,
            ev_in0=ev_in0,
            ev_in1=ev_in1,
            ts_capture=bool(setup.get("ts_capture", False)),
            msb_first=bool(pick(msb_first, "msb_first")),
            wdog_limit=wdog,
        )
        self.set_match_mode(
            engine_idx,
            sr_eq_mode=bool(meta.get("sr_eq_mode", False)),
            sr_eq_7bit=bool(meta.get("sr_eq_7bit", False)),
            nrzi_rx_mode=bool(meta.get("nrzi_rx_mode", False)),
            phase_key_mode=bool(meta.get("phase_key_mode", False)),
        )
        poly, ctrl = setup.get("crc_poly"), setup.get("crc_ctrl")
        if write_crc and poly is not None:
            ctrl = 0 if ctrl is None else ctrl
            self.write_cfg(CfgAddr.CRC_POLY_LO, poly & 0xFF, (poly >> 8) & 0xFF, ctrl & 0x0F)
        elif write_crc and ctrl is not None:
            # CRC-32 mode uses a fixed polynomial, so leave the shared CRC-16 polynomial alone.
            self.write_cfg(CfgAddr.CRC_CTRL, ctrl & 0x0F)

    def set_match_mode(
        self, engine_idx, sr_eq_mode=False, sr_eq_7bit=False, nrzi_rx_mode=False, phase_key_mode=False
    ):
        """Configure per-engine OFF_MATCH_MODE ([0]=sr_eq, [1]=7bit_addr, [2]=nrzi_rx, [3]=phase_key)."""
        val = (
            (1 if sr_eq_mode else 0)
            | ((1 if sr_eq_7bit else 0) << 1)
            | ((1 if nrzi_rx_mode else 0) << 2)
            | ((1 if phase_key_mode else 0) << 3)
        )
        self.write_cfg(CfgAddr.eng(engine_idx, CfgAddr.OFF_MATCH_MODE), val)

    def route_uio_out(self, pin_idx, src_sel):
        if not (0 <= pin_idx < 8):
            raise ValueError("uio pin_idx must be 0..7")
        if not (0 <= src_sel <= 15):
            raise ValueError("uio src_sel must be 0..15")
        self.write_cfg(CfgAddr.UIO_OUT_SEL0 + pin_idx, src_sel)

    def route_uo_out(self, pin_idx, src_sel):
        if not (0 <= pin_idx < 6):
            raise ValueError("uo_out pin_idx must be 0..5 (physical uo_out[2..7])")
        if not (0 <= src_sel <= 15):
            raise ValueError("uo_out src_sel must be 0..15")
        self.write_cfg(CfgAddr.UO_OUT_SEL0 + pin_idx, src_sel)

    def set_open_drain_mask(self, mask):
        self.write_cfg(CfgAddr.OD_MASK, mask & 0xFF)

    def set_crc(self, poly=0x1021, init_ones=False, xorout=False, reflect=False, crc32_mode=False):
        """Configure shared CRC polynomial and v1.3 CRC_CTRL flags (crc_32_mode applies to E0)."""
        ctrl = (
            (1 if init_ones else 0)
            | ((1 if xorout else 0) << 1)
            | ((1 if reflect else 0) << 2)
            | ((1 if crc32_mode else 0) << 3)
        )
        self.write_cfg(CfgAddr.CRC_POLY_LO, poly & 0xFF, (poly >> 8) & 0xFF, ctrl)

    def clear_sticky(self):
        self.write_cfg(CfgAddr.CLEAR_STICKY, 1)

    def read_fifo_flags(self):
        val = self.read_status(StatusIdx.FIFO_FLAGS)
        return (val >> 4) & 0x0F, val & 0x0F

    def read_sticky_err(self):
        return self.read_status(StatusIdx.STICKY_ERR)

    def read_run_wdog(self):
        return self.read_status(StatusIdx.RUN_WDOG)

    def push_tx(self, engine_idx, payload):
        if not (0 <= engine_idx < 4):
            raise ValueError("engine_idx must be 0..3")
        self._xfer([SpiCmd.PUSH_TX, engine_idx] + [b & 0xFF for b in payload])

    def pop_rx(self, engine_idx):
        if not (0 <= engine_idx < 4):
            raise ValueError("engine_idx must be 0..3")
        return self._xfer([SpiCmd.POP_RX, engine_idx, 0x00])[-1]

    def pop_rx_burst(self, engine_idx, count):
        """Pop `count` bytes in one streaming SPI POP_RX transaction (cs_n held low)."""
        if not (0 <= engine_idx < 4):
            raise ValueError("engine_idx must be 0..3")
        if count <= 0:
            return []
        if count == 1:
            return [self.pop_rx(engine_idx)]
        cmd = [SpiCmd.POP_RX, engine_idx] + [0x01] * (count - 1) + [0x00]
        return list(self._xfer(cmd)[2:])

    def version(self):
        return self.read_status(StatusIdx.VERSION)

    def read_irq_sticky(self):
        return self.read_status(StatusIdx.IRQ_STICKY) & 0x0F

    def clear_irq(self, mask=0x0F):
        self.write_cfg(CfgAddr.CLEAR_IRQ, mask & 0x0F)

    def flush_fifo(self, tx_mask=0, rx_mask=0):
        self.write_cfg(CfgAddr.FLUSH_FIFO, (tx_mask & 0x0F) | ((rx_mask & 0x0F) << 4))

    def read_uio_in(self):
        return self.read_status(StatusIdx.UIO_IN)

    def set_ev_pin_sel(self, engine_idx, ev0_pin=13, ev1_pin=13):
        """Route external syncPins (0..12) or evBus (13..15) onto ev_in[1:0] (v1.4)."""
        if not (0 <= ev0_pin <= 15) or not (0 <= ev1_pin <= 15):
            raise ValueError("ev_pin_sel values must be 0..15")
        self.write_cfg(
            CfgAddr.eng(engine_idx, CfgAddr.OFF_EV_PIN_SEL),
            ev0_pin | (ev1_pin << 4),
        )

    def configure_ev_counter(self, ev_ch=0, enable=True, clear=False):
        val = (ev_ch & 0x07) | ((1 if enable else 0) << 3) | ((1 if clear else 0) << 7)
        self.write_cfg(CfgAddr.EV_CNT_CTRL, val)

    def read_ev_count(self):
        lo = self.read_status(StatusIdx.EV_CNT_LO) & 0xFF
        hi = self.read_status(StatusIdx.EV_CNT_HI) & 0xFF
        return (hi << 8) | lo
