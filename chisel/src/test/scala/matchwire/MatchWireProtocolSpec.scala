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

    def loadProgram(bank: Int, rules: Seq[Rule], rulesPerBank: Int = 12): Unit = {
      rules.zipWithIndex.foreach { case (r, i) =>
        val targetBank = bank + (i / rulesPerBank)
        val slot       = i % rulesPerBank
        commitRule((targetBank << 4) | slot, r)
      }
      // Clear remaining slots in each occupied bank cleanly (round 1x48's 3-bank occupancy up to 4)
      val rawBanks     = (math.max(1, rules.length) + rulesPerBank - 1) / rulesPerBank
      val numBanksUsed = if (rawBanks == 3) 4 else rawBanks
      for (i <- rules.length until (numBanksUsed * rulesPerBank)) {
        val targetBank = bank + (i / rulesPerBank)
        val slot       = i % rulesPerBank
        commitRule((targetBank << 4) | slot, Rule(Key(), Act(0), valid = false))
      }
    }

    def pushTx(eng: Int, bytes: Seq[Int]): Unit = {
      xfer(Seq(SpiCmd.PushTx, eng) ++ bytes)
    }

    def popRx(eng: Int): Int = {
      xfer(Seq(SpiCmd.PopRx, eng, 0x00)).last
    }

    def popRxBurst(eng: Int, count: Int): Seq[Int] = {
      if (count <= 0) Seq.empty
      else if (count == 1) Seq(popRx(eng))
      else xfer(Seq(SpiCmd.PopRx, eng) ++ Seq.fill(count - 1)(0x01) :+ 0x00).drop(2)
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

  /** 1-Wire device on a wired-AND bus, one call per clock cycle with the master's drive; returns whether the
    * device pulls the bus low. `us` is cycles per microsecond. It answers a reset (low >= 480 us) with a presence
    * pulse 30-150 us after release, samples write slots 30 us in, answers read slots after [0xCC, 0xBE] with
    * `scratch`, and records any master timing outside the 1-Wire standard-speed limits in `errors`. */
  private class OneWireDevice(us: Int, scratch: Seq[Int], var present: Boolean = true) {
    val written = ArrayBuffer[Int]()
    val errors  = ArrayBuffer[String]()
    var resets  = 0
    private var cyc = 0
    private var lowStart = -1
    private var released = -1
    private var afterReset = -1
    private var pullFrom = 0
    private var pullTo = 0
    private var sampleAt = -1
    private var bits = 0
    private var nbits = 0
    private val reading = scala.collection.mutable.Queue[Int]()

    def deviceLow: Boolean = pullFrom <= cyc && cyc < pullTo

    /** Advance one cycle; `masterLow` is the master's drive, `bus` the wired-AND result of the last cycle. */
    def step(masterLow: Boolean, bus: Int): Unit = {
      cyc += 1
      if (masterLow && lowStart < 0) {
        lowStart = cyc
        if (afterReset >= 0) {
          if (cyc - afterReset < 480 * us) errors += s"first slot ${(cyc - afterReset) / us} us after the reset"
          afterReset = -1
        }
        if (released >= 0 && cyc - released < us) errors += "slot recovery under 1 us"
        if (present && reading.nonEmpty) {
          val bit = (reading.head >> nbits) & 1
          nbits += 1
          if (nbits == 8) { reading.dequeue(); nbits = 0 }
          if (bit == 0) { pullFrom = cyc; pullTo = cyc + 30 * us }
        } else if (present) {
          sampleAt = cyc + 30 * us
        }
      } else if (!masterLow && lowStart >= 0) {
        val low = cyc - lowStart
        lowStart = -1
        released = cyc
        if (low >= 480 * us) {
          resets += 1
          bits = 0; nbits = 0; reading.clear(); sampleAt = -1; afterReset = cyc
          if (present) { pullFrom = cyc + 30 * us; pullTo = cyc + 150 * us }
        } else if (!((low >= us && low <= 15 * us) || (low >= 60 * us && low <= 120 * us))) {
          errors += s"slot low for $low cycles: neither a 1/read nor a 0"
        }
      }
      if (sampleAt >= 0 && cyc == sampleAt) {
        sampleAt = -1
        bits |= bus << nbits
        nbits += 1
        if (nbits == 8) {
          written += bits
          bits = 0; nbits = 0
          if (written.takeRight(2) == Seq(0xcc, 0xbe)) reading ++= scratch
        }
      }
    }
  }

  behavior of "MatchWireTop end-to-end via Host SPI"

  it should "respond to WHOAMI, enforce open-drain safety, write lock, ClearSticky, IrqEn, partial mergeAll, and watchdog IRQ" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      spi.readStatus(StatusIdx.WhoAmI) should be (WhoAmIMagic)

      // Test pad-edge open-drain guard LIVE before watchdog trips (wdogLimit=0 first):
      // Rule 0: IDLE & txValid=0 -> IDLE with Drive0 (uio_oe[0]=1, uio_out[0]=0)
      // Rule 1: IDLE & txValid=1 -> state 1 with Drive1 (masked to Hi-Z: uio_oe[0]=0, uio_out[0]=0)
      spi.writeCfg(CfgAddr.OdMask, 0x01)
      spi.writeCfg(CfgAddr.UioOutSel0, 0x00) // uio[0] = E0.outA
      spi.commitRule(0, Rule(Key(state = Some(0), txValid = Some(0)), Act(0, outA = OutOp.Drive0)))
      spi.commitRule(1, Rule(Key(state = Some(0), txValid = Some(1)), Act(1, outA = OutOp.Drive1, fifo = FifoOp.PopTx)))
      spi.commitRule(2, Rule(Key(state = Some(1)), Act(1, outA = OutOp.Drive1)))
      spi.writeCfg(CfgAddr.RunMerge, 0x01) // run_en[0] = 1, wdogLimit = 0

      dut.clock.step(2)
      (dut.io.uio_oe.peek().litValue.toInt & 0x01) should be (1)
      (dut.io.uio_out.peek().litValue.toInt & 0x01) should be (0)

      // Trigger Rule 1 (Drive1) while running and check open-drain mask while state == 1
      spi.pushTx(0, Seq(0x11))
      spi.readStatus(StatusIdx.Eng0State) should be (1)
      val uioOut = dut.io.uio_out.peek().litValue.toInt
      val uioOe  = dut.io.uio_oe.peek().litValue.toInt
      (uioOe & 0x01) should be (0)
      (uioOut & 0x01) should be (0)

      // Verify write lock rejects rule commit while running, and ClearSticky clears it
      spi.commitRule(3, Rule(Key(state = Some(0)), Act(0)))
      (spi.readStatus(StatusIdx.StickyErr) & 0x80) should be (0x80)
      spi.writeCfg(CfgAddr.ClearSticky, 0x01)
      spi.readStatus(StatusIdx.StickyErr) should be (0x00)

      // Out-of-range slot index (12 >= 12) sets writeLockedErr even on halted Bank 1
      spi.commitRule((1 << 4) | 12, Rule(Key(state = Some(0)), Act(0)))
      (spi.readStatus(StatusIdx.StickyErr) & 0x80) should be (0x80)
      spi.writeCfg(CfgAddr.ClearSticky, 0x01)
      spi.readStatus(StatusIdx.StickyErr) should be (0x00)

      // Arm watchdog=12 while already in state 1 -> forces safe idle + wdog_fault + host_irq
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffWdogLo, 12, 0)
      dut.clock.step(20)
      (spi.readStatus(StatusIdx.RunWdog) & 0x10) should be (0x10)
      spi.readStatus(StatusIdx.Eng0State) should be (0)
      (dut.io.uo_out.peek().litValue.toInt & 0x02) should be (0x02) // host_irq high

      // Verify IrqEn masks and re-enables host_irq cleanly
      spi.writeCfg(CfgAddr.IrqEn, 0x00)
      dut.clock.step(2)
      (dut.io.uo_out.peek().litValue.toInt & 0x02) should be (0x00)
      spi.writeCfg(CfgAddr.IrqEn, 0x04) // wdog_irq_en = 1
      dut.clock.step(2)
      (dut.io.uo_out.peek().litValue.toInt & 0x02) should be (0x02)
      spi.writeCfg(CfgAddr.IrqEn, 0x07)

      // ClearSticky recovers from wdogFault and lets E0 resume Rule 0 (Drive0)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffWdogLo, 0, 0)
      spi.writeCfg(CfgAddr.ClearSticky, 0x01)
      dut.clock.step(3)
      (spi.readStatus(StatusIdx.RunWdog) & 0x10) should be (0x00)
      (dut.io.uo_out.peek().litValue.toInt & 0x02) should be (0x00)
      (dut.io.uio_oe.peek().litValue.toInt & 0x01) should be (1)

      // Partial mergeAll (0x41/0x51/0x61) must NOT merge Bank 2 into E0; full 0x71 MUST
      spi.writeCfg(CfgAddr.RunMerge, 0x00)
      spi.loadProgram(0, Seq.fill(12)(Rule(Key(state = Some(0), inA = Some(1)), Act(0), valid = false)))
      spi.commitRule((2 << 4) | 0, Rule(Key(state = Some(0)), Act(3)))
      spi.commitRule((2 << 4) | 1, Rule(Key(state = Some(3)), Act(3)))
      for (partial <- Seq(0x41, 0x51, 0x61)) {
        spi.writeCfg(CfgAddr.RunMerge, 0x00)
        spi.writeCfg(CfgAddr.RunMerge, partial)
        dut.clock.step(3)
        spi.readStatus(StatusIdx.Eng0State) should be (0)
      }
      spi.writeCfg(CfgAddr.RunMerge, 0x00)
      spi.writeCfg(CfgAddr.RunMerge, 0x71)
      dut.clock.step(3)
      spi.readStatus(StatusIdx.Eng0State) should be (3)
      spi.readStatus(StatusIdx.Eng3State) should be (0)
    }
  }

  it should "emulate UART TX accurately over uo_out[2]" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      val bitPeriod = 16
      spi.writeCfg(CfgAddr.UoOutSel0, 0x00) // uo_out[2] = E0.outA
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT0Lo, bitPeriod - 1, 0)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCntAuxCfg, 0x07) // N_cfg = 7
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCtrlEv, 0x00)    // LSB-first
      spi.loadProgram(0, Protocols.uartTxRules())

      // Enable engine first so uart_tx_idle_high drives uo_out[2]=1 before TX push
      spi.writeCfg(CfgAddr.RunMerge, 0x01)
      spi.step(5)
      ((dut.io.uo_out.peek().litValue.toInt >> 2) & 1) should be (1)

      val txLine = ArrayBuffer[Int]()
      spi.onCycle = () => { txLine += ((dut.io.uo_out.peek().litValue.toInt >> 2) & 1) }
      spi.pushTx(0, Seq(0x55, 0xa3))
      spi.step(400)
      spi.onCycle = () => ()

      // Sample UART TX pin at exact 50% bit centers from confirmed 1->0 start-bit edge
      txLine.head should be (1)
      var idx = txLine.indexOf(0)
      val decoded = ArrayBuffer[Int]()
      for (_ <- 0 until 2) {
        idx should be > 0
        txLine(idx + bitPeriod / 2) should be (0) // start bit
        var b = 0
        for (i <- 0 until 8) {
          b |= (txLine(idx + bitPeriod * (i + 1) + bitPeriod / 2) << i)
        }
        txLine(idx + bitPeriod * 9 + bitPeriod / 2) should be (1) // stop bit
        decoded += b
        if (decoded.length < 2) {
          idx = txLine.indexWhere(_ == 0, idx + bitPeriod * 10 - 2)
        }
      }
      decoded.toSeq should be (Seq(0x55, 0xa3))
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)
    }
  }

  it should "emulate UART RX with glitch rejection and +/-3% baud drift" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      // 32 cycles/bit nominal -> T0=31, T1=15; test +3% (33 cyc/bit) and -3% (31 cyc/bit) drift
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

      // Send two bytes at +3% baud drift (33 cycles/bit) and one byte at -3% drift (31 cycles/bit)
      for ((byteVal, bitCyc) <- Seq((0x4a, 33), (0xe7, 33), (0x93, 31))) {
        spi.setProtoUiIn(0x00); dut.clock.step(bitCyc) // start
        for (i <- 0 until 8) {
          spi.setProtoUiIn((byteVal >> i) & 1); dut.clock.step(bitCyc)
        }
        spi.setProtoUiIn(0x01); dut.clock.step(bitCyc) // stop
      }
      dut.clock.step(20)
      (spi.readStatus(StatusIdx.FifoFlags) & 0x10) should be (0x10) // rx_valid == 1
      spi.popRx(0) should be (0x4a)
      spi.popRx(0) should be (0xe7)
      spi.popRx(0) should be (0x93)

      // Bad stop bit (stop=0 framing error) must be rejected, flag IrqSticky, recover via BREAK_WAIT, then receive 0x55
      spi.writeCfg(CfgAddr.ClearIrq, 0x0f)
      spi.setProtoUiIn(0x00); dut.clock.step(32) // start
      for (i <- 0 until 8) { spi.setProtoUiIn((0xa5 >> i) & 1); dut.clock.step(32) }
      spi.setProtoUiIn(0x00); dut.clock.step(40) // invalid stop=0 (line stays low briefly)
      spi.setProtoUiIn(0x01); dut.clock.step(20) // release back to idle mark=1
      (spi.readStatus(StatusIdx.FifoFlags) & 0x10) should be (0)
      (spi.readStatus(StatusIdx.IrqSticky) & 0x01) should be (0x01)
      spi.writeCfg(CfgAddr.ClearIrq, 0x01)
      // Send valid byte 0x55 after framing error to verify clean recovery
      spi.setProtoUiIn(0x00); dut.clock.step(32)
      for (i <- 0 until 8) { spi.setProtoUiIn((0x55 >> i) & 1); dut.clock.step(32) }
      spi.setProtoUiIn(0x01); dut.clock.step(40)
      spi.popRx(0) should be (0x55)
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)
    }
  }

  it should "emulate full-duplex SPI Master across all 4 modes (Mode 0, 1, 2, 3)" in {
    for ((cpol, cpha) <- Seq((false, false), (false, true), (true, false), (true, true))) {
      simulate(new MatchWireTop()) { dut =>
        resetDut(dut)
        val spi = new HostSpiDriver(dut)

        // Pin map: uo_out[2]=MOSI(outA), uo_out[3]=SCLK(outB), uo_out[4]=CS_N(outC), ui_in[3]=MISO
        spi.writeCfg(CfgAddr.UoOutSel0, 0x00, 0x01, 0x02) // E0.outA, E0.outB, E0.outC
        spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT0Lo, 4, 0) // 5 cycles half-period
        spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCntAuxCfg, 0x07)
        spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffInMux, 0x08) // inA = ui_in[3]
        spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCtrlEv, 0x80) // msb_first = 1
        spi.loadProgram(0, Protocols.spiMasterRules(cpol = cpol, cpha = cpha))
        spi.writeCfg(CfgAddr.RunMerge, 0x01) // enter IDLE (CS_N=1, SCLK=CPOL) before pushing TX

        // Behavioral SPI slave across all (CPOL, CPHA) modes
        val idleClk  = if (cpol) 1 else 0
        val actClk   = if (cpol) 0 else 1
        val slaveTx  = 0x6b
        var slaveRx  = 0
        var bitCount = 0
        var txBitIdx = 7
        var prevSclk = idleClk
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
              val isLeadEdge  = (prevSclk == idleClk) && (sclk == actClk)
              val isTrailEdge = (prevSclk == actClk) && (sclk == idleClk)
              if (!cpha) {
                if (isLeadEdge) { slaveRx = ((slaveRx << 1) | mosi) & 0xff; bitCount += 1 }
                if (isTrailEdge && txBitIdx > 0) {
                  txBitIdx -= 1; spi.setProtoUiIn((slaveTx >> txBitIdx) & 1)
                }
              } else {
                if (isLeadEdge) spi.setProtoUiIn((slaveTx >> txBitIdx) & 1)
                if (isTrailEdge) {
                  slaveRx = ((slaveRx << 1) | mosi) & 0xff
                  bitCount += 1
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

        done should be (true)
        bitCount should be (8)
        slaveRx should be (0x9d)
        spi.popRx(0) should be (0x6b)
        (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)
      }
    }
  }

  it should "emulate the I2C write master with true open-drain, slave clock-stretching, ACK checks and NACK abort" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      // uio[0] = SDA (outA/inA), uio[1] = SCL (outB/inB), true open-drain on both
      spi.writeCfg(CfgAddr.OdMask, 0x03)
      spi.writeCfg(CfgAddr.UioOutSel0, 0x00, 0x01)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT0Lo, 4, 0)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT1Lo, 4, 0) // >= 4 cycles for 2-FF sync!
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCntAuxCfg, 0x07)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffInMux, 0x10)     // inA=uio[0], inB=uio[1]
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCtrlEv, 0x80)    // msb_first=1
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffMatchMode, 0x08) // phaseKeyMode=1 (Key[16]=outC)
      spi.loadProgram(0, Protocols.i2cMasterTxRules())

      // Open-drain bus model with a slave that ACKs (or not) every byte and stretches SCL once
      var prevSda = 1
      var prevScl = 1
      var bitCount = 0
      var curByte = 0
      val gotBytes = ArrayBuffer[Int]()
      var ackLow = false
      var driveAck = true
      var stretchLeft = 0
      var stretched = false
      var sawStretch = false
      var starts = 0
      var stops = 0

      spi.setUioIn(0x03)
      spi.onCycle = () => {
        val uioOut = dut.io.uio_out.peek().litValue.toInt
        val uioOe  = dut.io.uio_oe.peek().litValue.toInt
        ((uioOe & uioOut) & 0x03) should be (0) // never drive high
        val masterSdaLow = (uioOe & 1) != 0 && (uioOut & 1) == 0
        val masterSclLow = (uioOe & 2) != 0 && (uioOut & 2) == 0
        val slaveSclLow = stretchLeft > 0
        if (stretchLeft > 0) { stretchLeft -= 1; sawStretch = true }
        val sda = if (masterSdaLow || ackLow) 0 else 1
        val scl = if (masterSclLow || slaveSclLow) 0 else 1
        spi.setUioIn((scl << 1) | sda)

        if (scl == 1 && prevScl == 1 && sda != prevSda) {
          if (sda == 0) { starts += 1; bitCount = 0; curByte = 0 } else stops += 1
        }
        if (prevScl == 0 && scl == 1) {
          if (bitCount < 8) curByte = ((curByte << 1) | sda) & 0xff
          bitCount += 1
        }
        if (prevScl == 1 && scl == 0) {
          if (bitCount == 4 && !stretched) { stretchLeft = 18; stretched = true }
          if (bitCount == 8) {
            gotBytes += curByte
            ackLow = driveAck
          } else if (bitCount == 9) {
            ackLow = false
            bitCount = 0
            curByte = 0
          }
        }
        prevSda = sda
        prevScl = scl
      }

      // Phase 1: a register write [addr 0x50 W, reg 0x10, data 0x5a] is one transaction
      spi.pushTx(0, Seq(0xa0, 0x10, 0x5a))
      spi.writeCfg(CfgAddr.RunMerge, 0x11) // 2x24 ganged (24 rules span Bank 0 + Bank 1)
      var cyc = 0
      while (stops == 0 && cyc < 2000) { spi.step(1); cyc += 1 }
      spi.step(40)
      stops should be (1)
      starts should be (1)
      sawStretch should be (true)
      gotBytes.toSeq should be (Seq(0xa0, 0x10, 0x5a))
      (spi.readStatus(StatusIdx.FifoFlags) & 0x10) should be (0) // nothing pushed to RX
      (spi.readStatus(StatusIdx.IrqSticky) & 0x01) should be (0)

      // Phase 2: the slave NACKs the address -> IRQ, the rest of the TX FIFO dropped, STOP
      driveAck = false; stretched = false; starts = 0; stops = 0; gotBytes.clear()
      spi.pushTx(0, Seq(0xa2, 0x33, 0x44))
      cyc = 0
      while (stops == 0 && cyc < 2000) { spi.step(1); cyc += 1 }
      spi.step(40)
      spi.onCycle = () => ()
      stops should be (1)
      starts should be (1)
      gotBytes.toSeq should be (Seq(0xa2))
      (spi.readStatus(StatusIdx.IrqSticky) & 0x01) should be (0x01)
      (spi.readStatus(StatusIdx.FifoFlags) & 0x01) should be (0x01)
      spi.readStatus(StatusIdx.Eng0State) should be (0)
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)
    }
  }

  it should "emulate a photonic coincidence window with deterministic feed-forward strobe" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      // inA=ui_in[3] (Det A), inB=ui_in[4] (Det B), outA=uo_out[2] (Switch Strobe)
      spi.writeCfg(CfgAddr.UoOutSel0, 0x00)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT0Lo, 10, 0) // Coincidence window = 10 cycles
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT1Lo, 6, 0)  // Strobe pulse = 7 cycles (T1+1)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffInMux, 0x98) // inA=ui_in[3](8), inB=ui_in[4](9)
      spi.loadProgram(0, Protocols.photonicCoincidenceRules())
      spi.writeCfg(CfgAddr.RunMerge, 0x01)
      dut.clock.step(4)

      // Non-coincident pulses (16 cycles apart > window 10): monitor EVERY cycle from pulse A through after B
      def assertNoStrobeSteps(n: Int): Unit = {
        for (_ <- 0 until n) {
          dut.clock.step(1)
          ((dut.io.uo_out.peek().litValue.toInt >> 2) & 1) should be (0)
        }
      }
      spi.setProtoUiIn(0x01); assertNoStrobeSteps(2); spi.setProtoUiIn(0x00)
      assertNoStrobeSteps(16)
      spi.setProtoUiIn(0x02); assertNoStrobeSteps(2); spi.setProtoUiIn(0x00)
      assertNoStrobeSteps(15)
      spi.setProtoUiIn(0x02); assertNoStrobeSteps(2); spi.setProtoUiIn(0x00)
      assertNoStrobeSteps(16)
      spi.setProtoUiIn(0x01); assertNoStrobeSteps(2); spi.setProtoUiIn(0x00)
      assertNoStrobeSteps(15)

      def checkCoincStrobe(label: String): Unit = {
        val trace = (0 until 15).map { _ =>
          val v = (dut.io.uo_out.peek().litValue.toInt >> 2) & 1
          dut.clock.step(1)
          v
        }
        withClue(s"$label trace=$trace: ") {
          val firstHi = trace.indexOf(1)
          firstHi should be >= 0
          firstHi should be <= 4
          trace.slice(firstHi, firstHi + 7) should be (Seq.fill(7)(1))
          trace.drop(firstHi + 7).forall(_ == 0) should be (true)
        }
      }

      // Case 1: A then B within window
      spi.setProtoUiIn(0x01); dut.clock.step(2); spi.setProtoUiIn(0x00)
      dut.clock.step(2)
      spi.setProtoUiIn(0x02); dut.clock.step(2); spi.setProtoUiIn(0x00)
      checkCoincStrobe("A-first")

      // Case 2: B then A within window
      spi.setProtoUiIn(0x02); dut.clock.step(2); spi.setProtoUiIn(0x00)
      dut.clock.step(2)
      spi.setProtoUiIn(0x01); dut.clock.step(2); spi.setProtoUiIn(0x00)
      checkCoincStrobe("B-first")

      // Case 3: Simultaneous A & B
      spi.setProtoUiIn(0x03); dut.clock.step(2); spi.setProtoUiIn(0x00)
      checkCoincStrobe("simultaneous")
    }
  }

  it should "emulate WS2812B PWM TX with accurate bit timings" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      // Bit 1 = High(24) + Low(12); Bit 0 = High(12) + Low(24) (T0=23, T1=11)
      spi.writeCfg(CfgAddr.UoOutSel0, 0x00) // uo_out[2] = E0.outA
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT0Lo, 23, 0)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT1Lo, 11, 0)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCntAuxCfg, 0x07)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCtrlEv, 0x80) // msb_first = 1
      spi.loadProgram(0, Protocols.ws2812bTxRules())
      spi.writeCfg(CfgAddr.RunMerge, 0x01)
      dut.clock.step(4)

      val txBytes = Seq(0xa5, 0x3c)
      val highWidths = ArrayBuffer[Int]()
      val lowWidths  = ArrayBuffer[Int]()
      var prevPin = 0
      var hiLen   = 0
      var loLen   = 0
      var started = false
      spi.onCycle = () => {
        val pin = (dut.io.uo_out.peek().litValue.toInt >> 2) & 1
        if (pin == 1) {
          if (started && prevPin == 0) {
            lowWidths += loLen
            loLen = 0
          }
          started = true
          hiLen += 1
        } else if (started) {
          if (prevPin == 1) {
            highWidths += hiLen
            hiLen = 0
          }
          loLen += 1
        }
        prevPin = pin
      }
      spi.pushTx(0, txBytes)

      var cyc = 0
      while (highWidths.length < 16 && cyc < 1200) {
        spi.step(1); cyc += 1
      }
      spi.step(40)
      spi.onCycle = () => ()

      highWidths.length should be (16)
      lowWidths.length should be (15) // inter-bit LOW durations for bits 0..14
      val decoded = (0 until 2).map { byteIdx =>
        var b = 0
        for (bit <- 0 until 8) {
          val idx = byteIdx * 8 + bit
          val w = highWidths(idx)
          val bitVal = if (w >= 18) 1 else 0
          if (bitVal == 1) w should be (24) else w should be (12)
          if (idx < 15) {
            val lw = lowWidths(idx)
            val extraByteCyc = if (bit == 7) 1 else 0 // LOW_LAST -> BIT_START adds 1 LOW cycle between bytes
            val expLow = (if (bitVal == 1) 12 else 24) + extraByteCyc
            lw should be (expLow)
            (w + lw) should be (36 + extraByteCyc)
          }
          b = (b << 1) | bitVal
        }
        b
      }
      decoded should be (txBytes)
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)
    }
  }

  it should "emulate IEEE 802.3 Manchester TX cleanly" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      val halfBit = 10
      spi.writeCfg(CfgAddr.UoOutSel0, 0x00)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT0Lo, halfBit - 1, 0)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCntAuxCfg, 0x07)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCtrlEv, 0x80) // msb_first = 1
      spi.loadProgram(0, Protocols.manchesterTxRules())
      spi.writeCfg(CfgAddr.RunMerge, 0x01)
      dut.clock.step(4)

      val payload = Seq(0x3b, 0x4c) // 0x3b starts with MSB=0 -> !0 = 1 -> immediate rising edge on cycle 0
      val rawSamples = ArrayBuffer[Int]()
      var started = false
      spi.onCycle = () => {
        val pin = (dut.io.uo_out.peek().litValue.toInt >> 2) & 1
        if (!started && pin == 1) started = true
        if (started) rawSamples += pin
      }
      spi.pushTx(0, payload)

      var waitCyc = 0
      while (rawSamples.length < 16 * halfBit * 2 && waitCyc < 600) {
        spi.step(1); waitCyc += 1
      }
      spi.onCycle = () => ()

      rawSamples.length should be >= (16 * halfBit * 2)
      val decoded = (0 until 2).map { byteIdx =>
        var b = 0
        for (bitIdx <- 0 until 8) {
          val base = (byteIdx * 8 + bitIdx) * halfBit * 2
          val h1 = rawSamples(base + halfBit / 2)
          val h2 = rawSamples(base + halfBit + halfBit / 2)
          h1 should not be h2 // Guaranteed mid-bit Manchester transition
          b = (b << 1) | h2
        }
        b
      }
      decoded should be (payload)
    }
  }

  it should "emulate the 1-Wire open-drain master: reset, presence, write and read slots, no-device presence byte" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      // uio[0] open-drain; time scaled to 1 cycle per microsecond: T0 + 1 = 6, T1 + 1 = 70, aux_cfg = 6
      spi.writeCfg(CfgAddr.OdMask, 0x01)
      spi.writeCfg(CfgAddr.UioOutSel0, 0x00) // uio[0] = E0.outA
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT0Lo, 5, 0)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT1Lo, 69, 0)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCntAuxCfg, 0x67) // auxCfg=6, N_cfg=7
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffInMux, 0x00)     // inA = uio[0]
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCtrlEv, 0x00)    // LSB-first
      spi.loadProgram(0, Protocols.oneWireMasterTxRules())
      spi.writeCfg(CfgAddr.RunMerge, 0x01)

      val dev = new OneWireDevice(1, Seq(0x50, 0x05))
      var bus = 1
      spi.setUioIn(0x01)
      spi.onCycle = () => {
        val uioOut = dut.io.uio_out.peek().litValue.toInt
        val uioOe  = dut.io.uio_oe.peek().litValue.toInt
        ((uioOe & uioOut) & 1) should be (0) // True open-drain invariant
        val masterLow = (uioOe & 1) != 0 && (uioOut & 1) == 0
        dev.step(masterLow, bus)
        bus = if (masterLow || dev.deviceLow) 0 else 1
        spi.setUioIn(bus)
      }

      // Skip ROM, Read Scratchpad, one read byte: presence byte, the two writes echoed, the byte read
      // (four bytes, as many as E0's RX FIFO holds without popping)
      spi.pushTx(0, Seq(0xcc, 0xbe, 0xff))
      var cyc = 0
      while (spi.readStatus(StatusIdx.Eng0State) == 0 && cyc < 100) { spi.step(1); cyc += 1 }
      cyc = 0
      while (spi.readStatus(StatusIdx.Eng0State) != 0 && cyc < 5000) { spi.step(20); cyc += 20 }
      spi.readStatus(StatusIdx.Eng0State) should be (0)
      dev.errors shouldBe empty
      dev.resets should be (1)
      dev.written.toSeq should be (Seq(0xcc, 0xbe))
      spi.popRxBurst(0, 4) should be (Seq(0x00, 0xcc, 0xbe, 0x50))

      // No device: the presence byte is 0x80 and a write is echoed as sent
      dev.present = false
      spi.pushTx(0, Seq(0xaa))
      cyc = 0
      while (spi.readStatus(StatusIdx.Eng0State) == 0 && cyc < 100) { spi.step(1); cyc += 1 }
      cyc = 0
      while (spi.readStatus(StatusIdx.Eng0State) != 0 && cyc < 5000) { spi.step(20); cyc += 20 }
      spi.onCycle = () => ()
      dev.errors shouldBe empty
      spi.popRxBurst(0, 2) should be (Seq(0x80, 0xaa))
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)
    }
  }

  it should "emulate PS/2 asynchronous external-clock slave RX" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      // inA=ui_in[3] (PS2_DATA), inB=ui_in[4] (PS2_CLK), LSB-first
      spi.setProtoUiIn(0x03) // DATA=1, CLK=1
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCntAuxCfg, 0x07)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffInMux, 0x98) // inA=8, inB=9
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCtrlEv, 0x00) // LSB-first
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT0Lo, 200, 0)  // timeout: 201 cycles without a CLK fall
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffMatchMode, 0x08) // phaseKeyMode: parity in outC
      spi.loadProgram(0, Protocols.ps2RxRules())
      spi.writeCfg(CfgAddr.RunMerge, 0x01)
      dut.clock.step(5)

      def sendPs2Bit(bit: Int, clkHalfLow: Int, clkHalfHigh: Int): Unit = {
        spi.setProtoUiIn(0x02 | (bit & 1)) // CLK=1, set DATA
        dut.clock.step(4)
        spi.setProtoUiIn(0x00 | (bit & 1)) // CLK falls -> slave samples!
        dut.clock.step(clkHalfLow)
        spi.setProtoUiIn(0x02 | (bit & 1)) // CLK rises
        dut.clock.step(clkHalfHigh)
      }

      val targetByte = 0xa6
      val oddParity  = 1 ^ Integer.bitCount(targetByte) % 2
      sendPs2Bit(0, 7, 9) // Start bit
      for (i <- 0 until 8) {
        sendPs2Bit((targetByte >> i) & 1, 6 + (i % 5), 7 + ((i * 3) % 4)) // Irregular async clock
      }
      sendPs2Bit(oddParity, 8, 8)
      sendPs2Bit(1, 8, 8) // Stop bit
      dut.clock.step(10)

      spi.popRx(0) should be (targetByte)

      // Bad stop bit (stop=0) must be rejected without PushRx and set IrqSticky
      spi.writeCfg(CfgAddr.ClearIrq, 0x0f)
      sendPs2Bit(0, 8, 8)
      for (i <- 0 until 8) { sendPs2Bit((0x5c >> i) & 1, 7, 7) }
      sendPs2Bit(1, 8, 8)
      sendPs2Bit(0, 8, 8) // invalid stop=0
      dut.clock.step(10)
      (spi.readStatus(StatusIdx.FifoFlags) & 0x10) should be (0)
      (spi.readStatus(StatusIdx.IrqSticky) & 0x01) should be (0x01)
      spi.writeCfg(CfgAddr.ClearIrq, 0x01)

      // Bad parity (0x5c has four 1s, so odd parity is 1; send 0) is rejected the same way
      sendPs2Bit(0, 8, 8)
      for (i <- 0 until 8) { sendPs2Bit((0x5c >> i) & 1, 7, 7) }
      sendPs2Bit(0, 8, 8) // wrong parity
      sendPs2Bit(1, 8, 8)
      dut.clock.step(10)
      (spi.readStatus(StatusIdx.FifoFlags) & 0x10) should be (0)
      (spi.readStatus(StatusIdx.IrqSticky) & 0x01) should be (0x01)
      spi.writeCfg(CfgAddr.ClearIrq, 0x01)

      // A frame cut off after 4 bits times out (IRQ), and the next frame is received cleanly
      sendPs2Bit(0, 8, 8)
      for (i <- 0 until 4) { sendPs2Bit(1, 7, 7) }
      dut.clock.step(250)
      (spi.readStatus(StatusIdx.IrqSticky) & 0x01) should be (0x01)
      spi.readStatus(StatusIdx.Eng0State) should be (0)
      spi.writeCfg(CfgAddr.ClearIrq, 0x01)
      sendPs2Bit(0, 7, 9)
      for (i <- 0 until 8) { sendPs2Bit((0x3c >> i) & 1, 7, 7) }
      sendPs2Bit(1, 8, 8) // 0x3c has four 1s: parity 1
      sendPs2Bit(1, 8, 8)
      dut.clock.step(10)
      spi.popRx(0) should be (0x3c)
      (spi.readStatus(StatusIdx.IrqSticky) & 0x01) should be (0)
    }
  }

  it should "characterize single-engine 2-cycle photonic ΔT floor and achieve 20ns zero-deadtime in 2-engine mode" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      val tsBeforeLo = spi.readStatus(StatusIdx.TimestampLo)
      val tsBeforeHi = spi.readStatus(StatusIdx.TimestampHi)
      val tsBefore   = (tsBeforeHi << 8) | tsBeforeLo
      dut.clock.step(40)
      val tsAfterLo  = spi.readStatus(StatusIdx.TimestampLo)
      val tsAfterHi  = spi.readStatus(StatusIdx.TimestampHi)
      val tsAfter    = (tsAfterHi << 8) | tsAfterLo
      val tsDelta = (tsAfter - tsBefore) & 0xffff
      // Two 3-byte SPI status reads (~500 cycles at halfPeriod=5) + 40 explicit step cycles = 540 cycles
      tsDelta should be >= 500
      tsDelta should be <= 600

      // Configure Engine 0 for tsCaptureMode=1 (OffCtrlEv[6]=1 => 0x40), inA=DetA, inB=DetB, outA=Strobe
      spi.writeCfg(CfgAddr.UoOutSel0, 0x00)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT0Lo, 40, 0) // window = 40 cycles
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT1Lo, 8, 0)  // strobe = 8 cycles
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffInMux, 0x98) // inA=ui_in[3], inB=ui_in[4]
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCtrlEv, 0x40) // tsCaptureMode = 1
      spi.loadProgram(0, Protocols.photonicTimestampRules())
      spi.writeCfg(CfgAddr.RunMerge, 0x01)
      dut.clock.step(5)

      // 1. Align near 0x..FF -> 0x..00 rollover and test exact ΔT = 32
      var loSample = spi.readStatus(StatusIdx.TimestampLo)
      while (loSample < 0x8c || loSample > 0x9c) {
        dut.clock.step(11) // 250 + 11 = 261 == +5 mod 256 (coprime to 256)
        loSample = spi.readStatus(StatusIdx.TimestampLo)
      }

      val exactDelta = 32
      spi.setProtoUiIn(0x01); dut.clock.step(2); spi.setProtoUiIn(0x00)
      dut.clock.step(exactDelta - 2)
      spi.setProtoUiIn(0x02); dut.clock.step(2); spi.setProtoUiIn(0x00)
      dut.clock.step(15)

      val tALo = spi.popRx(0)
      val tAHi = spi.popRx(0)
      val tBLo = spi.popRx(0)
      val tBHi = spi.popRx(0)
      val tA   = (tAHi << 8) | tALo
      val tB   = (tBHi << 8) | tBLo
      tBHi should not be (tAHi)
      ((tB - tA) & 0xffff) should be (exactDelta)

      // 2. Honest single-engine characterization for small gaps {0, 1, 2, 3, 7}:
      //    t_A push consumes cycles t and t+1, so t_B cannot push until t+2 (2-cycle floor for ΔT in {0,1}).
      val singleMeasured = Seq(0, 1, 2, 3, 7).map { gap =>
        if (gap == 0) {
          spi.setProtoUiIn(0x03); dut.clock.step(1); spi.setProtoUiIn(0x00)
        } else {
          spi.setProtoUiIn(0x01); dut.clock.step(1); spi.setProtoUiIn(0x00)
          if (gap > 1) dut.clock.step(gap - 1)
          spi.setProtoUiIn(0x02); dut.clock.step(1); spi.setProtoUiIn(0x00)
        }
        dut.clock.step(18)
        val b = (0 until 4).map(_ => spi.popRx(0))
        val ta = (b(1) << 8) | b(0)
        val tb = (b(3) << 8) | b(2)
        gap -> ((tb - ta) & 0xffff)
      }.toMap
      singleMeasured should be (Map(0 -> 2, 1 -> 2, 2 -> 2, 3 -> 3, 7 -> 7))

      // 3. Zero-deadtime 2-engine solution (no RTL change): E0 captures t_A + coincidence strobe,
      //    E1 captures t_B independently from the SAME shared 16-bit timestamp counter -> exact ΔT for ALL {-3,-1,0,1,2,3,7}
      //    AND outA coincidence strobe fires for every in-window pair (|dT| <= T0=40) and stays low for out-of-window pairs (±45).
      spi.writeCfg(CfgAddr.RunMerge, 0x00)
      val b1 = CfgAddr.EngBase + CfgAddr.EngStride
      spi.writeCfg(b1 + CfgAddr.OffInMux, 0x09)    // E1 inA = ui_in[4] (Det B)
      spi.writeCfg(b1 + CfgAddr.OffCtrlEv, 0x40)   // E1 tsCaptureMode = 1
      spi.loadProgram(0, Protocols.photonicDtPrimaryRules())
      spi.loadProgram(1, Protocols.photonicDtSecondaryRules())
      spi.writeCfg(CfgAddr.FlushFifo, 0x30)        // Flush RX[0..1]
      spi.writeCfg(CfgAddr.RunMerge, 0x03)         // Enable E0 + E1 in 4x12
      dut.clock.step(5)

      for (gap <- Seq(-3, -1, 0, 1, 2, 3, 7)) {
        var sawStrobe = false
        spi.onCycle = () => {
          if (((dut.io.uo_out.peek().litValue.toInt >> 2) & 1) == 1) sawStrobe = true
        }
        if (gap == 0) {
          spi.setProtoUiIn(0x03); spi.step(1); spi.setProtoUiIn(0x00)
        } else if (gap > 0) {
          spi.setProtoUiIn(0x01); spi.step(1); spi.setProtoUiIn(0x00)
          if (gap > 1) spi.step(gap - 1)
          spi.setProtoUiIn(0x02); spi.step(1); spi.setProtoUiIn(0x00)
        } else {
          spi.setProtoUiIn(0x02); spi.step(1); spi.setProtoUiIn(0x00)
          if (-gap > 1) spi.step(-gap - 1)
          spi.setProtoUiIn(0x01); spi.step(1); spi.setProtoUiIn(0x00)
        }
        spi.step(20)
        spi.onCycle = () => ()
        val ta = spi.popRx(0) | (spi.popRx(0) << 8)
        val tb = spi.popRx(1) | (spi.popRx(1) << 8)
        val signedDiff = ((tb - ta) & 0xffff).toShort.toInt
        withClue(s"2-engine photonic ΔT gap=$gap: ") {
          signedDiff should be (gap)
          sawStrobe should be (true)
        }
      }
      // Out-of-window pairs (+45, -45 > T0=40) must NOT assert the coincidence strobe
      for (gap <- Seq(45, -45)) {
        var sawStrobe = false
        spi.onCycle = () => {
          if (((dut.io.uo_out.peek().litValue.toInt >> 2) & 1) == 1) sawStrobe = true
        }
        if (gap > 0) {
          spi.setProtoUiIn(0x01); spi.step(1); spi.setProtoUiIn(0x00)
          spi.step(gap - 1)
          spi.setProtoUiIn(0x02); spi.step(1); spi.setProtoUiIn(0x00)
        } else {
          spi.setProtoUiIn(0x02); spi.step(1); spi.setProtoUiIn(0x00)
          spi.step(-gap - 1)
          spi.setProtoUiIn(0x01); spi.step(1); spi.setProtoUiIn(0x00)
        }
        spi.step(20)
        spi.onCycle = () => ()
        withClue(s"2-engine photonic out-of-window gap=$gap: ") {
          sawStrobe should be (false)
        }
        spi.writeCfg(CfgAddr.FlushFifo, 0x30)
      }
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)
    }
  }

  it should "gang Banks 0+1 (2x24 mode) to run a 19-rule framed packet + CRC-16 protocol" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      def refCrc16Ccitt(bytes: Seq[Int]): Int = {
        var crc = 0xffff
        for (b <- bytes; bit <- 7 to 0 by -1) {
          val bitIn = ((b >> bit) & 1) != 0
          val fb    = ((crc & 0x8000) != 0) ^ bitIn
          crc = (crc << 1) & 0xffff
          if (fb) crc ^= 0x1021
        }
        crc
      }

      // Pin map: uo_out[2]=MOSI, uo_out[3]=SCLK, uo_out[4]=CS_N
      spi.writeCfg(CfgAddr.UoOutSel0, 0x00, 0x01, 0x02) // E0.outA, E0.outB, E0.outC
      spi.writeCfg(CfgAddr.CrcPolyLo, 0x21, 0x10)       // CRC-16/CCITT (0x1021)
      spi.writeCfg(CfgAddr.CrcCtrl, 0x01)               // crc_init_ones = 1
      spi.writeCfg(CfgAddr.IrqEn, 0x02)                 // eng_irq_en = 1 (Fires IRQ on EOF!)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT0Lo, 3, 0)      // 4-cycle half period
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCntAuxCfg, 0x17) // auxCfg=1 (2 bytes), N_cfg=7
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffConstCfg, 0x7e)  // SOF/EOF flag
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCtrlEv, 0x80)    // msb_first = 1

      val rules = Protocols.framedCrc16Tx2x24Rules()
      rules.length should be (19) // Proves rule table genuinely spills into Bank 1!
      spi.loadProgram(0, rules)
      spi.writeCfg(CfgAddr.RunMerge, 0x11) // merge01 = 1, run_en[0] = 1 (2x24 ganged!)

      val rxBytes = ArrayBuffer[Int]()
      var curByte = 0
      var bitCnt  = 0
      var prevSclk = 0
      var sawCsLow = false
      var sawIrq   = false
      var done     = false
      spi.onCycle = () => {
        val uo   = dut.io.uo_out.peek().litValue.toInt
        if ((uo & 0x02) != 0) sawIrq = true
        val mosi = (uo >> 2) & 1
        val sclk = (uo >> 3) & 1
        val csn  = (uo >> 4) & 1
        if (csn == 0) {
          sawCsLow = true
          if (prevSclk == 0 && sclk == 1) {
            curByte = ((curByte << 1) | mosi) & 0xff
            bitCnt += 1
            if (bitCnt == 8) {
              rxBytes += curByte
              curByte = 0
              bitCnt = 0
            }
          }
        } else if (sawCsLow && bitCnt == 0 && rxBytes.nonEmpty) {
          done = true
        }
        prevSclk = sclk
      }

      val payload = Seq(0x12, 0x34)
      spi.pushTx(0, payload)

      var cyc = 0
      while (!done && cyc < 1000) {
        spi.step(1); cyc += 1
      }
      spi.step(5)
      spi.onCycle = () => ()

      done should be (true)
      sawIrq should be (true)
      val expCrc = refCrc16Ccitt(payload)
      rxBytes.toSeq should be (Seq(0x7e, 0x12, 0x34, (expCrc >> 8) & 0xff, expCrc & 0xff, 0x7e))
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)
    }
  }

  it should "run 4 independent protocols concurrently (UART + SPI + 1-Wire + Photonic Timestamp)" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      // E0 (UART TX -> uo_out[2]): T0=15 (16 cyc/bit), LSB-first
      spi.writeCfg(CfgAddr.UoOutSel0, 0x00)
      spi.writeCfg(CfgAddr.EngBase + 0 * CfgAddr.EngStride + CfgAddr.OffT0Lo, 15, 0)
      spi.writeCfg(CfgAddr.EngBase + 0 * CfgAddr.EngStride + CfgAddr.OffCntAuxCfg, 0x07)
      spi.loadProgram(0, Protocols.uartTxRules())

      // E1 (SPI Mode 0: MOSI=uo[3], SCLK=uo[4], CS_N=uo[5], MISO=ui_in[3]): T0=4, MSB-first
      spi.writeCfg(CfgAddr.UoOutSel0 + 1, 0x03, 0x04, 0x05) // E1.outA, E1.outB, E1.outC
      spi.writeCfg(CfgAddr.EngBase + 1 * CfgAddr.EngStride + CfgAddr.OffT0Lo, 4, 0)
      spi.writeCfg(CfgAddr.EngBase + 1 * CfgAddr.EngStride + CfgAddr.OffCntAuxCfg, 0x07)
      spi.writeCfg(CfgAddr.EngBase + 1 * CfgAddr.EngStride + CfgAddr.OffInMux, 0x08) // inA=ui_in[3]
      spi.writeCfg(CfgAddr.EngBase + 1 * CfgAddr.EngStride + CfgAddr.OffCtrlEv, 0x80)
      spi.loadProgram(1, Protocols.spiMasterRules(mode3 = false))

      // E2 (1-Wire Open-Drain Master on uio[0]): 1 cycle per microsecond, T0=5, T1=69, auxCfg=6, LSB-first
      spi.writeCfg(CfgAddr.OdMask, 0x01)
      spi.writeCfg(CfgAddr.UioOutSel0, 0x06) // uio[0] = E2.outA
      spi.writeCfg(CfgAddr.EngBase + 2 * CfgAddr.EngStride + CfgAddr.OffT0Lo, 5, 0)
      spi.writeCfg(CfgAddr.EngBase + 2 * CfgAddr.EngStride + CfgAddr.OffT1Lo, 69, 0)
      spi.writeCfg(CfgAddr.EngBase + 2 * CfgAddr.EngStride + CfgAddr.OffCntAuxCfg, 0x67)
      spi.writeCfg(CfgAddr.EngBase + 2 * CfgAddr.EngStride + CfgAddr.OffInMux, 0x00) // inA=uio[0]
      spi.writeCfg(CfgAddr.EngBase + 2 * CfgAddr.EngStride + CfgAddr.OffCtrlEv, 0x00) // LSB-first
      spi.loadProgram(2, Protocols.oneWireMasterTxRules())

      // E3 (Photonic Timestamp: DetA=ui_in[4], DetB=ui_in[5], Strobe=uo[6]): tsCaptureMode=1
      spi.writeCfg(CfgAddr.UoOutSel0 + 4, 0x09) // uo_out[6] = E3.outA
      spi.writeCfg(CfgAddr.EngBase + 3 * CfgAddr.EngStride + CfgAddr.OffT0Lo, 40, 0)
      spi.writeCfg(CfgAddr.EngBase + 3 * CfgAddr.EngStride + CfgAddr.OffT1Lo, 8, 0)
      spi.writeCfg(CfgAddr.EngBase + 3 * CfgAddr.EngStride + CfgAddr.OffInMux, 0xa9) // inA=ui_in[4](9), inB=ui_in[5](10)
      spi.writeCfg(CfgAddr.EngBase + 3 * CfgAddr.EngStride + CfgAddr.OffCtrlEv, 0x40)
      spi.loadProgram(3, Protocols.photonicTimestampRules())

      // Enable all 4 independent engines concurrently!
      spi.writeCfg(CfgAddr.RunMerge, 0x0f)
      (spi.readStatus(StatusIdx.RunWdog) & 0x0f) should be (0x0f)

      // Concurrent external responders for UART RX, SPI Slave, 1-Wire Slave
      var uartRxBytes = ArrayBuffer[Int]()
      var uState = 0; var uTimer = 0; var uBits = 0; var uByte = 0; var prevUart = 1

      val spiSlaveTx = 0x5c; var spiSlaveRx = 0; var spiBitIdx = 7
      var prevSpiSclk = 0; var prevSpiCsn = 1

      val owDev = new OneWireDevice(1, Seq.empty)
      var owLine = 1

      var photonicDetMask = 0
      def driveProtoUiIn(): Unit = {
        val misoBit = (spiSlaveTx >> spiBitIdx) & 1
        spi.setProtoUiIn(misoBit | (photonicDetMask << 1))
      }

      driveProtoUiIn()
      spi.setUioIn(0x01)
      spi.onCycle = () => {
        val uo = dut.io.uo_out.peek().litValue.toInt
        val uioOut = dut.io.uio_out.peek().litValue.toInt
        val uioOe  = dut.io.uio_oe.peek().litValue.toInt
        ((uioOe & uioOut) & 0x01) should be (0) // E2 true open-drain invariant

        // UART sampler (uo_out[2])
        val uPin = (uo >> 2) & 1
        uState match {
          case 0 => if (prevUart == 1 && uPin == 0) { uState = 1; uTimer = 7 }
          case 1 => if (uTimer > 0) uTimer -= 1 else { uState = 2; uTimer = 15; uBits = 0; uByte = 0 }
          case 2 =>
            if (uTimer > 0) uTimer -= 1
            else {
              uByte |= (uPin << uBits); uBits += 1
              if (uBits == 8) { uState = 3; uTimer = 15 } else uTimer = 15
            }
          case 3 => if (uTimer > 0) uTimer -= 1 else { uPin should be (1); uState = 0; uartRxBytes += uByte }
        }
        prevUart = uPin

        // SPI responder (E1)
        val mosi = (uo >> 3) & 1; val sclk = (uo >> 4) & 1; val csn = (uo >> 5) & 1
        if (csn == 0 && prevSpiCsn == 0) {
          if (prevSpiSclk == 0 && sclk == 1) spiSlaveRx = ((spiSlaveRx << 1) | mosi) & 0xff
          if (prevSpiSclk == 1 && sclk == 0 && spiBitIdx > 0) { spiBitIdx -= 1; driveProtoUiIn() }
        }
        prevSpiSclk = sclk; prevSpiCsn = csn

        // 1-Wire device (E2 on uio[0])
        val mOwLow = (uioOe & 1) != 0 && (uioOut & 1) == 0
        owDev.step(mOwLow, owLine)
        owLine = if (mOwLow || owDev.deviceLow) 0 else 1
        spi.setUioIn(owLine)
      }

      // Push transactions to all 3 serial engines simultaneously
      spi.pushTx(0, Seq(0xd5))
      spi.pushTx(1, Seq(0x9d))
      spi.pushTx(2, Seq(0xcc))

      // Trigger E3 photonic coincidence pulses right in the middle of active UART/SPI/1-Wire traffic!
      spi.step(30)
      photonicDetMask = 0x01; driveProtoUiIn(); spi.step(2); photonicDetMask = 0x00; driveProtoUiIn()
      spi.step(14)
      photonicDetMask = 0x02; driveProtoUiIn(); spi.step(2); photonicDetMask = 0x00; driveProtoUiIn()
      spi.step(350)
      uartRxBytes.toSeq should be (Seq(0xd5))
      spiSlaveRx should be (0x9d)
      spi.popRx(1) should be (spiSlaveTx)
      // 1-Wire: reset (490) + presence (70) + recovery (490) + 8 slots (88 each), then the engine idles
      spi.step(1500)
      spi.onCycle = () => ()
      owDev.errors shouldBe empty
      owDev.written.toSeq should be (Seq(0xcc))
      spi.popRxBurst(2, 2) should be (Seq(0x00, 0xcc))

      val tALo = spi.popRx(3); val tAHi = spi.popRx(3)
      val tBLo = spi.popRx(3); val tBHi = spi.popRx(3)
      val tA = (tAHi << 8) | tALo
      val tB = (tBHi << 8) | tBLo
      ((tB - tA) & 0xffff) should be (16)
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)
    }
  }

  it should "emulate USB-LS NRZI + 6-consecutive-1s bit-stuffing TX cleanly" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      // T0 = 8 -> (T0 + 2) = 10 cycles per NRZI bit cell; auxCfg = 5 -> stuff 0 after 6 consecutive 1s
      val cellCycles = 10
      spi.writeCfg(CfgAddr.UoOutSel0, 0x00) // uo_out[2] = E0.outA
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT0Lo, cellCycles - 2, 0)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCntAuxCfg, 0x57) // auxCfg=5, N_cfg=7
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCtrlEv, 0x80)    // msb_first = 1
      spi.loadProgram(0, Protocols.usbNrziStuffTxRules())
      spi.writeCfg(CfgAddr.RunMerge, 0x11) // 2x24 ganged (16 rules span Bank 0 + Bank 1)
      dut.clock.step(5)

      // 0x7f, 0xff = 0 followed by 15 ones -> triggers 2 stuffed '0' transitions across byte boundary (18 total cells + EOP)
      val txBytes    = Seq(0x7f, 0xff)
      val rawSamples = ArrayBuffer[Int]()
      var started    = false
      var prevPin    = 1
      spi.onCycle = () => {
        val pin = (dut.io.uo_out.peek().litValue.toInt >> 2) & 1
        if (!started && prevPin == 1 && pin == 0) started = true
        if (started) rawSamples += pin
        prevPin = pin
      }
      spi.pushTx(0, txBytes)

      val expectedCells = 18 // 16 payload bits + 2 stuffed zeros
      var cyc = 0
      while (rawSamples.length < expectedCells * cellCycles + cellCycles * 2 && cyc < 500) {
        spi.step(1); cyc += 1
      }
      spi.onCycle = () => ()

      rawSamples.length should be >= (expectedCells * cellCycles + cellCycles * 2)
      // Verify 1-cell Drive0 EOP occurs after the 18 NRZI cells, followed by Idle(1)
      val eopBase = expectedCells * cellCycles + cellCycles / 2
      rawSamples(eopBase) should be (0)
      rawSamples(eopBase + cellCycles) should be (1)

      // Decode NRZI relative to Idle-High (1), then remove stuffed '0' after every 6 consecutive '1's
      var prevLevel = 1
      val nrziBits = (0 until expectedCells).map { idx =>
        val lvl = rawSamples(idx * cellCycles + cellCycles / 2)
        val b   = if (lvl == prevLevel) 1 else 0
        prevLevel = lvl
        b
      }

      val unstuffed = ArrayBuffer[Int]()
      var onesRun   = 0
      var skipNext  = false
      for (b <- nrziBits) {
        if (skipNext) {
          b should be (0) // Stuffed bit MUST be 0!
          onesRun = 0
          skipNext = false
        } else {
          unstuffed += b
          if (b == 1) {
            onesRun += 1
            if (onesRun == 6) skipNext = true
          } else {
            onesRun = 0
          }
        }
      }

      unstuffed.length should be (16)
      val decoded = (0 until 2).map { byteIdx =>
        (0 until 8).foldLeft(0) { (acc, i) => (acc << 1) | unstuffed(byteIdx * 8 + i) }
      }
      decoded should be (txBytes)
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)
    }
  }

  it should "gang all 4 banks (1x48) for bidirectional I2C Write + Repeated-START Read w/ clock stretching" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      // Open-drain SDA=uio[0], SCL=uio[1]; 1x48 ganged mode spanning all 4 banks (44 rules)
      spi.writeCfg(CfgAddr.OdMask, 0x03)
      spi.writeCfg(CfgAddr.UioOutSel0, 0x00, 0x01)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT0Lo, 4, 0)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT1Lo, 4, 0)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCntAuxCfg, 0x07) // auxCfg=0 (write mode), N_cfg=7
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffConstCfg, 0xa1)  // Read address byte (0x50 << 1 | 1)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffInMux, 0x10)     // inA=uio[0], inB=uio[1]
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCtrlEv, 0x80)    // msb_first=1
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffMatchMode, 0x08) // phaseKeyMode=1 (Key[16]=outC)

      val rules = Protocols.i2cMasterBidir1x48Rules()
      rules.length should be (44)
      spi.loadProgram(0, rules)

      // External I2C EEPROM slave model (addr 0x50) supporting WRITE, Repeated-START, READ, and clock stretch
      val mem = Array.fill(256)(0)
      var memPtr = 0
      var sState = 0 // 0=idle, 1=rx_addr, 2=rx_ptr, 3=rx_data, 4=tx_data
      var sBits  = 0
      var sByte  = 0
      var sAckDrive = false
      var sMasterAck = false
      var sTxByte = 0
      var stretchRemain = 0
      var sawStretch = false
      var sawRstart = false
      var sawStop = false
      var prevSda = 1
      var prevScl = 1

      spi.setUioIn(0x03)
      spi.onCycle = () => {
        val uioOut = dut.io.uio_out.peek().litValue.toInt
        val uioOe  = dut.io.uio_oe.peek().litValue.toInt
        ((uioOe & uioOut) & 0x03) should be (0) // True open-drain safety invariant

        val mSdaLow = (uioOe & 1) != 0 && (uioOut & 1) == 0
        val mSclLow = (uioOe & 2) != 0 && (uioOut & 2) == 0

        val sSdaLow = if (sAckDrive) true else if (sState == 4 && sBits < 8) ((sTxByte >> (7 - sBits)) & 1) == 0 else false
        val sSclLow = stretchRemain > 0
        if (stretchRemain > 0) {
          stretchRemain -= 1
          sawStretch = true
        }

        val sda = if (mSdaLow || sSdaLow) 0 else 1
        val scl = if (mSclLow || sSclLow) 0 else 1
        spi.setUioIn((scl << 1) | sda)

        // Detect START / RSTART and STOP while SCL is high
        if (scl == 1 && prevScl == 1) {
          if (prevSda == 1 && sda == 0) {
            if (sState != 0) sawRstart = true
            sState = 1; sBits = 0; sByte = 0; sAckDrive = false; sMasterAck = false
          } else if (prevSda == 0 && sda == 1) {
            sState = 0; sBits = 0; sAckDrive = false; sMasterAck = false; sawStop = true
          }
        }

        // Sample on SCL rise (NEVER mutate slave-driven SDA on rising SCL!)
        if (prevScl == 0 && scl == 1 && sState != 0) {
          if (sState == 1 || sState == 2 || sState == 3) {
            if (sBits < 8) {
              sByte = ((sByte << 1) | sda) & 0xff
              sBits += 1
            } else {
              // Master checked ACK; transition handled on next SCL fall
              sBits = 9
            }
          } else if (sState == 4) {
            if (sBits == 8) {
              sMasterAck = (sda == 0)
            }
          }
        }

        // Drive changes on SCL fall
        if (prevScl == 1 && scl == 0 && sState != 0) {
          if (sState == 1 || sState == 2 || sState == 3) {
            if (sBits == 8) {
              if (sState == 1) {
                if ((sByte >> 1) == 0x50) {
                  sAckDrive = true
                } else {
                  sState = 0
                }
              } else {
                sAckDrive = true
              }
            } else if (sBits == 9) {
              sAckDrive = false
              sBits = 0
              if (sState == 1) {
                if ((sByte & 1) == 1) {
                  sState = 4
                  sTxByte = mem(memPtr)
                  sMasterAck = false
                  stretchRemain = 12 // Stretch SCL before read byte!
                } else {
                  sState = 2
                }
              } else if (sState == 2) {
                memPtr = sByte
                sState = 3
              } else if (sState == 3) {
                mem(memPtr) = sByte
                memPtr = (memPtr + 1) & 0xff
                stretchRemain = 12 // Stretch SCL after byte write!
              }
            }
          } else if (sState == 4) {
            if (sBits < 8) {
              sBits += 1
            } else {
              if (sMasterAck) {
                sBits = 0
                memPtr = (memPtr + 1) & 0xff
                sTxByte = mem(memPtr)
                sMasterAck = false
                stretchRemain = 12
              } else {
                sState = 0
              }
            }
          }
        }

        prevSda = sda
        prevScl = scl
      }

      // Phase 1: Multi-byte Write [0xA0, 0x10, 0x5A, 0xC3]
      spi.writeCfg(CfgAddr.RunMerge, 0x71) // mergeAll=1, merge23=1, merge01=1, run_en[0]=1
      spi.pushTx(0, Seq(0xa0, 0x10, 0x5a, 0xc3))
      var cyc = 0
      while (!sawStop && cyc < 3500) {
        spi.step(1); cyc += 1
      }
      sawStop should be (true)
      sawStretch should be (true)
      mem(0x10) should be (0x5a)
      mem(0x11) should be (0xc3)

      // Phase 2: Repeated-START Read of 2 bytes from ptr 0x10
      sawStop = false; sawRstart = false; sawStretch = false
      spi.writeCfg(CfgAddr.RunMerge, 0x70) // brief pause to update auxCfg=2
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCntAuxCfg, 0x27) // auxCfg=2 bytes to read
      spi.writeCfg(CfgAddr.RunMerge, 0x71)
      spi.pushTx(0, Seq(0xa0, 0x10))

      cyc = 0
      while (!sawStop && cyc < 4500) {
        spi.step(1); cyc += 1
      }
      spi.onCycle = () => ()

      sawRstart should be (true)
      sawStop should be (true)
      sawStretch should be (true)
      spi.popRx(0) should be (0x5a)
      spi.popRx(0) should be (0xc3)
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)
    }
  }

  it should "emulate Left-Justified I2S stereo audio TX accurately" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      // outA(uo[2])=SD, outB(uo[3])=BCLK, outC(uo[4])=LRCLK
      spi.writeCfg(CfgAddr.UoOutSel0, 0x00, 0x01, 0x02)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT0Lo, 5, 0) // 6 cycles half BCLK -> 96 cycles/byte > 80-cycle SPI byte
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCntAuxCfg, 0x07)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCtrlEv, 0x80) // MSB-first
      spi.loadProgram(0, Protocols.i2sStereoTxRules())

      val leftSamples  = ArrayBuffer[Int]()
      val rightSamples = ArrayBuffer[Int]()
      var curLr = -1
      var curByte = 0
      var bitCnt = 0
      var prevBclk = 0

      spi.pushTx(0, Seq(0x12, 0xab, 0x34, 0xcd))
      spi.onCycle = () => {
        val uo    = dut.io.uo_out.peek().litValue.toInt
        val sd    = (uo >> 2) & 1
        val bclk  = (uo >> 3) & 1
        val lrclk = (uo >> 4) & 1
        if (prevBclk == 0 && bclk == 1) {
          if (bitCnt == 0) curLr = lrclk else lrclk should be (curLr)
          curByte = ((curByte << 1) | sd) & 0xff
          bitCnt += 1
          if (bitCnt == 8) {
            if (curLr == 0) leftSamples += curByte else rightSamples += curByte
            curByte = 0
            bitCnt = 0
          }
        }
        prevBclk = bclk
      }

      spi.writeCfg(CfgAddr.RunMerge, 0x01)
      var cyc = 0
      while ((leftSamples.length < 2 || rightSamples.length < 2) && cyc < 800) {
        spi.step(1); cyc += 1
      }
      spi.onCycle = () => ()

      leftSamples.toSeq should be (Seq(0x12, 0x34))
      rightSamples.toSeq should be (Seq(0xab, 0xcd))
    }
  }

  it should "emulate full-duplex back-to-back SPI Mode 0 Slave driven by external SCLK" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      // inA=ui_in[3](8=MOSI), inB=ui_in[4](9=SCLK), outA=uo_out[2](MISO)
      spi.writeCfg(CfgAddr.UoOutSel0, 0x00) // uo_out[2] = E0.outA
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffInMux, 0x98)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCntAuxCfg, 0x07)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCtrlEv, 0x80) // MSB-first
      spi.loadProgram(0, Protocols.spiSlaveMode0Rules())

      spi.pushTx(0, Seq(0x5a, 0xc3))
      spi.writeCfg(CfgAddr.RunMerge, 0x01)
      spi.step(5)

      var sawIrq = false
      spi.onCycle = () => {
        if ((dut.io.uo_out.peek().litValue.toInt & 0x02) != 0) sawIrq = true
      }

      val txFromMaster = Seq(0xa5, 0x3c)
      val masterGot = ArrayBuffer[Int]()
      for (b <- txFromMaster) {
        var rxByte = 0
        for (bit <- 7 to 0 by -1) {
          val mosiBit = (b >> bit) & 1
          spi.setProtoUiIn(mosiBit) // SCLK=0, MOSI=mosiBit
          spi.step(8)
          val misoBit = (dut.io.uo_out.peek().litValue.toInt >> 2) & 1
          rxByte = (rxByte << 1) | misoBit
          spi.setProtoUiIn(0x02 | mosiBit) // SCLK=1, MOSI=mosiBit
          spi.step(10)
          spi.setProtoUiIn(mosiBit) // SCLK=0
          spi.step(8)
        }
        masterGot += rxByte
      }
      spi.onCycle = () => ()

      masterGot.toSeq should be (Seq(0x5a, 0xc3))
      sawIrq should be (true)
      (dut.io.uo_out.peek().litValue.toInt & 0x02) should be (0x02) // rxValid IRQ asserted before pop
      spi.popRx(0) should be (0xa5)
      spi.popRx(0) should be (0x3c)
    }
  }

  it should "emulate DMX512 TX with BREAK, MAB, Start Code, 8N2 slots, and Host IRQ" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      val bitPeriod = 6
      spi.writeCfg(CfgAddr.UoOutSel0, 0x00) // uo_out[2] = E0.outA
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT0Lo, bitPeriod - 1, 0)         // T0 = 1 bit
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT1Lo, (2 * bitPeriod) - 1, 0)   // T1 = 2 bits (MAB & 2 stops)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCntAuxCfg, 0x37) // auxCfg=3 (4*12=48c BREAK), nCfg=7
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffConstCfg, 0x00)  // DMX Start Code = 0x00
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCtrlEv, 0x00)    // LSB-first
      spi.loadProgram(0, Protocols.dmx512TxRules())

      // Enable E0 first so dmx_idle drives uo_out[2]=1 before pushing TX bytes
      spi.writeCfg(CfgAddr.RunMerge, 0x01)
      spi.step(5)
      ((dut.io.uo_out.peek().litValue.toInt >> 2) & 1) should be (1)

      val trace = ArrayBuffer[Int]()
      var sawIrq = false
      spi.onCycle = () => {
        val uo = dut.io.uo_out.peek().litValue.toInt
        trace += ((uo >> 2) & 1)
        if ((uo & 0x02) != 0) sawIrq = true
      }
      spi.pushTx(0, Seq(0xff, 0x42))
      spi.step(400)
      spi.onCycle = () => ()

      // Locate initial BREAK low run ((auxCfg + 1) x (T1 + 1) = 48 cycles) followed by MAB high run
      // ((T1 + 1) + (T0 + 1) = 18 cycles)
      trace.head should be (1)
      val brkStart = trace.indexOf(0)
      brkStart should be > 0
      val brkEnd = trace.indexOf(1, brkStart)
      (brkEnd - brkStart) should be (48)

      val mabEnd = trace.indexOf(0, brkEnd)
      (mabEnd - brkEnd) should be (18)

      // Decode 3 LSB-first 8N2 frames: Start Code 0x00 + channel bytes 0xFF, 0x42
      var cursor = mabEnd
      val frames = ArrayBuffer[Int]()
      for (_ <- 0 until 3) {
        trace(cursor + bitPeriod / 2) should be (0) // start bit
        var byteVal = 0
        for (bit <- 0 until 8) {
          val sample = trace(cursor + bitPeriod * (bit + 1) + bitPeriod / 2)
          byteVal |= (sample << bit)
        }
        trace(cursor + bitPeriod * 9 + bitPeriod / 2) should be (1)  // stop 1
        trace(cursor + bitPeriod * 10 + bitPeriod / 2) should be (1) // stop 2
        frames += byteVal
        cursor += bitPeriod * 11
      }
      frames.toSeq should be (Seq(0x00, 0xff, 0x42))
      sawIrq should be (true)
    }
  }

  it should "decode 32-bit NEC IR frames and repeat codes while rejecting leader noise glitches" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      spi.setProtoUiIn(1) // IR receiver idles HIGH
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffInMux, 0x08) // inA = ui_in[3]
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT0Lo, 24, 0) // 25-cycle leader mark threshold
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT1Lo, 11, 0) // 12-cycle unit (1.125 ms scaled): 0=6c, 1=18c
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCntAuxCfg, 0x37) // auxCfg=3 (4 bytes, repeat threshold 36c), nCfg=7
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCtrlEv, 0x00)    // LSB-first
      spi.loadProgram(0, Protocols.necIrRxRules())
      spi.writeCfg(CfgAddr.RunMerge, 0x11) // 2x24 ganged
      spi.step(6)

      // Inject 8-cycle noise glitch -> must reject cleanly
      spi.setProtoUiIn(0); spi.step(8)
      spi.setProtoUiIn(1); spi.step(20)
      (spi.readStatus(StatusIdx.FifoFlags) & 0x10) should be (0x00)

      // Inject full valid 32-bit NEC frame: [0x00, 0xFF, 0x45, 0xBA] (LSB-first per byte)
      spi.setProtoUiIn(0); spi.step(35) // 9 ms leader mark (> 25)
      spi.setProtoUiIn(1); spi.step(48) // 4.5 ms leader space (4 units)
      val necBytes = Seq(0x00, 0xff, 0x45, 0xba)
      for (b <- necBytes; bit <- 0 until 8) {
        spi.setProtoUiIn(0); spi.step(6)
        spi.setProtoUiIn(1); spi.step(if (((b >> bit) & 1) == 1) 18 else 6)
      }
      // Trailing stop mark + return idle
      spi.setProtoUiIn(0); spi.step(6)
      spi.setProtoUiIn(1); spi.step(12)

      (spi.readStatus(StatusIdx.FifoFlags) & 0x10) should be (0x10)
      (0 until 4).map(_ => spi.popRx(0)) should be (necBytes)
      (spi.readStatus(StatusIdx.IrqSticky) & 0x01) should be (0x01)
      spi.writeCfg(CfgAddr.ClearIrq, 0x01)

      // Repeat code: 9 ms leader, 2.25 ms space (2 units), a mark -> IRQ, nothing pushed
      spi.setProtoUiIn(0); spi.step(35)
      spi.setProtoUiIn(1); spi.step(24)
      spi.setProtoUiIn(0); spi.step(6)
      spi.setProtoUiIn(1); spi.step(20)
      (spi.readStatus(StatusIdx.IrqSticky) & 0x01) should be (0x01)
      (spi.readStatus(StatusIdx.FifoFlags) & 0x10) should be (0x00)
      spi.readStatus(StatusIdx.Eng0State) should be (0)
      spi.writeCfg(CfgAddr.ClearIrq, 0x01)

      // A frame cut off after 5 bits times out, and the next frame is received in step
      spi.setProtoUiIn(0); spi.step(35)
      spi.setProtoUiIn(1); spi.step(48)
      for (bit <- 0 until 5) { spi.setProtoUiIn(0); spi.step(6); spi.setProtoUiIn(1); spi.step(6) }
      spi.step(60)
      spi.readStatus(StatusIdx.Eng0State) should be (0)
      spi.setProtoUiIn(0); spi.step(35)
      spi.setProtoUiIn(1); spi.step(48)
      val necBytes2 = Seq(0x10, 0xef, 0x07, 0xf8)
      for (b <- necBytes2; bit <- 0 until 8) {
        spi.setProtoUiIn(0); spi.step(6)
        spi.setProtoUiIn(1); spi.step(if (((b >> bit) & 1) == 1) 18 else 6)
      }
      spi.setProtoUiIn(0); spi.step(6)
      spi.setProtoUiIn(1); spi.step(12)
      (0 until 4).map(_ => spi.popRx(0)) should be (necBytes2)
      (spi.readStatus(StatusIdx.FifoFlags) & 0x10) should be (0x00)
    }
  }

  it should "execute 3-engine Photonic -> SPI DAC + concurrent UART router via evBus in 4x12 mode" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      // uo_out[2]=E0.outA strobe, uo_out[3..5]=E1.{MOSI,SCLK,CS_N}, uo_out[6]=E2.outA UART
      spi.writeCfg(CfgAddr.UoOutSel0, 0x00, 0x03, 0x04, 0x05, 0x06)

      // E0: Photonic Coincidence + Timestamp (inA=ui_in[4]=9, inB=ui_in[5]=10)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT0Lo, 20, 0)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT1Lo, 6, 0)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffInMux, 0xa9)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCtrlEv, 0x40) // tsCaptureMode=1
      spi.loadProgram(0, Protocols.photonicTimestampRules())

      // E1: Event-Triggered SPI DAC (evIn0Sel=0 -> evBus[0]=E0.ev0Out, evIn1Sel=1 -> evBus[1]=0, msbFirst=1)
      val b1 = CfgAddr.EngBase + CfgAddr.EngStride
      spi.writeCfg(b1 + CfgAddr.OffT0Lo, 1, 0)
      spi.writeCfg(b1 + CfgAddr.OffCntAuxCfg, 0x07)
      spi.writeCfg(b1 + CfgAddr.OffCtrlEv, 0x88)
      spi.loadProgram(1, Protocols.eventSpiDacTxRules())
      spi.pushTx(1, Seq(0xd5))

      // E2: Concurrent UART TX telemetry (32 cycles/bit = 320-cycle frame)
      val b2 = CfgAddr.EngBase + 2 * CfgAddr.EngStride
      spi.writeCfg(b2 + CfgAddr.OffT0Lo, 31, 0)
      spi.writeCfg(b2 + CfgAddr.OffCntAuxCfg, 0x07)
      spi.writeCfg(b2 + CfgAddr.OffCtrlEv, 0x00)
      spi.loadProgram(2, Protocols.uartTxRules())

      // Enable E0 + E1 + E2 first so outputs settle to idle levels (E2 UART mark-HIGH=1, E1 CS_N=1)
      spi.writeCfg(CfgAddr.RunMerge, 0x07)
      spi.step(5)

      val uoLog = ArrayBuffer[Int]()
      spi.onCycle = () => { uoLog += dut.io.uo_out.peek().litValue.toInt }

      // Push UART byte while recording so start bit 1 -> 0 edge is captured cleanly, then fire photonic coincidence immediately
      spi.pushTx(2, Seq(0x51))

      // Fire Detector A then 7 cycles later Detector B -> ΔT = 7
      spi.setProtoUiIn(0x02); spi.step(1) // ui_in[4] = 1
      spi.setProtoUiIn(0x00); spi.step(6)
      spi.setProtoUiIn(0x04); spi.step(1) // ui_in[5] = 1
      spi.setProtoUiIn(0x00)
      spi.step(340)
      spi.onCycle = () => ()

      // Verify E0 timestamp delta == 7 and strobe fired
      val ta = spi.popRx(0) | (spi.popRx(0) << 8)
      val tb = spi.popRx(0) | (spi.popRx(0) << 8)
      ((tb - ta) & 0xffff) should be (7)
      uoLog.exists(v => ((v >> 2) & 1) == 1) should be (true)

      // Verify E1 clocked out 0xD5 SPI DAC word on uo_out[3..5] automatically
      var dacByte  = 0
      var dacBits  = 0
      var prevSclk = 0
      for (v <- uoLog) {
        val mosi = (v >> 3) & 1
        val sclk = (v >> 4) & 1
        val csn  = (v >> 5) & 1
        if (csn == 0 && prevSclk == 0 && sclk == 1) {
          dacByte = ((dacByte << 1) | mosi) & 0xff
          dacBits += 1
        }
        prevSclk = sclk
      }
      dacBits should be (8)
      dacByte should be (0xd5)

      // Verify E2 transmitted 0x51 over UART on uo_out[6] concurrently with E0/E1
      val uartTrace = uoLog.map(v => (v >> 6) & 1)
      uartTrace.head should be (1)
      val startIdx = uartTrace.indexOf(0)
      startIdx should be > 0
      var uartRx = 0
      for (bit <- 0 until 8) {
        val s = uartTrace(startIdx + 32 * (bit + 1) + 16)
        uartRx |= (s << bit)
      }
      uartRx should be (0x51)
      uartTrace(startIdx + 32 * 9 + 16) should be (1)

      val firstCsnLow = uoLog.indexWhere(v => ((v >> 5) & 1) == 0)
      firstCsnLow should be > startIdx
      firstCsnLow should be < (startIdx + 320)
    }
  }

  it should "emulate a 2x24 I2C Target/Slave with hardware 7-bit address filtering, RX write, and TX read" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      // Route E0.outA (SDA) -> uio[0] with od_mask[0]=1, inA=uio[0], inB=uio[1] (SCL)
      spi.writeCfg(CfgAddr.OdMask, 0x01)
      spi.writeCfg(CfgAddr.UioOutSel0, 0x00)
      val b0 = CfgAddr.EngBase
      spi.writeCfg(b0 + CfgAddr.OffT0Lo, 4, 0)
      spi.writeCfg(b0 + CfgAddr.OffCntAuxCfg, 0x07) // auxCfg=0, N_cfg=7
      spi.writeCfg(b0 + CfgAddr.OffConstCfg, 0x42 << 1)
      spi.writeCfg(b0 + CfgAddr.OffInMux, 0x10) // inA=uio[0], inB=uio[1]
      spi.writeCfg(b0 + CfgAddr.OffCtrlEv, 0x80) // msbFirst=1
      spi.writeCfg(b0 + CfgAddr.OffMatchMode, 0x03) // srEqMode=1, srEq7Bit=1
      spi.loadProgram(0, Protocols.i2cTargetSlave2x24Rules())
      spi.pushTx(0, Seq(0xca, 0xfe))
      spi.writeCfg(CfgAddr.RunMerge, 0x11) // merge01=1, runEn[0]=1

      var masterSdaOut = true
      var sclOut       = true
      def sampleBus(): (Int, Int) = {
        val oe  = dut.io.uio_oe.peek().litValue.toInt
        val out = dut.io.uio_out.peek().litValue.toInt
        ((oe & out) & 0x01) should be (0) // Open-drain invariant on SDA
        val sdaBus = if (masterSdaOut && !(((oe & 1) != 0) && ((out & 1) == 0))) 1 else 0
        val sclBus = if (sclOut) 1 else 0
        dut.io.uio_in.poke(((sclBus << 1) | sdaBus).U)
        dut.clock.step(1)
        (sdaBus, sclBus)
      }
      def i2cHalf(): Unit = { for (_ <- 0 until 12) sampleBus() }
      def i2cStart(): Unit = {
        masterSdaOut = true; sclOut = true; i2cHalf()
        masterSdaOut = false; i2cHalf()
        sclOut = false; i2cHalf()
      }
      def i2cStop(): Unit = {
        masterSdaOut = false; sclOut = false; i2cHalf()
        sclOut = true; i2cHalf()
        masterSdaOut = true; i2cHalf()
      }
      def i2cWriteByte(v: Int): Boolean = {
        for (bit <- 7 to 0 by -1) {
          masterSdaOut = ((v >> bit) & 1) != 0
          sclOut = false; i2cHalf()
          sclOut = true; i2cHalf()
        }
        masterSdaOut = true
        sclOut = false; i2cHalf()
        sclOut = true
        val (ackBit, _) = sampleBus()
        for (_ <- 0 until 11) sampleBus()
        sclOut = false; i2cHalf()
        ackBit == 0
      }
      def i2cReadByte(sendAck: Boolean): Int = {
        var r = 0
        masterSdaOut = true
        for (_ <- 0 until 8) {
          sclOut = false; i2cHalf()
          sclOut = true
          val (sdaBit, _) = sampleBus()
          r = (r << 1) | sdaBit
          for (_ <- 0 until 11) sampleBus()
        }
        masterSdaOut = !sendAck
        sclOut = false; i2cHalf()
        sclOut = true; i2cHalf()
        sclOut = false; masterSdaOut = true; i2cHalf()
        r
      }

      // 1) Wrong address 0x33 must be NACKed and push nothing
      i2cStart()
      i2cWriteByte((0x33 << 1) | 0) should be (false)
      i2cStop()
      (spi.readStatus(StatusIdx.FifoFlags) & 0x10) should be (0)

      // 2) Matching Write to 0x42 [0xDE, 0xAD], followed by Repeated-START Read [0xCA, 0xFE]
      i2cStart()
      i2cWriteByte((0x42 << 1) | 0) should be (true)
      i2cWriteByte(0xde) should be (true)
      i2cWriteByte(0xad) should be (true)

      // Repeated-START + Read
      i2cStart()
      i2cWriteByte((0x42 << 1) | 1) should be (true)
      i2cReadByte(sendAck = true) should be (0xca)
      i2cReadByte(sendAck = false) should be (0xfe)
      i2cStop()

      spi.popRx(0) should be (0xde)
      spi.popRx(0) should be (0xad)
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)
    }
  }

  it should "run E0 passive SPI Snoop -> evBus -> E1 surgical Fault Injector in 120 ns" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      // uio[2]=E1.outA (true open-drain glitch bus via odMask[2]=1), uo_out[3]=E1.outB (scope trigger)
      spi.writeCfg(CfgAddr.OdMask, 0x04)
      spi.writeCfg(CfgAddr.UioOutSel0 + 2, 0x03) // uio[2] = E1.outA
      spi.writeCfg(CfgAddr.UoOutSel0 + 1, 0x04)  // uo_out[3] = E1.outB

      // E0: SPI Snoop matching opcode 0x03 (inA=uio[0]=MOSI, inB=uio[1]=SCLK)
      val b0 = CfgAddr.EngBase
      spi.writeCfg(b0 + CfgAddr.OffT0Lo, 80, 0)
      spi.writeCfg(b0 + CfgAddr.OffCntAuxCfg, 0x07) // N_cfg=7
      spi.writeCfg(b0 + CfgAddr.OffConstCfg, 0x03)
      spi.writeCfg(b0 + CfgAddr.OffInMux, 0x10)
      spi.writeCfg(b0 + CfgAddr.OffCtrlEv, 0x80) // msbFirst=1
      spi.writeCfg(b0 + CfgAddr.OffMatchMode, 0x01) // srEqMode=1
      spi.loadProgram(0, Protocols.spiSnoopTriggerRules())

      // E1: Fault Injector triggered on evBus[0] -> 2-cycle trigger + 6-cycle open-drain low glitch
      val b1 = CfgAddr.EngBase + CfgAddr.EngStride
      spi.writeCfg(b1 + CfgAddr.OffT0Lo, 1, 0) // 2-cycle arm delay
      spi.writeCfg(b1 + CfgAddr.OffT1Lo, 5, 0) // 6-cycle glitch width
      spi.writeCfg(b1 + CfgAddr.OffCtrlEv, 0x08) // evIn0Sel=0 (E0.ev0Out), evIn1Sel=1 (0)
      spi.loadProgram(1, Protocols.faultInjectorRules())

      spi.writeCfg(CfgAddr.RunMerge, 0x03) // E0 + E1 running
      spi.step(4)

      val trigLog   = ArrayBuffer[Int]()
      val glitchLog = ArrayBuffer[Int]()
      spi.onCycle = () => {
        val uo     = dut.io.uo_out.peek().litValue.toInt
        val uioOut = dut.io.uio_out.peek().litValue.toInt
        val uioOe  = dut.io.uio_oe.peek().litValue.toInt
        ((uioOe & uioOut) & 0x04) should be (0) // Open-drain invariant on glitch pin uio[2]
        glitchLog += (if ((uioOe & 0x04) != 0 && (uioOut & 0x04) == 0) 1 else 0)
        trigLog += (uo >> 3) & 1
      }

      def sendSpiByte(b: Int): Int = {
        var lastRiseIdx = -1
        for (bit <- 7 to 0 by -1) {
          val mosi = (b >> bit) & 1
          spi.setUioIn(mosi)
          spi.step(6)
          spi.setUioIn(0x02 | mosi) // SCLK rise
          if (bit == 0) lastRiseIdx = trigLog.length
          spi.step(6)
          spi.setUioIn(mosi) // SCLK fall
          spi.step(6)
        }
        lastRiseIdx
      }

      // First byte 0xAA: must NOT trigger fault injector or glitch
      sendSpiByte(0xaa)
      trigLog.count(_ == 1) should be (0)
      glitchLog.count(_ == 1) should be (0)

      // Target byte 0x03: must fire 2-cycle scope trigger in ~6 cycles (120 ns) + 6-cycle open-drain glitch
      val eighthRiseIdx = sendSpiByte(0x03)
      spi.step(30)
      // Third byte 0x55: passes cleanly while all 3 bytes recorded in E0 RX FIFO
      sendSpiByte(0x55)
      spi.step(90)
      spi.onCycle = () => ()

      trigLog.count(_ == 1) should be (2)
      glitchLog.count(_ == 1) should be (6)
      val firstTrig   = trigLog.indexOf(1)
      val firstGlitch = glitchLog.indexOf(1)
      trigLog.slice(firstTrig, firstTrig + 2) should be (Seq(1, 1))
      firstGlitch should be (firstTrig + 2)
      glitchLog.slice(firstGlitch, firstGlitch + 6) should be (Seq.fill(6)(1))
      val latCycles = firstTrig - eighthRiseIdx
      latCycles should be (5) // Exact 6-clock-edge pipeline latency (120 ns @ 50 MHz)
      spi.popRx(0) should be (0xaa)
      spi.popRx(0) should be (0x03)
      spi.popRx(0) should be (0x55)
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)
    }
  }

  it should "loopback IEEE 802.3 Manchester TX (E0) -> Self-Clocking RX (E1) across 4 bytes" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      // E0 TX on uo_out[2], E1 RX on uio[0]
      spi.writeCfg(CfgAddr.UoOutSel0, 0x00)
      val b0 = CfgAddr.EngBase
      spi.writeCfg(b0 + CfgAddr.OffT0Lo, 7, 0) // half-bit = 8 cycles
      spi.writeCfg(b0 + CfgAddr.OffCntAuxCfg, 0x07)
      spi.writeCfg(b0 + CfgAddr.OffCtrlEv, 0x80) // msbFirst=1
      spi.loadProgram(0, Protocols.manchesterTxRules())

      val b1 = CfgAddr.EngBase + CfgAddr.EngStride
      spi.writeCfg(b1 + CfgAddr.OffT0Lo, 11, 0) // lockout = 12 cycles (1.5 * H)
      spi.writeCfg(b1 + CfgAddr.OffT1Lo, 20, 0) // eof idle timeout = 21 cycles
      spi.writeCfg(b1 + CfgAddr.OffCntAuxCfg, 0x07)
      spi.writeCfg(b1 + CfgAddr.OffInMux, 0x00) // inA = uio[0]
      spi.writeCfg(b1 + CfgAddr.OffCtrlEv, 0x80) // msbFirst=1
      spi.loadProgram(1, Protocols.manchesterRxRules())

      val bytes = Seq(0xaa, 0x3c, 0x85, 0xff)
      spi.pushTx(0, bytes)
      spi.writeCfg(CfgAddr.RunMerge, 0x03)

      spi.onCycle = () => {
        val m = (dut.io.uo_out.peek().litValue.toInt >> 2) & 1
        dut.io.uio_in.poke(m.U)
      }
      spi.step(700)
      spi.onCycle = () => ()

      bytes.map(_ => spi.popRx(1)) should be (bytes)
    }
  }

  it should "loopback 2x24 USB-LS NRZI + 6-ones bit-stuffing TX (E0) -> RX unstuffing (E2)" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      // E0+E1 ganged TX on uo_out[2], E2+E3 ganged RX on uio[0]
      spi.writeCfg(CfgAddr.UoOutSel0, 0x00)
      val b0 = CfgAddr.EngBase
      spi.writeCfg(b0 + CfgAddr.OffT0Lo, 14, 0) // W = T0+2 = 16 cycles/bit
      spi.writeCfg(b0 + CfgAddr.OffCntAuxCfg, 0x57) // auxCfg=5, N_cfg=7
      spi.writeCfg(b0 + CfgAddr.OffCtrlEv, 0x00) // lsbFirst
      spi.loadProgram(0, Protocols.usbNrziStuffTxRules())

      val b2 = CfgAddr.EngBase + 2 * CfgAddr.EngStride
      spi.writeCfg(b2 + CfgAddr.OffT0Lo, 15, 0) // W - 1 = 15
      spi.writeCfg(b2 + CfgAddr.OffT1Lo, 7, 0)  // W/2 - 1 = 7
      spi.writeCfg(b2 + CfgAddr.OffCntAuxCfg, 0x57) // auxCfg=5, N_cfg=7
      spi.writeCfg(b2 + CfgAddr.OffConstCfg, 0x80)  // USB SYNC byte
      spi.writeCfg(b2 + CfgAddr.OffInMux, 0x00)     // inA = uio[0]
      spi.writeCfg(b2 + CfgAddr.OffCtrlEv, 0x00)    // lsbFirst
      spi.writeCfg(b2 + CfgAddr.OffMatchMode, 0x05) // srEqMode=1, nrziRxMode=1
      spi.loadProgram(2, Protocols.usbNrziUnstuffRx2x24Rules())

      dut.io.uio_in.poke(1.U)
      spi.writeCfg(CfgAddr.RunMerge, 0x35) // merge01=1, merge23=1, runEn[0]=1, runEn[2]=1
      spi.onCycle = () => {
        val dp = (dut.io.uo_out.peek().litValue.toInt >> 2) & 1
        dut.io.uio_in.poke(dp.U)
      }
      spi.step(25)

      // SYNC 0x80 + 0xFF (forces 6-ones bit-stuffing!) + 0x55
      spi.pushTx(0, Seq(0x80, 0xff, 0x55))
      spi.step(550)
      spi.onCycle = () => ()

      spi.popRx(2) should be (0xff)
      spi.popRx(2) should be (0x55)
      (spi.readStatus(StatusIdx.FifoFlags) & 0x40) should be (0) // nothing pushed for the end of packet
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)
    }
  }

  it should "hot-swap halted Bank 2 zero-glitch while E0 streams UART and test tear-free SPI timestamp latch" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      // Verify atomic spiTsHiLatch across 0x00FF -> 0x0100 rollover right after reset
      val loEarly = spi.readStatus(StatusIdx.TimestampLo) // latched page 0x00 at t < 200
      loEarly should be > 140
      dut.clock.step(140) // free-running timestamp crosses into page 0x01
      spi.readStatus(StatusIdx.TimestampHi) should be (0x00)
      spi.readStatus(StatusIdx.TimestampLo) // now refreshes latch to new page
      spi.readStatus(StatusIdx.TimestampHi) should be >= 0x02

      // Start E0 streaming "HI!" continuously (UART TX, 32 cycles/bit = 960-cycle frame) on uo_out[2]
      spi.writeCfg(CfgAddr.UoOutSel0, 0x00, 0x06) // uo_out[2]=E0.outA, uo_out[3]=E2.outA (MOSI)
      spi.writeCfg(CfgAddr.UoOutSel0 + 2, 0x07, 0x08) // uo_out[4]=E2.outB (SCLK), uo_out[5]=E2.outC (CS_N)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffT0Lo, 31, 0)
      spi.writeCfg(CfgAddr.EngBase + CfgAddr.OffCntAuxCfg, 0x07)
      spi.loadProgram(0, Protocols.uartTxRules())

      // Enable E0 first so UART TX line settles to mark-HIGH=1 before recording
      spi.writeCfg(CfgAddr.RunMerge, 0x01)
      spi.step(5)

      val uoLog = ArrayBuffer[Int]()
      spi.onCycle = () => { uoLog += dut.io.uo_out.peek().litValue.toInt }
      spi.pushTx(0, Seq('H'.toInt, 'I'.toInt, '!'.toInt))

      // Live hot-swap SPI Master Mode 0 into halted Bank 2 while E0 is streaming (Bank 2 rule loads overlap E0 TX)
      val b2 = CfgAddr.EngBase + 2 * CfgAddr.EngStride
      spi.writeCfg(b2 + CfgAddr.OffT0Lo, 3, 0)
      spi.writeCfg(b2 + CfgAddr.OffCntAuxCfg, 0x07)
      spi.writeCfg(b2 + CfgAddr.OffCtrlEv, 0x80)
      spi.loadProgram(2, Protocols.spiMasterRules(mode3 = false))
      spi.pushTx(2, Seq(0xa5))
      spi.writeCfg(CfgAddr.RunMerge, 0x05) // Enable E2 without halting E0
      spi.step(200)
      spi.onCycle = () => ()

      // Decode UART "HI!" from uo_out[2], asserting EVERY cycle in every bit cell (zero bit-edge glitches!)
      val rxBytes = ArrayBuffer[Int]()
      val txLine  = uoLog.map(v => (v >> 2) & 1)
      txLine.head should be (1)
      var idx     = txLine.indexOf(0)
      for (_ <- 0 until 3) {
        idx should be > 0
        txLine.slice(idx, idx + 32).forall(_ == 0) should be (true)
        var b = 0
        for (bit <- 0 until 8) {
          val bitSlice = txLine.slice(idx + 32 * (bit + 1), idx + 32 * (bit + 2))
          bitSlice.distinct.length should be (1)
          b |= (bitSlice.head << bit)
        }
        txLine.slice(idx + 32 * 9, idx + 32 * 10).forall(_ == 1) should be (true)
        rxBytes += b
        if (rxBytes.length < 3) {
          val nextOffset = idx + 32 * 10 - 2
          idx = txLine.indexWhere(_ == 0, nextOffset)
        }
      }
      rxBytes.toSeq should be (Seq('H'.toInt, 'I'.toInt, '!'.toInt))

      // Decode E2 SPI word 0xA5 from uo_out[3..5]
      var spiByte = 0
      var spiBits = 0
      var prevClk = 0
      for (v <- uoLog) {
        val mosi = (v >> 3) & 1
        val sclk = (v >> 4) & 1
        val csn  = (v >> 5) & 1
        if (csn == 0 && prevClk == 0 && sclk == 1) {
          spiByte = ((spiByte << 1) | mosi) & 0xff
          spiBits += 1
        }
        prevClk = sclk
      }
      spiBits should be (8)
      spiByte should be (0xa5)
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)
    }
  }

  it should "run 4-bank USB-LS differential DPLL RX (E0+E1) -> evBus -> differential ACK TX (E2+E3) at 33.33 cyc/bit" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      // E0+E1 (2x24): USB-LS DPLL RX on uio[0]=D-, uio[1]=D+
      val b0 = CfgAddr.EngBase
      spi.writeCfg(b0 + CfgAddr.OffT0Lo, 32, 0)
      spi.writeCfg(b0 + CfgAddr.OffT1Lo, 15, 0)
      spi.writeCfg(b0 + CfgAddr.OffCntAuxCfg, 0x57) // auxCfg=5, nCfg=7
      spi.writeCfg(b0 + CfgAddr.OffConstCfg, 0x80)  // USB SYNC
      spi.writeCfg(b0 + CfgAddr.OffInMux, 0x10)     // inA=uio[0], inB=uio[1]
      spi.writeCfg(b0 + CfgAddr.OffCtrlEv, 0x00)    // lsbFirst
      spi.writeCfg(b0 + CfgAddr.OffMatchMode, 0x05) // srEqMode=1, nrziRxMode=1
      spi.loadProgram(0, Protocols.usbLsDpllRx2x24Rules())

      // E2+E3 (2x24): USB-LS Differential TX on uo_out[2]=D-, uo_out[3]=D+, triggered on E0.Ev0 (evIn=1)
      spi.writeCfg(CfgAddr.UoOutSel0, 0x06, 0x07) // uo_out[2]=E2.outA, uo_out[3]=E2.outB
      val b2 = CfgAddr.EngBase + 2 * CfgAddr.EngStride
      spi.writeCfg(b2 + CfgAddr.OffT0Lo, 31, 0)     // 33 cycles/bit
      spi.writeCfg(b2 + CfgAddr.OffT1Lo, 65, 0)     // 2-bit SE0 and the turnaround before the handshake
      spi.writeCfg(b2 + CfgAddr.OffCntAuxCfg, 0x57) // auxCfg=5, nCfg=7
      spi.writeCfg(b2 + CfgAddr.OffCtrlEv, 0x08)    // evIn0=0 (E0.Ev0), evIn1=1 (0) -> evIn=1
      spi.loadProgram(2, Protocols.usbLsDiffTx2x24Rules())
      spi.pushTx(2, Seq(0x80, 0xd2))

      // Idle J (D-=1, D+=0 -> uio_in=0x01)
      spi.setUioIn(0x01)
      spi.writeCfg(CfgAddr.RunMerge, 0x35) // merge01=1, merge23=1, runEn[0]=1, runEn[2]=1
      spi.step(10)

      // Encode fractional 33.33 cyc/bit (33,33,34) NRZI + 6-ones bit-stuffed frame [0x80, 0xE1, 0xFF, 0x55] + SE0 + J
      val rawBits = Seq(0x80, 0xe1, 0xff, 0x55).flatMap(b => (0 until 8).map(i => (b >> i) & 1))
      val stuffed = ArrayBuffer[Int]()
      var ones = 0
      for (b <- rawBits) {
        stuffed += b
        if (b == 1) {
          ones += 1
          if (ones == 6) {
            stuffed += 0
            ones = 0
          }
        } else {
          ones = 0
        }
      }
      var curJ = true
      val syms = stuffed.map { b =>
        if (b == 0) curJ = !curJ
        if (curJ) (1, 0) else (0, 1)
      } ++ Seq((0, 0), (0, 0), (1, 0), (1, 0))

      val txPairs = ArrayBuffer[(Int, Int)]()
      spi.onCycle = () => {
        val uo = dut.io.uo_out.peek().litValue.toInt
        txPairs += (((uo >> 2) & 1, (uo >> 3) & 1))
      }

      var se0ToJIdx: Option[Int] = None
      for (((dm, dp), symIdx) <- syms.zipWithIndex) {
        if (symIdx == syms.length - 2) se0ToJIdx = Some(txPairs.length)
        spi.setUioIn((dp << 1) | dm)
        val dur = if (symIdx % 3 == 2) 34 else 33
        spi.step(dur)
      }
      spi.setUioIn(0x01)
      spi.step(800)
      spi.onCycle = () => ()

      // Verify E0 RX decoded bytes and the differential ACK turnaround
      spi.popRx(0) should be (0xe1)
      spi.popRx(0) should be (0xff)
      spi.popRx(0) should be (0x55)
      txPairs.contains((1, 1)) should be (false)
      val firstK = txPairs.indexWhere(_ == (0, 1))
      // USB inter-packet delay: at least 2 bit times (66.7 cycles) after the host's EOP, at most 6.5
      (firstK - se0ToJIdx.get) should be >= 67
      (firstK - se0ToJIdx.get) should be <= 216

      // Decode differential NRZI ACK [0x80, 0xD2] and verify 66-cycle SE0 EOP -> J idle
      val decBits = ArrayBuffer[Int]()
      var pos = firstK + 16
      var prev = (1, 0)
      while (pos < txPairs.length && txPairs(pos) != (0, 0)) {
        val sym = txPairs(pos)
        decBits += (if (sym == prev) 1 else 0)
        prev = sym
        pos += 33
      }
      val ackBytes = (0 until (decBits.length / 8)).map { bi =>
        (0 until 8).foldLeft(0)((acc, k) => acc | (decBits(bi * 8 + k) << k))
      }
      ackBytes should be (Seq(0x80, 0xd2))
      val se0Start = txPairs.indexOf((0, 0), firstK)
      se0Start should be >= 0
      val se0End = txPairs.indexWhere(_ != (0, 0), se0Start)
      se0End should be > se0Start
      (se0End - se0Start) should be (66)
      txPairs(se0End) should be ((1, 0))
      // one bit of driven J, then both lines released (HiZ reads as 0 on the push-pull uo_out pins)
      val jEnd = txPairs.indexWhere(_ != (1, 0), se0End)
      (jEnd - se0End) should be >= 32
      (jEnd - se0End) should be <= 34
      txPairs.drop(jEnd).forall(_ == (0, 0)) should be (true)
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)
    }
  }

  it should "run 3-engine 10BASE-T Ethernet (2+3 10.000 Mbps TX + 0xD5 SFD RX + 100 ns NLP)" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      // E0: 10BASE-T TX on uo_out[2]=TD+, uo_out[3]=TD- (T0=1 -> 40 ns, T1=2 -> 60 ns)
      // E2: 10BASE-T NLP on uo_out[4]=NLP+, uo_out[5]=NLP-
      spi.writeCfg(CfgAddr.UoOutSel0, 0x00, 0x01, 0x06, 0x07)
      val b0 = CfgAddr.EngBase
      spi.writeCfg(b0 + CfgAddr.OffT0Lo, 1, 0)
      spi.writeCfg(b0 + CfgAddr.OffT1Lo, 2, 0)
      spi.writeCfg(b0 + CfgAddr.OffCntAuxCfg, 0x37) // auxCfg=3 (TP_IDL), nCfg=7
      spi.writeCfg(b0 + CfgAddr.OffCtrlEv, 0x00)    // lsbFirst
      spi.loadProgram(0, Protocols.eth10BaseTTxRules())

      // E1: 10BASE-T SFD Snooper + Payload RX on uio[0]
      val b1 = CfgAddr.EngBase + CfgAddr.EngStride
      spi.writeCfg(b1 + CfgAddr.OffT0Lo, 2, 0)
      spi.writeCfg(b1 + CfgAddr.OffT1Lo, 4, 0)
      spi.writeCfg(b1 + CfgAddr.OffCntAuxCfg, 0x07)
      spi.writeCfg(b1 + CfgAddr.OffConstCfg, 0xd5)  // IEEE 802.3 SFD
      spi.writeCfg(b1 + CfgAddr.OffInMux, 0x00)     // inA = uio[0]
      spi.writeCfg(b1 + CfgAddr.OffCtrlEv, 0x00)    // lsbFirst
      spi.writeCfg(b1 + CfgAddr.OffMatchMode, 0x01) // srEqMode=1
      spi.loadProgram(1, Protocols.eth10BaseTSfdRxRules())

      // E2: 10BASE-T NLP generator (short interval for sim, exact 5-cycle = 100 ns pulse)
      val b2 = CfgAddr.EngBase + 2 * CfgAddr.EngStride
      spi.writeCfg(b2 + CfgAddr.OffT0Lo, 15, 0)
      spi.writeCfg(b2 + CfgAddr.OffT1Lo, 4, 0)
      spi.writeCfg(b2 + CfgAddr.OffCntAuxCfg, 0x20) // auxCfg=2
      spi.loadProgram(2, Protocols.eth10BaseTNlpRules())

      spi.pushTx(0, Seq(0x55, 0xd5, 0xab, 0x42))
      spi.setUioIn(0)

      val tdPairs   = ArrayBuffer[(Int, Int)]()
      val nlpStarts = ArrayBuffer[Int]()
      val nlpWidths = ArrayBuffer[Int]()
      var curNlp = 0
      var prevNlpP = 0
      var nlpMinusHigh = false
      var diffInvalid = false
      var cycIdx = 0

      spi.onCycle = () => {
        val uo = dut.io.uo_out.peek().litValue.toInt
        val tdP = (uo >> 2) & 1
        val tdM = (uo >> 3) & 1
        if (tdP == 1 && tdM == 1) diffInvalid = true
        tdPairs += ((tdP, tdM))
        val nlpP = (uo >> 4) & 1
        val nlpM = (uo >> 5) & 1
        if (nlpM != 0) nlpMinusHigh = true
        if (nlpP == 1) {
          if (prevNlpP == 0) nlpStarts += cycIdx
          curNlp += 1
        } else if (curNlp > 0) {
          nlpWidths += curNlp
          curNlp = 0
        }
        prevNlpP = nlpP
        cycIdx += 1
        spi.setUioIn(tdP)
      }

      spi.writeCfg(CfgAddr.RunMerge, 0x07) // enable E0, E1, E2 after pre-loading TX FIFO
      spi.step(300)
      spi.onCycle = () => ()

      diffInvalid should be (false)
      nlpMinusHigh should be (false)
      val ethStart = tdPairs.indexWhere(_ != (0, 0))
      ethStart should be >= 0
      // 32 Manchester bits * 5 cycles = 160 active differential cycles, followed by 12-cycle TP_IDL (1,0) -> (0,0)
      val expTx = Seq(0x55, 0xd5, 0xab, 0x42)
      for (bi <- expTx.indices; k <- 0 until 8) {
        val bitVal = (expTx(bi) >> k) & 1
        val bOff = ethStart + (bi * 8 + k) * 5
        tdPairs.slice(bOff, bOff + 2) should be (Seq.fill(2)((1 - bitVal, bitVal)))
        tdPairs.slice(bOff + 2, bOff + 5) should be (Seq.fill(3)((bitVal, 1 - bitVal)))
      }
      val tpStart = ethStart + 32 * 5
      tdPairs.slice(tpStart, tpStart + 12) should be (Seq.fill(12)((1, 0)))
      tdPairs(tpStart + 12) should be ((0, 0))

      spi.popRx(1) should be (0xab)
      spi.popRx(1) should be (0x42)
      nlpWidths.length should be >= 2
      nlpWidths.forall(_ == 5) should be (true)
      for (i <- 1 until nlpWidths.length) {
        (nlpStarts(i) - nlpStarts(i - 1)) should be (54)
      }
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)
    }
  }

  it should "emulate CAN 2.0A open-drain TX (1x48) with 12-bit bus-idle, stuffing, and multi-byte arb drain" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      spi.writeCfg(CfgAddr.OdMask, 0x01)
      spi.writeCfg(CfgAddr.UioOutSel0, 0x00) // uio[0] <- E0.outA
      val b0 = CfgAddr.EngBase
      spi.writeCfg(b0 + CfgAddr.OffT0Lo, 7, 0)
      spi.writeCfg(b0 + CfgAddr.OffT1Lo, 3, 0)
      spi.writeCfg(b0 + CfgAddr.OffCntAuxCfg, 0x37) // auxCfg=3 (5 same bits), nCfg=7
      spi.writeCfg(b0 + CfgAddr.OffInMux, 0x00)     // inA = uio[0]
      spi.writeCfg(b0 + CfgAddr.OffCtrlEv, 0x80)    // msbFirst=1
      spi.writeCfg(b0 + CfgAddr.OffMatchMode, 0x04) // nrziRxMode=1 (AuxOp.LoadAuxCfg captures lastSampledBit)
      spi.loadProgram(0, Protocols.can20aTxArb1x48Rules())

      // Part A: Pre-load [0x00, 0xFF, 0x5A] while halted, verify >= 12 bit-times (144 cyc) bus-idle wait before SOF
      spi.pushTx(0, Seq(0x00, 0xff, 0x5a))
      spi.setUioIn(0x01)
      spi.step(6)

      val busLog = ArrayBuffer[Int]()
      var odViolation = false
      spi.onCycle = () => {
        val uioOut = dut.io.uio_out.peek().litValue.toInt
        val uioOe  = dut.io.uio_oe.peek().litValue.toInt
        if ((uioOut & uioOe & 1) != 0) odViolation = true
        val bus = if ((uioOe & 1) != 0 && (uioOut & 1) == 0) 0 else 1
        spi.setUioIn(bus)
        busLog += bus
      }
      spi.writeCfg(CfgAddr.RunMerge, 0x71) // 1x48 mode
      spi.step(750)
      spi.onCycle = () => ()

      odViolation should be (false)
      val sof = busLog.indexOf(0)
      sof should be >= 144
      val rawBits = ArrayBuffer[Int]()
      var pos = sof
      while (pos < busLog.length) {
        val cur = busLog(pos)
        var end = pos
        while (end < busLog.length && busLog(end) == cur) end += 1
        if (end == busLog.length) {
          pos = end
        } else {
          val runLen = end - pos
          (runLen % 12) should be (0)
          rawBits ++= Seq.fill(runLen / 12)(cur)
          pos = end
        }
      }
      rawBits.head should be (0) // SOF
      val unstuffed = ArrayBuffer[Int]()
      var prevB = 0
      var sameCnt = 1
      var skipNext = false
      for (b <- rawBits.drop(1) if unstuffed.length < 24) {
        if (skipNext) {
          b should not be prevB
          prevB = b
          sameCnt = 1
          skipNext = false
        } else {
          unstuffed += b
          if (b == prevB) {
            sameCnt += 1
            if (sameCnt == 5) skipNext = true
          } else {
            prevB = b
            sameCnt = 1
          }
        }
      }
      val gotBytes = (0 until 3).map { i =>
        (0 until 8).foldLeft(0)((acc, k) => (acc << 1) | unstuffed(i * 8 + k))
      }
      gotBytes should be (Seq(0x00, 0xff, 0x5a))

      // Part B: Multi-byte arbitration loss ([0x55, 0xAA, 0x0F]) while competing node sends 40-bit frame
      spi.writeCfg(CfgAddr.RunMerge, 0x70)
      spi.writeCfg(CfgAddr.ClearIrq, 0x0f)
      spi.pushTx(0, Seq(0x55, 0xaa, 0x0f))
      spi.setUioIn(0x01)
      spi.step(6)
      val winnerBits = Seq(0) ++ Seq.fill(4)(Seq(1, 0, 1, 1, 0, 1, 0, 0, 1, 1)).flatten
      var sinceSof = -1
      var sawLateDrive = false
      spi.onCycle = () => {
        val uioOut = dut.io.uio_out.peek().litValue.toInt
        val uioOe  = dut.io.uio_oe.peek().litValue.toInt
        val ownBus = if ((uioOe & 1) != 0 && (uioOut & 1) == 0) 0 else 1
        if (sinceSof < 0 && ownBus == 0) sinceSof = 0
        else if (sinceSof >= 0) sinceSof += 1
        val extDom = if (sinceSof >= 24) {
          val k = (sinceSof - 24) / 12
          if (k < winnerBits.length) winnerBits(k) else 1
        } else 1
        spi.setUioIn(ownBus & extDom)
        if (sinceSof >= 36 && (uioOe & 1) != 0) {
          sawLateDrive = true
        }
      }
      spi.writeCfg(CfgAddr.RunMerge, 0x71)
      spi.step(24 + 12 * winnerBits.length + 120)
      spi.onCycle = () => ()

      sinceSof should be >= 200
      sawLateDrive should be (false) // ARB_DRAIN emptied leftover bytes without re-entering winner's frame
      (spi.readStatus(StatusIdx.FifoFlags) & 0x01) should be (0x01) // TX FIFO drained
      (spi.readStatus(StatusIdx.IrqSticky) & 0x01) should be (0x01)
      spi.readStatus(StatusIdx.Eng0State) should be (0)

      // Part C: Mid-frame bus-idle holdoff — periodic dominant traffic resets 12-bit idle monitor
      var cycHold = 0
      var holdOffDrive = false
      var recessiveFor = 0 // cycles since the bus was last dominant
      spi.onCycle = () => {
        cycHold += 1
        if ((dut.io.uio_oe.peek().litValue.toInt & 1) != 0) holdOffDrive = true
        val level = if (cycHold % 60 < 8) 0 else 1
        spi.setUioIn(level)
        recessiveFor = if (level == 0) 0 else recessiveFor + 1
      }
      spi.pushTx(0, Seq(0x55))
      spi.step(300)
      spi.onCycle = () => ()
      holdOffDrive should be (false) // never intruded while bus stayed active every 60 cycles!
      // Once bus stays recessive, node completes its 12-bit idle and transmits SOF + 0x55 cleanly
      val postLog = ArrayBuffer[Int]()
      spi.onCycle = () => {
        val uioOut = dut.io.uio_out.peek().litValue.toInt
        val uioOe  = dut.io.uio_oe.peek().litValue.toInt
        val bus    = if ((uioOe & 1) != 0 && (uioOut & 1) == 0) 0 else 1
        postLog += bus
        spi.setUioIn(bus) // the node reads its own bits back, as on a real bus
      }
      spi.setUioIn(0x01)
      spi.step(400)
      spi.onCycle = () => ()
      val postSof = postLog.indexOf(0)
      postSof should be >= 0
      (recessiveFor + postSof) should be >= 144 // 12 bits of idle bus before SOF
      val postBits = (0 until 9).map(i => postLog(postSof + 12 * i + 6))
      postBits should be (Seq(0, 0, 1, 0, 1, 0, 1, 0, 1)) // SOF=0 followed by 0x55 MSB-first (no stuff bits)
      spi.readStatus(StatusIdx.Eng0State) should be (0)
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)
    }
  }

  it should "emulate IEEE 1149.1 JTAG TAP Master with 4-bit Shift-IR, 32-bit IDCODE Shift-DR, and 12-bit Shift-DR" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      // Behavioral IEEE 1149.1 TAP target with standard 4-bit IR (ARM DAP) & configurable DR lengths
      var tapState = 0 // 0=TLR, 1=RTI, 2..8=DR, 9..15=IR
      var irReg    = 0x0f
      var shReg    = 0L
      var tdoBit   = 0
      var prevTck  = 0
      def stepTap(tck: Int, tms: Int, tdi: Int): Int = {
        if (prevTck == 0 && tck == 1) {
          tapState match {
            case 0  => tapState = if (tms == 0) 1 else 0
            case 1  => tapState = if (tms != 0) 2 else 1
            case 2  => tapState = if (tms != 0) 9 else 3
            case 3  => shReg = if (irReg == 0x0e) 0x1ba00477L else 0x0a5L; tapState = if (tms != 0) 5 else 4
            case 4  =>
              val topBit = if (irReg == 0x0e) 31 else 11
              shReg = ((tdi.toLong & 1L) << topBit) | ((shReg >>> 1) & ((1L << topBit) - 1L))
              tapState = if (tms != 0) 5 else 4
            case 5  => tapState = if (tms != 0) 8 else 6
            case 6  => tapState = if (tms != 0) 7 else 6
            case 7  => tapState = if (tms != 0) 8 else 4
            case 8  => tapState = if (tms != 0) 2 else 1
            case 9  => tapState = if (tms != 0) 0 else 10
            case 10 => shReg = 0x01L; tapState = if (tms != 0) 12 else 11
            case 11 => shReg = ((tdi.toLong & 1L) << 3) | ((shReg >>> 1) & 0x7L); tapState = if (tms != 0) 12 else 11
            case 12 => tapState = if (tms != 0) 15 else 13
            case 13 => tapState = if (tms != 0) 14 else 13
            case 14 => tapState = if (tms != 0) 15 else 11
            case 15 => irReg = (shReg & 0x0fL).toInt; tapState = if (tms != 0) 2 else 1
          }
        } else if (prevTck == 1 && tck == 0) {
          tdoBit = (shReg & 1L).toInt
        }
        prevTck = tck
        tdoBit
      }

      // Move TAP from TLR to RTI
      stepTap(0, 0, 0); stepTap(1, 0, 0); stepTap(0, 0, 0)
      tapState should be (1)

      // E0+E1 (2x24): uo_out[2]=TMS, uo_out[3]=TDI, uo_out[4]=TCK, uio[0]=TDO
      spi.writeCfg(CfgAddr.UoOutSel0, 0x00, 0x01, 0x02)
      val b0 = CfgAddr.EngBase
      spi.writeCfg(b0 + CfgAddr.OffT0Lo, 3, 0)
      spi.writeCfg(b0 + CfgAddr.OffT1Lo, 1, 0)
      spi.writeCfg(b0 + CfgAddr.OffInMux, 0x00)  // inA = uio[0] (TDO)
      spi.writeCfg(b0 + CfgAddr.OffCtrlEv, 0x00) // lsbFirst
      spi.loadProgram(0, Protocols.jtagTapMaster2x24Rules())

      def attachTap(): Unit = {
        spi.onCycle = () => {
          val uo  = dut.io.uo_out.peek().litValue.toInt
          val tdo = stepTap((uo >> 4) & 1, (uo >> 2) & 1, (uo >> 3) & 1)
          spi.setUioIn(tdo)
        }
      }

      // Phase 1: Standard 4-bit Shift-IR (0x0E), constCfg=0x03, auxCfg=3, nCfg=3 (4 bits -> top 4 bits of RX byte)
      spi.writeCfg(b0 + CfgAddr.OffCntAuxCfg, 0x33)
      spi.writeCfg(b0 + CfgAddr.OffConstCfg, 0x03)
      spi.pushTx(0, Seq(0x0e))
      attachTap()
      spi.writeCfg(CfgAddr.RunMerge, 0x11)
      spi.step(180)
      spi.onCycle = () => ()
      irReg should be (0x0e)
      tapState should be (1)
      ((spi.popRx(0) >> 4) & 0x0f) should be (0x01) // 4-bit capture value shifted into [7:4]

      // Phase 2: Shift-DR 32-bit IDCODE, constCfg=0x01, auxCfg=2, nCfg=7
      spi.writeCfg(CfgAddr.RunMerge, 0x10)
      spi.writeCfg(b0 + CfgAddr.OffCntAuxCfg, 0x27)
      spi.writeCfg(b0 + CfgAddr.OffConstCfg, 0x01)
      spi.pushTx(0, Seq(0x00, 0x00, 0x00, 0x00))
      attachTap()
      spi.writeCfg(CfgAddr.RunMerge, 0x11)
      spi.step(500)
      spi.onCycle = () => ()

      tapState should be (1)
      Seq(spi.popRx(0), spi.popRx(0), spi.popRx(0), spi.popRx(0)) should be (Seq(0x77, 0x04, 0xa0, 0x1b))

      // Phase 3: Non-byte-multiple 12-bit Shift-DR (2 x 6-bit via nCfg=5, IR=0x05 -> reads 0x0A5!)
      spi.writeCfg(CfgAddr.RunMerge, 0x10)
      spi.writeCfg(b0 + CfgAddr.OffCntAuxCfg, 0x33) // 4-bit IR
      spi.writeCfg(b0 + CfgAddr.OffConstCfg, 0x03)
      spi.pushTx(0, Seq(0x05))
      attachTap()
      spi.writeCfg(CfgAddr.RunMerge, 0x11)
      spi.step(180)
      spi.onCycle = () => ()
      irReg should be (0x05)
      spi.popRx(0) // discard IR capture

      spi.writeCfg(CfgAddr.RunMerge, 0x10)
      spi.writeCfg(b0 + CfgAddr.OffCntAuxCfg, 0x25) // auxCfg=2, nCfg=5 (6 bits/word)
      spi.writeCfg(b0 + CfgAddr.OffConstCfg, 0x01)
      spi.pushTx(0, Seq(0x12, 0x34))
      attachTap()
      spi.writeCfg(CfgAddr.RunMerge, 0x11)
      spi.step(260)
      spi.onCycle = () => ()
      val lo6 = (spi.popRx(0) >> 2) & 0x3f
      val hi6 = (spi.popRx(0) >> 2) & 0x3f
      ((hi6 << 6) | lo6) should be (0x0a5)
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)
    }
  }

  it should "emulate 10BASE-T Ethernet + E0 Hardware FCS-32 TX (2x24) captured by SFD RX (E2)" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      // E0+E1 (2x24): 10BASE-T + FCS-32 TX on uo_out[2]=TD+, uo_out[3]=TD-
      spi.writeCfg(CfgAddr.UoOutSel0, 0x00, 0x01)
      spi.writeCfg(CfgAddr.CrcCtrl, 0x0b) // crcInitOnes=1, crcXorout=1, crc32Mode=1
      val b0 = CfgAddr.EngBase
      spi.writeCfg(b0 + CfgAddr.OffT0Lo, 1, 0)
      spi.writeCfg(b0 + CfgAddr.OffT1Lo, 2, 0)
      spi.writeCfg(b0 + CfgAddr.OffCntAuxCfg, 0x37) // auxCfg=3 (4 FCS bytes & TP_IDL), nCfg=7
      spi.writeCfg(b0 + CfgAddr.OffConstCfg, 0xd5)  // IEEE 802.3 SFD
      spi.writeCfg(b0 + CfgAddr.OffCtrlEv, 0x00)    // lsbFirst
      spi.loadProgram(0, Protocols.eth10BaseTFcs32Tx2x24Rules())

      // E2 (1x12): 10BASE-T SFD Snooper + Payload RX on uio[0]
      val b2 = CfgAddr.EngBase + 2 * CfgAddr.EngStride
      spi.writeCfg(b2 + CfgAddr.OffT0Lo, 2, 0)
      spi.writeCfg(b2 + CfgAddr.OffT1Lo, 4, 0)
      spi.writeCfg(b2 + CfgAddr.OffCntAuxCfg, 0x07)
      spi.writeCfg(b2 + CfgAddr.OffConstCfg, 0xd5)
      spi.writeCfg(b2 + CfgAddr.OffInMux, 0x00)
      spi.writeCfg(b2 + CfgAddr.OffCtrlEv, 0x00)
      spi.writeCfg(b2 + CfgAddr.OffMatchMode, 0x01)
      spi.loadProgram(2, Protocols.eth10BaseTSfdRxRules())

      // Pre-load b"Hi" while halted before enabling RunMerge (40 cyc/byte < 80 cyc/byte SPI)
      spi.pushTx(0, Seq(0x48, 0x69))
      spi.setUioIn(0)

      var diffInvalid = false
      val tdPairs = ArrayBuffer[(Int, Int)]()
      spi.onCycle = () => {
        val uo = dut.io.uo_out.peek().litValue.toInt
        val tdP = (uo >> 2) & 1
        val tdM = (uo >> 3) & 1
        if (tdP == 1 && tdM == 1) diffInvalid = true
        tdPairs += ((tdP, tdM))
        spi.setUioIn(tdP)
      }
      spi.writeCfg(CfgAddr.RunMerge, 0x15) // merge01=1, runEn[0]=1, runEn[2]=1
      // Drain first 2 captured RX bytes mid-stream immediately (pop #1 at t~169 after 3 bytes received,
      // pop #2 at t~249 before byte 6 arrives at t~283) so depth-4 E2 RX FIFO never overflows or underflows
      val firstTwo = spi.popRxBurst(2, 2)
      spi.step(100)
      spi.onCycle = () => ()

      diffInvalid should be (false)
      // Verify BOTH halves of all 56 Manchester bits for [0xD5, 0x48, 0x69, 0x0E, 0x0E, 0x17, 0x4D] + 12-cycle TP_IDL
      val expWire = Seq(0xd5, 0x48, 0x69, 0x0e, 0x0e, 0x17, 0x4d)
      val ethStart = tdPairs.indexWhere(_ != (0, 0))
      ethStart should be >= 0
      for (bi <- expWire.indices; k <- 0 until 8) {
        val bitVal = (expWire(bi) >> k) & 1
        val bOff = ethStart + (bi * 8 + k) * 5
        tdPairs.slice(bOff, bOff + 2) should be (Seq.fill(2)((1 - bitVal, bitVal)))
        tdPairs.slice(bOff + 2, bOff + 5) should be (Seq.fill(3)((bitVal, 1 - bitVal)))
      }
      val tpStart = ethStart + 56 * 5
      tdPairs.slice(tpStart, tpStart + 12) should be (Seq.fill(12)((1, 0)))
      tdPairs(tpStart + 12) should be ((0, 0))

      val restFour = spi.popRxBurst(2, 4)
      (firstTwo ++ restFour) should be (Seq(0x48, 0x69, 0x0e, 0x0e, 0x17, 0x4d))
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)
    }
  }

  it should "send a whole 64-byte 10BASE-T Ethernet frame from 8 host bytes (E0 + E2 timekeeper)" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      spi.writeCfg(CfgAddr.UoOutSel0, 0x00, 0x01)
      spi.writeCfg(CfgAddr.CrcCtrl, 0x0b)
      val b0 = CfgAddr.EngBase
      spi.writeCfg(b0 + CfgAddr.OffT0Lo, 1, 0)
      spi.writeCfg(b0 + CfgAddr.OffT1Lo, 2, 0)
      spi.writeCfg(b0 + CfgAddr.OffCntAuxCfg, 0x67)
      spi.writeCfg(b0 + CfgAddr.OffConstCfg, 0xd5)
      spi.writeCfg(b0 + CfgAddr.OffCtrlEv, 0x2c) // evIn0 = E2.Ev0 (channel 4), evIn1 = E2.Ev1 (channel 5)
      spi.writeCfg(b0 + CfgAddr.OffMatchMode, 0x08)
      spi.loadProgram(0, Protocols.eth10BaseTFrameTx2x24Rules())
      val b2 = CfgAddr.EngBase + 2 * CfgAddr.EngStride
      spi.writeCfg(b2 + CfgAddr.OffT0Lo, 2715 & 0xff, 2715 >> 8)
      spi.writeCfg(b2 + CfgAddr.OffT1Lo, 39, 0)
      spi.writeCfg(b2 + CfgAddr.OffCntAuxCfg, 0x3c)
      spi.writeCfg(b2 + CfgAddr.OffCtrlEv, 0x00) // evIn0 = E0.Ev0
      spi.loadProgram(2, Protocols.eth10BaseTFrameClockRules())

      val data = "MatchWir".map(_.toInt)
      spi.pushTx(0, data)
      val pairs = ArrayBuffer[(Int, Int)]()
      spi.onCycle = () => {
        val uo = dut.io.uo_out.peek().litValue.toInt
        pairs += (((uo >> 2) & 1, (uo >> 3) & 1))
      }
      spi.writeCfg(CfgAddr.RunMerge, 0x15)
      spi.step(72 * 40 + 14 * 40)
      spi.onCycle = () => ()

      val padded = data ++ Seq.fill(60 - data.length)(0)
      val crc = new java.util.zip.CRC32()
      padded.foreach(b => crc.update(b))
      val wire = Seq.fill(7)(0x55) ++ Seq(0xd5) ++ padded ++ (0 until 4).map(i => ((crc.getValue >> (8 * i)) & 0xff).toInt)
      val start = pairs.indexWhere(_ != ((0, 0)))
      start should be >= 0
      for (bi <- wire.indices; k <- 0 until 8) {
        val b = (wire(bi) >> k) & 1
        val off = start + (bi * 8 + k) * 5
        pairs.slice(off, off + 2) should be (Seq.fill(2)((1 - b, b)))
        pairs.slice(off + 2, off + 5) should be (Seq.fill(3)((b, 1 - b)))
      }
      val tp = start + wire.length * 40
      pairs.slice(tp, tp + 14) should be (Seq.fill(14)((1, 0))) // 280 ns of TP_IDL
      pairs.drop(tp + 14).forall(_ == ((0, 0))) should be (true)
      (spi.readStatus(StatusIdx.IrqSticky) & 0x01) should be (1)
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)
      spi.readStatus(StatusIdx.RunWdog) should be (0x05)
    }
  }

  it should "emulate Modbus RTU 8N2 UART + Hardware Reflected CRC-16 TX" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      spi.writeCfg(CfgAddr.UoOutSel0, 0x00) // uo_out[2] <- E0.outA
      spi.writeCfg(CfgAddr.CrcPolyLo, 0x01, 0xa0) // 0xA001 reflected Modbus poly
      spi.writeCfg(CfgAddr.CrcCtrl, 0x05)         // crcInitOnes=1, crcReflect=1
      val b0 = CfgAddr.EngBase
      spi.writeCfg(b0 + CfgAddr.OffT0Lo, 15, 0)    // 16 cycles/bit (176 cycles/byte > 80-cycle SPI byte)
      spi.writeCfg(b0 + CfgAddr.OffT1Lo, 31, 0)    // two stop bits (8N2)
      spi.writeCfg(b0 + CfgAddr.OffCntAuxCfg, 0x17) // auxCfg=1 (2 CRC bytes), nCfg=7
      spi.writeCfg(b0 + CfgAddr.OffCtrlEv, 0x00)   // lsbFirst
      spi.loadProgram(0, Protocols.modbusCrc16TxRules())

      // Enable E0 cleanly into mb_idle (outA=1) first, then record txLog and push 4-byte Modbus frame
      spi.writeCfg(CfgAddr.RunMerge, 0x01)
      spi.step(5)
      val txLog = ArrayBuffer[Int]()
      spi.onCycle = () => { txLog += ((dut.io.uo_out.peek().litValue.toInt >> 2) & 1) }
      spi.pushTx(0, Seq(0x01, 0x03, 0x00, 0x00))
      spi.step(1150)
      spi.onCycle = () => ()

      // Locate Byte 0 start bit (0) starting from confirmed idle-high
      txLog.head should be (1)
      var idx = txLog.indexOf(0)
      val decoded = ArrayBuffer[Int]()
      for (_ <- 0 until 6) {
        idx should be >= 0
        var b = 0
        for (bit <- 0 until 8) {
          b |= (txLog(idx + 16 * (bit + 1) + 8) << bit)
        }
        txLog(idx + 16 * 9 + 8) should be (1)  // first stop bit
        txLog(idx + 16 * 10 + 8) should be (1) // second stop bit
        decoded += b
        if (decoded.length < 6) {
          txLog.indexWhere(_ == 0, idx + 16 * 9) should be (idx + 16 * 11) // next start right after 2 stop bits
          idx = txLog.indexWhere(_ == 0, idx + 16 * 11 - 2)
        }
      }
      // Modbus CRC-16([0x01, 0x03, 0x00, 0x00]) = 0xD8F1 -> Lo=0xF1, Hi=0xD8
      decoded.toSeq should be (Seq(0x01, 0x03, 0x00, 0x00, 0xf1, 0xd8))
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)
    }
  }

  it should "support E0 8-deep TX FIFO bursting and streaming single-transaction POP_RX" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      // 1. E0 holds 8 TX bytes (txReady=1 after 4, txReady=0 after 8) while E1 stays depth 4
      spi.loadProgram(0, Protocols.i2sStereoTxRules())
      spi.writeCfg(CfgAddr.UoOutSel0, 0x00, 0x01, 0x02) // SD=uo[2], BCLK=uo[3], LRCLK=uo[4]
      val b0 = CfgAddr.EngBase
      spi.writeCfg(b0 + CfgAddr.OffT0Lo, 1, 0)         // 2 cyc/half-bit (4 cyc/bit)
      spi.writeCfg(b0 + CfgAddr.OffCntAuxCfg, 0x07)
      spi.writeCfg(b0 + CfgAddr.OffCtrlEv, 0x80)       // msb_first=1

      val burst = Seq(0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77, 0x88)
      spi.pushTx(0, burst.take(4))
      (spi.readStatus(StatusIdx.FifoFlags) & 0x01) should be (1)
      spi.pushTx(1, Seq(0x01, 0x02, 0x03, 0x04))
      (spi.readStatus(StatusIdx.FifoFlags) & 0x02) should be (0) // E1 full at 4
      spi.pushTx(0, burst.drop(4))
      (spi.readStatus(StatusIdx.FifoFlags) & 0x01) should be (0) // E0 full at 8
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)

      // Pushing a 9th byte into full E0 triggers sticky TX FIFO overflow, cleared by ClearSticky
      spi.pushTx(0, Seq(0x99))
      (spi.readStatus(StatusIdx.StickyErr) & 0x01) should be (0x01)
      spi.writeCfg(CfgAddr.ClearSticky, 0x01)
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)

      // Transmit all 8 bytes back-to-back over BCLK-locked I2S and verify LRCLK framing
      val i2sBits = ArrayBuffer[Int]()
      val i2sLr   = ArrayBuffer[Int]()
      var prevBclk = 0
      spi.onCycle = () => {
        val uo = dut.io.uo_out.peek().litValue.toInt
        val sd = (uo >> 2) & 1
        val bclk = (uo >> 3) & 1
        val lrclk = (uo >> 4) & 1
        if (prevBclk == 0 && bclk == 1) {
          i2sBits += sd
          i2sLr += lrclk
        }
        prevBclk = bclk
      }
      spi.writeCfg(CfgAddr.RunMerge, 0x01)
      spi.step(350)
      spi.onCycle = () => ()
      i2sBits.length should be (64)
      for (bi <- 0 until 8) {
        i2sLr.slice(bi * 8, (bi + 1) * 8) should be (Seq.fill(8)(bi & 1))
      }
      val i2sBytes = (0 until 8).map { bi =>
        (0 until 8).foldLeft(0)((acc, k) => (acc << 1) | i2sBits(bi * 8 + k))
      }
      i2sBytes should be (burst)
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)

      // 2. Pop 4 SPI Master loopback bytes in one streaming POP_RX burst
      spi.writeCfg(CfgAddr.RunMerge, 0x00)
      spi.writeCfg(CfgAddr.UoOutSel0, 0x00, 0x01, 0x02) // MOSI=uo[2], SCLK=uo[3], CS_N=uo[4]
      spi.writeCfg(b0 + CfgAddr.OffT0Lo, 3, 0)
      spi.writeCfg(b0 + CfgAddr.OffCntAuxCfg, 0x07)
      spi.writeCfg(b0 + CfgAddr.OffInMux, 0x00)
      spi.writeCfg(b0 + CfgAddr.OffCtrlEv, 0x80) // msb_first=1
      spi.loadProgram(0, Protocols.spiMasterRules(mode3 = false))
      val loopBytes = Seq(0xc1, 0xc2, 0xc3, 0xc4)
      spi.onCycle = () => {
        val mosi = (dut.io.uo_out.peek().litValue.toInt >> 2) & 1
        spi.setUioIn(mosi)
      }
      spi.pushTx(0, loopBytes)
      spi.writeCfg(CfgAddr.RunMerge, 0x01)
      spi.step(400)
      spi.onCycle = () => ()

      (spi.readStatus(StatusIdx.FifoFlags) & 0x10) should be (0x10)
      spi.popRxBurst(0, 4) should be (loopBytes)
      (spi.readStatus(StatusIdx.FifoFlags) & 0x10) should be (0)
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)
    }
  }

  it should "emulate full 4-bank USB-LS DATA0 + hardware reflected CRC-16/USB TX into DPLL RX" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      // E0+E1 (2x24): USB-LS DATA0 + Hardware Reflected CRC-16/USB TX -> uo_out[2]=D-, uo_out[3]=D+
      spi.writeCfg(CfgAddr.UoOutSel0, 0x00, 0x01)
      spi.writeCfg(CfgAddr.CrcPolyLo, 0x01, 0xa0)
      spi.writeCfg(CfgAddr.CrcCtrl, 0x07) // initOnes=1, xorout=1, reflect=1
      val b0 = CfgAddr.EngBase
      spi.writeCfg(b0 + CfgAddr.OffT0Lo, 31, 0)
      spi.writeCfg(b0 + CfgAddr.OffT1Lo, 32, 0) // every bit is T0 + 2 = T1 + 1 = 33 cycles
      spi.writeCfg(b0 + CfgAddr.OffCntAuxCfg, 0x57)
      spi.writeCfg(b0 + CfgAddr.OffConstCfg, 0xc3) // USB DATA0 PID
      spi.writeCfg(b0 + CfgAddr.OffCtrlEv, 0x00)   // lsbFirst
      spi.writeCfg(b0 + CfgAddr.OffMatchMode, 0x08) // phaseKeyMode=1
      spi.loadProgram(0, Protocols.usbLsDataCrc16Tx2x24Rules())

      // E2+E3 (2x24): USB-LS Differential DPLL RX reading uio_in[0]=D-, uio_in[1]=D+
      val b2 = CfgAddr.EngBase + 2 * CfgAddr.EngStride
      spi.writeCfg(b2 + CfgAddr.OffT0Lo, 32, 0)
      spi.writeCfg(b2 + CfgAddr.OffT1Lo, 15, 0)
      spi.writeCfg(b2 + CfgAddr.OffCntAuxCfg, 0x57)
      spi.writeCfg(b2 + CfgAddr.OffConstCfg, 0x80) // USB SYNC
      spi.writeCfg(b2 + CfgAddr.OffInMux, 0x10)
      spi.writeCfg(b2 + CfgAddr.OffCtrlEv, 0x00)
      spi.writeCfg(b2 + CfgAddr.OffMatchMode, 0x05) // srEqMode=1, nrziRxMode=1
      spi.loadProgram(2, Protocols.usbLsDpllRx2x24Rules())

      val diffLog = ArrayBuffer[(Int, Int)]()
      spi.onCycle = () => {
        val pair = (dut.io.uo_out.peek().litValue.toInt >> 2) & 0x03
        spi.setUioIn(pair)
        diffLog += ((pair & 1, (pair >> 1) & 1))
      }
      spi.writeCfg(CfgAddr.RunMerge, 0x35) // E0+E1 TX, E2+E3 RX
      spi.step(20)
      // Non-palindromic 2-byte payload [0x37, 0xFF] exercises udtx_data_next_byte + cross-boundary stuffing;
      // CRC-16/USB([0x37, 0xFF]) = 0x3FA8 -> Lo=0xA8, Hi=0x3F
      spi.pushTx(0, Seq(0x37, 0xff))
      spi.step(700)
      (spi.readStatus(StatusIdx.FifoFlags) & 0x40) should be (0x40)
      spi.popRx(2) should be (0xc3) // Drain PID mid-flight so depth-4 E2 RX FIFO fits remaining 4 bytes
      spi.step(1000)
      spi.onCycle = () => ()

      val activeStart = diffLog.indexOf((1, 0))
      activeStart should be >= 0
      diffLog.drop(activeStart).contains((1, 1)) should be (false)
      val se0Start = diffLog.indexOf((0, 0), activeStart)
      se0Start should be > activeStart
      val se0End = diffLog.indexWhere(_ != (0, 0), se0Start)
      se0End should be > se0Start
      (se0End - se0Start) should be (66)
      diffLog(se0End) should be ((1, 0))

      // Wait for E2 RX valid & decode remaining [0x37, 0xFF, 0xA8, 0x3F]
      (spi.readStatus(StatusIdx.FifoFlags) & 0x40) should be (0x40)
      spi.popRxBurst(2, 4) should be (Seq(0x37, 0xff, 0xa8, 0x3f))
      (spi.readStatus(StatusIdx.FifoFlags) & 0x40) should be (0)
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)
    }
  }

  it should "support v1.4 version ID, merge write-lock, W1C IrqSticky, FlushFifo, UioIn, OffEvPinSel 4-input matching, and 16-bit EvCnt" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)

      // 1. Read-only silicon version ID + live 2-FF UioIn pin readback
      spi.readStatus(StatusIdx.Version) should be (VersionMagic)
      spi.setUioIn(0xa5)
      dut.clock.step(3)
      spi.readStatus(StatusIdx.UioIn) should be (0xa5)

      // 2. Unbypassable RUN_MERGE write-lock
      spi.loadProgram(0, Seq(Rule(Key(state = Some(0)), Act(0))))
      spi.writeCfg(CfgAddr.RunMerge, 0x11) // merge01=1, runEn[0]=1
      dut.clock.step(2)
      spi.readStatus(StatusIdx.RunWdog) should be (0x01)

      // Illegal live un-merge (0x11 -> 0x01) must be rejected & set writeLockedErr
      spi.writeCfg(CfgAddr.RunMerge, 0x01)
      (spi.readStatus(StatusIdx.StickyErr) & 0x80) should be (0x80)
      spi.readStatus(StatusIdx.RunWdog) should be (0x01)
      spi.writeCfg(CfgAddr.ClearSticky, 0x01)

      // Legal halt + un-merge in one write (0x11 -> 0x00), then illegal live merge (0x01 -> 0x11)
      spi.writeCfg(CfgAddr.RunMerge, 0x00)
      (spi.readStatus(StatusIdx.StickyErr) & 0x80) should be (0x00)
      spi.writeCfg(CfgAddr.RunMerge, 0x01)
      spi.writeCfg(CfgAddr.RunMerge, 0x11) // rejected
      (spi.readStatus(StatusIdx.StickyErr) & 0x80) should be (0x80)
      spi.writeCfg(CfgAddr.ClearSticky, 0x01)

      // Legal Bank 2+3 hot-swap while E0 runs alone (0x01 -> 0x25)
      spi.writeCfg(CfgAddr.RunMerge, 0x25)
      (spi.readStatus(StatusIdx.StickyErr) & 0x80) should be (0x00)
      spi.writeCfg(CfgAddr.RunMerge, 0x00)

      // Illegal stealing of running E1's bank (0x02 -> 0x11) and live 1x48 partial un-merge (0x71 -> 0x51)
      spi.writeCfg(CfgAddr.RunMerge, 0x02)
      spi.writeCfg(CfgAddr.RunMerge, 0x11)
      (spi.readStatus(StatusIdx.StickyErr) & 0x80) should be (0x80)
      spi.writeCfg(CfgAddr.ClearSticky, 0x01)
      spi.writeCfg(CfgAddr.RunMerge, 0x00)
      spi.writeCfg(CfgAddr.RunMerge, 0x71)
      spi.writeCfg(CfgAddr.RunMerge, 0x51)
      (spi.readStatus(StatusIdx.StickyErr) & 0x80) should be (0x80)
      spi.writeCfg(CfgAddr.ClearSticky, 0x01)
      spi.writeCfg(CfgAddr.RunMerge, 0x00)

      // 3. Explicit FlushFifo (TX + RX) + W1C IrqSticky + 16-bit EvCnt + OffEvPinSel (4-input engine)
      val b0 = CfgAddr.EngBase
      spi.writeCfg(b0 + CfgAddr.OffConstCfg, 0x5c)
      spi.writeCfg(b0 + CfgAddr.OffInMux, 0x10)     // inA=uio[0], inB=uio[1]
      spi.writeCfg(b0 + CfgAddr.OffEvPinSel, 0x32)  // evIn0=uio[2], evIn1=uio[3]
      spi.writeCfg(b0 + CfgAddr.OffCtrlEv, 0x00)
      spi.loadProgram(0, Seq(
        Rule(Key(state = Some(0), inA = Some(1), inB = Some(0), evIn = Some(2)),
             Act(1, sr = SrOp.LoadConst, fifo = FifoOp.PushRx, evOut = EvOutOp.FireEv0), name = "match4"),
        Rule(Key(state = Some(1), txValid = Some(1)),
             Act(1, fifo = FifoOp.PopTx, evOut = EvOutOp.FireEv0), name = "pop_ev"),
        Rule(Key(state = Some(1), txValid = Some(0)),
             Act(2, evOut = EvOutOp.FireHostIrq), name = "done_irq"),
        Rule(Key(state = Some(2)), Act(2), name = "hold")
      ))

      // Flush E0 8-deep TX FIFO cleanly
      spi.pushTx(0, Seq(1, 2, 3, 4, 5, 6, 7, 8))
      (spi.readStatus(StatusIdx.FifoFlags) & 0x01) should be (0x00) // full
      spi.writeCfg(CfgAddr.FlushFifo, 0x01)                         // flush TX[0]
      (spi.readStatus(StatusIdx.FifoFlags) & 0x01) should be (0x01) // ready again
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0x00)

      // Enable hardware EvCnt on evBus[0] (clear + enable) and push 2 TX bytes
      spi.writeCfg(CfgAddr.EvCntCtrl, 0x88)
      spi.writeCfg(CfgAddr.EvCntCtrl, 0x08)
      spi.pushTx(0, Seq(0xaa, 0xbb))
      spi.setUioIn(0x00)
      spi.writeCfg(CfgAddr.RunMerge, 0x01)
      dut.clock.step(3)
      spi.readStatus(StatusIdx.Eng0State) should be (0) // non-matching pins stay IDLE

      // Drive uio[3:0] = 4'b1001 -> inA=1, inB=0, evIn=2'b10 -> matches rule 0, drains 2 TX bytes, fires 3 Ev0s + HostIrq
      spi.setUioIn(0x09)
      dut.clock.step(12)
      spi.readStatus(StatusIdx.Eng0State) should be (2)
      spi.readStatus(StatusIdx.EvCntLo) should be (3)
      spi.readStatus(StatusIdx.EvCntHi) should be (0)

      // Sticky IRQ held on uo_out[1]; ClearSticky must NOT clear it; wrong W1C bit must NOT clear it
      spi.readStatus(StatusIdx.IrqSticky) should be (0x01)
      (dut.io.uo_out.peek().litValue.toInt & 0x02) should be (0x02)
      spi.writeCfg(CfgAddr.ClearSticky, 0x01)
      spi.readStatus(StatusIdx.IrqSticky) should be (0x01)
      spi.writeCfg(CfgAddr.ClearIrq, 0x02)
      spi.readStatus(StatusIdx.IrqSticky) should be (0x01)
      spi.writeCfg(CfgAddr.ClearIrq, 0x01)
      spi.readStatus(StatusIdx.IrqSticky) should be (0x00)

      // E0 pushed 0x5C into RX FIFO -> test FlushFifo RX[0] removes it cleanly -> host_irq drops to 0
      (spi.readStatus(StatusIdx.FifoFlags) & 0x10) should be (0x10)
      (dut.io.uo_out.peek().litValue.toInt & 0x02) should be (0x02) // rxValid IRQ still active
      spi.writeCfg(CfgAddr.FlushFifo, 0x10)                         // flush RX[0]
      (spi.readStatus(StatusIdx.FifoFlags) & 0x10) should be (0x00)
      (dut.io.uo_out.peek().litValue.toInt & 0x02) should be (0x00) // all IRQ sources cleared
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0x00)

      // Clear EvCnt via EvCntCtrl[7]
      spi.writeCfg(CfgAddr.EvCntCtrl, 0x88)
      spi.readStatus(StatusIdx.EvCntLo) should be (0)
      spi.readStatus(StatusIdx.EvCntHi) should be (0)
    }
  }

  it should "emulate CS_N-gated SPI Slave Mode 0 with Hi-Z MISO and mid-byte abort via OffEvPinSel" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)
      val b0  = CfgAddr.EngBase

      // uio[0]=MISO (E0.outA, OdMask=0 => push-pull HiZ when OutOp.HiZ), uio_in[1]=MOSI (pin 1),
      // ui_in[3]=SCLK (pin 8 -> protoUiIn[0]), ui_in[4]=CS_N (pin 9 -> protoUiIn[1])
      spi.writeCfg(CfgAddr.OdMask, 0x00)
      spi.writeCfg(CfgAddr.UioOutSel0, 0x00)
      spi.writeCfg(b0 + CfgAddr.OffInMux, 0x81)     // inA=pin1(MOSI), inB=pin8(SCLK)
      spi.writeCfg(b0 + CfgAddr.OffEvPinSel, 0xd9)  // ev0=pin9(CS_N), ev1=13(evBus)
      spi.writeCfg(b0 + CfgAddr.OffCntAuxCfg, 0x07) // 8 bits
      spi.writeCfg(b0 + CfgAddr.OffConstCfg, 0x55)  // fallback MISO byte
      spi.writeCfg(b0 + CfgAddr.OffCtrlEv, 0x80)    // MSB-first
      spi.loadProgram(0, Protocols.spiSlaveCsMode0Rules())

      // Start with CS_N=1 (deselected); spurious SCLK pulses must leave MISO Hi-Z and RX empty
      spi.setProtoUiIn(0x02) // CS_N=1, SCLK=0
      spi.setUioIn(0x02)
      spi.writeCfg(CfgAddr.RunMerge, 0x01)
      spi.step(6)
      (dut.io.uio_oe.peek().litValue.toInt & 0x01) should be (0)

      for (_ <- 0 until 4) {
        spi.setProtoUiIn(0x03) // CS_N=1, SCLK=1
        spi.step(5)
        (dut.io.uio_oe.peek().litValue.toInt & 0x01) should be (0)
        spi.setProtoUiIn(0x02) // CS_N=1, SCLK=0
        spi.step(5)
        (dut.io.uio_oe.peek().litValue.toInt & 0x01) should be (0)
      }
      (spi.readStatus(StatusIdx.FifoFlags) & 0x10) should be (0)

      // Arm 2-byte TX payload, drop CS_N=0, clock 2 bytes [0xa7, 0x5b] while receiving [0x3c, 0x95]
      spi.pushTx(0, Seq(0x3c, 0x95))
      val mosiBytes = Seq(0xa7, 0x5b)
      val misoGot   = ArrayBuffer[Int]()
      spi.setUioIn(((mosiBytes.head >> 7) & 1) << 1)
      spi.setProtoUiIn(0x00) // CS_N=0, SCLK=0
      spi.step(6)
      (dut.io.uio_oe.peek().litValue.toInt & 0x01) should be (1)

      for (bi <- mosiBytes.indices) {
        val mByte = mosiBytes(bi)
        var rxMiso = 0
        for (bit <- 7 to 0 by -1) {
          spi.setUioIn(((mByte >> bit) & 1) << 1)
          spi.step(4)
          val mBit = dut.io.uio_out.peek().litValue.toInt & 1
          rxMiso = (rxMiso << 1) | mBit
          spi.setProtoUiIn(0x01) // SCLK=1
          spi.step(6)
          spi.setProtoUiIn(0x00) // SCLK=0
          spi.step(6)
        }
        misoGot += rxMiso
      }
      spi.setProtoUiIn(0x02) // CS_N=1 (deselect)
      spi.step(6)

      (dut.io.uio_oe.peek().litValue.toInt & 0x01) should be (0)
      misoGot should be (Seq(0x3c, 0x95))
      spi.popRxBurst(0, 2) should be (Seq(0xa7, 0x5b))
      (spi.readStatus(StatusIdx.IrqSticky) & 0x01) should be (0x01)
      spi.writeCfg(CfgAddr.ClearIrq, 0x01)

      // Mid-byte CS_N abort after 3 clocks must return MISO to Hi-Z and discard partial bits
      spi.setProtoUiIn(0x00) // CS_N=0
      spi.step(6)
      (dut.io.uio_oe.peek().litValue.toInt & 0x01) should be (1)
      for (_ <- 0 until 3) {
        spi.setProtoUiIn(0x01)
        spi.step(5)
        spi.setProtoUiIn(0x00)
        spi.step(5)
      }
      spi.setProtoUiIn(0x02) // CS_N=1 abort
      spi.step(6)
      (dut.io.uio_oe.peek().litValue.toInt & 0x01) should be (0)
      (spi.readStatus(StatusIdx.FifoFlags) & 0x10) should be (0)
      (spi.readStatus(StatusIdx.IrqSticky) & 0x01) should be (0)

      // Separate 1-byte-per-CS frames must preserve preloaded TX reply bytes (and fallback/reload cleanly)
      def xferOneByteCs(mosiByte: Int): Int = {
        var rxMiso = 0
        spi.setUioIn(((mosiByte >> 7) & 1) << 1)
        spi.setProtoUiIn(0x00) // CS_N=0
        spi.step(6)
        (dut.io.uio_oe.peek().litValue.toInt & 0x01) should be (1)
        for (bit <- 7 to 0 by -1) {
          spi.setUioIn(((mosiByte >> bit) & 1) << 1)
          spi.step(4)
          rxMiso = (rxMiso << 1) | (dut.io.uio_out.peek().litValue.toInt & 1)
          spi.setProtoUiIn(0x01) // SCLK=1
          spi.step(6)
          spi.setProtoUiIn(0x00) // SCLK=0
          spi.step(6)
        }
        spi.setProtoUiIn(0x02) // CS_N=1 between frames
        spi.step(8)
        (dut.io.uio_oe.peek().litValue.toInt & 0x01) should be (0)
        rxMiso
      }
      spi.pushTx(0, Seq(0xa1, 0xb2))
      xferOneByteCs(0x11) should be (0xa1)
      xferOneByteCs(0x22) should be (0xb2)
      spi.popRxBurst(0, 2) should be (Seq(0x11, 0x22))
      xferOneByteCs(0x33) should be (0x55) // constCfg fallback when TX FIFO empty
      spi.popRx(0) should be (0x33)
      spi.pushTx(0, Seq(0xc3))
      xferOneByteCs(0x44) should be (0xc3)
      spi.popRx(0) should be (0x44)
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)
    }
  }

  it should "emulate Left-Justified I2S Stereo RX capturing BCLK/LRCLK/SD from I2S TX via OffEvPinSel" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)
      val b0  = CfgAddr.EngBase
      val b1  = CfgAddr.EngBase + CfgAddr.EngStride

      // E1 generates I2S TX on uo_out[2]=SD, uo_out[3]=BCLK, uo_out[4]=LRCLK
      // Looped back in simulation onto uio_in[2:0] -> E0 reads inA=pin0(SD), inB=pin1(BCLK), ev0=pin2(LRCLK)
      spi.writeCfg(CfgAddr.UoOutSel0, 0x03, 0x04, 0x05)
      spi.writeCfg(b1 + CfgAddr.OffT0Lo, 5, 0)
      spi.writeCfg(b1 + CfgAddr.OffCntAuxCfg, 0x07)
      spi.writeCfg(b1 + CfgAddr.OffCtrlEv, 0x80) // MSB-first
      spi.loadProgram(1, Protocols.i2sStereoTxRules())

      spi.writeCfg(b0 + CfgAddr.OffInMux, 0x10)     // inA=pin0(SD), inB=pin1(BCLK)
      spi.writeCfg(b0 + CfgAddr.OffEvPinSel, 0xd2)  // ev0=pin2(LRCLK), ev1=evBus
      spi.writeCfg(b0 + CfgAddr.OffCntAuxCfg, 0x06) // nCfg=6 (7 remaining shifts after entry bit)
      spi.writeCfg(b0 + CfgAddr.OffCtrlEv, 0x80)    // MSB-first
      spi.loadProgram(0, Protocols.i2sStereoRxRules())

      val audioSamples = Seq(0xa5, 0x3c, 0xf0, 0x0f) // L0, R0, L1, R1
      spi.pushTx(1, audioSamples)
      spi.onCycle = () => {
        val uo = dut.io.uo_out.peek().litValue.toInt
        spi.setUioIn((uo >> 2) & 0x07)
      }

      spi.writeCfg(CfgAddr.RunMerge, 0x03) // start E0 RX + E1 TX simultaneously
      spi.step(550)
      spi.onCycle = () => ()

      spi.popRxBurst(0, 4) should be (audioSamples)
      (spi.readStatus(StatusIdx.IrqSticky) & 0x01) should be (0x01)
      (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)
    }
  }

  it should "emulate 1x48 ARM SWD Master (ADIv5 rising-edge timing, ACK/WAIT/FAULT, RnW latch, aux count, line reset)" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)
      val b0  = CfgAddr.EngBase

      // 1x48 mode (setup halted 0x70), outA/inA=uio[0]=SWDIO, outB=uio[1]=SWCLK
      spi.writeCfg(CfgAddr.RunMerge, 0x70)
      spi.writeCfg(CfgAddr.OdMask, 0x00)
      spi.writeCfg(CfgAddr.UioOutSel0, 0x00, 0x01)
      spi.writeCfg(b0 + CfgAddr.OffInMux, 0x00)
      spi.writeCfg(b0 + CfgAddr.OffCtrlEv, 0x00)     // LSB-first
      spi.writeCfg(b0 + CfgAddr.OffMatchMode, 0x08)  // phaseKeyMode=1 (latches RnW & line-reset phase in outC)
      spi.writeCfg(b0 + CfgAddr.OffT0Lo, 4, 0)       // 5 cycles/half-bit (SWCLK = 10 cycles/bit)
      spi.writeCfg(b0 + CfgAddr.OffCntAuxCfg, 0x37)  // auxCfg=3 (4 bytes/4-bit slices), nCfg=7
      spi.writeCfg(CfgAddr.CrcPolyLo, 0x01, 0x00)    // poly=0x0001
      spi.writeCfg(CfgAddr.CrcCtrl, 0x04)            // crcReflect=1, initOnes=0 -> crc(0) = running even parity
      spi.loadProgram(0, Protocols.swdMaster1x48Rules(), rulesPerBank = 12)

      // ADIv5-compliant rising-edge SWD target supporting multi-op queues, WAIT/FAULT ACKs, and line reset
      case class SwdResp(kind: String, ack: Int = 1, rdata: Long = 0L, flipPar: Boolean = false)
      case class SwdObs(
        ops: Seq[(String, Int, Long, Int)],
        lrstHighClks: Int,
        lrstLowClks: Int,
        hostDroveAfterBadAck: Boolean,
        busContention: Boolean
      )

      def runSwdOps(txBytes: Seq[Int], resps: Seq[SwdResp], runCycles: Int): SwdObs = {
        var phase     = "WAIT_START"
        var opIdx     = 0
        var bitIdx    = 0
        var hdr       = 0
        var wrWord    = 0L
        var wrPar     = -1
        var prevSwclk = 0
        var onesRun   = 0
        var lowsRun   = 0
        var lrstHigh  = 0
        var lrstLow   = 0
        var badDrive  = false
        var cont      = false
        val obsOps    = ArrayBuffer[(String, Int, Long, Int)]()

        spi.setUioIn(0x01)
        spi.onCycle = () => {
          val uo     = dut.io.uio_out.peek().litValue.toInt
          val ue     = dut.io.uio_oe.peek().litValue.toInt
          val swclk  = (uo >> 1) & 1
          val swdioO = uo & 1
          val swdioE = ue & 1
          val rise   = (prevSwclk == 0 && swclk == 1)
          prevSwclk  = swclk

          if (rise) {
            phase match {
              case "WAIT_START" =>
                if (swdioE == 1 && swdioO == 1) {
                  if (onesRun >= 50 || (opIdx < resps.length && resps(opIdx).kind == "LRST")) {
                    onesRun += 1
                  } else {
                    phase = "HDR"
                    hdr = 1
                    bitIdx = 1
                  }
                } else if (swdioE == 1 && swdioO == 0) {
                  if (onesRun >= 50) {
                    lowsRun += 1
                    if (lowsRun == 8) {
                      lrstHigh = onesRun
                      lrstLow  = lowsRun
                      obsOps += (("LRST", 0, 0L, 0))
                      opIdx += 1
                      onesRun = 0
                      lowsRun = 0
                    }
                  } else {
                    onesRun = 0
                  }
                } else {
                  onesRun = 0
                }
              case "HDR" =>
                swdioE should be (1)
                hdr |= (swdioO << bitIdx)
                bitIdx += 1
                if (bitIdx == 8) { phase = "TRN1"; bitIdx = 0 }
              case "TRN1" =>
                swdioE should be (0) // turnaround Hi-Z
                val ack = resps(opIdx).ack
                spi.setUioIn(ack & 1) // ADIv5: target drives ACK[0] on SWCLK rise
                phase = "ACK"
                bitIdx = 0
              case "ACK" =>
                swdioE should be (0)
                val resp = resps(opIdx)
                bitIdx += 1
                if (bitIdx < 3) {
                  spi.setUioIn((resp.ack >> bitIdx) & 1)
                } else {
                  val isRead = ((hdr >> 2) & 1) != 0
                  if (resp.ack != 1) {
                    spi.setUioIn(1)
                    obsOps += (("BAD_ACK", hdr, resp.ack.toLong, 0))
                    opIdx += 1
                    phase = "BAD_END"
                  } else if (isRead) {
                    spi.setUioIn((resp.rdata & 1L).toInt)
                    phase = "RD"
                    bitIdx = 0
                  } else {
                    spi.setUioIn(1)
                    phase = "TRN2"
                    bitIdx = 0
                    wrWord = 0L
                  }
                }
              case "BAD_END" =>
                if (swdioE == 1) badDrive = true
                phase = "WAIT_START"
              case "RD" =>
                if (swdioE == 1) cont = true
                val resp = resps(opIdx)
                bitIdx += 1
                if (bitIdx < 32) {
                  spi.setUioIn(((resp.rdata >> bitIdx) & 1L).toInt)
                } else {
                  val par = (java.lang.Long.bitCount(resp.rdata & 0xffffffffL) & 1) ^ (if (resp.flipPar) 1 else 0)
                  spi.setUioIn(par)
                  phase = "RDPAR"
                }
              case "RDPAR" =>
                if (swdioE == 1) cont = true
                spi.setUioIn(1)
                obsOps += (("RD", hdr, 0L, 0))
                opIdx += 1
                phase = "END"
              case "TRN2" =>
                swdioE should be (0)
                phase = "WR"
                bitIdx = 0
              case "WR" =>
                swdioE should be (1)
                wrWord |= (swdioO.toLong << bitIdx)
                bitIdx += 1
                if (bitIdx == 32) phase = "WRPAR"
              case "WRPAR" =>
                swdioE should be (1)
                wrPar = swdioO
                obsOps += (("WR", hdr, wrWord, wrPar))
                opIdx += 1
                phase = "WR_END"
              case "WR_END" =>
                // no turnaround after a write: the master keeps driving, and the extra clock
                // must read as an idle 0, not a released line the pull-up turns into a start bit
                swdioE should be (1)
                swdioO should be (0)
                phase = "WAIT_START"
              case "END" =>
                swdioE should be (0)
                phase = "WAIT_START"
            }
          }
        }

        spi.pushTx(0, txBytes)
        spi.writeCfg(CfgAddr.RunMerge, 0x71)
        spi.step(runCycles)
        spi.onCycle = () => ()
        spi.writeCfg(CfgAddr.RunMerge, 0x70)
        SwdObs(obsOps.toSeq, lrstHigh, lrstLow, badDrive, cont)
      }

      // 1. Valid 32-bit Read (DPIDR = 0x2ba01477) vs spec rising-edge target
      val dpidr = 0x2ba01477L
      val o1 = runSwdOps(Seq(0xa5), Seq(SwdResp("RD", 1, dpidr)), 600)
      o1.ops should be (Seq(("RD", 0xa5, 0L, 0)))
      o1.busContention should be (false)
      spi.popRxBurst(0, 4) should be (Seq(0x77, 0x14, 0xa0, 0x2b))
      (spi.readStatus(StatusIdx.IrqSticky) & 0x01) should be (0x00)

      // 2. Corrupted Read parity bit -> IrqSticky[0] latches fault
      val o2 = runSwdOps(Seq(0xa5), Seq(SwdResp("RD", 1, dpidr, flipPar = true)), 600)
      o2.ops should be (Seq(("RD", 0xa5, 0L, 0)))
      spi.popRxBurst(0, 4) should be (Seq(0x77, 0x14, 0xa0, 0x2b))
      (spi.readStatus(StatusIdx.IrqSticky) & 0x01) should be (0x01)
      spi.writeCfg(CfgAddr.ClearIrq, 0x01)

      // 3. Valid 32-bit Write with odd-parity data (0x5a3cc3a4 -> 15 ones -> HW parity=1)
      val wrData  = 0x5a3cc3a4L
      val wrBytes = Seq(0x81, 0xa4, 0xc3, 0x3c, 0x5a)
      val o3 = runSwdOps(wrBytes, Seq(SwdResp("WR", 1)), 600)
      o3.ops should be (Seq(("WR", 0x81, wrData, java.lang.Long.bitCount(wrData) & 1)))
      (spi.readStatus(StatusIdx.FifoFlags) & 0x10) should be (0x00) // an OK write pushes nothing to RX
      (spi.readStatus(StatusIdx.IrqSticky) & 0x01) should be (0x00)

      // 4. Write with ACK=WAIT (0b010): must NOT drive WDATA, drains its 4 data bytes, pushes the ACK byte and
      //    raises the IRQ. The host pops the ACK, clears the IRQ and retries with a Read, as real software would.
      val o4 = runSwdOps(wrBytes, Seq(SwdResp("WR", 2)), 600)
      o4.hostDroveAfterBadAck should be (false)
      o4.busContention should be (false)
      o4.ops should be (Seq(("BAD_ACK", 0x81, 2L, 0)))
      (spi.readStatus(StatusIdx.IrqSticky) & 0x01) should be (0x01)
      ((spi.popRx(0) >> 5) & 0x07) should be (0x02)
      spi.writeCfg(CfgAddr.ClearIrq, 0x01)
      val o4r = runSwdOps(Seq(0xa5), Seq(SwdResp("RD", 1, 0x12345678L)), 600)
      o4r.busContention should be (false)
      o4r.ops should be (Seq(("RD", 0xa5, 0L, 0)))
      spi.popRxBurst(0, 4) should be (Seq(0x78, 0x56, 0x34, 0x12))
      spi.readStatus(StatusIdx.StickyErr) should be (0)

      // 5. Two back-to-back queued Reads: no bus contention. Eight RDATA bytes don't fit E0's 4-deep RX FIFO,
      //    so the second word overflows and StickyErr[0] flags it. The host must pop each word before the next read ends.
      spi.writeCfg(CfgAddr.FlushFifo, 0xff)
      val o5 = runSwdOps(Seq(0xa5, 0xa5), Seq(SwdResp("RD", 1, dpidr), SwdResp("RD", 1, 0xdeadbeefL)), 1250)
      o5.busContention should be (false)
      o5.ops should be (Seq(("RD", 0xa5, 0L, 0), ("RD", 0xa5, 0L, 0)))
      (spi.readStatus(StatusIdx.IrqSticky) & 0x01) should be (0x00)
      (spi.readStatus(StatusIdx.StickyErr) & 0x01) should be (0x01)
      spi.popRxBurst(0, 4) should be (Seq(0x77, 0x14, 0xa0, 0x2b))
      spi.writeCfg(CfgAddr.ClearSticky, 0x00)

      // 6. Write then Read with no popping in between: the OK write leaves RX empty, so all 4 RDATA bytes fit
      spi.writeCfg(CfgAddr.FlushFifo, 0xff)
      spi.writeCfg(CfgAddr.ClearIrq, 0x0f)
      runSwdOps(wrBytes, Seq(SwdResp("WR", 1)), 600)
      val o6 = runSwdOps(Seq(0xa5), Seq(SwdResp("RD", 1, dpidr)), 600)
      o6.ops should be (Seq(("RD", 0xa5, 0L, 0)))
      o6.busContention should be (false)
      spi.popRxBurst(0, 4) should be (Seq(0x77, 0x14, 0xa0, 0x2b))
      (spi.readStatus(StatusIdx.IrqSticky) & 0x01) should be (0x00)
      spi.readStatus(StatusIdx.StickyErr) should be (0)

      // 7. ADIv5 Line Reset (0x00) immediately followed by DPIDR Read (0xA5)
      spi.writeCfg(CfgAddr.FlushFifo, 0xff)
      spi.writeCfg(CfgAddr.ClearIrq, 0x0f)
      val o7 = runSwdOps(Seq(0x00, 0xa5), Seq(SwdResp("LRST"), SwdResp("RD", 1, dpidr)), 2000)
      o7.ops should be (Seq(("LRST", 0, 0L, 0), ("RD", 0xa5, 0L, 0)))
      (o7.lrstHighClks >= 50) should be (true)
      (o7.lrstLowClks >= 2) should be (true)
      spi.popRxBurst(0, 4) should be (Seq(0x77, 0x14, 0xa0, 0x2b))
      (spi.readStatus(StatusIdx.IrqSticky) & 0x01) should be (0x00)
      spi.readStatus(StatusIdx.StickyErr) should be (0)
    }
  }

  it should "pass randomized wire-level protocol fuzzing across UART RX, CS-gated SPI Slave, and 1x48 CAN 2.0A" in {
    simulate(new MatchWireTop()) { dut =>
      resetDut(dut)
      val spi = new HostSpiDriver(dut)
      val rng = new scala.util.Random(0x2026cafeL)
      val b0  = CfgAddr.EngBase

      // A. Randomized UART RX with mixed valid bytes and bad stop-bit framing errors (8 rounds)
      spi.writeCfg(b0 + CfgAddr.OffInMux, 0x00)
      spi.writeCfg(b0 + CfgAddr.OffT0Lo, 9, 0)
      spi.writeCfg(b0 + CfgAddr.OffT1Lo, 4, 0)
      spi.writeCfg(b0 + CfgAddr.OffCntAuxCfg, 0x07)
      spi.writeCfg(b0 + CfgAddr.OffCtrlEv, 0x00)
      spi.loadProgram(0, Protocols.uartRxRules())
      spi.setUioIn(0x01)
      spi.writeCfg(CfgAddr.RunMerge, 0x01)
      spi.step(5)

      for (round <- 0 until 8) {
        val b      = rng.nextInt(256)
        val badStop = (round % 3 == 1)
        spi.setUioIn(0x00); spi.step(10)
        for (bit <- 0 until 8) {
          spi.setUioIn((b >> bit) & 1); spi.step(10)
        }
        if (badStop) {
          spi.setUioIn(0x00); spi.step(12)
          spi.setUioIn(0x01); spi.step(10)
          (spi.readStatus(StatusIdx.FifoFlags) & 0x10) should be (0)
          (spi.readStatus(StatusIdx.IrqSticky) & 0x01) should be (0x01)
          spi.writeCfg(CfgAddr.ClearIrq, 0x01)
        } else {
          spi.setUioIn(0x01); spi.step(14)
          (spi.readStatus(StatusIdx.FifoFlags) & 0x10) should be (0x10)
          spi.popRx(0) should be (b)
        }
      }

      // B. Randomized 4-byte burst over CS_N-gated SPI Slave + spurious deselected clocks
      spi.writeCfg(CfgAddr.RunMerge, 0x00)
      spi.writeCfg(CfgAddr.FlushFifo, 0x11)
      spi.writeCfg(CfgAddr.ClearIrq, 0x0f)
      spi.writeCfg(CfgAddr.OdMask, 0x00)
      spi.writeCfg(CfgAddr.UioOutSel0, 0x00)
      spi.writeCfg(b0 + CfgAddr.OffInMux, 0x81)     // inA=pin1(MOSI), inB=pin8(SCLK)
      spi.writeCfg(b0 + CfgAddr.OffEvPinSel, 0xd9)  // ev0=pin9(CS_N)
      spi.writeCfg(b0 + CfgAddr.OffCntAuxCfg, 0x07)
      spi.writeCfg(b0 + CfgAddr.OffCtrlEv, 0x80)    // MSB-first
      spi.loadProgram(0, Protocols.spiSlaveCsMode0Rules())

      val slaveTxRand = Seq.fill(4)(rng.nextInt(256))
      val mosiRand    = Seq.fill(4)(rng.nextInt(256))
      spi.pushTx(0, slaveTxRand)
      spi.setProtoUiIn(0x02) // CS_N=1
      spi.writeCfg(CfgAddr.RunMerge, 0x01)
      spi.step(5)
      for (_ <- 0 until 3) { spi.setProtoUiIn(0x03); spi.step(4); spi.setProtoUiIn(0x02); spi.step(4) }

      val misoCaptured = ArrayBuffer[Int]()
      spi.setUioIn(((mosiRand.head >> 7) & 1) << 1)
      spi.setProtoUiIn(0x00)
      spi.step(5)
      for (byteVal <- mosiRand) {
        var rxM = 0
        for (bit <- 7 to 0 by -1) {
          spi.setUioIn(((byteVal >> bit) & 1) << 1)
          spi.step(4)
          rxM = (rxM << 1) | (dut.io.uio_out.peek().litValue.toInt & 1)
          spi.setProtoUiIn(0x01)
          spi.step(5)
          spi.setProtoUiIn(0x00)
          spi.step(5)
        }
        misoCaptured += rxM
      }
      spi.setProtoUiIn(0x02)
      spi.step(5)
      misoCaptured should be (slaveTxRand)
      spi.popRxBurst(0, 4) should be (mosiRand)

      // C. Randomized 3-byte frames on 1x48 CAN 2.0A TX verified with bit-unstuffer
      spi.writeCfg(CfgAddr.RunMerge, 0x70)
      spi.writeCfg(CfgAddr.FlushFifo, 0xff)
      spi.writeCfg(CfgAddr.ClearIrq, 0x0f)
      spi.writeCfg(CfgAddr.OdMask, 0x01)
      spi.writeCfg(CfgAddr.UioOutSel0, 0x00)
      spi.writeCfg(b0 + CfgAddr.OffInMux, 0x00)
      spi.writeCfg(b0 + CfgAddr.OffCtrlEv, 0x80)     // MSB-first
      spi.writeCfg(b0 + CfgAddr.OffT0Lo, 7, 0)       // 8 cycles Seg1
      spi.writeCfg(b0 + CfgAddr.OffT1Lo, 3, 0)       // 4 cycles Seg2 (12 cycles/bit)
      spi.writeCfg(b0 + CfgAddr.OffCntAuxCfg, 0x37)  // auxCfg=3, nCfg=7
      spi.writeCfg(b0 + CfgAddr.OffConstCfg, 0x00)
      spi.writeCfg(b0 + CfgAddr.OffMatchMode, 0x04)  // nrziRxMode=1 (AuxOp.LoadAuxCfg captures lastSampledBit)
      spi.loadProgram(0, Protocols.can20aTxArb1x48Rules(), rulesPerBank = 12)

      for (_ <- 0 until 2) {
        val frameBytes = Seq.fill(3)(rng.nextInt(256))
        val busLog = ArrayBuffer[Int]()
        spi.setUioIn(0x01)
        spi.step(6)
        spi.pushTx(0, frameBytes)
        spi.onCycle = () => {
          val oe  = dut.io.uio_oe.peek().litValue.toInt & 1
          val out = dut.io.uio_out.peek().litValue.toInt & 1
          val bus = if (oe != 0 && out == 0) 0 else 1
          spi.setUioIn(bus)
          busLog += bus
        }
        spi.writeCfg(CfgAddr.RunMerge, 0x71)
        spi.step(750)
        spi.onCycle = () => ()
        spi.writeCfg(CfgAddr.RunMerge, 0x70)

        val sof = busLog.indexOf(0)
        sof should be >= 144 // >= 12 recessive bit-times (12 * 12 = 144 cycles) before SOF
        val bitSeq = ArrayBuffer[Int]()
        var pos = sof
        while (pos < busLog.length) {
          if (pos + 6 < busLog.length) bitSeq += busLog(pos + 6)
          pos += 12
        }
        val unstuffed = ArrayBuffer[Int]()
        var sameCnt = 1
        var prevB   = 0 // SOF was 0
        var idx     = 1
        while (unstuffed.length < 24 && idx < bitSeq.length) {
          val curB = bitSeq(idx)
          if (sameCnt == 5) {
            curB should be (1 - prevB) // stuff bit must be complementary
            sameCnt = 1
            prevB = curB
          } else {
            unstuffed += curB
            if (curB == prevB) sameCnt += 1 else { sameCnt = 1; prevB = curB }
          }
          idx += 1
        }
        val decoded = (0 until 3).map { bi =>
          (0 until 8).foldLeft(0)((acc, k) => (acc << 1) | unstuffed(bi * 8 + k))
        }
        decoded should be (frameBytes)
        (spi.readStatus(StatusIdx.StickyErr) & 0x8f) should be (0)
      }
    }
  }
}

