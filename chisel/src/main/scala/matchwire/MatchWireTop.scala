package matchwire

import chisel3._
import chisel3.util._
import _root_.circt.stage.ChiselStage
import java.nio.charset.StandardCharsets
import java.nio.file.{Files, Paths}

class MatchWireTop(val p: MatchWireParams = MatchWireParams()) extends Module {
  import MatchWireSpec._

  private val n = p.numBanks

  val io = IO(new Bundle {
    val ui_in   = Input(UInt(8.W))
    val uo_out  = Output(UInt(8.W))
    val uio_in  = Input(UInt(8.W))
    val uio_out = Output(UInt(8.W))
    val uio_oe  = Output(UInt(8.W))
  })

  // Global configuration registers
  val runEn       = RegInit(0.U(4.W))
  val merge01     = RegInit(false.B)
  val merge23     = RegInit(false.B)
  val gAllReg     = RegInit(false.B) // Pre-registered mergeAll && merge01 && merge23 for 1x48 slow-corner timing
  val odMask      = RegInit(0.U(8.W))
  val crcPoly     = RegInit(0x1021.U(16.W))
  val crcInitOnes = RegInit(false.B)
  val crcXorout   = RegInit(false.B)
  val crcReflect  = RegInit(false.B)
  val crc32Mode   = RegInit(false.B)
  val irqEn       = RegInit(0x07.U(3.W)) // [0]=rx, [1]=eng, [2]=wdog

  val uioOutSel   = RegInit(VecInit(Seq.fill(8)(14.U(4.W)))) // default HI-Z
  val uoOutSel    = RegInit(VecInit(Seq.fill(6)(14.U(4.W)))) // default HI-Z

  // Per-engine configuration registers
  val t0Cfg       = RegInit(VecInit(Seq.fill(n)(0.U(16.W))))
  val t1Cfg       = RegInit(VecInit(Seq.fill(n)(0.U(16.W))))
  val nCfg        = RegInit(VecInit(Seq.fill(n)(0.U(4.W))))
  val auxCfg      = RegInit(VecInit(Seq.fill(n)(0.U(4.W))))
  val constCfg    = RegInit(VecInit(Seq.fill(n)(0.U(8.W))))
  val inASel      = RegInit(VecInit(Seq.fill(n)(13.U(4.W)))) // default CONST_0
  val inBSel      = RegInit(VecInit(Seq.fill(n)(13.U(4.W)))) // default CONST_0
  val msbFirst    = RegInit(VecInit(Seq.fill(n)(false.B)))
  val evIn0Sel      = RegInit(VecInit(Seq.fill(n)(0.U(3.W))))
  val evIn1Sel      = RegInit(VecInit(Seq.fill(n)(0.U(3.W))))
  val tsCaptureMode = RegInit(VecInit(Seq.fill(n)(false.B)))
  val srEqMode      = RegInit(VecInit(Seq.fill(n)(false.B)))
  val srEq7Bit      = RegInit(VecInit(Seq.fill(n)(false.B)))
  val nrziRxMode    = RegInit(VecInit(Seq.fill(n)(false.B)))
  val phaseKeyMode  = RegInit(VecInit(Seq.fill(n)(false.B)))
  val wdogLimit     = RegInit(VecInit(Seq.fill(n)(0.U(16.W))))
  val ev0PinSel     = RegInit(VecInit(Seq.fill(n)(13.U(4.W)))) // 0..12=syncPin, 13..15=evBus
  val ev1PinSel     = RegInit(VecInit(Seq.fill(n)(13.U(4.W)))) // 0..12=syncPin, 13..15=evBus

  val writeLockedErr = RegInit(false.B)
  val engIrqSticky   = RegInit(0.U(4.W))
  val evCntSel       = RegInit(0.U(3.W))
  val evCntEn        = RegInit(false.B)
  val evCnt          = RegInit(0.U(16.W))
  val spiEvHiLatch   = RegInit(0.U(8.W))

  // Global free-running 16-bit cycle timestamp counter (20 ns resolution @ 50 MHz) + tear-free SPI latch
  val timestamp    = RegInit(0.U(16.W))
  val spiTsHiLatch = RegInit(0.U(8.W))
  timestamp := timestamp + 1.U

  // Submodules
  val spi      = Module(new HostSpiSlave)
  val crossbar = Module(new PinCrossbarSafety(n))
  val banks    = Seq.fill(n)(Module(new TcamBank(p.rulesPerBank)))
  val engines  = Seq.tabulate(n)(e => Module(new EngineDatapath(p.fifoDepth, hasCrc32 = (e == 0), txFifoDepthOpt = if (e == 0) Some(p.fifoDepth * 2) else None)))

  // Registered 8-bit cross-engine event bus (2 bits per engine)
  val evBus = RegInit(VecInit(Seq.fill(8)(false.B)))

  // Host SPI port wiring: ui_in[0]=sclk, ui_in[1]=cs_n, ui_in[2]=mosi; uo_out[0]=miso, uo_out[1]=irq
  spi.io.sclk := io.ui_in(0)
  spi.io.csN  := io.ui_in(1)
  spi.io.mosi := io.ui_in(2)

  // Clear sticky pulse
  val clearStickyPulse = spi.io.cfgWrEn && (spi.io.cfgWrAddr === CfgAddr.ClearSticky.U)
  when(clearStickyPulse) {
    writeLockedErr := false.B
  }

  // Config writes
  when(spi.io.cfgWrEn) {
    val a = spi.io.cfgWrAddr
    val d = spi.io.cfgWrData
    switch(a) {
      is(CfgAddr.RunMerge.U) {
        val newRun  = d(3, 0)
        val newM01  = d(4)
        val newM23  = d(5)
        val newGAll = d(6) && d(4) && d(5)
        val stayRun = runEn & newRun
        val badM01  = (newM01 =/= merge01) && (stayRun(0) || stayRun(1) || (newM01 && runEn(1)))
        val badM23  = (newM23 =/= merge23) && (stayRun(2) || stayRun(3) || (newM23 && runEn(3)) || ((gAllReg || newGAll) && stayRun(0)))
        val badGAll = (newGAll =/= gAllReg) && (stayRun(0) || stayRun(2) || stayRun(3) || (newGAll && (runEn(2) || runEn(3))))
        when(badM01 || badM23 || badGAll) {
          writeLockedErr := true.B
        }.otherwise {
          runEn   := newRun
          merge01 := newM01
          merge23 := newM23
          gAllReg := newGAll
        }
      }
      is(CfgAddr.OdMask.U)    { odMask := d }
      is(CfgAddr.CrcPolyLo.U) { crcPoly := Cat(crcPoly(15, 8), d) }
      is(CfgAddr.CrcPolyHi.U) { crcPoly := Cat(d, crcPoly(7, 0)) }
      is(CfgAddr.CrcCtrl.U)   { crcInitOnes := d(0); crcXorout := d(1); crcReflect := d(2); crc32Mode := d(3) }
      is(CfgAddr.IrqEn.U)     { irqEn := d(2, 0) }
      is(CfgAddr.EvCntCtrl.U) { evCntSel := d(2, 0); evCntEn := d(3) }
    }
    for (pIdx <- 0 until 8) {
      when(a === (CfgAddr.UioOutSel0 + pIdx).U) {
        uioOutSel(pIdx) := d(3, 0)
      }
    }
    for (kIdx <- 0 until 6) {
      when(a === (CfgAddr.UoOutSel0 + kIdx).U) {
        uoOutSel(kIdx) := d(3, 0)
      }
    }
    for (e <- 0 until n) {
      val base = CfgAddr.EngBase + e * CfgAddr.EngStride
      when(a === (base + CfgAddr.OffT0Lo).U)      { t0Cfg(e) := Cat(t0Cfg(e)(15, 8), d) }
      when(a === (base + CfgAddr.OffT0Hi).U)      { t0Cfg(e) := Cat(d, t0Cfg(e)(7, 0)) }
      when(a === (base + CfgAddr.OffT1Lo).U)      { t1Cfg(e) := Cat(t1Cfg(e)(15, 8), d) }
      when(a === (base + CfgAddr.OffT1Hi).U)      { t1Cfg(e) := Cat(d, t1Cfg(e)(7, 0)) }
      when(a === (base + CfgAddr.OffCntAuxCfg).U) { nCfg(e) := d(3, 0); auxCfg(e) := d(7, 4) }
      when(a === (base + CfgAddr.OffConstCfg).U)  { constCfg(e) := d }
      when(a === (base + CfgAddr.OffInMux).U)     { inASel(e) := d(3, 0); inBSel(e) := d(7, 4) }
      when(a === (base + CfgAddr.OffCtrlEv).U)    {
        evIn0Sel(e)      := d(2, 0)
        evIn1Sel(e)      := d(5, 3)
        tsCaptureMode(e) := d(6)
        msbFirst(e)      := d(7)
      }
      when(a === (base + CfgAddr.OffWdogLo).U)    { wdogLimit(e) := Cat(wdogLimit(e)(15, 8), d) }
      when(a === (base + CfgAddr.OffWdogHi).U)    { wdogLimit(e) := Cat(d, wdogLimit(e)(7, 0)) }
      when(a === (base + CfgAddr.OffMatchMode).U) {
        srEqMode(e)     := d(0)
        srEq7Bit(e)     := d(1)
        nrziRxMode(e)   := d(2)
        phaseKeyMode(e) := d(3)
      }
      when(a === (base + CfgAddr.OffEvPinSel).U) {
        ev0PinSel(e) := d(3, 0)
        ev1PinSel(e) := d(7, 4)
      }
    }
  }

  // Bank write locking, Match-Key input muxing, and 2-level Action priority muxing
  val (bankLocked, engHit, engAction) = BankGanging.connect(
    n = n,
    runEn = runEn,
    merge01 = merge01,
    merge23 = merge23,
    mergeAll = gAllReg,
    banks = banks,
    engLiveKeys = engines.map(_.io.liveKey),
    gAllOpt = Some(gAllReg)
  )

  val wrBankIdx = spi.io.ruleWrIdx(5, 4)
  val wrRuleIdx = spi.io.ruleWrIdx(3, 0)
  for (b <- 0 until n) {
    banks(b).io.locked := bankLocked(b)
    banks(b).io.wrEn   := spi.io.ruleWrEn && (wrBankIdx === b.U)
    banks(b).io.wrIdx  := wrRuleIdx
    banks(b).io.wrData := spi.io.ruleWrData
    when(banks(b).io.wrRejected) {
      writeLockedErr := true.B
    }
  }
  if (n < 4) {
    when(spi.io.ruleWrEn && (wrBankIdx >= n.U)) {
      writeLockedErr := true.B
    }
  }

  for (e <- 0 until n) {
    engines(e).io.hit    := engHit(e)
    engines(e).io.action := engAction(e)
  }

  // Wire engines, crossbar, and FIFOs
  crossbar.io.protoUiIn  := io.ui_in(7, 3)
  crossbar.io.protoUioIn := io.uio_in
  crossbar.io.odMask     := odMask
  crossbar.io.uioOutSel  := uioOutSel
  crossbar.io.uoOutSel   := uoOutSel
  crossbar.io.inASel     := inASel
  crossbar.io.inBSel     := inBSel

  val evBusNext   = Wire(Vec(8, Bool()))
  val wdogVec     = Wire(Vec(4, Bool()))
  val rxValidVec  = Wire(Vec(4, Bool()))
  val txReadyVec  = Wire(Vec(4, Bool()))
  val fifoErrVec  = Wire(Vec(4, Bool()))
  val engIrqVec   = Wire(Vec(4, Bool()))
  val rxPopDatas  = Wire(Vec(4, UInt(8.W)))

  for (i <- 0 until 4) {
    evBusNext(2 * i)     := false.B
    evBusNext(2 * i + 1) := false.B
    wdogVec(i)           := false.B
    rxValidVec(i)        := false.B
    txReadyVec(i)        := false.B
    fifoErrVec(i)        := false.B
    engIrqVec(i)         := false.B
    rxPopDatas(i)        := 0.U(8.W)
  }

  val flushFifoEn = spi.io.cfgWrEn && (spi.io.cfgWrAddr === CfgAddr.FlushFifo.U)
  val evPinTable  = (0 until 13).map(i => i.U -> crossbar.io.syncPins(i))

  for (e <- 0 until n) {
    val eng = engines(e)
    eng.io.runEn       := runEn(e)
    eng.io.inA         := crossbar.io.engInA(e)
    eng.io.inARise     := crossbar.io.engInARise(e)
    eng.io.inAFall     := crossbar.io.engInAFall(e)
    eng.io.inB         := crossbar.io.engInB(e)
    eng.io.inBRise     := crossbar.io.engInBRise(e)
    eng.io.inBFall     := crossbar.io.engInBFall(e)
    val evIn0Val       = MuxLookup(ev0PinSel(e), evBus(evIn0Sel(e)))(evPinTable)
    val evIn1Val       = MuxLookup(ev1PinSel(e), evBus(evIn1Sel(e)))(evPinTable)
    eng.io.evIn        := Cat(evIn1Val, evIn0Val)

    crossbar.io.engOutA(e) := eng.io.outA
    crossbar.io.engOutB(e) := eng.io.outB
    crossbar.io.engOutC(e) := eng.io.outC

    eng.io.t0          := t0Cfg(e)
    eng.io.t1          := t1Cfg(e)
    eng.io.nCfg        := nCfg(e)
    eng.io.auxCfg      := auxCfg(e)
    eng.io.constCfg    := constCfg(e)
    eng.io.msbFirst    := msbFirst(e)
    eng.io.crcPoly     := crcPoly
    eng.io.crcInitOnes := crcInitOnes
    eng.io.crcXorout   := crcXorout
    eng.io.crcReflect  := crcReflect
    eng.io.crc32Mode.foreach(_ := crc32Mode)
    eng.io.wdogLimit     := wdogLimit(e)
    eng.io.clearSticky   := clearStickyPulse
    eng.io.tsCaptureMode := tsCaptureMode(e)
    eng.io.srEqMode      := srEqMode(e)
    eng.io.srEq7Bit      := srEq7Bit(e)
    eng.io.nrziRxMode    := nrziRxMode(e)
    eng.io.phaseKeyMode  := phaseKeyMode(e)
    eng.io.timestamp     := timestamp

    eng.io.hostTxPush  := spi.io.txPushEn && (spi.io.txPushEng === e.U)
    eng.io.hostTxData  := spi.io.txPushData
    eng.io.hostRxPop   := spi.io.rxPopEn && (spi.io.rxPopEng === e.U)
    eng.io.flushTx     := flushFifoEn && spi.io.cfgWrData(e)
    eng.io.flushRx     := flushFifoEn && spi.io.cfgWrData(e + 4)

    evBusNext(2 * e)     := eng.io.ev0Out
    evBusNext(2 * e + 1) := eng.io.ev1Out
    wdogVec(e)           := eng.io.wdogFault
    rxValidVec(e)        := eng.io.rxValid
    txReadyVec(e)        := eng.io.txReady
    fifoErrVec(e)        := eng.io.fifoErr
    engIrqVec(e)         := eng.io.irqOut
    rxPopDatas(e)        := eng.io.hostRxData
  }

  evBus := evBusNext

  // Saturating 16-bit hardware event counter over registered evBus[7:0]
  val clearEvCnt = spi.io.cfgWrEn && (spi.io.cfgWrAddr === CfgAddr.EvCntCtrl.U) && spi.io.cfgWrData(7)
  when(clearEvCnt) {
    evCnt := 0.U
  }.elsewhen(evCntEn && evBus(evCntSel) && (evCnt =/= 0xffff.U)) {
    evCnt := evCnt + 1.U
  }

  spi.io.rxPopData := rxPopDatas(spi.io.rxPopEng)

  // Status readback (atomic upper-byte latches on TimestampLo and EvCntLo reads)
  when(spi.io.statusRdEn && (spi.io.statusAddr === StatusIdx.TimestampLo.U)) {
    spiTsHiLatch := timestamp(15, 8)
  }
  when(spi.io.statusRdEn && (spi.io.statusAddr === StatusIdx.EvCntLo.U)) {
    spiEvHiLatch := evCnt(15, 8)
  }

  // W1C sticky engine IRQ bits (decoupled from watchdog IRQ via !wdogVec(e))
  val clearIrqMask = Mux(spi.io.cfgWrEn && (spi.io.cfgWrAddr === CfgAddr.ClearIrq.U), spi.io.cfgWrData(3, 0), 0.U(4.W))
  val newEngIrq    = VecInit((0 until 4).map(e => engIrqVec(e) && !wdogVec(e))).asUInt
  engIrqSticky    := (engIrqSticky & (~clearIrqMask)) | newEngIrq

  val statusVal = MuxLookup(spi.io.statusAddr, 0.U(8.W))(Seq(
    StatusIdx.RunWdog.U     -> Cat(wdogVec.asUInt, runEn),
    StatusIdx.FifoFlags.U   -> Cat(rxValidVec.asUInt, txReadyVec.asUInt),
    StatusIdx.StickyErr.U   -> Cat(writeLockedErr, 0.U(3.W), fifoErrVec.asUInt),
    StatusIdx.Eng0State.U   -> Cat(0.U(3.W), engines(0).io.stateOut),
    StatusIdx.WhoAmI.U      -> WhoAmIMagic.U(8.W),
    StatusIdx.Eng1State.U   -> Cat(0.U(3.W), if (n > 1) engines(1).io.stateOut else 0.U(5.W)),
    StatusIdx.Eng2State.U   -> Cat(0.U(3.W), if (n > 2) engines(2).io.stateOut else 0.U(5.W)),
    StatusIdx.Eng3State.U   -> Cat(0.U(3.W), if (n > 3) engines(3).io.stateOut else 0.U(5.W)),
    StatusIdx.TimestampLo.U -> timestamp(7, 0),
    StatusIdx.TimestampHi.U -> spiTsHiLatch,
    StatusIdx.IrqSticky.U   -> Cat(0.U(4.W), engIrqSticky),
    StatusIdx.Version.U     -> VersionMagic.U(8.W),
    StatusIdx.UioIn.U       -> crossbar.io.syncPins(7, 0),
    StatusIdx.EvCntLo.U     -> evCnt(7, 0),
    StatusIdx.EvCntHi.U     -> spiEvHiLatch
  ))
  spi.io.statusData := statusVal

  // Host IRQ (registered 1-cycle aligned with outputs; sticky engine IRQ held until W1C)
  val irqComb =
    (irqEn(0) && rxValidVec.asUInt.orR) ||
    (irqEn(1) && (engIrqSticky.orR || newEngIrq.orR)) ||
    (irqEn(2) && wdogVec.asUInt.orR)
  val hostIrqReg = RegNext(irqComb, false.B)

  io.uo_out  := Cat(crossbar.io.protoUoOut, hostIrqReg, spi.io.miso)
  io.uio_out := crossbar.io.uioOut
  io.uio_oe  := crossbar.io.uioOe
}

object VerilogEmitter {
  val firtoolOpts: Array[String] = Array(
    "--disable-all-randomization",
    "--strip-debug-info",
    "--default-layer-specialization=disable",
    "--lowering-options=disallowLocalVariables,disallowPackedArrays,locationInfoStyle=wrapInAtSquareBracket"
  )

  def cleanSplit(rawSv: String): String = {
    val marker = "// ----- 8< ----- FILE"
    rawSv.indexOf(marker) match {
      case idx if idx >= 0 => rawSv.substring(0, idx)
      case _               => rawSv
    }
  }

  def emitTo(gen: => RawModule, path: String): Unit = {
    val rawSv = ChiselStage.emitSystemVerilog(gen = gen, firtoolOpts = firtoolOpts)
    Files.writeString(Paths.get(path), cleanSplit(rawSv), StandardCharsets.UTF_8)
  }
}

object EmitVerilog extends App {
  VerilogEmitter.emitTo(
    new MatchWireTop(MatchWireParams(numBanks = 4, rulesPerBank = 12, fifoDepth = 4)),
    "../src/MatchWireTop.v"
  )
}

/**
 * Formal-only EngineDatapath wrapper exposing internal zero-flag and watchdog registers
 * without modifying EngineDatapath or MatchWireTop silicon RTL.
 */
class EngineDatapathProbe(fifoDepth: Int = 4) extends EngineDatapath(fifoDepth, hasCrc32 = true, txFifoDepthOpt = Some(fifoDepth * 2)) {
  val dbg = IO(new Bundle {
    val timer        = Output(UInt(16.W))
    val bitcnt       = Output(UInt(4.W))
    val aux          = Output(UInt(4.W))
    val timerZeroReg = Output(Bool())
    val cntZeroReg   = Output(Bool())
    val auxZeroReg   = Output(Bool())
    val wdogCnt      = Output(UInt(16.W))
    val sr           = Output(UInt(8.W))
  })
  dbg.timer        := timer
  dbg.bitcnt       := bitcnt
  dbg.aux          := aux
  dbg.timerZeroReg := timerZeroReg
  dbg.cntZeroReg   := cntZeroReg
  dbg.auxZeroReg   := auxZeroReg
  dbg.wdogCnt      := wdogCnt
  dbg.sr           := sr
}

class SyncFifo8 extends SyncFifo(8, 8)

object EmitFormal extends App {
  VerilogEmitter.emitTo(new SyncFifo(8, 4), "../formal/SyncFifo.v")
  VerilogEmitter.emitTo(new SyncFifo8, "../formal/SyncFifo8.v")
  VerilogEmitter.emitTo(new TcamBank(12), "../formal/TcamBank.v")
  VerilogEmitter.emitTo(new PinCrossbarSafety(4), "../formal/PinCrossbarSafety.v")
  VerilogEmitter.emitTo(new BankGangingCluster(12), "../formal/BankGangingCluster.v")
  VerilogEmitter.emitTo(new EngineDatapathProbe(4), "../formal/EngineDatapathProbe.v")
}
