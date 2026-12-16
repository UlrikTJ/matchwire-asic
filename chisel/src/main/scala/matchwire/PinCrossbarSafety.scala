package matchwire

import chisel3._
import chisel3.util._

class PinCrossbarSafety(val numEngines: Int = 1) extends Module {
  require(numEngines >= 1 && numEngines <= 4)

  val io = IO(new Bundle {
    // External protocol pins
    val protoUiIn  = Input(UInt(5.W))  // ui_in[7:3]
    val protoUioIn = Input(UInt(8.W))  // uio_in[7:0] (pad input, never uio_out)
    val protoUoOut = Output(UInt(6.W)) // uo_out[7:2]
    val uioOut     = Output(UInt(8.W)) // uio_out[7:0]
    val uioOe      = Output(UInt(8.W)) // uio_oe[7:0]

    // Configuration
    val odMask     = Input(UInt(8.W))
    val uioOutSel  = Input(Vec(8, UInt(4.W)))
    val uoOutSel   = Input(Vec(6, UInt(4.W)))
    val inASel     = Input(Vec(numEngines, UInt(4.W)))
    val inBSel     = Input(Vec(numEngines, UInt(4.W)))

    // Engine outputs -> Crossbar (3 outputs per engine)
    val engOutA    = Input(Vec(numEngines, new PinDrive))
    val engOutB    = Input(Vec(numEngines, new PinDrive))
    val engOutC    = Input(Vec(numEngines, new PinDrive))

    // Synchronized inputs -> Engines
    val engInA     = Output(Vec(numEngines, Bool()))
    val engInARise = Output(Vec(numEngines, Bool()))
    val engInAFall = Output(Vec(numEngines, Bool()))
    val engInB     = Output(Vec(numEngines, Bool()))
    val engInBRise = Output(Vec(numEngines, Bool()))
    val engInBFall = Output(Vec(numEngines, Bool()))
    val syncPins   = Output(UInt(13.W))
  })

  // Unconditional 2-FF input synchronizers + 1-FF edge detectors on all 13 protocol inputs
  val extRaw = Cat(io.protoUiIn, io.protoUioIn) // [7:0]=uio_in, [12:8]=ui_in[7:3]
  val sync1  = RegNext(extRaw, 0.U(13.W))
  val sync2  = RegNext(sync1, 0.U(13.W))
  val prev   = RegNext(sync2, 0.U(13.W))

  val riseVec = sync2 & (~prev)
  val fallVec = (~sync2) & prev
  io.syncPins := sync2

  def selectInput(sel: UInt, srcVec: UInt, const0: Bool, const1: Bool): Bool = {
    val muxTable = (0 until 13).map(i => i.U -> srcVec(i)) ++ Seq(
      13.U -> const0,
      14.U -> const1
    )
    MuxLookup(sel, false.B)(muxTable)
  }

  for (e <- 0 until numEngines) {
    io.engInA(e)     := selectInput(io.inASel(e), sync2, false.B, true.B)
    io.engInARise(e) := selectInput(io.inASel(e), riseVec, false.B, false.B)
    io.engInAFall(e) := selectInput(io.inASel(e), fallVec, false.B, false.B)

    io.engInB(e)     := selectInput(io.inBSel(e), sync2, false.B, true.B)
    io.engInBRise(e) := selectInput(io.inBSel(e), riseVec, false.B, false.B)
    io.engInBFall(e) := selectInput(io.inBSel(e), fallVec, false.B, false.B)
  }

  // Flipped Output Crossbar: 16-entry source pool per physical output pin (collision-free)
  val zeroDrive = Wire(new PinDrive)
  zeroDrive.v  := false.B
  zeroDrive.oe := false.B

  val const0Drive = Wire(new PinDrive)
  const0Drive.v  := false.B
  const0Drive.oe := true.B

  val const1Drive = Wire(new PinDrive)
  const1Drive.v  := true.B
  const1Drive.oe := true.B

  val engineSources = Seq.tabulate(4) { e =>
    if (e < numEngines) Seq(io.engOutA(e), io.engOutB(e), io.engOutC(e))
    else Seq(zeroDrive, zeroDrive, zeroDrive)
  }.flatten

  val allSources = engineSources ++ Seq(const0Drive, const1Drive, zeroDrive, zeroDrive)
  val srcVec     = VecInit(allSources)

  // Bidirectional uio[7:0] with unbypassable pad-edge Open-Drain guard
  val uioOutWires = Wire(Vec(8, Bool()))
  val uioOeWires  = Wire(Vec(8, Bool()))
  for (p <- 0 until 8) {
    val drv = srcVec(io.uioOutSel(p))
    val od  = io.odMask(p)
    uioOutWires(p) := Mux(od, false.B, drv.v)
    uioOeWires(p)  := Mux(od, drv.oe && !drv.v, drv.oe)
  }
  io.uioOut := uioOutWires.asUInt
  io.uioOe  := uioOeWires.asUInt

  // Dedicated push-pull uo_out[7:2]: HI-Z drives 0 safely
  val uoOutWires = Wire(Vec(6, Bool()))
  for (k <- 0 until 6) {
    val drv = srcVec(io.uoOutSel(k))
    uoOutWires(k) := Mux(drv.oe, drv.v, false.B)
  }
  io.protoUoOut := uoOutWires.asUInt
}
