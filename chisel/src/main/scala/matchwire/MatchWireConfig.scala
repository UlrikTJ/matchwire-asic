package matchwire

case class MatchWireParams(
  numBanks: Int = 4,
  rulesPerBank: Int = 12,
  fifoDepth: Int = 4
) {
  require(numBanks == 1 || numBanks == 2 || numBanks == 4, "numBanks must be 1, 2, or 4")
  require(rulesPerBank >= 2 && rulesPerBank <= 16, "rulesPerBank must be between 2 and 16")
  require(fifoDepth >= 2 && (fifoDepth & (fifoDepth - 1)) == 0, "fifoDepth must be power of 2")
}

object MatchWireSpec {
  val KeyWidth    = 20
  val ActionWidth = 28
  val RuleWidth   = 69 // keyVal[19:0] + keyMask[39:20] + valid[40] + action[68:41]

  val WhoAmIMagic  = 0xa5
  val VersionMagic = 0x14

  object OutOp {
    val Hold       = 0
    val Drive0     = 1
    val Drive1     = 2
    val HiZ        = 3
    val DriveSrBit = 4
    val DriveInvSr = 5
    val Toggle     = 6
    val DriveInA   = 7
  }

  object OutCOp {
    val Hold   = 0
    val Drive0 = 1
    val Drive1 = 2
    val HiZ    = 3
  }

  object TimerOp {
    val AutoDec = 0
    val LoadT0  = 1
    val LoadT1  = 2
    val Pause   = 3
  }

  object CntOp {
    val Hold     = 0
    val Dec      = 1
    val LoadNCfg = 2
    val Clear    = 3
  }

  object SrOp {
    val Hold        = 0
    val Shift       = 1
    val LoadTx      = 2
    val LoadConst   = 3
    val LoadTimerLo = 4
    val LoadTimerHi = 5
    val LoadCrcLo   = 6
    val LoadCrcHi   = 7
  }

  object FifoOp {
    val None       = 0
    val PopTx      = 1
    val PushRx     = 2
    val PopAndPush = 3
  }

  object AuxOp {
    val Hold       = 0
    val Dec        = 1
    val LoadAuxCfg = 2
    val Inc        = 3
  }

  object CrcOp {
    val Hold      = 0
    val StepInA   = 1
    val StepSrBit = 2
    val Reset     = 3
  }

  object EvOutOp {
    val None        = 0
    val FireEv0     = 1
    val FireEv1     = 2
    val FireHostIrq = 3
  }

  object SpiCmd {
    val WriteStaging = 0x01
    val CommitRule   = 0x02
    val WriteCfg     = 0x03
    val ReadStatus   = 0x04
    val PushTx       = 0x05
    val PopRx        = 0x06
  }

  object CfgAddr {
    val RunMerge     = 0x00 // [3:0]=run_en, [4]=merge_01, [5]=merge_23, [6]=merge_all
    val OdMask       = 0x01 // [7:0]=od_mask
    val CrcPolyLo    = 0x02
    val CrcPolyHi    = 0x03
    val CrcCtrl      = 0x04 // [0]=crc_init_ones, [1]=crc_xorout, [2]=crc_reflect, [3]=crc_32_mode (E0 only)
    val IrqEn        = 0x05 // [0]=rx_irq_en, [1]=eng_irq_en, [2]=wdog_irq_en
    val ClearSticky  = 0x06 // write any value to clear sticky faults/overflows/underflows
    val ClearIrq     = 0x07 // W1C [3:0]: clear sticky engine IRQ bits
    val FlushFifo    = 0x08 // [3:0]=flush TX FIFO, [7:4]=flush RX FIFO (1-cycle pulse)
    val EvCntCtrl    = 0x09 // [2:0]=evBus ch (0..7), [3]=enable, [7]=clear counter
    val UioOutSel0   = 0x10 // 0x10..0x17: uio[0..7] source select (0..11 engine, 12=0, 13=1, 14..15=HiZ)
    val UoOutSel0    = 0x18 // 0x18..0x1D: uo_out[2..7] source select
    val EngBase      = 0x40 // 0x40 + e * 0x10
    val EngStride    = 0x10

    // Per-engine offsets
    val OffT0Lo      = 0x00
    val OffT0Hi      = 0x01
    val OffT1Lo      = 0x02
    val OffT1Hi      = 0x03
    val OffCntAuxCfg = 0x04 // [3:0]=N_cfg, [7:4]=AUX_cfg
    val OffConstCfg  = 0x05 // [7:0]=CONST_cfg
    val OffInMux     = 0x06 // [3:0]=inA_sel, [7:4]=inB_sel
    val OffCtrlEv    = 0x07 // [2:0]=ev_in0_sel, [5:3]=ev_in1_sel, [6]=ts_capture_mode, [7]=msb_first
    val OffWdogLo    = 0x08
    val OffWdogHi    = 0x09
    val OffMatchMode = 0x0a // [0]=sr_eq_mode (Key[14]=sr==constCfg), [1]=sr_eq_7bit (ignore bit 0), [2]=nrzi_rx_mode, [3]=phase_key_mode (Key[16]=outCValReg)
    val OffEvPinSel  = 0x0b // [3:0]=ev_in0 pin sel (0..12=ext pin, 13..15=evBus), [7:4]=ev_in1 pin sel
  }

  object StatusIdx {
    val RunWdog     = 0x00 // {wdog_fault[3:0], run_en[3:0]}
    val FifoFlags   = 0x01 // {rx_valid[3:0], tx_ready[3:0]}
    val StickyErr   = 0x02 // {write_locked_err, 3'b0, fifo_err[3:0]}
    val Eng0State   = 0x03 // {3'b0, eng0_state[4:0]}
    val WhoAmI      = 0x04 // 0xA5
    val Eng1State   = 0x05 // {3'b0, eng1_state[4:0]}
    val Eng2State   = 0x06 // {3'b0, eng2_state[4:0]}
    val Eng3State   = 0x07 // {3'b0, eng3_state[4:0]}
    val TimestampLo = 0x08 // timestamp[7:0]
    val TimestampHi = 0x09 // timestamp[15:8]
    val IrqSticky   = 0x0a // {4'b0, eng_irq_sticky[3:0]}
    val Version     = 0x0b // 0x14 (MatchWire v1.4; v1.3 returns 0x00)
    val UioIn       = 0x0c // live 2-FF synchronized uio_in[7:0]
    val EvCntLo     = 0x0d // hardware ev_bus counter[7:0] (atomically latches [15:8])
    val EvCntHi     = 0x0e // latched hardware ev_bus counter[15:8]
  }
}
