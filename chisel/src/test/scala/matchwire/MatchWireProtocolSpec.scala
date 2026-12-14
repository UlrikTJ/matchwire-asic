package matchwire

import chisel3._
import chisel3.simulator.scalatest.ChiselSim
import org.scalatest.flatspec.AnyFlatSpec
import org.scalatest.matchers.should.Matchers
import scala.collection.mutable.ArrayBuffer

class MatchWireProtocolSpec extends AnyFlatSpec with ChiselSim with Matchers {
  import MatchWireDsl._
  import MatchWireSpec._

  class HostSpiDriver(dut: MatchWireTop, halfPeriod: Int = 5) {
    private var curUiIn  = 0x02 // cs_n = 1, sclk = 0, mosi = 0
    private var curUioIn = 0x00
    var onCycle: () => Unit = () => ()

    def step(cycles: Int): Unit = {
      for (_ <- 0 until cycles) {
        dut.clock.step(1)
        onCycle()
      }
    }

    def setProtoUiIn(bits7to3: Int): Unit = {
      curUiIn = (curUiIn & 0x07) | ((bits7to3 & 0x1f) << 3)
      dut.io.ui_in.poke(curUiIn.U)
    }

    def setUioIn(v: Int): Unit = {
      curUioIn = v & 0xff
      dut.io.uio_in.poke(curUioIn.U)
    }

    private def driveSpi(sclk: Int, csN: Int, mosi: Int): Unit = {
      curUiIn = (curUiIn & 0xf8) | ((mosi & 1) << 2) | ((csN & 1) << 1) | (sclk & 1)
      dut.io.ui_in.poke(curUiIn.U)
    }

    def xfer(bytes: Seq[Int]): Seq[Int] = {
      val rx = ArrayBuffer[Int]()
      driveSpi(0, 0, 0)
      step(4)

      for (b <- bytes) {
        var r = 0
        for (bit <- 7 to 0 by -1) {
          val mosiBit = (b >> bit) & 1
          driveSpi(0, 0, mosiBit)
          step(halfPeriod)
          val misoBit = (dut.io.uo_out.peek().litValue.toInt) & 1
          r = (r << 1) | misoBit
          driveSpi(1, 0, mosiBit)
          step(halfPeriod)
        }
        rx += r
      }

      driveSpi(0, 0, 0)
      step(2)
      driveSpi(0, 1, 0)
      step(4)
      rx.toSeq
    }

    def writeCfg(addr: Int, data: Int*): Unit = {
      xfer(Seq(SpiCmd.WriteCfg, addr) ++ data)
    }

    def readStatus(idx: Int): Int = {
      xfer(Seq(SpiCmd.ReadStatus, idx, 0x00)).last
    }

    def commitRule(ruleIdx: Int, rule: Rule): Unit = {
      xfer(Seq(SpiCmd.WriteStaging) ++ rule.stagingBytes)
      xfer(Seq(SpiCmd.CommitRule, ruleIdx))
    }

    def loadProgram(bank: Int, rules: Seq[Rule]): Unit = {
      rules.zipWithIndex.foreach { case (r, i) =>
        commitRule((bank << 4) | i, r)
      }
      // Clear remaining rules in bank
      for (i <- rules.length until 16) {
        commitRule((bank << 4) | i, Rule(Key(), Act(0), valid = false))
      }
    }

    def pushTx(eng: Int, bytes: Seq[Int]): Unit = {
      xfer(Seq(SpiCmd.PushTx, eng) ++ bytes)
    }

    def popRx(eng: Int): Int = {
      xfer(Seq(SpiCmd.PopRx, eng, 0x00)).last
    }
  }

  private def resetDut(dut: MatchWireTop): Unit = {
    dut.reset.poke(true.B)
    dut.io.ui_in.poke(0x02.U) // cs_n = 1
    dut.io.uio_in.poke(0.U)
    dut.clock.step(4)
    dut.reset.poke(false.B)
    dut.clock.step(2)
  }

  behavior of "MatchWireTop end-to-end via Host SPI"

  it should "respond to WHOAMI, enforce open-drain safety, write lock, and watchdog IRQ" in {
    simulate(new MatchWireTop(MatchWireParams(numBanks = 1))) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      spi.readStatus(StatusIdx.WhoAmI) should be (WhoAmIMagic)

      // Test pad-edge open-drain guard: rule always drives outA=1 on uio[0], with odMask[0]=1
      spi.writeCfg(CfgAddr.OdMask, 0x01)
      spi.writeCfg(CfgAddr.UioOutSel0, 0x00) // uio[0] = E0.outA
      spi.commitRule(0, Rule(Key(state = Some(0)), Act(1, outA = OutOp.Drive1)))
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffWdogLo, 12, 0) // watchdog trips after 12 cycles in state 1
      spi.writeCfg(CfgAddr.RunMerge, 0x01) // run_en[0] = 1

      // Verify write lock rejects rule commit while running
      spi.commitRule(1, Rule(Key(state = Some(0)), Act(0)))
      val sticky = spi.readStatus(StatusIdx.StickyErr)
      (sticky & 0x80) should be (0x80)

      // Check open-drain: DRIVE_1 must NOT set uio_oe(0)=1 && uio_out(0)=1
      dut.clock.step(2)
      val uioOut = dut.io.uio_out.peek().litValue.toInt
      val uioOe  = dut.io.uio_oe.peek().litValue.toInt
      (uioOe & uioOut & 1) should be (0)

      // Wait for watchdog trip -> forces safe idle + wdog_fault + host_irq
      dut.clock.step(20)
      val runWdog = spi.readStatus(StatusIdx.RunWdog)
      (runWdog & 0x10) should be (0x10)
      (dut.io.uo_out.peek().litValue.toInt & 0x02) should be (0x02) // host_irq high
    }
  }

  it should "emulate UART TX accurately over uo_out[2]" in {
    simulate(new MatchWireTop(MatchWireParams(numBanks = 1))) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      val bitPeriod = 16
      spi.writeCfg(CfgAddr.UoOutSel0, 0x00) // uo_out[2] = E0.outA
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT0Lo, bitPeriod - 1, 0)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCntAuxCfg, 0x07) // N_cfg = 7
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCtrlEv, 0x00)    // LSB-first
      spi.loadProgram(0, Protocols.uartTxRules())
      spi.pushTx(0, Seq(0x55, 0xa3))
      spi.writeCfg(CfgAddr.RunMerge, 0x01)

      // Sample UART TX pin on uo_out[2]
      val decoded = ArrayBuffer[Int]()
      var cycles = 0
      while (decoded.length < 2 && cycles < 600) {
        // Wait for falling edge (start bit)
        while (((dut.io.uo_out.peek().litValue.toInt >> 2) & 1) == 1 && cycles < 600) {
          dut.clock.step(1); cycles += 1
        }
        if (cycles < 600) {
          dut.clock.step(bitPeriod / 2)
          ((dut.io.uo_out.peek().litValue.toInt >> 2) & 1) should be (0) // start bit
          var b = 0
          for (i <- 0 until 8) {
            dut.clock.step(bitPeriod)
            val bit = (dut.io.uo_out.peek().litValue.toInt >> 2) & 1
            b |= (bit << i)
          }
          dut.clock.step(bitPeriod)
          ((dut.io.uo_out.peek().litValue.toInt >> 2) & 1) should be (1) // stop bit
          decoded += b
          cycles += bitPeriod * 10
        }
      }
      decoded.toSeq should be (Seq(0x55, 0xa3))
    }
  }

  it should "emulate UART RX with glitch rejection and +3% baud drift" in {
    simulate(new MatchWireTop(MatchWireParams(numBanks = 1))) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      // 32 cycles/bit nominal -> T0=31, T1=15; test +3% drift (33 cycles/bit)
      spi.setProtoUiIn(0x01) // ui_in[3] = 1 (UART idle high)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT0Lo, 31, 0)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT1Lo, 15, 0)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCntAuxCfg, 0x07)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffInMux, 0x08) // inA = ui_in[3] (idx 8)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCtrlEv, 0x00) // LSB-first
      spi.loadProgram(0, Protocols.uartRxRules())
      spi.writeCfg(CfgAddr.RunMerge, 0x01)
      dut.clock.step(5)

      // Inject 3-cycle false-start glitch -> must be rejected!
      spi.setProtoUiIn(0x00); dut.clock.step(3); spi.setProtoUiIn(0x01); dut.clock.step(40)
      (spi.readStatus(StatusIdx.FifoFlags) & 0x10) should be (0) // rx_valid == 0

      // Send two bytes at +3% baud drift (33 cycles/bit)
      for (byteVal <- Seq(0x4a, 0xe7)) {
        spi.setProtoUiIn(0x00); dut.clock.step(33) // start
        for (i <- 0 until 8) {
          spi.setProtoUiIn((byteVal >> i) & 1); dut.clock.step(33)
        }
        spi.setProtoUiIn(0x01); dut.clock.step(33) // stop
      }
      dut.clock.step(20)
      (spi.readStatus(StatusIdx.FifoFlags) & 0x10) should be (0x10) // rx_valid == 1
      spi.popRx(0) should be (0x4a)
      spi.popRx(0) should be (0xe7)
    }
  }

  it should "emulate full-duplex SPI Master (Mode 0 & Mode 3)" in {
    for (mode3 <- Seq(false, true)) {
      simulate(new MatchWireTop(MatchWireParams(numBanks = 1))) { dut =>
        resetDut(dut)
        val spi = new HostSpiDriver(dut)

        // Pin map: uo_out[2]=MOSI(outA), uo_out[3]=SCLK(outB), uo_out[4]=CS_N(outC), ui_in[3]=MISO
        spi.writeCfg(CfgAddr.UoOutSel0, 0x00, 0x01, 0x02) // E0.outA, E0.outB, E0.outC
        spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT0Lo, 4, 0) // 5 cycles half-period
        spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCntAuxCfg, 0x07)
        spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffInMux, 0x08) // inA = ui_in[3]
        spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCtrlEv, 0x80) // msb_first = 1
        spi.loadProgram(0, Protocols.spiMasterRules(mode3 = mode3))
        spi.writeCfg(CfgAddr.RunMerge, 0x01) // enter IDLE (CS_N=1, SCLK=CPOL) before pushing TX

        // Simulate external SPI slave responding with 0x6b (hooked on every cycle so bit 7 is never missed)
        val slaveTx  = 0x6b
        var slaveRx  = 0
        var txBitIdx = 7
        var prevSclk = if (mode3) 1 else 0
        var prevCsn  = 1
        var sawCsLow = false
        var done     = false
        var cyc      = 0

        spi.setProtoUiIn((slaveTx >> txBitIdx) & 1)
        spi.onCycle = () => {
          val uo   = dut.io.uo_out.peek().litValue.toInt
          val mosi = (uo >> 2) & 1
          val sclk = (uo >> 3) & 1
          val csn  = (uo >> 4) & 1

          if (csn == 0) {
            sawCsLow = true
            if (prevCsn == 0) {
              if (!mode3) {
                if (prevSclk == 0 && sclk == 1) { slaveRx = ((slaveRx << 1) | mosi) & 0xff }
                if (prevSclk == 1 && sclk == 0 && txBitIdx > 0) {
                  txBitIdx -= 1; spi.setProtoUiIn((slaveTx >> txBitIdx) & 1)
                }
              } else {
                if (prevSclk == 1 && sclk == 0) {
                  spi.setProtoUiIn((slaveTx >> txBitIdx) & 1)
                }
                if (prevSclk == 0 && sclk == 1) {
                  slaveRx = ((slaveRx << 1) | mosi) & 0xff
                  if (txBitIdx > 0) txBitIdx -= 1
                }
              }
            }
          }
          prevSclk = sclk
          prevCsn = csn
        }

        spi.pushTx(0, Seq(0x9d))
        while (!done && cyc < 400) {
          spi.step(1); cyc += 1
          val csn = (dut.io.uo_out.peek().litValue.toInt >> 4) & 1
          if (sawCsLow && csn == 1) {
            done = true
          }
        }
        spi.onCycle = () => ()

        slaveRx should be (0x9d)
        spi.popRx(0) should be (0x6b)
      }
    }
  }

  it should "emulate I2C Master with true open-drain, real slave clock-stretching, and ACK" in {
    simulate(new MatchWireTop(MatchWireParams(numBanks = 1))) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      // uio[0] = SDA (outA/inA), uio[1] = SCL (outB/inB), true open-drain on both
      spi.writeCfg(CfgAddr.OdMask, 0x03)
      spi.writeCfg(CfgAddr.UioOutSel0, 0x00, 0x01)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT0Lo, 4, 0)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT1Lo, 4, 0) // >= 4 cycles for 2-FF sync!
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCntAuxCfg, 0x07)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffInMux, 0x10) // inA=uio[0], inB=uio[1]
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCtrlEv, 0x80) // msb_first=1
      spi.loadProgram(0, Protocols.i2cMasterTxRules())
      spi.pushTx(0, Seq(0xa4))

      // External open-drain bus model + slave clock stretching + ACK (active during RunMerge trailing clocks)
      var prevSda = 1
      var prevScl = 1
      var bitCount = 0
      var rxByte = 0
      var stretchArmed = false
      var ackArmed = false
      var stretchCycles = 0
      var sawStretch = false
      var sawStop = false
      var cyc = 0

      spi.setUioIn(0x03)
      spi.onCycle = () => {
        val uioOut = dut.io.uio_out.peek().litValue.toInt
        val uioOe  = dut.io.uio_oe.peek().litValue.toInt

        // Assert pad-edge open-drain invariant on every cycle: never drive high!
        ((uioOe & uioOut) & 0x03) should be (0)

        val masterSdaLow = (uioOe & 1) != 0 && (uioOut & 1) == 0
        val masterSclLow = (uioOe & 2) != 0 && (uioOut & 2) == 0

        if (bitCount == 4 && masterSclLow) {
          stretchArmed = true
        }
        if (bitCount == 8 && masterSclLow) {
          ackArmed = true
        }
        if (bitCount == 9 && masterSclLow) {
          ackArmed = false
        }

        // Slave stretches SCL low for 18 cycles on bit 4 release, and pulls SDA low on ACK bit (bitCount == 8)
        val slaveAckLow = ackArmed && !masterSdaLow
        val slaveSclLow = if (stretchArmed && !masterSclLow && stretchCycles < 18) {
          stretchCycles += 1; sawStretch = true; true
        } else false

        val sdaWire = if (masterSdaLow || slaveAckLow) 0 else 1
        val sclWire = if (masterSclLow || slaveSclLow) 0 else 1
        spi.setUioIn((sclWire << 1) | sdaWire)

        if (prevScl == 0 && sclWire == 1) {
          if (bitCount < 8) {
            rxByte = ((rxByte << 1) | sdaWire) & 0xff
          }
          bitCount += 1
        }
        if (sclWire == 1 && prevSda == 0 && sdaWire == 1 && bitCount >= 9) {
          sawStop = true
        }

        prevSda = sdaWire
        prevScl = sclWire
      }

      spi.writeCfg(CfgAddr.RunMerge, 0x01)
      while (!sawStop && cyc < 700) {
        spi.step(1); cyc += 1
      }
      spi.onCycle = () => ()

      sawStretch should be (true)
      sawStop should be (true)
      rxByte should be (0xa4)
      (spi.popRx(0) & 1) should be (0) // ACK sampled!
    }
  }

  it should "emulate a photonic coincidence window with deterministic feed-forward strobe" in {
    simulate(new MatchWireTop(MatchWireParams(numBanks = 1))) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      // inA=ui_in[3] (Det A), inB=ui_in[4] (Det B), outA=uo_out[2] (Switch Strobe)
      spi.writeCfg(CfgAddr.UoOutSel0, 0x00)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT0Lo, 10, 0) // Coincidence window = 10 cycles
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT1Lo, 6, 0)  // Strobe pulse = 6 cycles
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffInMux, 0x98) // inA=ui_in[3](8), inB=ui_in[4](9)
      spi.loadProgram(0, Protocols.photonicCoincidenceRules())
      spi.writeCfg(CfgAddr.RunMerge, 0x01)
      dut.clock.step(4)

      // Non-coincident pulses (16 cycles apart > window 10): strobe must stay 0
      spi.setProtoUiIn(0x01); dut.clock.step(2); spi.setProtoUiIn(0x00)
      dut.clock.step(16)
      spi.setProtoUiIn(0x02); dut.clock.step(2); spi.setProtoUiIn(0x00)
      for (_ <- 0 until 15) {
        ((dut.io.uo_out.peek().litValue.toInt >> 2) & 1) should be (0)
        dut.clock.step(1)
      }

      // Coincident pulses (4 cycles apart <= window 10): strobe MUST fire!
      spi.setProtoUiIn(0x01); dut.clock.step(2); spi.setProtoUiIn(0x00)
      dut.clock.step(2)
      spi.setProtoUiIn(0x02); dut.clock.step(2); spi.setProtoUiIn(0x00)

      var sawStrobe = false
      for (_ <- 0 until 10) {
        if (((dut.io.uo_out.peek().litValue.toInt >> 2) & 1) == 1) sawStrobe = true
        dut.clock.step(1)
      }
      sawStrobe should be (true)
    }
  }
}
