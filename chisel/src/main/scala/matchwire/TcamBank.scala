package matchwire

import chisel3._
import chisel3.util._

class TcamBank(val rules: Int = 16) extends Module {
  require(rules >= 2 && isPow2(rules), "TCAM rules must be a power of 2 >= 2")
  private val idxWidth = log2Ceil(rules)

  val io = IO(new Bundle {
    val liveKey    = Input(UInt(MatchWireSpec.KeyWidth.W))
    val hit        = Output(Bool())
    val matchedIdx = Output(UInt(idxWidth.W))
    val action     = Output(UInt(MatchWireSpec.ActionWidth.W))

    val locked     = Input(Bool())
    val wrEn       = Input(Bool())
    val wrIdx      = Input(UInt(idxWidth.W))
    val wrData     = Input(UInt(MatchWireSpec.RuleWidth.W))
    val wrRejected = Output(Bool())
  })

  val keyVal  = RegInit(VecInit(Seq.fill(rules)(0.U(MatchWireSpec.KeyWidth.W))))
  val keyMask = RegInit(VecInit(Seq.fill(rules)(0.U(MatchWireSpec.KeyWidth.W))))
  val valid   = RegInit(VecInit(Seq.fill(rules)(false.B)))
  val actReg  = RegInit(VecInit(Seq.fill(rules)(0.U(MatchWireSpec.ActionWidth.W))))

  private case class MatchNode(hit: Bool, idx: UInt, act: UInt)

  private def reduceTree(nodes: Seq[MatchNode]): MatchNode = {
    if (nodes.length == 1) nodes.head
    else {
      val paired = nodes.grouped(2).map {
        case Seq(left, right) =>
          MatchNode(
            hit = left.hit || right.hit,
            idx = Mux(left.hit, left.idx, right.idx),
            act = Mux(left.hit, left.act, right.act)
          )
        case Seq(only) => only
      }.toSeq
      reduceTree(paired)
    }
  }

  private val leaves = (0 until rules).map { i =>
    val h = valid(i) && (((io.liveKey ^ keyVal(i)) & keyMask(i)) === 0.U)
    MatchNode(h, i.U(idxWidth.W), actReg(i))
  }
  private val winner = reduceTree(leaves)

  io.hit        := winner.hit
  io.matchedIdx := winner.idx
  io.action     := Mux(winner.hit, winner.act, 0.U(MatchWireSpec.ActionWidth.W))

  io.wrRejected := io.wrEn && io.locked

  when(io.wrEn && !io.locked) {
    keyVal(io.wrIdx)  := io.wrData(19, 0)
    keyMask(io.wrIdx) := io.wrData(39, 20)
    valid(io.wrIdx)   := io.wrData(40)
    actReg(io.wrIdx)  := io.wrData(68, 41)
  }
}
