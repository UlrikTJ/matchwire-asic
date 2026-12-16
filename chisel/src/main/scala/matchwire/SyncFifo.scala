package matchwire

import chisel3._
import chisel3.util._

class SyncFifo(val width: Int = 8, val depth: Int = 4) extends Module {
  require(depth >= 2 && isPow2(depth), "FIFO depth must be a power of 2 >= 2")

  private val ptrWidth   = log2Ceil(depth)
  private val countWidth = log2Ceil(depth + 1)

  val io = IO(new Bundle {
    val push        = Input(Bool())
    val pushData    = Input(UInt(width.W))
    val pop         = Input(Bool())
    val popData     = Output(UInt(width.W))
    val valid       = Output(Bool())
    val ready       = Output(Bool())
    val count       = Output(UInt(countWidth.W))
    val flush       = Input(Bool())
    val clearSticky = Input(Bool())
    val overflow    = Output(Bool())
    val underflow   = Output(Bool())
  })

  val mem       = RegInit(VecInit(Seq.fill(depth)(0.U(width.W))))
  val rdPtr     = RegInit(0.U(ptrWidth.W))
  val wrPtr     = RegInit(0.U(ptrWidth.W))
  val countReg  = RegInit(0.U(countWidth.W))
  val ovfReg    = RegInit(false.B)
  val udfReg    = RegInit(false.B)

  val validWire = countReg =/= 0.U
  val readyWire = countReg =/= depth.U

  val doPop  = !io.flush && io.pop && validWire
  val doPush = !io.flush && io.push && (readyWire || doPop)

  when(io.flush) {
    rdPtr    := 0.U
    wrPtr    := 0.U
    countReg := 0.U
  }.otherwise {
    when(doPush) {
      mem(wrPtr) := io.pushData
      wrPtr := wrPtr + 1.U
    }
    when(doPop) {
      rdPtr := rdPtr + 1.U
    }

    countReg := Mux(
      doPush && !doPop,
      countReg + 1.U,
      Mux(!doPush && doPop, countReg - 1.U, countReg)
    )
  }

  when(io.clearSticky) {
    ovfReg := false.B
    udfReg := false.B
  }.elsewhen(!io.flush) {
    when(io.push && !readyWire && !doPop) {
      ovfReg := true.B
    }
    when(io.pop && !validWire) {
      udfReg := true.B
    }
  }

  io.popData   := Mux(validWire, mem(rdPtr), 0.U(width.W))
  io.valid     := validWire
  io.ready     := readyWire
  io.count     := countReg
  io.overflow  := ovfReg
  io.underflow := udfReg
}
