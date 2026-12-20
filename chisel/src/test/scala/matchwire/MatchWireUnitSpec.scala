package matchwire

import chisel3._
import chisel3.util.Cat
import chisel3.simulator.scalatest.ChiselSim
import org.scalatest.flatspec.AnyFlatSpec
import org.scalatest.matchers.should.Matchers
import scala.util.Random

/**
 * Knobs for long differential-fuzzing runs outside CI. Both default to the CI behaviour.
 *   MW_FUZZ_SCALE  multiplies the cycle counts (e.g. 10 runs 600,000 + 400,000 cycles)
 *   MW_FUZZ_SEED   XORed into the fixed seeds, so every value gives a different random stream
 */
object FuzzKnobs {
  val scale: Double = sys.env.get("MW_FUZZ_SCALE").map(_.toDouble).getOrElse(1.0)
  val seed: Long    = sys.env.get("MW_FUZZ_SEED").map(s => java.lang.Long.decode(s).longValue).getOrElse(0L)
  def cycles(base: Int): Int = math.max(1, math.round(base * scale).toInt)
}

class MatchWireUnitSpec extends AnyFlatSpec with ChiselSim with Matchers {
  import MatchWireDsl._
  import MatchWireSpec._

  behavior of "SyncFifo"

  it should "handle push, pop, simultaneous push+pop when full, and sticky flags (depth 4)" in {
    simulate(new SyncFifo(8, 4)) { dut =>
      dut.reset.poke(true.B); dut.clock.step(2); dut.reset.poke(false.B)
      dut.io.flush.poke(false.B)
      dut.io.valid.expect(false.B)
      dut.io.ready.expect(true.B)

      // Fill 4 items
      for (i <- 1 to 4) {
        dut.io.push.poke(true.B); dut.io.pushData.poke((i * 10).U); dut.io.pop.poke(false.B)
        dut.clock.step(1)
      }
      dut.io.push.poke(false.B)
      dut.io.valid.expect(true.B)
      dut.io.ready.expect(false.B)
      dut.io.count.expect(4.U)
      dut.io.popData.expect(10.U)

      // Simultaneous push+pop while full should succeed without overflow
      dut.io.push.poke(true.B); dut.io.pushData.poke(50.U); dut.io.pop.poke(true.B)
      dut.clock.step(1)
      dut.io.push.poke(false.B); dut.io.pop.poke(false.B)
      dut.io.overflow.expect(false.B)
      dut.io.underflow.expect(false.B)
      dut.io.count.expect(4.U)
      dut.io.popData.expect(20.U)

      // Overflow when pushing full without pop
      dut.io.push.poke(true.B); dut.io.pushData.poke(99.U)
      dut.clock.step(1)
      dut.io.push.poke(false.B)
      dut.io.overflow.expect(true.B)

      // Clear sticky overflow
      dut.io.clearSticky.poke(true.B); dut.clock.step(1); dut.io.clearSticky.poke(false.B)
      dut.io.overflow.expect(false.B)

      // Drain all 4 elements and verify exact FIFO order [20, 30, 40, 50]
      val drained = (0 until 4).map { _ =>
        val v = dut.io.popData.peek().litValue.toInt
        dut.io.pop.poke(true.B); dut.clock.step(1)
        v
      }
      dut.io.pop.poke(false.B)
      drained should be (Seq(20, 30, 40, 50))
      dut.io.valid.expect(false.B)
      dut.io.count.expect(0.U)
      dut.io.popData.expect(0.U)

      // Underflow when popping empty FIFO, then clearSticky
      dut.io.pop.poke(true.B); dut.clock.step(1); dut.io.pop.poke(false.B)
      dut.io.underflow.expect(true.B)
      dut.io.count.expect(0.U)
      dut.io.popData.expect(0.U)
      dut.io.clearSticky.poke(true.B); dut.clock.step(1); dut.io.clearSticky.poke(false.B)
      dut.io.underflow.expect(false.B)

      // Flush clears non-empty FIFO immediately even while push & pop are asserted, without setting sticky errors
      for (v <- Seq(0x11, 0x22, 0x33)) {
        dut.io.push.poke(true.B); dut.io.pushData.poke(v.U); dut.clock.step(1)
      }
      dut.io.count.expect(3.U)
      dut.io.flush.poke(true.B); dut.io.push.poke(true.B); dut.io.pushData.poke(0x99.U); dut.io.pop.poke(true.B)
      dut.clock.step(1)
      dut.io.flush.poke(false.B); dut.io.push.poke(false.B); dut.io.pop.poke(false.B)
      dut.io.count.expect(0.U)
      dut.io.valid.expect(false.B)
      dut.io.ready.expect(true.B)
      dut.io.overflow.expect(false.B)
      dut.io.underflow.expect(false.B)
      dut.io.push.poke(true.B); dut.io.pushData.poke(0x55.U); dut.clock.step(1); dut.io.push.poke(false.B)
      dut.io.count.expect(1.U)
      dut.io.popData.expect(0x55.U)
    }
  }

  behavior of "TcamBank"

  it should "resolve lowest-index wildcard match in 1 cycle and enforce write lock and index bounds" in {
    simulate(new TcamBank(12)) { dut =>
      dut.reset.poke(true.B); dut.clock.step(2); dut.reset.poke(false.B)

      val r0 = Rule(Key(state = Some(3), inA = Some(1)), Act(7, outA = OutOp.Drive1))
      val r1 = Rule(Key(state = Some(3)), Act(9, outA = OutOp.Drive0))

      // Write r1 at idx 5, r0 at idx 2 (higher priority)
      dut.io.locked.poke(false.B)
      dut.io.wrEn.poke(true.B); dut.io.wrIdx.poke(5.U); dut.io.wrData.poke(r1.pack69.U)
      dut.clock.step(1)
      dut.io.wrIdx.poke(2.U); dut.io.wrData.poke(r0.pack69.U)
      dut.clock.step(1)
      dut.io.wrEn.poke(false.B)

      // Key matching both -> idx 2 wins
      dut.io.liveKey.poke((3 | (1 << 5)).U)
      dut.io.hit.expect(true.B)
      dut.io.matchedIdx.expect(2.U)
      dut.io.action.expect(r0.act.encode.U)

      // Key matching only idx 5 -> idx 5 wins
      dut.io.liveKey.poke(3.U)
      dut.io.hit.expect(true.B)
      dut.io.matchedIdx.expect(5.U)
      dut.io.action.expect(r1.act.encode.U)

      // Out-of-bounds slot index (>= 12) rejected even when unlocked
      dut.io.locked.poke(false.B)
      dut.io.wrEn.poke(true.B); dut.io.wrIdx.poke(12.U); dut.io.wrData.poke(0.U)
      dut.io.wrRejected.expect(true.B)
      dut.clock.step(1)
      dut.io.wrEn.poke(false.B)

      // Locked write rejected
      dut.io.locked.poke(true.B)
      dut.io.wrEn.poke(true.B); dut.io.wrIdx.poke(2.U); dut.io.wrData.poke(0.U)
      dut.io.wrRejected.expect(true.B)
      dut.clock.step(1)
      dut.io.wrEn.poke(false.B)
      dut.io.liveKey.poke((3 | (1 << 5)).U)
      dut.io.hit.expect(true.B)
      dut.io.matchedIdx.expect(2.U)
    }
  }

  behavior of "EngineDatapath CRC-16/CCITT"

  it should "compute CRC-16/CCITT-FALSE = 0x29B1 for ASCII '123456789'" in {
    simulate(new EngineDatapath(4)) { dut =>
      dut.reset.poke(true.B); dut.clock.step(2); dut.reset.poke(false.B)
      dut.io.flushTx.poke(false.B); dut.io.flushRx.poke(false.B)
      dut.io.runEn.poke(true.B)
      dut.io.crcPoly.poke(0x1021.U)
      dut.io.crcInitOnes.poke(true.B)
      dut.io.crcXorout.poke(false.B)
      dut.io.crcReflect.poke(false.B)
      dut.io.msbFirst.poke(true.B)
      dut.io.srEqMode.poke(false.B)
      dut.io.srEq7Bit.poke(false.B)
      dut.io.nrziRxMode.poke(false.B)
      dut.io.phaseKeyMode.poke(false.B)

      // Reset CRC to 0xFFFF
      dut.io.hit.poke(true.B)
      dut.io.action.poke(Act(1, crc = CrcOp.Reset).encode.U)
      dut.clock.step(1)

      // Feed "123456789" MSB-first via inA + StepInA
      val msg = "123456789".getBytes("US-ASCII")
      for (b <- msg; bit <- 7 to 0 by -1) {
        dut.io.inA.poke((((b >> bit) & 1) != 0).B)
        dut.io.action.poke(Act(1, crc = CrcOp.StepInA).encode.U)
        dut.clock.step(1)
      }

      // Read back CRC_LO and CRC_HI into RX FIFO
      dut.io.action.poke(Act(1, sr = SrOp.LoadCrcLo, fifo = FifoOp.PushRx).encode.U)
      dut.clock.step(1)
      dut.io.action.poke(Act(1, sr = SrOp.LoadCrcHi, fifo = FifoOp.PushRx).encode.U)
      dut.clock.step(1)
      dut.io.hit.poke(false.B)

      dut.io.hostRxData.expect(0xb1.U)
      dut.io.hostRxPop.poke(true.B); dut.clock.step(1)
      dut.io.hostRxData.expect(0x29.U)
      dut.io.hostRxPop.poke(true.B); dut.clock.step(1)
      dut.io.hostRxPop.poke(false.B)
    }
  }

  it should "compute reflected CRC-16/MODBUS (0x4B37), CRC-16/USB (0xB4C8), CRC-8/MAXIM (0xA1), and E0 CRC-32/IEEE 802.3 (0xCBF43926) for ASCII '123456789'" in {
    simulate(new EngineDatapath(4, hasCrc32 = true)) { dut =>
      dut.reset.poke(true.B); dut.clock.step(2); dut.reset.poke(false.B)
      dut.io.flushTx.poke(false.B); dut.io.flushRx.poke(false.B)
      dut.io.runEn.poke(true.B)
      dut.io.msbFirst.poke(false.B)
      dut.io.srEqMode.poke(false.B)
      dut.io.srEq7Bit.poke(false.B)
      dut.io.nrziRxMode.poke(false.B)
      dut.io.phaseKeyMode.poke(false.B)

      def runReflectedCheck(poly: Int, initOnes: Boolean, xorOut: Boolean, crc32: Boolean, bytesToPop: Int): Seq[Int] = {
        dut.io.crcPoly.poke(poly.U)
        dut.io.crcInitOnes.poke(initOnes.B)
        dut.io.crcXorout.poke(xorOut.B)
        dut.io.crcReflect.poke(true.B)
        dut.io.crc32Mode.get.poke(crc32.B)
        dut.io.hit.poke(true.B)
        dut.io.action.poke(Act(1, crc = CrcOp.Reset).encode.U)
        dut.clock.step(1)

        val msg = "123456789".getBytes("US-ASCII")
        for (b <- msg; bit <- 0 until 8) {
          dut.io.inA.poke((((b >> bit) & 1) != 0).B)
          dut.io.action.poke(Act(1, crc = CrcOp.StepInA).encode.U)
          dut.clock.step(1)
        }

        if (bytesToPop == 4) {
          for (_ <- 0 until 4) {
            dut.io.action.poke(Act(1, sr = SrOp.LoadCrcLo, fifo = FifoOp.PushRx).encode.U)
            dut.clock.step(1)
          }
        } else {
          dut.io.action.poke(Act(1, sr = SrOp.LoadCrcLo, fifo = FifoOp.PushRx).encode.U)
          dut.clock.step(1)
          if (bytesToPop >= 2) {
            dut.io.action.poke(Act(1, sr = SrOp.LoadCrcHi, fifo = FifoOp.PushRx).encode.U)
            dut.clock.step(1)
          }
        }
        dut.io.hit.poke(false.B)

        val out = (0 until bytesToPop).map { _ =>
          val v = dut.io.hostRxData.peek().litValue.toInt
          dut.io.hostRxPop.poke(true.B); dut.clock.step(1)
          v
        }
        dut.io.hostRxPop.poke(false.B)
        out
      }

      // 1. CRC-16/MODBUS (poly=0xA001, init=0xFFFF, xorout=false) = 0x4B37
      runReflectedCheck(0xa001, initOnes = true, xorOut = false, crc32 = false, bytesToPop = 2) should be (Seq(0x37, 0x4b))
      // 2. CRC-16/USB (poly=0xA001, init=0xFFFF, xorout=true) = 0xB4C8
      runReflectedCheck(0xa001, initOnes = true, xorOut = true, crc32 = false, bytesToPop = 2) should be (Seq(0xc8, 0xb4))
      // 3. CRC-8/MAXIM (poly=0x008C, init=0x0000, xorout=false) = 0xA1
      runReflectedCheck(0x008c, initOnes = false, xorOut = false, crc32 = false, bytesToPop = 1) should be (Seq(0xa1))
      // 4. CRC-32/IEEE 802.3 (E0 polynomial 0xEDB88320, init=0xFFFFFFFF, xorout=true) = 0xCBF43926
      runReflectedCheck(0x0000, initOnes = true, xorOut = true, crc32 = true, bytesToPop = 4) should be (Seq(0x26, 0x39, 0xf4, 0xcb))
    }
  }

  it should "compute CRC-16/CCITT, CRC-16/MODBUS, and E0 CRC-32 via CrcOp.StepSrBit from TX FIFO" in {
    simulate(new EngineDatapath(4, hasCrc32 = true)) { dut =>
      dut.reset.poke(true.B); dut.clock.step(2); dut.reset.poke(false.B)
      dut.io.flushTx.poke(false.B); dut.io.flushRx.poke(false.B)
      dut.io.runEn.poke(true.B)
      dut.io.srEqMode.poke(false.B)
      dut.io.srEq7Bit.poke(false.B)
      dut.io.nrziRxMode.poke(false.B)
      dut.io.phaseKeyMode.poke(false.B)

      def runSrBitCheck(poly: Int, initOnes: Boolean, xorOut: Boolean, reflect: Boolean, msbFirst: Boolean, crc32: Boolean, bytesToPop: Int): Seq[Int] = {
        dut.io.crcPoly.poke(poly.U)
        dut.io.crcInitOnes.poke(initOnes.B)
        dut.io.crcXorout.poke(xorOut.B)
        dut.io.crcReflect.poke(reflect.B)
        dut.io.msbFirst.poke(msbFirst.B)
        dut.io.crc32Mode.get.poke(crc32.B)
        dut.io.hit.poke(true.B)
        dut.io.action.poke(Act(1, crc = CrcOp.Reset).encode.U)
        dut.clock.step(1)

        val msg = "123456789".getBytes("US-ASCII")
        for (b <- msg) {
          dut.io.hit.poke(false.B)
          dut.io.hostTxPush.poke(true.B); dut.io.hostTxData.poke((b & 0xff).U)
          dut.clock.step(1)
          dut.io.hostTxPush.poke(false.B)
          dut.io.hit.poke(true.B)
          dut.io.action.poke(Act(1, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, crc = CrcOp.StepSrBit).encode.U)
          dut.clock.step(1)
          for (_ <- 0 until 7) {
            dut.io.action.poke(Act(1, sr = SrOp.Shift, crc = CrcOp.StepSrBit).encode.U)
            dut.clock.step(1)
          }
        }

        if (bytesToPop == 4) {
          for (_ <- 0 until 4) {
            dut.io.action.poke(Act(1, sr = SrOp.LoadCrcLo, fifo = FifoOp.PushRx).encode.U)
            dut.clock.step(1)
          }
        } else {
          dut.io.action.poke(Act(1, sr = SrOp.LoadCrcLo, fifo = FifoOp.PushRx).encode.U)
          dut.clock.step(1)
          dut.io.action.poke(Act(1, sr = SrOp.LoadCrcHi, fifo = FifoOp.PushRx).encode.U)
          dut.clock.step(1)
        }
        dut.io.hit.poke(false.B)

        val out = (0 until bytesToPop).map { _ =>
          val v = dut.io.hostRxData.peek().litValue.toInt
          dut.io.hostRxPop.poke(true.B); dut.clock.step(1)
          v
        }
        dut.io.hostRxPop.poke(false.B)
        out
      }

      runSrBitCheck(0x1021, initOnes = true, xorOut = false, reflect = false, msbFirst = true, crc32 = false, bytesToPop = 2) should be (Seq(0xb1, 0x29))
      runSrBitCheck(0xa001, initOnes = true, xorOut = false, reflect = true, msbFirst = false, crc32 = false, bytesToPop = 2) should be (Seq(0x37, 0x4b))
      runSrBitCheck(0x0000, initOnes = true, xorOut = true, reflect = true, msbFirst = false, crc32 = true, bytesToPop = 4) should be (Seq(0x26, 0x39, 0xf4, 0xcb))
    }
  }

  it should "compute exact 32-bit running even parity via crcPoly=0x0001 and crcReflect=1 (SWD parity)" in {
    simulate(new EngineDatapath(4, hasCrc32 = true)) { dut =>
      dut.reset.poke(true.B); dut.clock.step(2); dut.reset.poke(false.B)
      dut.io.flushTx.poke(false.B); dut.io.flushRx.poke(false.B)
      dut.io.runEn.poke(true.B)
      dut.io.crcPoly.poke(0x0001.U)
      dut.io.crcInitOnes.poke(false.B)
      dut.io.crcXorout.poke(false.B)
      dut.io.crcReflect.poke(true.B)
      dut.io.msbFirst.poke(false.B)
      dut.io.crc32Mode.get.poke(false.B)
      dut.io.srEqMode.poke(false.B); dut.io.srEq7Bit.poke(false.B)
      dut.io.nrziRxMode.poke(false.B); dut.io.phaseKeyMode.poke(false.B)

      val rng = new Random(0x5a170001L)
      for (_ <- 0 until 16) {
        val word = rng.nextInt()
        val expPar = Integer.bitCount(word) & 1

        // 1. StepInA path (SWD Read parity verification)
        dut.io.hit.poke(true.B)
        dut.io.action.poke(Act(1, crc = CrcOp.Reset).encode.U)
        dut.clock.step(1)
        for (bit <- 0 until 32) {
          dut.io.inA.poke((((word >>> bit) & 1) != 0).B)
          dut.io.action.poke(Act(1, crc = CrcOp.StepInA).encode.U)
          dut.clock.step(1)
        }
        dut.io.action.poke(Act(1, sr = SrOp.LoadCrcLo, fifo = FifoOp.PushRx).encode.U)
        dut.clock.step(1)
        dut.io.hit.poke(false.B)
        dut.io.hostRxData.expect(expPar.U)
        dut.io.hostRxPop.poke(true.B); dut.clock.step(1); dut.io.hostRxPop.poke(false.B)

        // 2. StepSrBit path (SWD Write parity generation from TX FIFO)
        dut.io.action.poke(Act(1, crc = CrcOp.Reset).encode.U)
        dut.io.hit.poke(true.B); dut.clock.step(1); dut.io.hit.poke(false.B)
        for (bi <- 0 until 4) {
          dut.io.hostTxPush.poke(true.B); dut.io.hostTxData.poke(((word >>> (8 * bi)) & 0xff).U)
          dut.clock.step(1); dut.io.hostTxPush.poke(false.B)
          dut.io.hit.poke(true.B)
          dut.io.action.poke(Act(1, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, crc = CrcOp.StepSrBit).encode.U)
          dut.clock.step(1)
          for (_ <- 0 until 7) {
            dut.io.action.poke(Act(1, sr = SrOp.Shift, crc = CrcOp.StepSrBit).encode.U)
            dut.clock.step(1)
          }
          dut.io.hit.poke(false.B)
        }
        dut.io.hit.poke(true.B)
        dut.io.action.poke(Act(1, sr = SrOp.LoadCrcLo, fifo = FifoOp.PushRx).encode.U)
        dut.clock.step(1); dut.io.hit.poke(false.B)
        dut.io.hostRxData.expect(expPar.U)
        dut.io.hostRxPop.poke(true.B); dut.clock.step(1); dut.io.hostRxPop.poke(false.B)
      }
    }
  }

  behavior of "HostSpiSlave standalone"

  it should "decode all 6 SPI commands, WriteCfg burst auto-inc, streaming PopRx, and CS_N abort" in {
    simulate(new HostSpiSlave) { dut =>
      dut.reset.poke(true.B)
      dut.io.csN.poke(true.B); dut.io.sclk.poke(false.B); dut.io.mosi.poke(false.B)
      dut.io.statusData.poke(0.U); dut.io.rxPopData.poke(0.U)
      dut.clock.step(4)
      dut.reset.poke(false.B); dut.clock.step(4)

      val cfgWrites  = scala.collection.mutable.ArrayBuffer[(Int, Int)]()
      val txPushes   = scala.collection.mutable.ArrayBuffer[(Int, Int)]()
      val ruleWrites = scala.collection.mutable.ArrayBuffer[(Int, BigInt)]()
      val rxQueue    = scala.collection.mutable.Queue(0xd1, 0xd2, 0xd3)
      var statusMap  = Map(0x04 -> 0xa5, 0x0b -> 0x14)

      def tickCapture(cycles: Int): Unit = {
        for (_ <- 0 until cycles) {
          if (dut.io.statusRdEn.peek().litToBoolean) {
            dut.io.statusData.poke(statusMap.getOrElse(dut.io.statusAddr.peek().litValue.toInt, 0).U)
          } else {
            dut.io.statusData.poke(0.U)
          }
          if (dut.io.rxPopEn.peek().litToBoolean && rxQueue.nonEmpty) {
            dut.io.rxPopData.poke(rxQueue.dequeue().U)
          } else {
            dut.io.rxPopData.poke(0.U)
          }
          dut.clock.step(1)
          if (dut.io.cfgWrEn.peek().litToBoolean) {
            cfgWrites += ((dut.io.cfgWrAddr.peek().litValue.toInt, dut.io.cfgWrData.peek().litValue.toInt))
          }
          if (dut.io.txPushEn.peek().litToBoolean) {
            txPushes += ((dut.io.txPushEng.peek().litValue.toInt, dut.io.txPushData.peek().litValue.toInt))
          }
          if (dut.io.ruleWrEn.peek().litToBoolean) {
            ruleWrites += ((dut.io.ruleWrIdx.peek().litValue.toInt, dut.io.ruleWrData.peek().litValue))
          }
        }
      }

      def xfer(bytes: Seq[Int]): Seq[Int] = {
        val rx = scala.collection.mutable.ArrayBuffer[Int]()
        dut.io.sclk.poke(false.B); dut.io.csN.poke(false.B); dut.io.mosi.poke(false.B)
        tickCapture(4)
        for (b <- bytes) {
          var r = 0
          for (bit <- 7 to 0 by -1) {
            val m = ((b >> bit) & 1) != 0
            dut.io.sclk.poke(false.B); dut.io.mosi.poke(m.B)
            tickCapture(5)
            r = (r << 1) | (if (dut.io.miso.peek().litToBoolean) 1 else 0)
            dut.io.sclk.poke(true.B)
            tickCapture(5)
          }
          rx += r
        }
        dut.io.sclk.poke(false.B); tickCapture(2)
        dut.io.csN.poke(true.B); tickCapture(4)
        rx.toSeq
      }

      // 1. ReadStatus
      xfer(Seq(SpiCmd.ReadStatus, StatusIdx.Version, 0x00)).last should be (0x14)
      xfer(Seq(SpiCmd.ReadStatus, StatusIdx.WhoAmI, 0x00)).last should be (0xa5)

      // 2. WriteStaging + CommitRule (69-bit payload)
      val rTest = Rule(Key(state = Some(3), evIn = Some(2)), Act(7, outA = OutOp.Drive1))
      xfer(Seq(SpiCmd.WriteStaging) ++ rTest.stagingBytes)
      xfer(Seq(SpiCmd.CommitRule, 0x25))
      ruleWrites should be (Seq((0x25, rTest.pack69)))

      // 3. WriteCfg auto-increment burst
      xfer(Seq(SpiCmd.WriteCfg, 0x40, 0x11, 0x22, 0x33))
      cfgWrites should be (Seq((0x40, 0x11), (0x41, 0x22), (0x42, 0x33)))

      // 4. PushTx multi-byte burst on E2
      xfer(Seq(SpiCmd.PushTx, 0x02, 0xaa, 0x55))
      txPushes should be (Seq((2, 0xaa), (2, 0x55)))

      // 5. Streaming PopRx burst on E1
      xfer(Seq(SpiCmd.PopRx, 0x01, 0x01, 0x01, 0x00)).drop(2) should be (Seq(0xd1, 0xd2, 0xd3))

      // 6. Mid-byte CS_N abort must reset decoder cleanly so next ReadStatus works
      dut.io.csN.poke(false.B); dut.io.sclk.poke(false.B); tickCapture(4)
      for (bit <- 7 to 4 by -1) {
        dut.io.sclk.poke(false.B); dut.io.mosi.poke((((SpiCmd.WriteCfg >> bit) & 1) != 0).B); tickCapture(5)
        dut.io.sclk.poke(true.B); tickCapture(5)
      }
      dut.io.sclk.poke(false.B); dut.io.csN.poke(true.B); tickCapture(4)
      xfer(Seq(SpiCmd.ReadStatus, StatusIdx.WhoAmI, 0x00)).last should be (0xa5)
    }
  }

  behavior of "Differential Fuzzing vs GoldenModel"

  it should "match GoldenModel cycle-by-cycle over 60,000 randomized cycles (1x12, depth-4, timestamp, CRC, wdog)" in {
    class BankPlusEngine extends Module {
      val io = IO(new Bundle {
        val runEn         = Input(Bool())
        val wrEn          = Input(Bool())
        val wrIdx         = Input(UInt(4.W))
        val wrData        = Input(UInt(RuleWidth.W))
        val inA           = Input(Bool())
        val inARise       = Input(Bool())
        val inAFall       = Input(Bool())
        val inB           = Input(Bool())
        val inBRise       = Input(Bool())
        val inBFall       = Input(Bool())
        val evIn          = Input(UInt(2.W))
        val hostTxPush    = Input(Bool())
        val hostTxData    = Input(UInt(8.W))
        val hostRxPop     = Input(Bool())
        val flushTx       = Input(Bool())
        val flushRx       = Input(Bool())
        val clearSticky   = Input(Bool())
        val t0            = Input(UInt(16.W))
        val t1            = Input(UInt(16.W))
        val nCfg          = Input(UInt(4.W))
        val auxCfg        = Input(UInt(4.W))
        val constCfg      = Input(UInt(8.W))
        val msbFirst      = Input(Bool())
        val tsCaptureMode = Input(Bool())
        val srEqMode      = Input(Bool())
        val srEq7Bit      = Input(Bool())
        val nrziRxMode    = Input(Bool())
        val phaseKeyMode  = Input(Bool())
        val timestamp     = Input(UInt(16.W))
        val crcPoly       = Input(UInt(16.W))
        val crcInitOnes   = Input(Bool())
        val crcXorout     = Input(Bool())
        val crcReflect    = Input(Bool())
        val crc32Mode     = Input(Bool())
        val wdogLimit     = Input(UInt(16.W))

        val outA      = Output(new PinDrive)
        val outB      = Output(new PinDrive)
        val outC      = Output(new PinDrive)
        val ev0Out    = Output(Bool())
        val ev1Out    = Output(Bool())
        val irqOut    = Output(Bool())
        val hostRxData= Output(UInt(8.W))
        val txReady   = Output(Bool())
        val rxValid   = Output(Bool())
        val fifoErr   = Output(Bool())
        val wdogFault = Output(Bool())
        val stateOut  = Output(UInt(5.W))
      })

      val bank = Module(new TcamBank(12))
      val eng  = Module(new EngineDatapath(4, hasCrc32 = true, txFifoDepthOpt = Some(8)))

      bank.io.liveKey := eng.io.liveKey
      bank.io.locked  := io.runEn
      bank.io.wrEn    := io.wrEn
      bank.io.wrIdx   := io.wrIdx
      bank.io.wrData  := io.wrData

      eng.io.runEn         := io.runEn
      eng.io.hit           := bank.io.hit
      eng.io.action        := bank.io.action
      eng.io.inA           := io.inA
      eng.io.inARise       := io.inARise
      eng.io.inAFall       := io.inAFall
      eng.io.inB           := io.inB
      eng.io.inBRise       := io.inBRise
      eng.io.inBFall       := io.inBFall
      eng.io.evIn          := io.evIn
      eng.io.t0            := io.t0
      eng.io.t1            := io.t1
      eng.io.nCfg          := io.nCfg
      eng.io.auxCfg        := io.auxCfg
      eng.io.constCfg      := io.constCfg
      eng.io.msbFirst      := io.msbFirst
      eng.io.tsCaptureMode := io.tsCaptureMode
      eng.io.srEqMode      := io.srEqMode
      eng.io.srEq7Bit      := io.srEq7Bit
      eng.io.nrziRxMode    := io.nrziRxMode
      eng.io.phaseKeyMode  := io.phaseKeyMode
      eng.io.timestamp     := io.timestamp
      eng.io.crcPoly       := io.crcPoly
      eng.io.crcInitOnes   := io.crcInitOnes
      eng.io.crcXorout     := io.crcXorout
      eng.io.crcReflect    := io.crcReflect
      eng.io.crc32Mode.foreach(_ := io.crc32Mode)
      eng.io.wdogLimit     := io.wdogLimit
      eng.io.clearSticky   := io.clearSticky
      eng.io.hostTxPush    := io.hostTxPush
      eng.io.hostTxData    := io.hostTxData
      eng.io.hostRxPop     := io.hostRxPop
      eng.io.flushTx       := io.flushTx
      eng.io.flushRx       := io.flushRx

      io.outA       := eng.io.outA
      io.outB       := eng.io.outB
      io.outC       := eng.io.outC
      io.ev0Out     := eng.io.ev0Out
      io.ev1Out     := eng.io.ev1Out
      io.irqOut     := eng.io.irqOut
      io.hostRxData := eng.io.hostRxData
      io.txReady    := eng.io.txReady
      io.rxValid    := eng.io.rxValid
      io.fifoErr    := eng.io.fifoErr
      io.wdogFault  := eng.io.wdogFault
      io.stateOut   := eng.io.stateOut
    }

    simulate(new BankPlusEngine) { dut =>
      val rng = new Random(0x1337beefL ^ FuzzKnobs.seed)
      val rulesArr = Array.fill(12)((0, 0, false, 0))
      val gs = new GoldenModel.EngineState
      gs.hasCrc32 = true
      gs.txFifoDepthOpt = Some(8)
      var gCfg = GoldenModel.GlobalCfg(fifoDepth = 4, crcPoly = 0x1021, crcInitOnes = true, crcXorout = true)
      var simTimestamp = 0x00fa

      val crcPolys    = Seq(0x1021, 0xa001, 0x008c, 0x8b32, 0x0001)
      val wdogLimits  = Seq(0, 12, 25, 40)
      val timerVals   = Seq(0, 1, 2, 3, 15, 0xffff)
      val cntVals     = Seq(0, 1, 5, 7, 15)
      val constVals   = Seq(0x00, 0x5a, 0xa5, 0xff)
      val stateMasks  = Seq(0x1f, 0x1e, 0x1c, 0x18, 0x0f, 0x00)

      def loadRandomProgram(): Unit = {
        dut.io.runEn.poke(false.B)
        dut.io.wrEn.poke(false.B)
        dut.io.hostTxPush.poke(false.B)
        dut.io.hostRxPop.poke(false.B)
        dut.io.flushTx.poke(false.B)
        dut.io.flushRx.poke(false.B)
        dut.io.clearSticky.poke(false.B)
        val tsMode   = rng.nextBoolean()
        val msb      = rng.nextBoolean()
        val poly     = crcPolys(rng.nextInt(crcPolys.length))
        val initOnes   = rng.nextBoolean()
        val xorOut     = rng.nextBoolean()
        val reflect    = rng.nextBoolean()
        val crc32      = rng.nextBoolean()
        val wdog       = wdogLimits(rng.nextInt(wdogLimits.length))
        val eqMode     = rng.nextBoolean()
        val eq7Bit     = rng.nextBoolean()
        val nrziRx     = rng.nextBoolean()
        val phaseKey   = rng.nextBoolean()
        val t0Val      = timerVals(rng.nextInt(timerVals.length))
        val t1Val      = timerVals(rng.nextInt(timerVals.length))
        val nVal       = cntVals(rng.nextInt(cntVals.length))
        val auxVal     = cntVals(rng.nextInt(cntVals.length))
        val cVal       = constVals(rng.nextInt(constVals.length))
        gs.t0            = t0Val
        gs.t1            = t1Val
        gs.nCfg          = nVal
        gs.auxCfg        = auxVal
        gs.constCfg      = cVal
        gs.tsCaptureMode = tsMode
        gs.msbFirst      = msb
        gs.srEqMode      = eqMode
        gs.srEq7Bit      = eq7Bit
        gs.nrziRxMode    = nrziRx
        gs.phaseKeyMode  = phaseKey
        gs.wdogLimit     = wdog
        gCfg = GoldenModel.GlobalCfg(fifoDepth = 4, crcPoly = poly, crcInitOnes = initOnes, crcXorout = xorOut, crcReflect = reflect, crc32Mode = crc32)
        dut.io.t0.poke(t0Val.U)
        dut.io.t1.poke(t1Val.U)
        dut.io.nCfg.poke(nVal.U)
        dut.io.auxCfg.poke(auxVal.U)
        dut.io.constCfg.poke(cVal.U)
        dut.io.tsCaptureMode.poke(tsMode.B)
        dut.io.msbFirst.poke(msb.B)
        dut.io.srEqMode.poke(eqMode.B)
        dut.io.srEq7Bit.poke(eq7Bit.B)
        dut.io.nrziRxMode.poke(nrziRx.B)
        dut.io.phaseKeyMode.poke(phaseKey.B)
        dut.io.crcPoly.poke(poly.U)
        dut.io.crcInitOnes.poke(initOnes.B)
        dut.io.crcXorout.poke(xorOut.B)
        dut.io.crcReflect.poke(reflect.B)
        dut.io.crc32Mode.poke(crc32.B)
        dut.io.wdogLimit.poke(wdog.U)
        for (i <- 0 until 12) {
          val stateV = rng.nextInt(32)
          val stateM = stateMasks(rng.nextInt(stateMasks.length))
          val kv = (stateV & stateM) | (rng.nextInt(1 << 15) << 5)
          var extraMask = 0
          for (_ <- 0 until rng.nextInt(5)) {
            extraMask |= (1 << (5 + rng.nextInt(15)))
          }
          val km = stateM | extraMask
          val ns = rng.nextInt(32)
          val act = Act(
            nextState = ns,
            outA = rng.nextInt(8),
            outB = rng.nextInt(8),
            outC = rng.nextInt(4),
            timer = rng.nextInt(4),
            cnt = rng.nextInt(4),
            sr = rng.nextInt(8),
            fifo = rng.nextInt(4),
            aux = rng.nextInt(4),
            crc = rng.nextInt(4),
            evOut = rng.nextInt(4)
          )
          val av = act.encode
          val valid = rng.nextInt(5) != 0
          val packed = BigInt(kv) | (BigInt(km) << 20) | ((if (valid) BigInt(1) else BigInt(0)) << 40) | (BigInt(av) << 41)
          rulesArr(i) = (kv, km, valid, av)
          dut.io.wrEn.poke(true.B); dut.io.wrIdx.poke(i.U); dut.io.wrData.poke(packed.U)
          dut.io.timestamp.poke(simTimestamp.U)
          dut.clock.step(1)
          GoldenModel.stepEngine(gs, None, GoldenModel.StepInputs(runEn = false, timestamp = simTimestamp), gCfg)
          simTimestamp = (simTimestamp + 1) & 0xffff
        }
        dut.io.wrEn.poke(false.B)
      }

      dut.reset.poke(true.B); dut.clock.step(2); dut.reset.poke(false.B)
      gs.t0 = 3; gs.t1 = 2; gs.nCfg = 7; gs.auxCfg = 5; gs.constCfg = 0xa5; gs.msbFirst = true; gs.wdogLimit = 25
      dut.io.t0.poke(3.U); dut.io.t1.poke(2.U); dut.io.nCfg.poke(7.U); dut.io.auxCfg.poke(5.U)
      dut.io.constCfg.poke(0xa5.U); dut.io.msbFirst.poke(true.B); dut.io.wdogLimit.poke(25.U)
      dut.io.crcPoly.poke(0x1021.U); dut.io.crcInitOnes.poke(true.B); dut.io.crcXorout.poke(true.B)

      loadRandomProgram()

      var prevInA = false
      var prevInB = false
      for (cycle <- 0 until FuzzKnobs.cycles(60000)) {
        if (cycle > 0 && cycle % 500 == 0) {
          loadRandomProgram()
        }

        val runEn = rng.nextInt(25) != 0
        val inA   = rng.nextBoolean()
        val inB   = rng.nextBoolean()
        val inARise = inA && !prevInA
        val inAFall = !inA && prevInA
        val inBRise = inB && !prevInB
        val inBFall = !inB && prevInB
        prevInA = inA; prevInB = inB

        val evIn = rng.nextInt(4)
        val txPush  = if (rng.nextInt(3) == 0) Some(rng.nextInt(256)) else None
        val rxPop   = rng.nextInt(3) == 0
        val flushTx = rng.nextInt(200) == 0
        val flushRx = rng.nextInt(200) == 0
        val clr     = rng.nextInt(40) == 0

        // Check RTL outputs match golden model BEFORE stepping
        dut.io.outA.v.expect(gs.outA.v.B)
        dut.io.outA.oe.expect(gs.outA.oe.B)
        dut.io.outB.v.expect(gs.outB.v.B)
        dut.io.outB.oe.expect(gs.outB.oe.B)
        dut.io.outC.v.expect(gs.outC.v.B)
        dut.io.outC.oe.expect(gs.outC.oe.B)
        dut.io.ev0Out.expect(gs.ev0Out.B)
        dut.io.ev1Out.expect(gs.ev1Out.B)
        dut.io.irqOut.expect(gs.irqOut.B)
        dut.io.txReady.expect((gs.txFifo.size < 8).B)
        dut.io.rxValid.expect(gs.rxFifo.nonEmpty.B)
        dut.io.fifoErr.expect(gs.fifoErr.B)
        dut.io.wdogFault.expect(gs.wdogFault.B)
        dut.io.stateOut.expect(gs.state.U)
        if (gs.wdogFault) {
          dut.io.stateOut.expect(0.U)
          dut.io.outA.oe.expect(false.B); dut.io.outB.oe.expect(false.B); dut.io.outC.oe.expect(false.B)
        }
        if (gs.rxFifo.nonEmpty) {
          dut.io.hostRxData.expect(gs.rxFifo.head.U)
        } else {
          dut.io.hostRxData.expect(0.U)
        }

        val stepIn = GoldenModel.StepInputs(
          runEn = runEn, inA = inA, inARise = inARise, inAFall = inAFall,
          inB = inB, inBRise = inBRise, inBFall = inBFall, evIn = evIn,
          hostTxPush = txPush, hostRxPop = rxPop, flushTx = flushTx, flushRx = flushRx,
          clearSticky = clr, timestamp = simTimestamp
        )
        val liveKey = GoldenModel.computeLiveKey(gs, stepIn, gCfg)
        val act     = if (runEn && !gs.wdogFault) GoldenModel.matchBank(rulesArr.toIndexedSeq, liveKey) else None

        // Periodically attempt locked TCAM writes while running to prove locked writes are ignored
        val lockedWrAttempt = runEn && (rng.nextInt(10) == 0)
        dut.io.wrEn.poke(lockedWrAttempt.B)
        dut.io.wrIdx.poke(rng.nextInt(12).U)
        dut.io.wrData.poke(0.U)
        dut.io.runEn.poke(runEn.B)
        dut.io.inA.poke(inA.B); dut.io.inARise.poke(inARise.B); dut.io.inAFall.poke(inAFall.B)
        dut.io.inB.poke(inB.B); dut.io.inBRise.poke(inBRise.B); dut.io.inBFall.poke(inBFall.B)
        dut.io.evIn.poke(evIn.U)
        dut.io.hostTxPush.poke(txPush.isDefined.B)
        dut.io.hostTxData.poke(txPush.getOrElse(0).U)
        dut.io.hostRxPop.poke(rxPop.B)
        dut.io.flushTx.poke(flushTx.B)
        dut.io.flushRx.poke(flushRx.B)
        dut.io.clearSticky.poke(clr.B)
        dut.io.timestamp.poke(simTimestamp.U)

        dut.clock.step(1)
        GoldenModel.stepEngine(gs, act, stepIn, gCfg)
        simTimestamp = (simTimestamp + 1) & 0xffff
      }
    }
  }

  it should "match GoldenModel across 4x12, 2x24, and 1x48 ganged topologies over 40,000 cycles (evBus, FIFOs, timestamp)" in {
    class GangCluster extends Module {
      val io = IO(new Bundle {
        val runEn         = Input(UInt(4.W))
        val merge01       = Input(Bool())
        val merge23       = Input(Bool())
        val mergeAll      = Input(Bool())
        val wrEn          = Input(Bool())
        val wrBank        = Input(UInt(2.W))
        val wrIdx         = Input(UInt(4.W))
        val wrData        = Input(UInt(RuleWidth.W))
        val t0            = Input(UInt(16.W))
        val t1            = Input(UInt(16.W))
        val nCfg          = Input(UInt(4.W))
        val auxCfg        = Input(UInt(4.W))
        val constCfg      = Input(UInt(8.W))
        val crcPoly       = Input(UInt(16.W))
        val crcInitOnes   = Input(Bool())
        val crcXorout     = Input(Bool())
        val crcReflect    = Input(Bool())
        val crc32Mode     = Input(Bool())
        val wdogLimit     = Input(UInt(16.W))
        val msbFirst      = Input(Bool())
        val tsCaptureMode = Input(Bool())
        val srEqMode      = Input(Bool())
        val srEq7Bit      = Input(Bool())
        val nrziRxMode    = Input(Bool())
        val phaseKeyMode  = Input(Bool())
        val timestamp     = Input(UInt(16.W))
        val inA           = Input(Vec(4, Bool()))
        val inARise       = Input(Vec(4, Bool()))
        val inAFall       = Input(Vec(4, Bool()))
        val inB           = Input(Vec(4, Bool()))
        val inBRise       = Input(Vec(4, Bool()))
        val inBFall       = Input(Vec(4, Bool()))
        val hostTxPush    = Input(UInt(4.W))
        val hostTxData    = Input(Vec(4, UInt(8.W)))
        val hostRxPop     = Input(UInt(4.W))
        val flushTx       = Input(UInt(4.W))
        val flushRx       = Input(UInt(4.W))
        val clearSticky   = Input(Bool())
        val wrRej         = Output(UInt(4.W))
        val stateOut      = Output(Vec(4, UInt(5.W)))
        val outA          = Output(Vec(4, new PinDrive))
        val outB          = Output(Vec(4, new PinDrive))
        val outC          = Output(Vec(4, new PinDrive))
        val txReady       = Output(UInt(4.W))
        val rxValid       = Output(UInt(4.W))
        val fifoErr       = Output(UInt(4.W))
        val hostRxData    = Output(Vec(4, UInt(8.W)))
      })

      val banks   = Seq.fill(4)(Module(new TcamBank(12)))
      val engines = Seq.tabulate(4)(e => Module(new EngineDatapath(4, hasCrc32 = (e == 0), txFifoDepthOpt = if (e == 0) Some(8) else None)))
      val evBus   = RegInit(VecInit(Seq.fill(8)(false.B)))

      val (bankLocked, engHit, engAction) = BankGanging.connect(
        4, io.runEn, io.merge01, io.merge23, io.mergeAll, banks, engines.map(_.io.liveKey)
      )

      val evBusNext   = Wire(Vec(8, Bool()))
      val rejVec      = Wire(Vec(4, Bool()))
      val txReadyVec  = Wire(Vec(4, Bool()))
      val rxValidVec  = Wire(Vec(4, Bool()))
      val fifoErrVec  = Wire(Vec(4, Bool()))

      for (e <- 0 until 4) {
        banks(e).io.locked := bankLocked(e)
        banks(e).io.wrEn   := io.wrEn && (io.wrBank === e.U)
        banks(e).io.wrIdx  := io.wrIdx
        banks(e).io.wrData := io.wrData
        rejVec(e)          := banks(e).io.wrRejected

        val eng = engines(e)
        eng.io.runEn         := io.runEn(e)
        eng.io.hit           := engHit(e)
        eng.io.action        := engAction(e)
        eng.io.inA           := io.inA(e)
        eng.io.inARise       := io.inARise(e)
        eng.io.inAFall       := io.inAFall(e)
        eng.io.inB           := io.inB(e)
        eng.io.inBRise       := io.inBRise(e)
        eng.io.inBFall       := io.inBFall(e)
        eng.io.evIn          := Cat(evBus((2 * e + 3) & 7), evBus((2 * e + 2) & 7))
        eng.io.t0            := io.t0
        eng.io.t1            := io.t1
        eng.io.nCfg          := io.nCfg
        eng.io.auxCfg        := io.auxCfg
        eng.io.constCfg      := io.constCfg
        eng.io.msbFirst      := io.msbFirst
        eng.io.tsCaptureMode := io.tsCaptureMode
        eng.io.srEqMode      := io.srEqMode
        eng.io.srEq7Bit      := io.srEq7Bit
        eng.io.nrziRxMode    := io.nrziRxMode
        eng.io.phaseKeyMode  := io.phaseKeyMode
        eng.io.timestamp     := io.timestamp
        eng.io.crcPoly       := io.crcPoly
        eng.io.crcInitOnes   := io.crcInitOnes
        eng.io.crcXorout     := io.crcXorout
        eng.io.crcReflect    := io.crcReflect
        eng.io.crc32Mode.foreach(_ := io.crc32Mode)
        eng.io.wdogLimit     := io.wdogLimit
        eng.io.clearSticky   := io.clearSticky
        eng.io.hostTxPush    := io.hostTxPush(e)
        eng.io.hostTxData    := io.hostTxData(e)
        eng.io.hostRxPop     := io.hostRxPop(e)
        eng.io.flushTx       := io.flushTx(e)
        eng.io.flushRx       := io.flushRx(e)

        evBusNext(2 * e)     := eng.io.ev0Out
        evBusNext(2 * e + 1) := eng.io.ev1Out
        txReadyVec(e)        := eng.io.txReady
        rxValidVec(e)        := eng.io.rxValid
        fifoErrVec(e)        := eng.io.fifoErr
        io.stateOut(e)       := eng.io.stateOut
        io.outA(e)           := eng.io.outA
        io.outB(e)           := eng.io.outB
        io.outC(e)           := eng.io.outC
        io.hostRxData(e)     := eng.io.hostRxData
      }
      evBus      := evBusNext
      io.wrRej   := rejVec.asUInt
      io.txReady := txReadyVec.asUInt
      io.rxValid := rxValidVec.asUInt
      io.fifoErr := fifoErrVec.asUInt
    }

    simulate(new GangCluster) { dut =>
      val rng    = new Random(0xdeadcafeL ^ FuzzKnobs.seed)
      val banks  = Array.fill(4, 12)((0, 0, false, 0))
      val states = Array.fill(4)(new GoldenModel.EngineState)
      val evBus  = Array.fill(8)(false)
      var gCfg   = GoldenModel.GlobalCfg(fifoDepth = 4)
      states(0).hasCrc32 = true
      states(0).txFifoDepthOpt = Some(8)
      states.foreach { e => e.t0 = 2; e.t1 = 1; e.nCfg = 7; e.auxCfg = 3; e.constCfg = 0x5a }
      var simTs = 0x00f8
      val gangCrcPolys  = Seq(0x1021, 0xa001, 0x008c, 0x0001)
      val gangTimerVals = Seq(0, 1, 2, 5)
      val gangCntVals   = Seq(0, 3, 7, 15)
      val gangWdogVals  = Seq(0, 15, 30)
      val gangStateMasks = Seq(0x1f, 0x1e, 0x1c, 0x18)

      def stepEvAndEngines(
        runEnSeq: Seq[Boolean],
        acts:     Seq[Option[Int]],
        ins:      Seq[GoldenModel.StepInputs]
      ): Unit = {
        val nextEv = Array.fill(8)(false)
        for (e <- 0 until 4) {
          nextEv(2 * e)     = states(e).ev0Out
          nextEv(2 * e + 1) = states(e).ev1Out
        }
        for (e <- 0 until 4) {
          GoldenModel.stepEngine(states(e), if (runEnSeq(e)) acts(e) else None, ins(e), gCfg)
        }
        System.arraycopy(nextEv, 0, evBus, 0, 8)
        simTs = (simTs + 1) & 0xffff
      }

      dut.reset.poke(true.B); dut.clock.step(2); dut.reset.poke(false.B)
      dut.io.wrEn.poke(false.B)
      dut.io.hostTxPush.poke(0.U)
      dut.io.hostRxPop.poke(0.U)
      dut.io.flushTx.poke(0.U)
      dut.io.flushRx.poke(0.U)
      dut.io.clearSticky.poke(false.B)

      val modes = Seq(
        (false, false, false),
        (true,  false, false),
        (false, true,  false),
        (true,  true,  false),
        (false, false, true),
        (true,  false, true),
        (false, true,  true),
        (true,  true,  true)
      )
      var modeIdx = 0
      val prevInAs = Array.fill(4)(false)
      val prevInBs = Array.fill(4)(false)
      for (cyc <- 0 until FuzzKnobs.cycles(40000)) {
        if (cyc % 500 == 0) {
          dut.io.runEn.poke(0.U)
          dut.io.wrEn.poke(false.B)
          dut.io.hostTxPush.poke(0.U)
          dut.io.hostRxPop.poke(0.U)
          dut.io.flushTx.poke(0.U)
          dut.io.flushRx.poke(0.U)
          dut.io.clearSticky.poke(false.B)
          dut.io.timestamp.poke(simTs.U)
          dut.clock.step(1)
          stepEvAndEngines(
            Seq.fill(4)(false),
            Seq.fill(4)(None),
            (0 until 4).map(e => GoldenModel.StepInputs(
              runEn = false,
              evIn = (if (evBus((2 * e + 2) & 7)) 1 else 0) | (if (evBus((2 * e + 3) & 7)) 2 else 0),
              timestamp = simTs
            ))
          )

          val (m01, m23, mAll) = modes(modeIdx % modes.length)
          modeIdx += 1
          val msb      = rng.nextBoolean()
          val tsMode   = rng.nextBoolean()
          val eqMode   = rng.nextBoolean()
          val eq7Bit   = rng.nextBoolean()
          val nrziRx   = rng.nextBoolean()
          val phaseKey = rng.nextBoolean()
          val t0V      = gangTimerVals(rng.nextInt(gangTimerVals.length))
          val t1V      = gangTimerVals(rng.nextInt(gangTimerVals.length))
          val nV       = gangCntVals(rng.nextInt(gangCntVals.length))
          val auxV     = gangCntVals(rng.nextInt(gangCntVals.length))
          val cV       = if (rng.nextBoolean()) 0x5a else 0xa5
          val wV       = gangWdogVals(rng.nextInt(gangWdogVals.length))
          val cPoly    = gangCrcPolys(rng.nextInt(gangCrcPolys.length))
          val cInit    = rng.nextBoolean()
          val cXor     = rng.nextBoolean()
          val cRefl    = rng.nextBoolean()
          val c32      = rng.nextBoolean()
          gCfg = GoldenModel.GlobalCfg(fifoDepth = 4, crcPoly = cPoly, crcInitOnes = cInit, crcXorout = cXor, crcReflect = cRefl, crc32Mode = c32)
          states.foreach { e =>
            e.t0            = t0V
            e.t1            = t1V
            e.nCfg          = nV
            e.auxCfg        = auxV
            e.constCfg      = cV
            e.wdogLimit     = wV
            e.msbFirst      = msb
            e.tsCaptureMode = tsMode
            e.srEqMode      = eqMode
            e.srEq7Bit      = eq7Bit
            e.nrziRxMode    = nrziRx
            e.phaseKeyMode  = phaseKey
          }
          dut.io.t0.poke(t0V.U); dut.io.t1.poke(t1V.U)
          dut.io.nCfg.poke(nV.U); dut.io.auxCfg.poke(auxV.U); dut.io.constCfg.poke(cV.U)
          dut.io.wdogLimit.poke(wV.U)
          dut.io.crcPoly.poke(cPoly.U); dut.io.crcInitOnes.poke(cInit.B)
          dut.io.crcXorout.poke(cXor.B); dut.io.crcReflect.poke(cRefl.B); dut.io.crc32Mode.poke(c32.B)
          dut.io.msbFirst.poke(msb.B)
          dut.io.tsCaptureMode.poke(tsMode.B)
          dut.io.srEqMode.poke(eqMode.B)
          dut.io.srEq7Bit.poke(eq7Bit.B)
          dut.io.nrziRxMode.poke(nrziRx.B)
          dut.io.phaseKeyMode.poke(phaseKey.B)
          dut.io.merge01.poke(m01.B); dut.io.merge23.poke(m23.B); dut.io.mergeAll.poke(mAll.B)

          // Load 48 sparse wildcard rules across all 4 banks (full 5-bit states 0..31 + multi-bit key masks)
          for (b <- 0 until 4; r <- 0 until 12) {
            val stV = rng.nextInt(32)
            val stM = gangStateMasks(rng.nextInt(gangStateMasks.length))
            val kv  = (stV & stM) | (rng.nextInt(1 << 15) << 5)
            var extraM = 0
            for (_ <- 0 until rng.nextInt(4)) {
              extraM |= (1 << (5 + rng.nextInt(15)))
            }
            val km    = stM | extraM
            val valid = rng.nextInt(3) == 0
            val act   = Act(
              nextState = rng.nextInt(32),
              outA      = rng.nextInt(8),
              outB      = rng.nextInt(8),
              outC      = rng.nextInt(4),
              timer     = rng.nextInt(4),
              cnt       = rng.nextInt(4),
              sr        = rng.nextInt(8),
              fifo      = rng.nextInt(4),
              aux       = rng.nextInt(4),
              crc       = rng.nextInt(4),
              evOut     = rng.nextInt(4)
            ).encode
            val pack  = BigInt(kv) | (BigInt(km) << 20) | ((if (valid) BigInt(1) else BigInt(0)) << 40) | (BigInt(act) << 41)
            banks(b)(r) = (kv, km, valid, act)
            dut.io.wrEn.poke(true.B); dut.io.wrBank.poke(b.U); dut.io.wrIdx.poke(r.U); dut.io.wrData.poke(pack.U)
            dut.io.timestamp.poke(simTs.U)
            dut.clock.step(1)
            stepEvAndEngines(
              Seq.fill(4)(false),
              Seq.fill(4)(None),
              (0 until 4).map(e => GoldenModel.StepInputs(
                runEn = false,
                evIn = (if (evBus((2 * e + 2) & 7)) 1 else 0) | (if (evBus((2 * e + 3) & 7)) 2 else 0),
                timestamp = simTs
              ))
            )
          }
          dut.io.wrEn.poke(false.B)
        }

        val m01  = dut.io.merge01.peek().litToBoolean
        val m23  = dut.io.merge23.peek().litToBoolean
        val mAll = dut.io.mergeAll.peek().litToBoolean
        val gAll = mAll && m01 && m23
        val runMask = rng.nextInt(16)
        val inAs = Seq.fill(4)(rng.nextBoolean())
        val inBs = Seq.fill(4)(rng.nextBoolean())
        val inARises = (0 until 4).map(e => inAs(e) && !prevInAs(e))
        val inAFalls = (0 until 4).map(e => !inAs(e) && prevInAs(e))
        val inBRises = (0 until 4).map(e => inBs(e) && !prevInBs(e))
        val inBFalls = (0 until 4).map(e => !inBs(e) && prevInBs(e))
        for (e <- 0 until 4) { prevInAs(e) = inAs(e); prevInBs(e) = inBs(e) }
        val txPushes = Seq.fill(4)(if (rng.nextInt(4) == 0) Some(rng.nextInt(256)) else None)
        val rxPops   = Seq.fill(4)(rng.nextInt(4) == 0)
        val flushTxs = Seq.fill(4)(rng.nextInt(200) == 0)
        val flushRxs = Seq.fill(4)(rng.nextInt(200) == 0)
        val clr      = rng.nextInt(40) == 0

        var lockedWrCycle = false
        if (rng.nextInt(10) == 0) {
          val wb = rng.nextInt(4)
          val expLocked = wb match {
            case 0 => (runMask & 1) != 0
            case 1 => if (m01) (runMask & 1) != 0 else (runMask & 2) != 0
            case 2 => if (gAll) (runMask & 1) != 0 else (runMask & 4) != 0
            case 3 => if (gAll) (runMask & 1) != 0 else if (m23) (runMask & 4) != 0 else (runMask & 8) != 0
          }
          dut.io.runEn.poke(runMask.U)
          dut.io.wrEn.poke(true.B); dut.io.wrBank.poke(wb.U); dut.io.wrIdx.poke(rng.nextInt(12).U); dut.io.wrData.poke(0.U)
          dut.io.wrRej.expect((if (expLocked) (1 << wb) else 0).U)
          if (expLocked) {
            // Keep wrEn asserted across the clock edge when locked to prove TCAM contents are preserved
            lockedWrCycle = true
          } else {
            dut.io.wrEn.poke(false.B)
          }
        }

        val expTxReady = (0 until 4).foldLeft(0)((m, e) => m | (if (states(e).txFifo.size < states(e).txFifoDepthOpt.getOrElse(4)) (1 << e) else 0))
        val expRxValid = (0 until 4).foldLeft(0)((m, e) => m | (if (states(e).rxFifo.nonEmpty) (1 << e) else 0))
        val expFifoErr = (0 until 4).foldLeft(0)((m, e) => m | (if (states(e).fifoErr) (1 << e) else 0))
        dut.io.txReady.expect(expTxReady.U)
        dut.io.rxValid.expect(expRxValid.U)
        dut.io.fifoErr.expect(expFifoErr.U)

        for (e <- 0 until 4) {
          dut.io.stateOut(e).expect(states(e).state.U)
          dut.io.outA(e).v.expect(states(e).outA.v.B)
          dut.io.outA(e).oe.expect(states(e).outA.oe.B)
          dut.io.outB(e).v.expect(states(e).outB.v.B)
          dut.io.outB(e).oe.expect(states(e).outB.oe.B)
          dut.io.outC(e).v.expect(states(e).outC.v.B)
          dut.io.outC(e).oe.expect(states(e).outC.oe.B)
          if (states(e).rxFifo.nonEmpty) {
            dut.io.hostRxData(e).expect(states(e).rxFifo.head.U)
          } else {
            dut.io.hostRxData(e).expect(0.U)
          }
        }

        val ins = (0 until 4).map { e =>
          GoldenModel.StepInputs(
            runEn = ((runMask >> e) & 1) != 0,
            inA = inAs(e),
            inARise = inARises(e),
            inAFall = inAFalls(e),
            inB = inBs(e),
            inBRise = inBRises(e),
            inBFall = inBFalls(e),
            evIn = (if (evBus((2 * e + 2) & 7)) 1 else 0) | (if (evBus((2 * e + 3) & 7)) 2 else 0),
            hostTxPush = txPushes(e),
            hostRxPop = rxPops(e),
            flushTx = flushTxs(e),
            flushRx = flushRxs(e),
            clearSticky = clr,
            timestamp = simTs
          )
        }
        val keys = (0 until 4).map(e => GoldenModel.computeLiveKey(states(e), ins(e), gCfg))

        val b0 = GoldenModel.matchBank(banks(0).toIndexedSeq, keys(0))
        val b1 = GoldenModel.matchBank(banks(1).toIndexedSeq, if (m01) keys(0) else keys(1))
        val b2 = GoldenModel.matchBank(banks(2).toIndexedSeq, if (gAll) keys(0) else keys(2))
        val b3 = GoldenModel.matchBank(banks(3).toIndexedSeq, if (gAll) keys(0) else if (m23) keys(2) else keys(3))

        val a0 = b0.orElse(if (m01) b1 else None).orElse(if (gAll) b2.orElse(b3) else None)
        val a1 = if (m01) None else b1
        val a2 = if (gAll) None else b2.orElse(if (m23) b3 else None)
        val a3 = if (gAll || m23) None else b3
        val acts = Seq(a0, a1, a2, a3)

        val pushMask    = (0 until 4).foldLeft(0)((m, e) => m | (if (txPushes(e).isDefined) (1 << e) else 0))
        val popMask     = (0 until 4).foldLeft(0)((m, e) => m | (if (rxPops(e)) (1 << e) else 0))
        val flushTxMask = (0 until 4).foldLeft(0)((m, e) => m | (if (flushTxs(e)) (1 << e) else 0))
        val flushRxMask = (0 until 4).foldLeft(0)((m, e) => m | (if (flushRxs(e)) (1 << e) else 0))

        dut.io.runEn.poke(runMask.U)
        dut.io.hostTxPush.poke(pushMask.U)
        dut.io.hostRxPop.poke(popMask.U)
        dut.io.flushTx.poke(flushTxMask.U)
        dut.io.flushRx.poke(flushRxMask.U)
        dut.io.clearSticky.poke(clr.B)
        dut.io.timestamp.poke(simTs.U)
        for (e <- 0 until 4) {
          dut.io.inA(e).poke(inAs(e).B)
          dut.io.inARise(e).poke(inARises(e).B)
          dut.io.inAFall(e).poke(inAFalls(e).B)
          dut.io.inB(e).poke(inBs(e).B)
          dut.io.inBRise(e).poke(inBRises(e).B)
          dut.io.inBFall(e).poke(inBFalls(e).B)
          dut.io.hostTxData(e).poke(txPushes(e).getOrElse(0).U)
        }
        dut.clock.step(1)
        if (lockedWrCycle) dut.io.wrEn.poke(false.B)
        stepEvAndEngines(ins.map(_.runEn), acts, ins)
      }
    }
  }
}
