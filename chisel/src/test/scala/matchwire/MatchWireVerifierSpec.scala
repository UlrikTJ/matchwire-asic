package matchwire

import org.scalatest.flatspec.AnyFlatSpec
import org.scalatest.matchers.should.Matchers

class MatchWireVerifierSpec extends AnyFlatSpec with Matchers {
  import MatchWireDsl._
  import MatchWireSpec._
  import MatchWireVerifier._

  behavior of "MatchWireVerifier"

  it should "prove every built-in protocol cleanly passes without errors or warnings" in {
    val checks = Seq(
      ("UART TX", Protocols.uartTxRules(), VerifyConfig(12)),
      ("UART RX", Protocols.uartRxRules(), VerifyConfig(12)),
      ("SPI Mode 0", Protocols.spiMasterRules(mode3 = false), VerifyConfig(12)),
      ("SPI Mode 3", Protocols.spiMasterRules(mode3 = true), VerifyConfig(12)),
      ("I2C Master TX (2x24)", Protocols.i2cMasterTxRules(), VerifyConfig(24)),
      ("Photonic Coincidence", Protocols.photonicCoincidenceRules(), VerifyConfig(12)),
      ("WS2812B TX", Protocols.ws2812bTxRules(), VerifyConfig(12)),
      ("Manchester TX", Protocols.manchesterTxRules(), VerifyConfig(12)),
      ("1-Wire Master TX", Protocols.oneWireMasterTxRules(), VerifyConfig(12, bidirPinA = true, openDrainA = true, odMaskEnabled = true)),
      ("PS/2 RX", Protocols.ps2RxRules(), VerifyConfig(12)),
      ("USB-LS NRZI+Stuff TX (2x24)", Protocols.usbNrziStuffTxRules(), VerifyConfig(24)),
      ("Photonic Timestamp", Protocols.photonicTimestampRules(), VerifyConfig(12)),
      ("Framed CRC-16 Packet TX (2x24)", Protocols.framedCrc16Tx2x24Rules(), VerifyConfig(24)),
      ("I2C Master TX (Bidir + OD Checked)", Protocols.i2cMasterTxRules(), VerifyConfig(24, t0 = Some(4), t1 = Some(4), bidirPinA = true, bidirPinB = true, openDrainA = true, openDrainB = true, odMaskEnabled = true)),
      ("I2C Bidir Master W/R+RS (1x48)", Protocols.i2cMasterBidir1x48Rules(), VerifyConfig(48, t0 = Some(4), t1 = Some(4), bidirPinA = true, bidirPinB = true, openDrainA = true, openDrainB = true, odMaskEnabled = true)),
      ("I2S Stereo Audio TX", Protocols.i2sStereoTxRules(), VerifyConfig(12)),
      ("SPI Slave Mode 0", Protocols.spiSlaveMode0Rules(), VerifyConfig(12)),
      ("DMX512 TX", Protocols.dmx512TxRules(), VerifyConfig(12)),
      ("NEC IR RX", Protocols.necIrRxRules(), VerifyConfig(12)),
      ("Event-Triggered SPI DAC TX", Protocols.eventSpiDacTxRules(), VerifyConfig(12))
    )

    for ((label, rules, cfg) <- checks) {
      val report = MatchWireVerifier.verify(rules, cfg)
      withClue(s"$label errors=${report.errors} warnings=${report.warnings}: ") {
        report.errors shouldBe empty
        report.warnings shouldBe empty
        report.reachableStates should contain (0)
      }
    }
  }

  it should "detect bank capacity overflow" in {
    val rules = Seq.fill(13)(Rule(Key(state = Some(0)), Act(0)))
    val report = MatchWireVerifier.verify(rules, VerifyConfig(bankCapacity = 12))
    report.isClean should be (false)
    report.errors.exists(_.contains("exceeding bankCapacity=12")) should be (true)
  }

  it should "detect physically unsatisfiable edge+level keys" in {
    val badRise = Seq(Rule(Key(state = Some(0), inARise = Some(1), inA = Some(0)), Act(0), name = "bad_rise"))
    val r1 = MatchWireVerifier.verify(badRise)
    r1.isClean should be (false)
    r1.errors.exists(_.contains("physically unsatisfiable")) should be (true)

    val bothEdges = Seq(Rule(Key(state = Some(0), inBRise = Some(1), inBFall = Some(1)), Act(0), name = "both_edges"))
    val r2 = MatchWireVerifier.verify(bothEdges)
    r2.isClean should be (false)
    r2.errors.exists(_.contains("physically unsatisfiable")) should be (true)
  }

  it should "detect single-rule shadowing and multi-rule union shadowing" in {
    // Multi-rule union: txValid=1 and txValid=0 together cover all of IDLE (0) before fallback
    val unionShadow = Seq(
      Rule(Key(state = Some(0), txValid = Some(1)), Act(1), name = "branch_tx1"),
      Rule(Key(state = Some(0), txValid = Some(0)), Act(0), name = "branch_tx0"),
      Rule(Key(state = Some(0)), Act(0), name = "dead_fallback"),
      Rule(Key(state = Some(1), timerZero = Some(1)), Act(0), name = "ret_idle")
    )
    val report = MatchWireVerifier.verify(unionShadow)
    report.isClean should be (false)
    report.errors.exists(_.contains("dead_fallback")) should be (true)
  }

  it should "flag ambiguous cross-cutting overlaps while allowing intentional priority fallbacks" in {
    val ambig = Seq(
      Rule(Key(state = Some(0), inA = Some(1)), Act(1, outA = OutOp.Drive1), name = "check_a"),
      Rule(Key(state = Some(0), timerZero = Some(1)), Act(0, outA = OutOp.Drive0), name = "check_timer"),
      Rule(Key(state = Some(1), timerZero = Some(1)), Act(0), name = "done")
    )
    val report = MatchWireVerifier.verify(ambig)
    report.isClean should be (true)
    report.warnings.exists(_.contains("Cross-cutting overlap")) should be (true)
  }

  it should "detect unreachable rules and deadlock sink states" in {
    val buggy = Seq(
      Rule(Key(state = Some(0), txValid = Some(1)), Act(1), name = "go_state1"),
      Rule(Key(state = Some(1), inA = Some(1)), Act(1), name = "trap_loop"), // cannot return to IDLE!
      Rule(Key(state = Some(9)), Act(0), name = "unreachable_rule")          // state 9 never reached
    )
    val report = MatchWireVerifier.verify(buggy)
    report.isClean should be (false)
    report.errors.exists(_.contains("deadlock/sink")) should be (true)
    report.errors.exists(_.contains("unreachable_rule")) should be (true)
  }

  it should "flag 2-FF bidirectional self-readback hazards and unmasked open-drain Drive1" in {
    val buggyI2c = Seq(
      Rule(Key(state = Some(0), txValid = Some(1)), Act(1, outB = OutOp.Drive1), name = "release_scl"),
      Rule(Key(state = Some(1), inB = Some(1)), Act(0, outB = OutOp.Drive0), name = "immediate_sample")
    )
    val r1 = MatchWireVerifier.verify(buggyI2c, VerifyConfig(16, bidirPinB = true, openDrainB = true, odMaskEnabled = false))
    r1.warnings.exists(_.contains("2-FF self-readback hazard")) should be (true)
    r1.warnings.exists(_.contains("Open-drain hazard")) should be (true)
  }

  it should "flag zero-length timer waits (t = Some(0)) before a bidirectional readback" in {
    val rules = Seq(
      Rule(Key(state = Some(0), txValid = Some(1)), Act(1, outA = OutOp.Drive1, timer = TimerOp.LoadT1), name = "release_sda"),
      Rule(Key(state = Some(1), timerZero = Some(1), inA = Some(1)), Act(0, outA = OutOp.Drive0), name = "sample_sda")
    )
    val zeroWait = MatchWireVerifier.verify(rules, VerifyConfig(12, t1 = Some(0), bidirPinA = true))
    zeroWait.warnings.exists(_.contains("Short setup delay (1 cycles")) should be (true)

    val unchecked = MatchWireVerifier.verify(rules, VerifyConfig(12, bidirPinA = true))
    unchecked.warnings.exists(_.contains("Short setup delay")) should be (false)
  }

  it should "treat datapath Shift of inA as a bidirectional readback" in {
    val rules = Seq(
      Rule(Key(state = Some(0), txValid = Some(1)), Act(1, outA = OutOp.Drive1), name = "release_bus"),
      Rule(Key(state = Some(1)), Act(0, sr = SrOp.Shift, fifo = FifoOp.PushRx), name = "ungated_presence_sample")
    )
    val r = MatchWireVerifier.verify(rules, VerifyConfig(12, bidirPinA = true))
    r.warnings.exists(w => w.contains("2-FF self-readback hazard on outA/inA") && w.contains("ungated_presence_sample")) should be (true)
  }

  behavior of "MatchWireVerifier negative mutation suite on production protocols"

  it should "catch rule-priority shadowing, missing wait timers, deadlock sinks, and watchdog misconfigs on mutated real protocols" in {
    // 1. Mutate UART TX by moving generic IDLE fallback above txValid=1 rule -> shadows uart_tx_start!
    val uart = Protocols.uartTxRules()
    val mutatedUartShadow = Seq(uart(1), uart(0)) ++ uart.drop(2)
    val rUart = MatchWireVerifier.verify(mutatedUartShadow, VerifyConfig(12))
    rUart.isClean should be (false)
    rUart.errors.exists(_.contains("uart_tx_start")) should be (true)

    // 2. Mutate I2C 1x48 to drop timerZero=1 on TX_ACK_WAIT_SCL -> 2-FF self-readback hazard
    val i2c = Protocols.i2cMasterBidir1x48Rules()
    val i2cNoSyncWait = i2c.map { r =>
      if (r.name == "bi2c_tx_scl_high") r.copy(key = r.key.copy(timerZero = None))
      else r
    }
    val rI2cRace = MatchWireVerifier.verify(
      i2cNoSyncWait,
      VerifyConfig(48, t0 = Some(4), t1 = Some(4), bidirPinA = true, bidirPinB = true, openDrainA = true, openDrainB = true, odMaskEnabled = true)
    )
    rI2cRace.isStrictClean should be (false)
    rI2cRace.warnings.exists(_.contains("2-FF self-readback hazard on outB/inB")) should be (true)

    // 3. Disable odMaskEnabled on open-drain Drive1 protocol -> open-drain guard warning
    val rI2cOd = MatchWireVerifier.verify(
      Protocols.i2cMasterTxRules(),
      VerifyConfig(24, t0 = Some(4), t1 = Some(4), bidirPinA = true, bidirPinB = true, openDrainA = true, openDrainB = true, odMaskEnabled = false)
    )
    rI2cOd.warnings.exists(_.contains("Open-drain hazard")) should be (true)

    // 4. Mutate 1-Wire with too-tight watchdog limit -> premature trip warning
    val rWdog = MatchWireVerifier.verify(
      Protocols.oneWireMasterTxRules(),
      VerifyConfig(12, t0 = Some(20), t1 = Some(4), wdogLimit = 10, bidirPinA = true, openDrainA = true, odMaskEnabled = true)
    )
    rWdog.warnings.exists(_.contains("Watchdog limit")) should be (true)

    // 5. Mutate USB-LS by severing EOP return to IDLE -> deadlock sink error
    val usbDeadlock = Protocols.usbNrziStuffTxRules().map { r =>
      if (r.name == "usb_eop_done") r.copy(act = r.act.copy(nextState = 8))
      else r
    }
    val rUsb = MatchWireVerifier.verify(usbDeadlock, VerifyConfig(24))
    rUsb.isClean should be (false)
    rUsb.errors.exists(_.contains("deadlock/sink")) should be (true)

    // 6. Mutate Photonic Coincidence by planting physically impossible simultaneous Rise+Fall on inA
    val ptBad = Protocols.photonicCoincidenceRules().updated(
      0,
      Rule(Key(state = Some(0), inARise = Some(1), inAFall = Some(1)), Act(3), name = "impossible_edge")
    )
    val rPt = MatchWireVerifier.verify(ptBad, VerifyConfig(12))
    rPt.isClean should be (false)
    rPt.errors.exists(_.contains("physically unsatisfiable")) should be (true)

    // 7. Mutate Framed CRC-16 onto wrong 1x12 bank capacity -> capacity overflow error
    val rCap = MatchWireVerifier.verify(Protocols.framedCrc16Tx2x24Rules(), VerifyConfig(12))
    rCap.isClean should be (false)
    rCap.errors.exists(_.contains("exceeding bankCapacity=12")) should be (true)
  }
}
