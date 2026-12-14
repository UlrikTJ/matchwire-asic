package matchwire

import chisel3._
import chisel3.simulator.scalatest.ChiselSim
import org.scalatest.flatspec.AnyFlatSpec
import org.scalatest.matchers.should.Matchers
import scala.util.Random

class MatchWireUnitSpec extends AnyFlatSpec with ChiselSim with Matchers {
  import MatchWireDsl._
  import MatchWireSpec._

  behavior of "SyncFifo"

  it should "handle push, pop, simultaneous push+pop when full, and sticky flags" in {
    simulate(new SyncFifo(8, 4)) { dut =>
      dut.reset.poke(true.B); dut.clock.step(2); dut.reset.poke(false.B)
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

      // Clear sticky
      dut.io.clearSticky.poke(true.B); dut.clock.step(1); dut.io.clearSticky.poke(false.B)
      dut.io.overflow.expect(false.B)
    }
  }

  behavior of "TcamBank"

  it should "resolve lowest-index wildcard match in 1 cycle and enforce write lock" in {
    simulate(new TcamBank(16)) { dut =>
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
      dut.io.runEn.poke(true.B)
      dut.io.crcPoly.poke(0x1021.U)
      dut.io.crcInitOnes.poke(true.B)
      dut.io.crcXorout.poke(false.B)
      dut.io.msbFirst.poke(true.B)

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

  behavior of "Differential Fuzzing vs GoldenModel"

  it should "match GoldenModel cycle-by-cycle over 10,000 randomized cycles (1x16)" in {
    class BankPlusEngine extends Module {
      val io = IO(new Bundle {
        val runEn       = Input(Bool())
        val wrEn        = Input(Bool())
        val wrIdx       = Input(UInt(4.W))
        val wrData      = Input(UInt(RuleWidth.W))
        val inA         = Input(Bool())
        val inARise     = Input(Bool())
        val inAFall     = Input(Bool())
        val inB         = Input(Bool())
        val inBRise     = Input(Bool())
        val inBFall     = Input(Bool())
        val evIn        = Input(UInt(2.W))
        val hostTxPush  = Input(Bool())
        val hostTxData  = Input(UInt(8.W))
        val hostRxPop   = Input(Bool())
        val clearSticky = Input(Bool())
        val t0          = Input(UInt(16.W))
        val t1          = Input(UInt(16.W))
        val nCfg        = Input(UInt(4.W))
        val auxCfg      = Input(UInt(4.W))
        val constCfg    = Input(UInt(8.W))
        val msbFirst    = Input(Bool())
        val crcPoly     = Input(UInt(16.W))
        val crcInitOnes = Input(Bool())
        val crcXorout   = Input(Bool())
        val wdogLimit   = Input(UInt(16.W))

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

      val bank = Module(new TcamBank(16))
      val eng  = Module(new EngineDatapath(4))

      bank.io.liveKey := eng.io.liveKey
      bank.io.locked  := io.runEn
      bank.io.wrEn    := io.wrEn
      bank.io.wrIdx   := io.wrIdx
      bank.io.wrData  := io.wrData

      eng.io.runEn       := io.runEn
      eng.io.hit         := bank.io.hit
      eng.io.action      := bank.io.action
      eng.io.inA         := io.inA
      eng.io.inARise     := io.inARise
      eng.io.inAFall     := io.inAFall
      eng.io.inB         := io.inB
      eng.io.inBRise     := io.inBRise
      eng.io.inBFall     := io.inBFall
      eng.io.evIn        := io.evIn
      eng.io.t0          := io.t0
      eng.io.t1          := io.t1
      eng.io.nCfg        := io.nCfg
      eng.io.auxCfg      := io.auxCfg
      eng.io.constCfg    := io.constCfg
      eng.io.msbFirst    := io.msbFirst
      eng.io.crcPoly     := io.crcPoly
      eng.io.crcInitOnes := io.crcInitOnes
      eng.io.crcXorout   := io.crcXorout
      eng.io.wdogLimit   := io.wdogLimit
      eng.io.clearSticky := io.clearSticky
      eng.io.hostTxPush  := io.hostTxPush
      eng.io.hostTxData  := io.hostTxData
      eng.io.hostRxPop   := io.hostRxPop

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
      val rng = new Random(0x1337beefL)
      val rulesArr = Array.fill(16)((0, 0, false, 0))
      val gs = new GoldenModel.EngineState
      val gCfg = GoldenModel.GlobalCfg(fifoDepth = 4, crcPoly = 0x1021, crcInitOnes = true, crcXorout = true)

      def loadRandomProgram(): Unit = {
        dut.io.runEn.poke(false.B)
        dut.io.hostTxPush.poke(false.B)
        dut.io.hostRxPop.poke(false.B)
        dut.io.clearSticky.poke(false.B)
        for (i <- 0 until 16) {
          val stateV = rng.nextInt(4)
          val stateM = if (rng.nextBoolean()) 0x1f else 0x00
          val kv = stateV | (rng.nextInt(1 << 15) << 5)
          val km = stateM | (if (rng.nextInt(4) == 0) (1 << (5 + rng.nextInt(15))) else 0)
          val ns = rng.nextInt(4)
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
          dut.clock.step(1)
          GoldenModel.stepEngine(gs, None, GoldenModel.StepInputs(runEn = false), gCfg)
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
      for (cycle <- 0 until 10000) {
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
        val txPush = if (rng.nextInt(4) == 0) Some(rng.nextInt(256)) else None
        val rxPop  = rng.nextInt(4) == 0
        val clr    = rng.nextInt(50) == 0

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
        dut.io.txReady.expect((gs.txFifo.size < 4).B)
        dut.io.rxValid.expect(gs.rxFifo.nonEmpty.B)
        dut.io.fifoErr.expect(gs.fifoErr.B)
        dut.io.wdogFault.expect(gs.wdogFault.B)
        dut.io.stateOut.expect(gs.state.U)
        if (gs.rxFifo.nonEmpty) {
          dut.io.hostRxData.expect(gs.rxFifo.head.U)
        }

        val stepIn = GoldenModel.StepInputs(
          runEn = runEn, inA = inA, inARise = inARise, inAFall = inAFall,
          inB = inB, inBRise = inBRise, inBFall = inBFall, evIn = evIn,
          hostTxPush = txPush, hostRxPop = rxPop, clearSticky = clr
        )
        val liveKey = GoldenModel.computeLiveKey(gs, stepIn, gCfg)
        val act     = if (runEn && !gs.wdogFault) GoldenModel.matchBank(rulesArr, liveKey) else None

        dut.io.runEn.poke(runEn.B)
        dut.io.inA.poke(inA.B); dut.io.inARise.poke(inARise.B); dut.io.inAFall.poke(inAFall.B)
        dut.io.inB.poke(inB.B); dut.io.inBRise.poke(inBRise.B); dut.io.inBFall.poke(inBFall.B)
        dut.io.evIn.poke(evIn.U)
        dut.io.hostTxPush.poke(txPush.isDefined.B)
        dut.io.hostTxData.poke(txPush.getOrElse(0).U)
        dut.io.hostRxPop.poke(rxPop.B)
        dut.io.clearSticky.poke(clr.B)

        dut.clock.step(1)
        GoldenModel.stepEngine(gs, act, stepIn, gCfg)
      }
    }
  }
}
