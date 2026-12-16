package matchwire

import scala.collection.mutable

/**
 * Cycle-accurate Scala golden reference model of MatchWire's TcamBank + EngineDatapath + Ganging.
 * Shares MatchWireSpec constants directly with the Chisel RTL for differential fuzzing.
 */
object GoldenModel {
  import MatchWireSpec._

  case class PinOut(v: Boolean = false, oe: Boolean = false)

  class EngineState {
    var state: Int          = 0
    var timer: Int          = 0
    var bitcnt: Int         = 0
    var aux: Int            = 0
    var sr: Int             = 0
    var lastSampled: Boolean = false
    var crc: Long           = 0L
    var hasCrc32: Boolean   = false
    var outA: PinOut        = PinOut()
    var outB: PinOut        = PinOut()
    var outC: PinOut        = PinOut()
    var ev0Out: Boolean     = false
    var ev1Out: Boolean     = false
    var irqOut: Boolean     = false
    var wdogCnt: Int        = 0
    var wdogFault: Boolean  = false

    val txFifo = mutable.Queue[Int]()
    val rxFifo = mutable.Queue[Int]()
    var fifoErr: Boolean = false

    // Config
    var t0: Int           = 0
    var t1: Int           = 0
    var nCfg: Int         = 0
    var auxCfg: Int       = 0
    var constCfg: Int     = 0
    var msbFirst: Boolean      = false
    var tsCaptureMode: Boolean = false
    var tsHiLatch: Int         = 0
    var srEqMode: Boolean      = false
    var srEq7Bit: Boolean      = false
    var nrziRxMode: Boolean    = false
    var phaseKeyMode: Boolean  = false
    var wdogLimit: Int         = 0
    var txFifoDepthOpt: Option[Int] = None
  }

  case class GlobalCfg(
    fifoDepth:   Int = 4,
    crcPoly:     Int = 0x1021,
    crcInitOnes: Boolean = false,
    crcXorout:   Boolean = false,
    crcReflect:  Boolean = false,
    crc32Mode:   Boolean = false
  )

  case class StepInputs(
    runEn:       Boolean = true,
    inA:         Boolean = false,
    inARise:     Boolean = false,
    inAFall:     Boolean = false,
    inB:         Boolean = false,
    inBRise:     Boolean = false,
    inBFall:     Boolean = false,
    evIn:        Int = 0,
    hostTxPush:  Option[Int] = None,
    hostRxPop:   Boolean = false,
    flushTx:     Boolean = false,
    flushRx:     Boolean = false,
    clearSticky: Boolean = false,
    timestamp:   Int = 0
  )

  def computeLiveKey(e: EngineState, in: StepInputs, cfg: GlobalCfg): Int = {
    val srBit   = if (e.msbFirst) ((e.sr >> 7) & 1) else (e.sr & 1)
    val sameBit = if (in.inA == e.lastSampled) 1 else 0
    val srEqMatch =
      (((e.sr >> 1) & 0x7f) == ((e.constCfg >> 1) & 0x7f)) &&
      (e.srEq7Bit || ((e.sr & 1) == (e.constCfg & 1)))
    val keyBit14 = if (e.srEqMode) (if (srEqMatch) 1 else 0) else (if (e.rxFifo.size < cfg.fifoDepth) 1 else 0)
    val keyBit16 = if (e.phaseKeyMode) (if (e.outC.v) 1 else 0) else sameBit
    (e.state & 0x1f) |
    ((if (in.inA) 1 else 0) << 5) |
    ((if (in.inARise) 1 else 0) << 6) |
    ((if (in.inAFall) 1 else 0) << 7) |
    ((if (in.inB) 1 else 0) << 8) |
    ((if (in.inBRise) 1 else 0) << 9) |
    ((if (in.inBFall) 1 else 0) << 10) |
    ((if (e.timer == 0) 1 else 0) << 11) |
    ((if (e.bitcnt == 0) 1 else 0) << 12) |
    ((if (e.txFifo.nonEmpty) 1 else 0) << 13) |
    (keyBit14 << 14) |
    (srBit << 15) |
    (keyBit16 << 16) |
    ((if (e.aux == 0) 1 else 0) << 17) |
    ((in.evIn & 0x3) << 18)
  }

  def matchBank(rules: Seq[(Int, Int, Boolean, Int)], liveKey: Int): Option[Int] = {
    rules.collectFirst {
      case (kv, km, valid, act) if valid && (((liveKey ^ kv) & km) == 0) => act
    }
  }

  def stepEngine(
    e:      EngineState,
    action: Option[Int],
    in:     StepInputs,
    cfg:    GlobalCfg
  ): Option[Int] = {
    var poppedRx: Option[Int] = None

    // Host FIFO pushes/pops happen concurrently on the same clock edge
    val txHeadBefore = if (e.txFifo.nonEmpty) e.txFifo.head else 0
    var engPopTx     = false
    var engPushRx    = Option.empty[Int]

    e.ev0Out = false
    e.ev1Out = false
    e.irqOut = false

    val wasWdogFault = e.wdogFault

    if (in.clearSticky) {
      e.wdogFault = false
      e.fifoErr   = false
    }

    if (!in.runEn) {
      e.state     = 0
      e.timer     = 0
      e.bitcnt    = 0
      e.aux       = 0
      e.outA      = PinOut()
      e.outB      = PinOut()
      e.outC      = PinOut()
      e.wdogCnt   = 0
      e.tsHiLatch = 0
    } else if (wasWdogFault) {
      e.state     = 0
      e.outA      = PinOut()
      e.outB      = PinOut()
      e.outC      = PinOut()
      e.wdogCnt   = 0
      e.tsHiLatch = 0 // matches EngineDatapath elsewhen(wdogFaultReg) branch
    } else if (e.wdogLimit != 0 && e.state != 0 && e.wdogCnt >= e.wdogLimit) {
      e.wdogFault = true
      e.state     = 0
      e.outA      = PinOut()
      e.outB      = PinOut()
      e.outC      = PinOut()
      e.wdogCnt   = 0
      e.irqOut    = true
    } else {
      if (e.state == 0) e.wdogCnt = 0 else e.wdogCnt += 1

      action match {
        case None =>
          if (e.timer > 0) e.timer -= 1

        case Some(act) =>
          val nextState = act & 0x1f
          val outAOp    = (act >> 5) & 0x7
          val outBOp    = (act >> 8) & 0x7
          val outCOp    = (act >> 11) & 0x3
          val timerOp   = (act >> 13) & 0x3
          val cntOp     = (act >> 15) & 0x3
          val srOp      = (act >> 17) & 0x7
          val fifoOp    = (act >> 20) & 0x3
          val auxOp     = (act >> 22) & 0x3
          val crcOp     = (act >> 24) & 0x3
          val evOutOp   = (act >> 26) & 0x3

          val useCrc32   = e.hasCrc32 && cfg.crc32Mode
          val crcMask    = if (e.hasCrc32) 0xffffffffL else 0xffffL
          val crcEff     = if (cfg.crcXorout) (~e.crc) & crcMask else e.crc
          val shiftInBit = if (e.nrziRxMode) (if (in.inA == e.lastSampled) 1 else 0) else (if (in.inA) 1 else 0)
          val srShifted  = if (e.msbFirst) ((e.sr << 1) & 0xfe) | shiftInBit else ((e.sr >> 1) & 0x7f) | (shiftInBit << 7)
          val srNext = srOp match {
            case SrOp.Hold        => e.sr
            case SrOp.Shift       => srShifted
            case SrOp.LoadTx      => txHeadBefore
            case SrOp.LoadConst   => e.constCfg & 0xff
            case SrOp.LoadTimerLo =>
              if (e.tsCaptureMode) in.timestamp & 0xff else e.timer & 0xff
            case SrOp.LoadTimerHi =>
              if (e.tsCaptureMode) e.tsHiLatch & 0xff else (e.timer >> 8) & 0xff
            case SrOp.LoadCrcLo   => (crcEff & 0xffL).toInt
            case SrOp.LoadCrcHi   => ((crcEff >> 8) & 0xffL).toInt
          }
          val srNextOutBit = if (e.msbFirst) ((srNext >> 7) & 1) != 0 else (srNext & 1) != 0

          if (fifoOp == FifoOp.PopTx || fifoOp == FifoOp.PopAndPush) engPopTx = true
          if (fifoOp == FifoOp.PushRx || fifoOp == FifoOp.PopAndPush) engPushRx = Some(srNext)

          e.state = nextState
          if (nextState == 0) e.wdogCnt = 0

          def nextPinAB(op: Int, cur: PinOut): PinOut = op match {
            case OutOp.Hold       => cur
            case OutOp.Drive0     => PinOut(v = false, oe = true)
            case OutOp.Drive1     => PinOut(v = true, oe = true)
            case OutOp.HiZ        => PinOut(v = false, oe = false)
            case OutOp.DriveSrBit => PinOut(v = srNextOutBit, oe = true)
            case OutOp.DriveInvSr => PinOut(v = !srNextOutBit, oe = true)
            case OutOp.Toggle     => PinOut(v = !cur.v, oe = true)
            case OutOp.DriveInA   => PinOut(v = in.inA, oe = true)
          }

          e.outA = nextPinAB(outAOp, e.outA)
          e.outB = nextPinAB(outBOp, e.outB)
          e.outC = outCOp match {
            case OutCOp.Hold   => e.outC
            case OutCOp.Drive0 => PinOut(v = false, oe = true)
            case OutCOp.Drive1 => PinOut(v = true, oe = true)
            case OutCOp.HiZ    => PinOut(v = false, oe = false)
          }

          timerOp match {
            case TimerOp.AutoDec => if (e.timer > 0) e.timer -= 1
            case TimerOp.LoadT0  => e.timer = e.t0 & 0xffff
            case TimerOp.LoadT1  => e.timer = e.t1 & 0xffff
            case TimerOp.Pause   => ()
          }

          cntOp match {
            case CntOp.Hold     => ()
            case CntOp.Dec      => if (e.bitcnt > 0) e.bitcnt -= 1
            case CntOp.LoadNCfg => e.bitcnt = e.nCfg & 0xf
            case CntOp.Clear    => e.bitcnt = 0
          }

          auxOp match {
            case AuxOp.Hold       => ()
            case AuxOp.Dec        => if (e.aux > 0) e.aux -= 1
            case AuxOp.LoadAuxCfg => e.aux = e.auxCfg & 0xf
            case AuxOp.Inc        => e.aux = (e.aux + 1) & 0xf
          }

          e.sr = srNext
          if (e.tsCaptureMode && srOp == SrOp.LoadTimerLo) {
            e.tsHiLatch = (in.timestamp >> 8) & 0xff
          }
          if (srOp == SrOp.Shift || (e.nrziRxMode && auxOp == AuxOp.LoadAuxCfg)) {
            e.lastSampled = in.inA
          }

          crcOp match {
            case CrcOp.Hold =>
              if (useCrc32 && srOp == SrOp.LoadCrcLo) {
                e.crc = (e.crc >>> 8) & 0xffffffffL
              }
            case CrcOp.StepInA | CrcOp.StepSrBit =>
              val bitIn = if (crcOp == CrcOp.StepInA) in.inA else srNextOutBit
              if (useCrc32) {
                val fb = ((e.crc & 1L) != 0L) ^ bitIn
                e.crc = ((e.crc >>> 1) & 0x7fffffffL) ^ (if (fb) 0xedb88320L else 0L)
              } else if (cfg.crcReflect) {
                val fb = ((e.crc & 1L) != 0L) ^ bitIn
                e.crc = ((e.crc >>> 1) & 0x7fffL) ^ (if (fb) (cfg.crcPoly.toLong & 0xffffL) else 0L)
              } else {
                val fb = (((e.crc >> 15) & 1L) != 0L) ^ bitIn
                e.crc = ((e.crc << 1) & 0xffffL) ^ (if (fb) (cfg.crcPoly.toLong & 0xffffL) else 0L)
              }
            case CrcOp.Reset =>
              if (useCrc32) {
                e.crc = if (cfg.crcInitOnes) 0xffffffffL else 0L
              } else {
                e.crc = if (cfg.crcInitOnes) 0xffffL else 0L
              }
          }

          evOutOp match {
            case EvOutOp.None        => ()
            case EvOutOp.FireEv0     => e.ev0Out = true
            case EvOutOp.FireEv1     => e.ev1Out = true
            case EvOutOp.FireHostIrq => e.irqOut = true
          }
      }
    }

    // Apply TX/RX FIFO updates matching SyncFifo exact simultaneous push/pop + flush semantics
    if (in.flushTx) {
      e.txFifo.clear()
    } else {
      val txValid = e.txFifo.nonEmpty
      val txReady = e.txFifo.size < e.txFifoDepthOpt.getOrElse(cfg.fifoDepth)
      val doTxPop = engPopTx && txValid
      val doTxPush = in.hostTxPush.isDefined && (txReady || doTxPop)
      if (doTxPop) e.txFifo.dequeue()
      if (doTxPush) e.txFifo.enqueue(in.hostTxPush.get & 0xff)
      if (!in.clearSticky && in.hostTxPush.isDefined && !txReady && !doTxPop) e.fifoErr = true
      if (!in.clearSticky && engPopTx && !txValid) e.fifoErr = true
    }

    if (in.flushRx) {
      e.rxFifo.clear()
    } else {
      val rxValid = e.rxFifo.nonEmpty
      val rxReady = e.rxFifo.size < cfg.fifoDepth
      val doRxPop = in.hostRxPop && rxValid
      val doRxPush = engPushRx.isDefined && (rxReady || doRxPop)
      if (doRxPop) poppedRx = Some(e.rxFifo.dequeue())
      if (doRxPush) e.rxFifo.enqueue(engPushRx.get & 0xff)
      if (!in.clearSticky && engPushRx.isDefined && !rxReady && !doRxPop) e.fifoErr = true
      if (!in.clearSticky && in.hostRxPop && !rxValid) e.fifoErr = true
    }

    poppedRx
  }
}
