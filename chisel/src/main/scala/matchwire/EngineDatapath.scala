package matchwire

import chisel3._
import chisel3.util._

class PinDrive extends Bundle {
  val v  = Bool()
  val oe = Bool()
}

class EngineDatapath(val fifoDepth: Int = 4, val hasCrc32: Boolean = false, val txFifoDepthOpt: Option[Int] = None) extends Module {
  import MatchWireSpec._

  private val txDepth  = txFifoDepthOpt.getOrElse(fifoDepth)
  private val crcWidth = if (hasCrc32) 32 else 16

  val io = IO(new Bundle {
    val runEn       = Input(Bool())
    val hit         = Input(Bool())
    val action      = Input(UInt(ActionWidth.W))
    val liveKey     = Output(UInt(KeyWidth.W))

    // Synchronized protocol inputs + event triggers
    val inA         = Input(Bool())
    val inARise     = Input(Bool())
    val inAFall     = Input(Bool())
    val inB         = Input(Bool())
    val inBRise     = Input(Bool())
    val inBFall     = Input(Bool())
    val evIn        = Input(UInt(2.W))

    // Registered engine pin drives and event pulses
    val outA        = Output(new PinDrive)
    val outB        = Output(new PinDrive)
    val outC        = Output(new PinDrive)
    val ev0Out      = Output(Bool())
    val ev1Out      = Output(Bool())
    val irqOut      = Output(Bool())

    // Configuration registers
    val t0          = Input(UInt(16.W))
    val t1          = Input(UInt(16.W))
    val nCfg        = Input(UInt(4.W))
    val auxCfg      = Input(UInt(4.W))
    val constCfg    = Input(UInt(8.W))
    val msbFirst    = Input(Bool())
    val crcPoly     = Input(UInt(16.W))
    val crcInitOnes = Input(Bool())
    val crcXorout   = Input(Bool())
    val crcReflect  = Input(Bool())
    val crc32Mode   = if (hasCrc32) Some(Input(Bool())) else None
    val wdogLimit     = Input(UInt(16.W))
    val clearSticky   = Input(Bool())
    val tsCaptureMode = Input(Bool())
    val srEqMode      = Input(Bool())
    val srEq7Bit      = Input(Bool())
    val nrziRxMode    = Input(Bool())
    val phaseKeyMode  = Input(Bool())
    val timestamp     = Input(UInt(16.W))

    // Host FIFO & status interface
    val hostTxPush  = Input(Bool())
    val hostTxData  = Input(UInt(8.W))
    val hostRxPop   = Input(Bool())
    val flushTx     = Input(Bool())
    val flushRx     = Input(Bool())
    val hostRxData  = Output(UInt(8.W))
    val txReady     = Output(Bool())
    val rxValid     = Output(Bool())
    val fifoErr     = Output(Bool())
    val wdogFault   = Output(Bool())
    val stateOut    = Output(UInt(5.W))
  })

  // Engine internal state
  val state          = RegInit(0.U(5.W))
  val timer          = RegInit(0.U(16.W))
  val bitcnt         = RegInit(0.U(4.W))
  val aux            = RegInit(0.U(4.W))
  val sr             = RegInit(0.U(8.W))
  val lastSampledBit = RegInit(false.B)
  val crc            = RegInit(0.U(crcWidth.W))

  val outAValReg = RegInit(false.B)
  val outAOeReg  = RegInit(false.B)
  val outBValReg = RegInit(false.B)
  val outBOeReg  = RegInit(false.B)
  val outCValReg = RegInit(false.B)
  val outCOeReg  = RegInit(false.B)

  val ev0Reg     = RegInit(false.B)
  val ev1Reg     = RegInit(false.B)
  val irqReg     = RegInit(false.B)

  val wdogCnt      = RegInit(0.U(16.W))
  val wdogFaultReg = RegInit(false.B)
  val tsHiLatch    = RegInit(0.U(8.W))

  val txFifo = Module(new SyncFifo(8, txDepth))
  val rxFifo = Module(new SyncFifo(8, fifoDepth))

  txFifo.io.push        := io.hostTxPush
  txFifo.io.pushData    := io.hostTxData
  txFifo.io.flush       := io.flushTx
  txFifo.io.clearSticky := io.clearSticky

  rxFifo.io.pop         := io.hostRxPop
  rxFifo.io.flush       := io.flushRx
  rxFifo.io.clearSticky := io.clearSticky

  // Pre-registered zero flags remove 16-bit/4-bit NOR trees from the TCAM slow-corner path
  val timerZeroReg = RegInit(true.B)
  val cntZeroReg   = RegInit(true.B)
  val auxZeroReg   = RegInit(true.B)

  val t0IsZero     = io.t0 === 0.U
  val t1IsZero     = io.t1 === 0.U
  val nCfgIsZero   = io.nCfg === 0.U
  val auxCfgIsZero = io.auxCfg === 0.U
  val timerLeOne   = timer <= 1.U
  val cntLeOne     = bitcnt <= 1.U
  val auxLeOne     = aux <= 1.U
  val auxIsMax     = aux === 0xf.U

  val srOutBitReg = Mux(io.msbFirst, sr(7), sr(0))
  val srEqMatch   = (sr(7, 1) === io.constCfg(7, 1)) && (io.srEq7Bit || (sr(0) === io.constCfg(0)))
  val keyBit14    = Mux(io.srEqMode, srEqMatch, rxFifo.io.ready)
  val keyBit16    = Mux(io.phaseKeyMode, outCValReg, io.inA === lastSampledBit)

  io.liveKey := Cat(
    io.evIn,
    auxZeroReg,
    keyBit16,
    srOutBitReg,
    keyBit14,
    txFifo.io.valid,
    cntZeroReg,
    timerZeroReg,
    io.inBFall,
    io.inBRise,
    io.inB,
    io.inAFall,
    io.inARise,
    io.inA,
    state
  )

  // Decode 28-bit action vector
  val nextState = io.action(4, 0)
  val outAOp    = io.action(7, 5)
  val outBOp    = io.action(10, 8)
  val outCOp    = io.action(12, 11)
  val timerOp   = io.action(14, 13)
  val cntOp     = io.action(16, 15)
  val srOp      = io.action(19, 17)
  val fifoOp    = io.action(21, 20)
  val auxOp     = io.action(23, 22)
  val crcOp     = io.action(25, 24)
  val evOutOp   = io.action(27, 26)

  // Combinational srNext calculation (atomic within-cycle forwarding)
  val crcEffective = Mux(io.crcXorout, ~crc, crc)
  val shiftInBit   = Mux(io.nrziRxMode, io.inA === lastSampledBit, io.inA)
  val srShifted    = Mux(io.msbFirst, Cat(sr(6, 0), shiftInBit), Cat(shiftInBit, sr(7, 1)))
  val srNext       = MuxLookup(srOp, sr)(Seq(
    SrOp.Hold.U        -> sr,
    SrOp.Shift.U       -> srShifted,
    SrOp.LoadTx.U      -> txFifo.io.popData,
    SrOp.LoadConst.U   -> io.constCfg,
    SrOp.LoadTimerLo.U -> Mux(io.tsCaptureMode, io.timestamp(7, 0), timer(7, 0)),
    SrOp.LoadTimerHi.U -> Mux(io.tsCaptureMode, tsHiLatch, timer(15, 8)),
    SrOp.LoadCrcLo.U   -> crcEffective(7, 0),
    SrOp.LoadCrcHi.U   -> crcEffective(15, 8)
  ))
  val srNextOutBit = Mux(io.msbFirst, srNext(7), srNext(0))

  // Default FIFO engine signals (gated by active hit)
  val activeHit = io.runEn && !wdogFaultReg && io.hit
  val wdogTrip  = io.runEn && !wdogFaultReg && (io.wdogLimit =/= 0.U) && (state =/= 0.U) && (wdogCnt >= io.wdogLimit)

  val engDoExec = activeHit && !wdogTrip
  txFifo.io.pop      := engDoExec && (fifoOp === FifoOp.PopTx.U || fifoOp === FifoOp.PopAndPush.U)
  rxFifo.io.push     := engDoExec && (fifoOp === FifoOp.PushRx.U || fifoOp === FifoOp.PopAndPush.U)
  rxFifo.io.pushData := srNext

  // Default 1-cycle event pulses
  ev0Reg := false.B
  ev1Reg := false.B
  irqReg := false.B

  when(io.clearSticky) {
    wdogFaultReg := false.B
  }

  def updateOutAB(op: UInt, valReg: Bool, oeReg: Bool): Unit = {
    switch(op) {
      is(OutOp.Drive0.U)     { valReg := false.B;       oeReg := true.B }
      is(OutOp.Drive1.U)     { valReg := true.B;        oeReg := true.B }
      is(OutOp.HiZ.U)        { valReg := false.B;       oeReg := false.B }
      is(OutOp.DriveSrBit.U) { valReg := srNextOutBit;  oeReg := true.B }
      is(OutOp.DriveInvSr.U) { valReg := !srNextOutBit; oeReg := true.B }
      is(OutOp.Toggle.U)     { valReg := !valReg;       oeReg := true.B }
      is(OutOp.DriveInA.U)   { valReg := io.inA;        oeReg := true.B }
    }
  }

  when(!io.runEn) {
    state        := 0.U
    timer        := 0.U
    timerZeroReg := true.B
    bitcnt       := 0.U
    cntZeroReg   := true.B
    aux          := 0.U
    auxZeroReg   := true.B
    outAValReg   := false.B; outAOeReg := false.B
    outBValReg   := false.B; outBOeReg := false.B
    outCValReg   := false.B; outCOeReg := false.B
    wdogCnt      := 0.U
    tsHiLatch    := 0.U
  }.elsewhen(wdogFaultReg) {
    state      := 0.U
    outAValReg := false.B; outAOeReg := false.B
    outBValReg := false.B; outBOeReg := false.B
    outCValReg := false.B; outCOeReg := false.B
    wdogCnt    := 0.U
    tsHiLatch  := 0.U
  }.elsewhen(wdogTrip) {
    wdogFaultReg := true.B
    state        := 0.U
    outAValReg   := false.B; outAOeReg := false.B
    outBValReg   := false.B; outBOeReg := false.B
    outCValReg   := false.B; outCOeReg := false.B
    wdogCnt      := 0.U
    irqReg       := true.B
  }.otherwise {
    // Watchdog tracking for active non-IDLE states
    when(state === 0.U) {
      wdogCnt := 0.U
    }.otherwise {
      wdogCnt := wdogCnt + 1.U
    }

    when(!io.hit) {
      // No rule matches: timer auto-decrements toward 0; all other state holds
      when(!timerZeroReg) {
        timer := timer - 1.U
      }
      timerZeroReg := timerLeOne
    }.otherwise {
      state := nextState
      when(nextState === 0.U) {
        wdogCnt := 0.U
      }

      updateOutAB(outAOp, outAValReg, outAOeReg)
      updateOutAB(outBOp, outBValReg, outBOeReg)

      switch(outCOp) {
        is(OutCOp.Drive0.U) { outCValReg := false.B; outCOeReg := true.B }
        is(OutCOp.Drive1.U) { outCValReg := true.B;  outCOeReg := true.B }
        is(OutCOp.HiZ.U)    { outCValReg := false.B; outCOeReg := false.B }
      }

      switch(timerOp) {
        is(TimerOp.AutoDec.U) {
          when(!timerZeroReg) { timer := timer - 1.U }
          timerZeroReg := timerLeOne
        }
        is(TimerOp.LoadT0.U) { timer := io.t0; timerZeroReg := t0IsZero }
        is(TimerOp.LoadT1.U) { timer := io.t1; timerZeroReg := t1IsZero }
        // TimerOp.Pause holds timer unchanged
      }

      switch(cntOp) {
        is(CntOp.Dec.U) {
          when(!cntZeroReg) { bitcnt := bitcnt - 1.U }
          cntZeroReg := cntLeOne
        }
        is(CntOp.LoadNCfg.U) { bitcnt := io.nCfg; cntZeroReg := nCfgIsZero }
        is(CntOp.Clear.U)    { bitcnt := 0.U; cntZeroReg := true.B }
      }

      switch(auxOp) {
        is(AuxOp.Dec.U) {
          when(!auxZeroReg) { aux := aux - 1.U }
          auxZeroReg := auxLeOne
        }
        is(AuxOp.LoadAuxCfg.U) { aux := io.auxCfg; auxZeroReg := auxCfgIsZero }
        is(AuxOp.Inc.U)        { aux := aux + 1.U; auxZeroReg := auxIsMax }
      }

      sr := srNext
      when(io.tsCaptureMode && (srOp === SrOp.LoadTimerLo.U)) {
        tsHiLatch := io.timestamp(15, 8)
      }
      when((srOp === SrOp.Shift.U) || (io.nrziRxMode && (auxOp === AuxOp.LoadAuxCfg.U))) {
        lastSampledBit := io.inA
      }

      val crcBitIn     = Mux(crcOp === CrcOp.StepInA.U, io.inA, srNextOutBit)
      val crc16MsbStep = Cat(crc(14, 0), 0.U(1.W)) ^ Mux(crc(15) ^ crcBitIn, io.crcPoly, 0.U(16.W))
      val crc16LsbStep = Cat(0.U(1.W), crc(15, 1)) ^ Mux(crc(0) ^ crcBitIn, io.crcPoly, 0.U(16.W))
      val crc16Stepped = Mux(io.crcReflect, crc16LsbStep, crc16MsbStep)
      val crc16Reset   = Mux(io.crcInitOnes, 0xffff.U(16.W), 0.U(16.W))
      if (hasCrc32) {
        val useCrc32     = io.crc32Mode.get
        val crc32Stepped = Cat(0.U(1.W), crc(31, 1)) ^ Mux(crc(0) ^ crcBitIn, "hedb88320".U(32.W), 0.U(32.W))
        val crc32Reset   = Mux(io.crcInitOnes, "hffffffff".U(32.W), 0.U(32.W))
        switch(crcOp) {
          is(CrcOp.StepInA.U)   { crc := Mux(useCrc32, crc32Stepped, Cat(0.U(16.W), crc16Stepped)) }
          is(CrcOp.StepSrBit.U) { crc := Mux(useCrc32, crc32Stepped, Cat(0.U(16.W), crc16Stepped)) }
          is(CrcOp.Reset.U)     { crc := Mux(useCrc32, crc32Reset,   Cat(0.U(16.W), crc16Reset)) }
          is(CrcOp.Hold.U) {
            when(useCrc32 && (srOp === SrOp.LoadCrcLo.U)) {
              crc := Cat(0.U(8.W), crc(31, 8))
            }
          }
        }
      } else {
        switch(crcOp) {
          is(CrcOp.StepInA.U)   { crc := crc16Stepped }
          is(CrcOp.StepSrBit.U) { crc := crc16Stepped }
          is(CrcOp.Reset.U)     { crc := crc16Reset }
        }
      }

      switch(evOutOp) {
        is(EvOutOp.FireEv0.U)     { ev0Reg := true.B }
        is(EvOutOp.FireEv1.U)     { ev1Reg := true.B }
        is(EvOutOp.FireHostIrq.U) { irqReg := true.B }
      }
    }
  }

  io.outA.v  := outAValReg; io.outA.oe := outAOeReg
  io.outB.v  := outBValReg; io.outB.oe := outBOeReg
  io.outC.v  := outCValReg; io.outC.oe := outCOeReg
  io.ev0Out  := ev0Reg
  io.ev1Out  := ev1Reg
  io.irqOut  := irqReg

  io.hostRxData := rxFifo.io.popData
  io.txReady    := txFifo.io.ready
  io.rxValid    := rxFifo.io.valid
  io.fifoErr    := txFifo.io.overflow || txFifo.io.underflow || rxFifo.io.overflow || rxFifo.io.underflow
  io.wdogFault  := wdogFaultReg
  io.stateOut   := state
}
