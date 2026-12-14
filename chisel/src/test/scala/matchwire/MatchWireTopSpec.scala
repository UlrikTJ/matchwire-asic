package matchwire

import chisel3._
import chisel3.simulator.scalatest.ChiselSim
import org.scalatest.flatspec.AnyFlatSpec
import org.scalatest.matchers.should.Matchers
import scala.util.Random

class MatchWireTopSpec extends AnyFlatSpec with ChiselSim with Matchers {

  behavior of "MatchWireTop"

  it should "reset cleanly and synchronize inputs through 2-FF stages" in {
    simulate(new MatchWireTop) { dut =>
      dut.reset.poke(true.B)
      dut.io.ui_in.poke(0.U)
      dut.io.uio_in.poke(0.U)
      dut.clock.step(2)
      dut.reset.poke(false.B)

      dut.io.uo_out.expect(0.U)
      dut.io.uio_out.expect(0.U)
      dut.io.uio_oe.expect(0.U)

      dut.io.ui_in.poke(20.U)
      dut.io.uio_in.poke(30.U)
      dut.clock.step(3)
      dut.io.uo_out.expect(50.U)
      dut.io.uio_out.expect(0.U)
      dut.io.uio_oe.expect(0.U)

      dut.io.ui_in.poke(100.U)
      dut.io.uio_in.poke(55.U)
      dut.clock.step(3)
      dut.io.uo_out.expect(155.U)
      dut.io.uio_oe.expect(0.U)
    }
  }

  it should "match a 3-stage Scala reference model over 256 randomized cycles" in {
    simulate(new MatchWireTop) { dut =>
      val rng = new Random(0x20261214L)
      var uiStage1, uiStage2, uioStage1, uioStage2, outModel = 0

      dut.reset.poke(true.B)
      dut.io.ui_in.poke(0.U)
      dut.io.uio_in.poke(0.U)
      dut.clock.step(2)
      dut.reset.poke(false.B)

      for (_ <- 0 until 256) {
        val doReset = rng.nextInt(40) == 0
        val uiVal   = rng.nextInt(256)
        val uioVal  = rng.nextInt(256)

        dut.io.uo_out.expect(outModel.U)
        dut.io.uio_out.expect(0.U)
        dut.io.uio_oe.expect(0.U)

        dut.reset.poke(doReset.B)
        dut.io.ui_in.poke(uiVal.U)
        dut.io.uio_in.poke(uioVal.U)
        dut.clock.step(1)

        if (doReset) {
          uiStage1 = 0
          uiStage2 = 0
          uioStage1 = 0
          uioStage2 = 0
          outModel = 0
        } else {
          outModel  = (uiStage2 + uioStage2) & 0xff
          uiStage2  = uiStage1
          uiStage1  = uiVal
          uioStage2 = uioStage1
          uioStage1 = uioVal
        }
      }
    }
  }
}
