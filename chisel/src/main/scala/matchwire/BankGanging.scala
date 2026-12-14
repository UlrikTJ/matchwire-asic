package matchwire

import chisel3._
import chisel3.util._

/**
 * Shared TCAM bank write-locking, LiveKey broadcast, and 2-level priority
 * muxing logic used by MatchWireTop and the BankGangingCluster formal harness.
 */
object BankGanging {
  import MatchWireSpec._

  def connect(
    n:           Int,
    runEn:       UInt,
    merge01:     Bool,
    merge23:     Bool,
    mergeAll:    Bool,
    banks:       Seq[TcamBank],
    engLiveKeys: Seq[UInt],
    gAllOpt:     Option[Bool] = None
  ): (Vec[Bool], Vec[Bool], Vec[UInt]) = {
    require(n == 1 || n == 2 || n == 4, s"Unsupported bank count n=$n")
    require(banks.length == n && engLiveKeys.length == n)

    val bankLocked = Wire(Vec(n, Bool()))
    val engHit     = Wire(Vec(n, Bool()))
    val engAction  = Wire(Vec(n, UInt(ActionWidth.W)))
    lazy val gAll  = gAllOpt.getOrElse(mergeAll && merge01 && merge23)

    bankLocked(0) := runEn(0)
    if (n >= 2) {
      bankLocked(1) := Mux(merge01, runEn(0), runEn(1))
    }
    if (n == 4) {
      bankLocked(2) := Mux(gAll, runEn(0), runEn(2))
      bankLocked(3) := Mux(gAll, runEn(0), Mux(merge23, runEn(2), runEn(3)))
    }

    if (n == 1) {
      banks(0).io.liveKey := engLiveKeys(0)
      engHit(0)           := banks(0).io.hit
      engAction(0)        := banks(0).io.action
    } else if (n == 2) {
      val key0 = engLiveKeys(0)
      val key1 = engLiveKeys(1)
      banks(0).io.liveKey := key0
      banks(1).io.liveKey := Mux(merge01, key0, key1)

      engHit(0)    := banks(0).io.hit || (merge01 && banks(1).io.hit)
      engAction(0) := Mux(banks(0).io.hit, banks(0).io.action, banks(1).io.action)

      engHit(1)    := !merge01 && banks(1).io.hit
      engAction(1) := banks(1).io.action
    } else {
      val key0 = engLiveKeys(0)
      banks(0).io.liveKey := key0
      banks(1).io.liveKey := Mux(merge01, key0, engLiveKeys(1))
      banks(2).io.liveKey := Mux(gAll, key0, engLiveKeys(2))
      banks(3).io.liveKey := Mux(gAll, key0, Mux(merge23, engLiveKeys(2), engLiveKeys(3)))

      val hit01 = banks(0).io.hit || (merge01 && banks(1).io.hit)
      val act01 = Mux(banks(0).io.hit, banks(0).io.action, banks(1).io.action)
      val hit23 = banks(2).io.hit || (merge23 && banks(3).io.hit)
      val act23 = Mux(banks(2).io.hit, banks(2).io.action, banks(3).io.action)

      engHit(0)    := hit01 || (gAll && hit23)
      engAction(0) := Mux(hit01, act01, act23)

      engHit(1)    := !merge01 && banks(1).io.hit
      engAction(1) := banks(1).io.action

      engHit(2)    := !gAll && hit23
      engAction(2) := act23

      engHit(3)    := !gAll && !merge23 && banks(3).io.hit
      engAction(3) := banks(3).io.action
    }

    (bankLocked, engHit, engAction)
  }
}

/**
 * Standalone 4-bank TCAM ganging wrapper used solely for SymbiYosys formal verification.
 * Exposes flat non-Vec scalar/UInt ports for deterministic SystemVerilog signal names.
 */
class BankGangingCluster(val rulesPerBank: Int = 12) extends Module {
  import MatchWireSpec._

  val io = IO(new Bundle {
    val runEn    = Input(UInt(4.W))
    val merge01  = Input(Bool())
    val merge23  = Input(Bool())
    val mergeAll = Input(Bool())
    val engKey0  = Input(UInt(KeyWidth.W))
    val engKey1  = Input(UInt(KeyWidth.W))
    val engKey2  = Input(UInt(KeyWidth.W))
    val engKey3  = Input(UInt(KeyWidth.W))
    val wrEn     = Input(Bool())
    val wrRuleIdx = Input(UInt(6.W))
    val wrData   = Input(UInt(RuleWidth.W))

    val engHit         = Output(UInt(4.W))
    val engAction0     = Output(UInt(ActionWidth.W))
    val engAction1     = Output(UInt(ActionWidth.W))
    val engAction2     = Output(UInt(ActionWidth.W))
    val engAction3     = Output(UInt(ActionWidth.W))
    val bankLocked     = Output(UInt(4.W))
    val bankWrRejected = Output(UInt(4.W))
    val bankHit        = Output(UInt(4.W))
    val bankAction0    = Output(UInt(ActionWidth.W))
    val bankAction1    = Output(UInt(ActionWidth.W))
    val bankAction2    = Output(UInt(ActionWidth.W))
    val bankAction3    = Output(UInt(ActionWidth.W))
    val bankLiveKey0   = Output(UInt(KeyWidth.W))
    val bankLiveKey1   = Output(UInt(KeyWidth.W))
    val bankLiveKey2   = Output(UInt(KeyWidth.W))
    val bankLiveKey3   = Output(UInt(KeyWidth.W))
  })

  val banks = Seq.fill(4)(Module(new TcamBank(rulesPerBank)))
  val keys  = Seq(io.engKey0, io.engKey1, io.engKey2, io.engKey3)

  val (bankLockedVec, engHitVec, engActionVec) =
    BankGanging.connect(4, io.runEn, io.merge01, io.merge23, io.mergeAll, banks, keys)

  val wrBank = io.wrRuleIdx(5, 4)
  val wrSlot = io.wrRuleIdx(3, 0)
  for (b <- 0 until 4) {
    banks(b).io.locked := bankLockedVec(b)
    banks(b).io.wrEn   := io.wrEn && (wrBank === b.U)
    banks(b).io.wrIdx  := wrSlot
    banks(b).io.wrData := io.wrData
  }

  io.engHit         := engHitVec.asUInt
  io.engAction0     := engActionVec(0)
  io.engAction1     := engActionVec(1)
  io.engAction2     := engActionVec(2)
  io.engAction3     := engActionVec(3)
  io.bankLocked     := bankLockedVec.asUInt
  io.bankWrRejected := VecInit(banks.map(_.io.wrRejected)).asUInt
  io.bankHit        := VecInit(banks.map(_.io.hit)).asUInt
  io.bankAction0    := banks(0).io.action
  io.bankAction1    := banks(1).io.action
  io.bankAction2    := banks(2).io.action
  io.bankAction3    := banks(3).io.action
  io.bankLiveKey0   := banks(0).io.liveKey
  io.bankLiveKey1   := banks(1).io.liveKey
  io.bankLiveKey2   := banks(2).io.liveKey
  io.bankLiveKey3   := banks(3).io.liveKey
}
