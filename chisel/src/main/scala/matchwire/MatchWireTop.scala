package matchwire

import chisel3._
import circt.stage.ChiselStage
import java.nio.charset.StandardCharsets
import java.nio.file.{Files, Paths}

/**
 * Day-0 bring-up top module for MatchWire on Tiny Tapeout.
 * Exercises unconditional 2-FF input synchronizers and registered outputs
 * with deterministic reset (zero X-propagation in Gate-Level Simulation).
 */
class MatchWireTop extends Module {
  val io = IO(new Bundle {
    val ui_in   = Input(UInt(8.W))
    val uo_out  = Output(UInt(8.W))
    val uio_in  = Input(UInt(8.W))
    val uio_out = Output(UInt(8.W))
    val uio_oe  = Output(UInt(8.W))
  })

  // Unconditional 2-FF input synchronizers
  val uiSync  = RegNext(RegNext(io.ui_in, 0.U(8.W)), 0.U(8.W))
  val uioSync = RegNext(RegNext(io.uio_in, 0.U(8.W)), 0.U(8.W))

  // Registered bring-up smoke datapath
  val outReg = RegInit(0.U(8.W))
  outReg := uiSync + uioSync

  io.uo_out  := outReg
  io.uio_out := 0.U
  io.uio_oe  := 0.U
}

object EmitVerilog extends App {
  val rawSv = ChiselStage.emitSystemVerilog(
    gen = new MatchWireTop,
    firtoolOpts = Array(
      "--disable-all-randomization",
      "--strip-debug-info",
      "--default-layer-specialization=disable",
      "--lowering-options=disallowLocalVariables,disallowPackedArrays,locationInfoStyle=wrapInAtSquareBracket"
    )
  )
  val marker = "// ----- 8< ----- FILE"
  val sv = rawSv.indexOf(marker) match {
    case idx if idx >= 0 => rawSv.substring(0, idx)
    case _               => rawSv
  }

  val outPath = Paths.get("..", "src", "MatchWireTop.v")
  Files.writeString(outPath, sv, StandardCharsets.UTF_8)
}
