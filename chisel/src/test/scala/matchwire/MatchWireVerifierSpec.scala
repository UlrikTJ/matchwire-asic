package matchwire

import org.scalatest.flatspec.AnyFlatSpec
import org.scalatest.matchers.should.Matchers

class MatchWireVerifierSpec extends AnyFlatSpec with Matchers {
  import MatchWireDsl._
  import MatchWireSpec._
  import MatchWireVerifier._

  behavior of "MatchWireVerifier"

  it should "prove every built-in protocol cleanly passes without errors or warnings" in {
    val checks = ProtocolCatalog.all.map(e => (e.name, e.rules, e.verifyCfg)) :+
      ("I2C Master TX (Raw 2x24)", Protocols.i2cMasterTxRules(), VerifyConfig(24))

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
    // Single-rule shadowing: more general rule at higher priority shadows specific rule below
    val singleShadow = Seq(
      Rule(Key(state = Some(0)), Act(0), name = "general_idle"),
      Rule(Key(state = Some(0), txValid = Some(1)), Act(1), name = "dead_specific"),
      Rule(Key(state = Some(1), timerZero = Some(1)), Act(0), name = "ret_idle")
    )
    val rSingle = MatchWireVerifier.verify(singleShadow)
    rSingle.isClean should be (false)
    rSingle.errors.exists(_.contains("dead_specific")) should be (true)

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

    val fallback = Seq(
      Rule(Key(state = Some(0), inA = Some(1), timerZero = Some(1)), Act(1, outA = OutOp.Drive1), name = "specific"),
      Rule(Key(state = Some(0)), Act(0, outA = OutOp.Drive0), name = "fallback"),
      Rule(Key(state = Some(1), timerZero = Some(1)), Act(0), name = "done")
    )
    val rClean = MatchWireVerifier.verify(fallback)
    rClean.isStrictClean should be (true)
    rClean.warnings shouldBe empty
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

  it should "flag bidirectional readback when timer is not reloaded and catch all active-HIGH open-drain ops" in {
    val noReload = Seq(
      Rule(Key(state = Some(0), txValid = Some(1)), Act(1, outA = OutOp.HiZ, timer = TimerOp.AutoDec), name = "release_no_reload"),
      Rule(Key(state = Some(1), timerZero = Some(1), inA = Some(1)), Act(0, outA = OutOp.Drive0), name = "sample_no_wait")
    )
    val rNoReload = MatchWireVerifier.verify(noReload, VerifyConfig(12, t0 = Some(5), bidirPinA = true))
    rNoReload.warnings.exists(_.contains("2-FF self-readback hazard on outA/inA")) should be (true)

    for (op <- Seq(OutOp.DriveSrBit, OutOp.DriveInvSr, OutOp.DriveInA)) {
      val odRules = Seq(
        Rule(Key(state = Some(0), txValid = Some(1)), Act(1, outA = op), name = s"active_op_$op"),
        Rule(Key(state = Some(1)), Act(0, outA = OutOp.Drive0), name = "ret")
      )
      val rOd = MatchWireVerifier.verify(odRules, VerifyConfig(12, openDrainA = true, odMaskEnabled = false))
      withClue(s"Expected open-drain warning for op=$op: ") {
        rOd.warnings.exists(_.contains("Open-drain hazard on outA")) should be (true)
      }
    }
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

    // 3. Disable odMaskEnabled on an open-drain protocol that drives a 1 -> open-drain guard warning
    val drivesHigh = Seq(
      Rule(Key(state = Some(0), txValid = Some(1)), Act(1, outA = OutOp.Drive0, outB = OutOp.Drive0, timer = TimerOp.LoadT0), name = "od_low"),
      Rule(Key(state = Some(0)), Act(0, outA = OutOp.HiZ, outB = OutOp.HiZ), name = "od_idle"),
      Rule(Key(state = Some(1), timerZero = Some(1)), Act(0, outA = OutOp.Drive1, outB = OutOp.Drive1), name = "od_high")
    )
    val rI2cOd = MatchWireVerifier.verify(
      drivesHigh,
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

    // 8. Mutate CAN 2.0A to drive push-pull HIGH without odMask -> Open-drain hazard warning
    val canBadOd = Protocols.can20aTxArb1x48Rules().map { r =>
      if (r.name == "can_drive_rec") r.copy(act = r.act.copy(outA = OutOp.Drive1))
      else r
    }
    val rCanOd = MatchWireVerifier.verify(
      canBadOd,
      VerifyConfig(48, t0 = Some(7), t1 = Some(3), bidirPinA = true, openDrainA = true, odMaskEnabled = false)
    )
    rCanOd.warnings.exists(_.contains("Open-drain hazard")) should be (true)

    // 9. Mutate CAN 2.0A to drop timerZero=1 before arbitration readback -> 2-FF self-readback hazard
    val canNoSync = Protocols.can20aTxArb1x48Rules().map { r =>
      if (r.name == "can_rec_arb_lost") r.copy(key = r.key.copy(timerZero = None))
      else r
    }
    val rCanRace = MatchWireVerifier.verify(
      canNoSync,
      VerifyConfig(48, t0 = Some(7), t1 = Some(3), bidirPinA = true, openDrainA = true, odMaskEnabled = true)
    )
    rCanRace.warnings.exists(_.contains("2-FF self-readback hazard on outA/inA")) should be (true)
  }

  it should "reject injected mutations programmatically across all 43 catalog protocols" in {
    for (entry <- ProtocolCatalog.all) {
      val cfg = entry.verifyCfg
      // 1. Capacity overflow mutation: pad past bankCapacity
      val overCap = entry.rules ++ Seq.fill(cfg.bankCapacity + 1 - entry.rules.length)(Rule(Key(state = Some(31)), Act(0)))
      val rCap    = MatchWireVerifier.verify(overCap, cfg)
      withClue(s"${entry.id} overflow: ") { rCap.isClean should be (false) }

      // 2. Shadowing mutation: duplicate head rule right below itself
      val dupShadow = Seq(entry.rules.head, entry.rules.head.copy(name = "mut_dup_shadow")) ++ entry.rules.tail.take(math.max(0, cfg.bankCapacity - 2))
      val rShad     = MatchWireVerifier.verify(dupShadow, cfg)
      withClue(s"${entry.id} shadow: ") { rShad.isClean should be (false) }

      // 3. Deadlock sink mutation: prepend entry from state 0 into trapped state 30 so catch-all rules don't shadow it
      if (entry.rules.length + 2 <= cfg.bankCapacity) {
        val withSink = Seq(Rule(Key(state = Some(0), evIn = Some(3)), Act(30), name = "mut_enter_sink")) ++
          entry.rules ++
          Seq(Rule(Key(state = Some(30)), Act(30), name = "mut_deadlock_sink"))
        val rSink = MatchWireVerifier.verify(withSink, cfg)
        withClue(s"${entry.id} deadlock sink: ") {
          rSink.isClean should be (false)
          rSink.errors.exists(_.contains("deadlock/sink")) should be (true)
        }
      }

      // 4. Open-drain mutation on all openDrainA protocols
      if (cfg.openDrainA) {
        val odMut = entry.rules.map(r => if (r.act.outA == OutOp.HiZ) r.copy(act = r.act.copy(outA = OutOp.Drive1)) else r)
        val rOd   = MatchWireVerifier.verify(odMut, cfg.copy(odMaskEnabled = false))
        withClue(s"${entry.id} od_mut: ") {
          rOd.warnings.exists(_.contains("Open-drain hazard on outA")) should be (true)
        }
      }
    }
  }

  behavior of "MatchWireVerifier stateMask wildcard support"

  it should "prove stateMask rules cover multi-state blocks and catch redundant lower rules" in {
    val cleanRules = Seq(
      Rule(Key(state = Some(0), txValid = Some(1)), Act(4), name = "start_a"),
      Rule(Key(state = Some(4), stateMask = Some(0x1c), inBFall = Some(1)), Act(0), name = "abort_4_to_7"),
      Rule(Key(state = Some(4), inBFall = Some(0), timerZero = Some(1)), Act(5), name = "s4_to_s5"),
      Rule(Key(state = Some(5), inBFall = Some(0), timerZero = Some(1)), Act(6), name = "s5_to_s6"),
      Rule(Key(state = Some(6), inBFall = Some(0), timerZero = Some(1)), Act(7), name = "s6_to_s7"),
      Rule(Key(state = Some(7), inBFall = Some(0), timerZero = Some(1)), Act(0), name = "s7_to_idle")
    )
    val rClean = MatchWireVerifier.verify(cleanRules, VerifyConfig(12))
    rClean.isStrictClean should be (true)
    rClean.reachableStates should be (Set(0, 4, 5, 6, 7))

    val shadowed = cleanRules :+ Rule(Key(state = Some(5), inBFall = Some(1)), Act(0), name = "dead_s5_abort")
    val rShadowed = MatchWireVerifier.verify(shadowed, VerifyConfig(12))
    rShadowed.isClean should be (false)
    rShadowed.errors.exists(_.contains("dead_s5_abort")) should be (true)
  }

  it should "have exactly one engine setup entry per catalog protocol, with values that fit the registers" in {
    ProtocolSetup.byId.keySet should be (ProtocolCatalog.all.map(_.id).toSet)
    for ((id, setup) <- ProtocolSetup.byId) {
      withClue(s"$id: ") {
        setup.nCfg.forall(v => v >= 0 && v <= 15) should be (true)
        setup.auxCfg.forall(v => v >= 0 && v <= 15) should be (true)
        setup.constCfg.forall(v => v >= 0 && v <= 0xff) should be (true)
        setup.crcPoly.forall(v => v >= 0 && v <= 0xffff) should be (true)
        setup.crcCtrl.forall(v => v >= 0 && v <= 0x0f) should be (true)
      }
    }
    for (id <- Seq("usb_nrzi_unstuff_rx", "usb_ls_dpll_rx")) {
      val entry = ProtocolCatalog.all.find(_.id == id).get
      entry.srEqMode should be (true)
      entry.nrziRxMode should be (true)
    }
  }

  it should "detect multi-hop, sameBit, and nrziRxMode LoadAuxCfg 2-FF self-readback hazards" in {
    // 1. Multi-hop (< 4 cycles across an intermediate Hold state with no timer wait)
    val multiHop = Seq(
      Rule(Key(state = Some(0), txValid = Some(1)), Act(1, outA = OutOp.HiZ), name = "release"),
      Rule(Key(state = Some(1)), Act(2), name = "hop"),
      Rule(Key(state = Some(2), inA = Some(1)), Act(0), name = "read_early")
    )
    val rHop = MatchWireVerifier.verify(multiHop, VerifyConfig(12, bidirPinA = true))
    rHop.warnings.exists(_.contains("2-FF self-readback hazard on outA/inA")) should be (true)

    // 2. sameBit (Key[16]) readback with phaseKeyMode = false
    val sameBitRules = Seq(
      Rule(Key(state = Some(0), txValid = Some(1)), Act(1, outA = OutOp.HiZ), name = "release"),
      Rule(Key(state = Some(1), sameBit = Some(1)), Act(0), name = "read_same")
    )
    val rSame = MatchWireVerifier.verify(sameBitRules, VerifyConfig(12, bidirPinA = true, phaseKeyMode = false))
    rSame.warnings.exists(_.contains("2-FF self-readback hazard on outA/inA")) should be (true)
    val rPhase = MatchWireVerifier.verify(sameBitRules, VerifyConfig(12, bidirPinA = true, phaseKeyMode = true))
    rPhase.warnings.exists(_.contains("2-FF self-readback hazard on outA/inA")) should be (false)

    // 3. nrziRxMode + AuxOp.LoadAuxCfg snapshots inA into lastSampledBit
    val nrziAuxRules = Seq(
      Rule(Key(state = Some(0), txValid = Some(1)), Act(1, outA = OutOp.HiZ), name = "release"),
      Rule(Key(state = Some(1)), Act(0, aux = AuxOp.LoadAuxCfg), name = "seed_last")
    )
    val rNrzi = MatchWireVerifier.verify(nrziAuxRules, VerifyConfig(12, bidirPinA = true, nrziRxMode = true))
    rNrzi.warnings.exists(_.contains("2-FF self-readback hazard on outA/inA")) should be (true)
  }
}
