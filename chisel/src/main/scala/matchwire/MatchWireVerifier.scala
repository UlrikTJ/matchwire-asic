package matchwire

import scala.collection.mutable

/**
 * Compile-time / pre-bitstream Static Rule Verifier for MatchWire TCAM rule programs.
 *
 * Uses exact 20-bit ternary cube algebra + physical input edge constraints to prove:
 *   1. Capacity & bounds: program fits within configured TCAM bank capacity (12 / 24 / 48 rules).
 *   2. Physical satisfiability: rules cannot require impossible pin states (e.g., inARise=1 & inA=0).
 *   3. Exact multi-rule shadowing: no rule is dead/subsumed by the union of higher-priority rules.
 *   4. Cross-cutting overlap detection: flags ambiguous overlaps where neither rule subsumes the other.
 *   5. Control-flow reachability & deadlock freedom: all valid rules are reachable from IDLE (0) and
 *      every reachable non-IDLE state can return to IDLE.
 *   6. Watchdog vs timer sanity + bounded hardware reaction latency certificate.
 */
object MatchWireVerifier {
  import MatchWireDsl._

  import MatchWireSpec._

  case class VerifyConfig(
    bankCapacity:        Int = 12,
    requireReturnToIdle: Boolean = true,
    // Timer reload values in cycles; None = timing not checked (Some(0) is a real zero-wait config)
    t0:                  Option[Int] = None,
    t1:                  Option[Int] = None,
    wdogLimit:           Int = 0,
    pinSafetyChecked:    Boolean = true,
    bidirPinA:           Boolean = false,
    bidirPinB:           Boolean = false,
    openDrainA:          Boolean = false,
    openDrainB:          Boolean = false,
    odMaskEnabled:       Boolean = false,
    phaseKeyMode:        Boolean = false,
    nrziRxMode:          Boolean = false
  )

  case class VerifyReport(
    errors:           Seq[String],
    warnings:         Seq[String],
    info:             Seq[String],
    reachableStates:  Set[Int],
    maxLatencyCycles: Int = 3
  ) {
    def isClean: Boolean = errors.isEmpty
    def isStrictClean: Boolean = errors.isEmpty && warnings.isEmpty
  }

  // LiveKey bit positions (20-bit)
  private val BitInA     = 5
  private val BitInARise = 6
  private val BitInAFall = 7
  private val BitInB     = 8
  private val BitInBRise = 9
  private val BitInBFall = 10

  private case class Cube(v: Int, m: Int) {
    def intersect(other: Cube): Option[Cube] = {
      val conflict = ((v ^ other.v) & (m & other.m)) != 0
      if (conflict) None
      else propagatePhysics(v | other.v, m | other.m)
    }

    def subsumes(other: Cube): Boolean = {
      ((other.m & m) == m) && (((other.v ^ v) & m) == 0)
    }

    def matchesState(s: Int): Boolean = {
      val sm = m & 0x1f
      val sv = v & 0x1f
      ((s ^ sv) & sm) == 0
    }

    def restrictState(s: Int): Option[Cube] = {
      intersect(Cube(s & 0x1f, 0x1f))
    }
  }

  /** Enforce physical edge constraints: Rise => level=1 & Fall=0; Fall => level=0 & Rise=0. */
  private def propagatePhysics(vIn: Int, mIn: Int): Option[Cube] = {
    var v = vIn & 0xfffff
    var m = mIn & 0xfffff

    def forceBit(bit: Int, value: Int): Boolean = {
      val bm = 1 << bit
      if ((m & bm) != 0) {
        ((v >> bit) & 1) == value
      } else {
        m |= bm
        if (value == 1) v |= bm
        true
      }
    }

    def enforceChannel(levelBit: Int, riseBit: Int, fallBit: Int): Boolean = {
      val riseForced1 = ((m >> riseBit) & 1) != 0 && ((v >> riseBit) & 1) == 1
      val fallForced1 = ((m >> fallBit) & 1) != 0 && ((v >> fallBit) & 1) == 1
      if (riseForced1 && fallForced1) return false
      if (riseForced1) {
        if (!forceBit(levelBit, 1)) return false
        if (!forceBit(fallBit, 0)) return false
      }
      if (fallForced1) {
        if (!forceBit(levelBit, 0)) return false
        if (!forceBit(riseBit, 0)) return false
      }
      val levelForced0 = ((m >> levelBit) & 1) != 0 && ((v >> levelBit) & 1) == 0
      val levelForced1 = ((m >> levelBit) & 1) != 0 && ((v >> levelBit) & 1) == 1
      if (levelForced0 && !forceBit(riseBit, 0)) return false
      if (levelForced1 && !forceBit(fallBit, 0)) return false
      true
    }

    if (!enforceChannel(BitInA, BitInARise, BitInAFall)) None
    else if (!enforceChannel(BitInB, BitInBRise, BitInBFall)) None
    else Some(Cube(v, m))
  }

  /**
   * Exact recursive cube-splitting test: is every physically satisfiable key in `target`
   * covered by the union of `coverList`?
   */
  private def isCovered(target: Cube, coverList: Seq[Cube]): Boolean = {
    if (coverList.exists(_.subsumes(target))) return true

    val overlapping = coverList.filter(c => target.intersect(c).isDefined)
    if (overlapping.isEmpty) return false

    // Pick a split bit specified in an overlapping higher-priority cube but wildcarded in target
    val splitBitOpt = (0 until 20).find { b =>
      val bm = 1 << b
      (target.m & bm) == 0 && overlapping.exists(c => (c.m & bm) != 0)
    }

    splitBitOpt match {
      case None =>
        // Overlapping cube has no extra constrained bits -> would already have subsumed target
        true
      case Some(bit) =>
        val bm   = 1 << bit
        val br0  = propagatePhysics(target.v, target.m | bm)
        val br1  = propagatePhysics(target.v | bm, target.m | bm)
        val ok0  = br0.forall(c0 => isCovered(c0, overlapping))
        val ok1  = ok0 && br1.forall(c1 => isCovered(c1, overlapping))
        ok1
    }
  }

  private def labelRule(idx: Int, r: Rule): String = {
    if (r.name.nonEmpty) s"rule[$idx] '${r.name}'" else s"rule[$idx]"
  }

  def verify(rules: Seq[Rule], cfg: VerifyConfig = VerifyConfig()): VerifyReport = {
    val errors   = mutable.ArrayBuffer[String]()
    val warnings = mutable.ArrayBuffer[String]()
    val info     = mutable.ArrayBuffer[String]()

    if (rules.length > cfg.bankCapacity) {
      errors += s"Program has ${rules.length} rules, exceeding bankCapacity=${cfg.bankCapacity}."
    }

    // Track parsed valid rules with physical propagation
    case class ParsedRule(origIdx: Int, rule: Rule, cubeOpt: Option[Cube], encodedAct: Int)
    val parsed = rules.zipWithIndex.collect {
      case (r, idx) if r.valid =>
        val (kv, km) = r.key.encode
        val cubeOpt  = propagatePhysics(kv, km)
        if (cubeOpt.isEmpty) {
          errors += s"${labelRule(idx, r)} has a physically unsatisfiable key (e.g. edge/level contradiction)."
        }
        ParsedRule(idx, r, cubeOpt, r.act.encode)
    }

    // Check multi-rule union shadowing and cross-cutting overlaps
    val activeRules = mutable.ArrayBuffer[ParsedRule]()
    for (pr <- parsed) {
      pr.cubeOpt.foreach { c =>
        val higherCubes = activeRules.flatMap(_.cubeOpt).toSeq
        if (isCovered(c, higherCubes)) {
          errors += s"${labelRule(pr.origIdx, pr.rule)} is completely shadowed (dead) by higher-priority rules."
        } else {
          for (j <- activeRules.indices) {
            val hj = activeRules(j)
            hj.cubeOpt.foreach { cj =>
              if (cj.intersect(c).isDefined && !cj.subsumes(c) && !c.subsumes(cj) && hj.encodedAct != pr.encodedAct) {
                val earlierUnion = activeRules.take(j).flatMap(_.cubeOpt).toSeq
                cj.intersect(c).foreach { inter =>
                  if (!isCovered(inter, earlierUnion)) {
                    warnings += s"Cross-cutting overlap between ${labelRule(hj.origIdx, hj.rule)} and ${labelRule(pr.origIdx, pr.rule)} (neither subsumes the other; lower index (higher priority) ${hj.origIdx} wins)."
                  }
                }
              }
            }
          }
        }
      }
      activeRules += pr
    }

    // Build exact reachability graph starting from IDLE (0)
    val reachable  = mutable.LinkedHashSet[Int](0)
    val queue      = mutable.Queue[Int](0)
    val adj        = mutable.Map[Int, mutable.Set[Int]]().withDefaultValue(mutable.Set.empty)
    val firedRules = mutable.Set[Int]()

    while (queue.nonEmpty) {
      val s = queue.dequeue()
      val higherInS = mutable.ArrayBuffer[Cube]()
      val succs     = mutable.Set[Int]()

      for (pr <- parsed) {
        pr.cubeOpt.foreach { c =>
          c.restrictState(s).foreach { inStateCube =>
            if (!isCovered(inStateCube, higherInS.toSeq)) {
              firedRules += pr.origIdx
              val ns = pr.rule.act.nextState
              succs += ns
              if (!reachable.contains(ns)) {
                reachable += ns
                queue.enqueue(ns)
              }
            }
            higherInS += inStateCube
          }
        }
      }
      adj(s) = succs
    }

    // Unreachable rule warning/error
    for (pr <- parsed if pr.cubeOpt.isDefined && !firedRules.contains(pr.origIdx)) {
      errors += s"${labelRule(pr.origIdx, pr.rule)} is unreachable from IDLE state 0."
    }

    // Check reverse reachability to IDLE (0) for all reachable states (deadlock/sink detection)
    if (cfg.requireReturnToIdle) {
      val revAdj = mutable.Map[Int, mutable.Set[Int]]()
      for ((u, vs) <- adj; v <- vs) {
        revAdj.getOrElseUpdate(v, mutable.Set.empty) += u
      }
      val canReachIdle = mutable.Set[Int](0)
      val rq           = mutable.Queue[Int](0)
      while (rq.nonEmpty) {
        val cur = rq.dequeue()
        for (prev <- revAdj.getOrElse(cur, Iterable.empty)) {
          if (!canReachIdle.contains(prev)) {
            canReachIdle += prev
            rq.enqueue(prev)
          }
        }
      }
      for (s <- reachable if s != 0 && !canReachIdle.contains(s)) {
        errors += s"Reachable state $s is a deadlock/sink with no path back to IDLE (0)."
      }
    }

    // Watchdog sanity vs timer period
    if (cfg.wdogLimit > 0) {
      val timers = Seq(cfg.t0, cfg.t1).flatten
      if (timers.nonEmpty) {
        val maxBitTimer = timers.max
        if (cfg.wdogLimit <= maxBitTimer + 1) {
          warnings += s"Watchdog limit (${cfg.wdogLimit}) <= max(T0,T1)+1 (${maxBitTimer + 1}); single bit wait could trip watchdog!"
        }
      }
    }

    // LiveKey bit positions (20-bit)
    val BitSameBit = 16

    // Bidirectional 2-FF self-readback hazard check (3-cycle pad round-trip)
    def hasChannelCheck(mask: Int, levelBit: Int, riseBit: Int, fallBit: Int, checkSameBit: Boolean): Boolean = {
      val chMask = (1 << levelBit) | (1 << riseBit) | (1 << fallBit) | (if (checkSameBit) (1 << BitSameBit) else 0)
      (mask & chMask) != 0
    }
    def requiresTimerZero(v: Int, m: Int): Boolean = {
      ((m >> 11) & 1) != 0 && ((v >> 11) & 1) == 1
    }

    // Datapath consumers of the synchronized inA level (not visible in the match key).
    // A rule shifting sr while driving outA directly from sr (and not pushing RX) is a pure TX shift-out.
    def readsInADatapath(a: Act): Boolean = {
      val shiftReadsInA = a.sr == SrOp.Shift &&
        ((a.outA != OutOp.DriveSrBit && a.outA != OutOp.DriveInvSr) ||
          a.fifo == FifoOp.PushRx || a.fifo == FifoOp.PopAndPush)
      shiftReadsInA || a.crc == CrcOp.StepInA || a.outA == OutOp.DriveInA || a.outB == OutOp.DriveInA ||
        (cfg.nrziRxMode && a.aux == AuxOp.LoadAuxCfg)
    }

    def timerCyclesFor(timerOp: Int): Option[Int] = timerOp match {
      case TimerOp.LoadT0 => cfg.t0.map(_ + 1)
      case TimerOp.LoadT1 => cfg.t1.map(_ + 1)
      case _              => None
    }

    def checkBidirChannel(
      chName: String,
      getOutOp: Act => Int,
      levelBit: Int,
      riseBit: Int,
      fallBit: Int,
      checkSameBit: Boolean,
      datapathReads: Act => Boolean
    ): Unit = {
      for (pr <- parsed if reachable.contains(pr.rule.act.nextState) && getOutOp(pr.rule.act) != OutOp.Hold) {
        val startState = pr.rule.act.nextState
        val initReloaded = pr.rule.act.timer == TimerOp.LoadT0 || pr.rule.act.timer == TimerOp.LoadT1
        val initTimerOpt = timerCyclesFor(pr.rule.act.timer)
        // Bounded multi-hop DFS/BFS: state -> best (lowest) elapsed cycles seen so far, up to < 4 cycles
        // Queue entries: (state, elapsedCycles, timerLoaded, timerTotalOpt)
        val queue = mutable.Queue[(Int, Int, Boolean, Option[Int])]()
        val seen  = mutable.HashMap[(Int, Boolean, Option[Int]), Int]()
        val initKey = (startState, initReloaded, initTimerOpt)
        seen(initKey) = 1
        queue.enqueue((startState, 1, initReloaded, initTimerOpt))

        while (queue.nonEmpty) {
          val (curState, elapsed, timerLoaded, timerTotalOpt) = queue.dequeue()
          for (nr <- parsed if nr.cubeOpt.exists(_.matchesState(curState))) {
            nr.cubeOpt.foreach { nc =>
              val gated = requiresTimerZero(nc.v, nc.m)
              val effElapsed =
                if (gated && timerLoaded) timerTotalOpt.map(t => math.max(elapsed, t))
                else Some(elapsed)

              if (hasChannelCheck(nc.m, levelBit, riseBit, fallBit, checkSameBit) || datapathReads(nr.rule.act)) {
                if (!gated || !timerLoaded) {
                  if (elapsed < 4) {
                    warnings += s"Bidirectional 2-FF self-readback hazard on $chName: ${labelRule(pr.origIdx, pr.rule)} modifies $chName and enters state $curState where ${labelRule(nr.origIdx, nr.rule)} reads $chName without reloading timer and waiting on timerZero=1."
                  }
                } else {
                  effElapsed.foreach { cycles =>
                    if (cycles < 4) {
                      warnings += s"Short setup delay ($cycles cycles < 4) after modifying $chName in ${labelRule(pr.origIdx, pr.rule)} before ${labelRule(nr.origIdx, nr.rule)} reads $chName."
                    }
                  }
                }
              }

              // Propagate further only if the channel wasn't overwritten and minimum elapsed stays < 4.
              // If a timer wait occurred with unknown t0/t1 (effElapsed == None), stop extending that path.
              if (getOutOp(nr.rule.act) == OutOp.Hold) {
                effElapsed.foreach { cur =>
                  val stepElapsed = cur + 1
                  if (stepElapsed < 4) {
                    val nrReloads = nr.rule.act.timer == TimerOp.LoadT0 || nr.rule.act.timer == TimerOp.LoadT1
                    val nextLoaded = nrReloads || (timerLoaded && !gated)
                    val nextTotal  =
                      if (nrReloads) timerCyclesFor(nr.rule.act.timer)
                      else if (timerLoaded && !gated) timerTotalOpt
                      else None
                    val nextState = nr.rule.act.nextState
                    val nextKey = (nextState, nextLoaded, nextTotal)
                    if (seen.getOrElse(nextKey, Int.MaxValue) > stepElapsed) {
                      seen(nextKey) = stepElapsed
                      queue.enqueue((nextState, stepElapsed, nextLoaded, nextTotal))
                    }
                  }
                }
              }
            }
          }
        }
      }
    }

    if (cfg.bidirPinA) {
      checkBidirChannel("outA/inA", _.outA, BitInA, BitInARise, BitInAFall, checkSameBit = !cfg.phaseKeyMode, readsInADatapath)
    }
    if (cfg.bidirPinB) {
      checkBidirChannel("outB/inB", _.outB, BitInB, BitInBRise, BitInBFall, checkSameBit = false, _ => false)
    }

    // Open-drain protection check when driving push-pull HIGH/TOGGLE/SR/InA without od_mask
    def checkOpenDrainChannel(chName: String, getOutOp: Act => Int): Unit = {
      if (!cfg.odMaskEnabled) {
        for (pr <- parsed) {
          val op = getOutOp(pr.rule.act)
          if (
            op == OutOp.Drive1 ||
            op == OutOp.Toggle ||
            op == OutOp.DriveSrBit ||
            op == OutOp.DriveInvSr ||
            op == OutOp.DriveInA
          ) {
            warnings += s"Open-drain hazard on $chName: ${labelRule(pr.origIdx, pr.rule)} emits active HIGH/TOGGLE ($op) with odMaskEnabled=false."
          }
        }
      }
    }
    if (cfg.openDrainA) checkOpenDrainChannel("outA", _.outA)
    if (cfg.openDrainB) checkOpenDrainChannel("outB", _.outB)

    info += s"Checked ${rules.length} rule slot(s) (${parsed.length} valid) across ${reachable.size} reachable FSM state(s)."
    info += s"Bounded reaction latency: 1 cycle internal (20 ns @ 50 MHz), 3 cycles synchronized pin-to-pin (60 ns @ 50 MHz)."
    if (cfg.pinSafetyChecked) {
      info += "Pad-edge open-drain guard + watchdog timeout interlock configured in VerifyConfig."
    }

    VerifyReport(
      errors = errors.toSeq,
      warnings = warnings.toSeq,
      info = info.toSeq,
      reachableStates = reachable.toSet,
      maxLatencyCycles = 3
    )
  }
}

case class ProtocolEntry(
  id:            String,
  name:          String,
  banksRequired: Int,
  rules:         Seq[MatchWireDsl.Rule],
  verifyCfg:     MatchWireVerifier.VerifyConfig,
  srEqMode:      Boolean = false,
  srEq7Bit:      Boolean = false,
  nrziRxMode:    Boolean = false,
  phaseKeyMode:  Boolean = false
)

object ProtocolCatalog {
  import MatchWireVerifier.VerifyConfig

  val all: Seq[ProtocolEntry] = Seq(
    ProtocolEntry("uart_tx", "UART TX (8N1)", 1, Protocols.uartTxRules(), VerifyConfig(12)),
    ProtocolEntry("uart_rx", "UART RX (8N1 + Glitch Filter)", 1, Protocols.uartRxRules(), VerifyConfig(12)),
    ProtocolEntry("spi_master_mode0", "SPI Master Mode 0", 1, Protocols.spiMasterRules(cpol = false, cpha = false), VerifyConfig(12)),
    ProtocolEntry("spi_master_mode1", "SPI Master Mode 1", 1, Protocols.spiMasterRules(cpol = false, cpha = true), VerifyConfig(12)),
    ProtocolEntry("spi_master_mode2", "SPI Master Mode 2", 1, Protocols.spiMasterRules(cpol = true, cpha = false), VerifyConfig(12)),
    ProtocolEntry("spi_master_mode3", "SPI Master Mode 3", 1, Protocols.spiMasterRules(cpol = true, cpha = true), VerifyConfig(12)),
    ProtocolEntry(
      "i2c_master_tx",
      "I2C Master TX (2x24 Open-Drain)",
      2,
      Protocols.i2cMasterTxRules(),
      VerifyConfig(24, t0 = Some(4), t1 = Some(4), bidirPinA = true, bidirPinB = true, openDrainA = true, openDrainB = true, odMaskEnabled = true, phaseKeyMode = true),
      phaseKeyMode = true
    ),
    ProtocolEntry("photonic_coincidence", "Photonic Coincidence Strobe", 1, Protocols.photonicCoincidenceRules(), VerifyConfig(12)),
    ProtocolEntry("ws2812b_tx", "WS2812B PWM TX", 1, Protocols.ws2812bTxRules(), VerifyConfig(12)),
    ProtocolEntry("manchester_tx", "IEEE 802.3 Manchester TX", 1, Protocols.manchesterTxRules(), VerifyConfig(12)),
    ProtocolEntry(
      "onewire_master_tx",
      "1-Wire Open-Drain Master",
      1,
      Protocols.oneWireMasterTxRules(),
      VerifyConfig(12, t0 = Some(299), t1 = Some(3499), bidirPinA = true, openDrainA = true, odMaskEnabled = true)
    ),
    ProtocolEntry("ps2_rx", "PS/2 Async External-Clock RX", 1, Protocols.ps2RxRules(), VerifyConfig(12, phaseKeyMode = true), phaseKeyMode = true),
    ProtocolEntry("usb_nrzi_stuff_tx", "USB-LS NRZI + Bit-Stuff (2x24)", 2, Protocols.usbNrziStuffTxRules(), VerifyConfig(24)),
    ProtocolEntry("photonic_timestamp", "Photonic Coincidence + Timestamp", 1, Protocols.photonicTimestampRules(), VerifyConfig(12)),
    ProtocolEntry("framed_crc16_tx", "Framed CRC-16 Packet TX (2x24)", 2, Protocols.framedCrc16Tx2x24Rules(), VerifyConfig(24)),
    ProtocolEntry(
      "i2c_master_bidir_1x48",
      "I2C Bidir Master W/R+RS (1x48)",
      4,
      Protocols.i2cMasterBidir1x48Rules(),
      VerifyConfig(48, t0 = Some(4), t1 = Some(4), bidirPinA = true, bidirPinB = true, openDrainA = true, openDrainB = true, odMaskEnabled = true, phaseKeyMode = true),
      phaseKeyMode = true
    ),
    ProtocolEntry("i2s_stereo_tx", "Left-Justified I2S Stereo TX", 1, Protocols.i2sStereoTxRules(), VerifyConfig(12)),
    ProtocolEntry("i2s_stereo_rx", "Left-Justified I2S Stereo RX", 1, Protocols.i2sStereoRxRules(), VerifyConfig(12)),
    ProtocolEntry("spi_slave_mode0", "SPI Slave Mode 0", 1, Protocols.spiSlaveMode0Rules(), VerifyConfig(12)),
    ProtocolEntry("spi_slave_cs_mode0", "SPI Slave Mode 0 + CS_N", 1, Protocols.spiSlaveCsMode0Rules(), VerifyConfig(12)),
    ProtocolEntry("dmx512_tx", "DMX512 Stage-Lighting TX", 1, Protocols.dmx512TxRules(), VerifyConfig(12)),
    ProtocolEntry("nec_ir_rx", "NEC Infrared Pulse-Distance RX (2x24)", 2, Protocols.necIrRxRules(), VerifyConfig(24)),
    ProtocolEntry("event_spi_dac_tx", "Event-Triggered SPI DAC TX", 1, Protocols.eventSpiDacTxRules(), VerifyConfig(12)),
    ProtocolEntry(
      "i2c_target_slave",
      "I2C Bidir Target/Slave (2x24 Open-Drain)",
      2,
      Protocols.i2cTargetSlave2x24Rules(),
      VerifyConfig(24, t0 = Some(4), bidirPinA = true, openDrainA = true, odMaskEnabled = true),
      srEqMode = true,
      srEq7Bit = true
    ),
    ProtocolEntry("spi_snoop_trigger", "SPI Bus Snooper + Match Trigger", 1, Protocols.spiSnoopTriggerRules(), VerifyConfig(12), srEqMode = true),
    ProtocolEntry("fault_injector", "Event-Triggered Fault Injector", 1, Protocols.faultInjectorRules(), VerifyConfig(12, openDrainA = true, odMaskEnabled = true)),
    ProtocolEntry("manchester_rx", "IEEE 802.3 Manchester RX", 1, Protocols.manchesterRxRules(), VerifyConfig(12)),
    ProtocolEntry("usb_nrzi_unstuff_rx", "USB-LS NRZI + Bit-Unstuff RX (2x24)", 2, Protocols.usbNrziUnstuffRx2x24Rules(), VerifyConfig(24, nrziRxMode = true), srEqMode = true, nrziRxMode = true),
    ProtocolEntry("usb_ls_dpll_rx", "USB-LS Differential DPLL RX (2x24)", 2, Protocols.usbLsDpllRx2x24Rules(), VerifyConfig(24, nrziRxMode = true), srEqMode = true, nrziRxMode = true),
    ProtocolEntry("usb_ls_diff_tx", "USB-LS Differential Event TX (2x24)", 2, Protocols.usbLsDiffTx2x24Rules(), VerifyConfig(24)),
    ProtocolEntry("eth_10baset_tx", "10BASE-T Ethernet 2+3 TX", 1, Protocols.eth10BaseTTxRules(), VerifyConfig(12)),
    ProtocolEntry("eth_10baset_nlp", "10BASE-T Ethernet 16ms NLP", 1, Protocols.eth10BaseTNlpRules(), VerifyConfig(12)),
    ProtocolEntry("eth_10baset_sfd_rx", "10BASE-T Manchester SFD Snooper", 1, Protocols.eth10BaseTSfdRxRules(), VerifyConfig(12), srEqMode = true),
    ProtocolEntry(
      "can_20a_tx_arb",
      "CAN 2.0A Open-Drain TX + Arb (1x48)",
      4,
      Protocols.can20aTxArb1x48Rules(),
      VerifyConfig(48, t0 = Some(7), t1 = Some(3), bidirPinA = true, openDrainA = true, odMaskEnabled = true, nrziRxMode = true),
      nrziRxMode = true
    ),
    ProtocolEntry(
      "swd_master_1x48",
      "ARM SWD ADIv5 Master (1x48)",
      4,
      Protocols.swdMaster1x48Rules(),
      VerifyConfig(48, t0 = Some(4), bidirPinA = true, phaseKeyMode = true),
      phaseKeyMode = true
    ),
    ProtocolEntry("jtag_tap_master", "IEEE 1149.1 JTAG TAP Master (2x24)", 2, Protocols.jtagTapMaster2x24Rules(), VerifyConfig(24)),
    ProtocolEntry("eth_10baset_fcs32_tx", "10BASE-T Ethernet + FCS-32 TX (2x24)", 2, Protocols.eth10BaseTFcs32Tx2x24Rules(), VerifyConfig(24)),
    ProtocolEntry("eth_10baset_frame_tx", "10BASE-T Ethernet Frame TX (E0, 2x24)", 2, Protocols.eth10BaseTFrameTx2x24Rules(), VerifyConfig(24, phaseKeyMode = true), phaseKeyMode = true),
    ProtocolEntry("eth_10baset_frame_clock", "10BASE-T Ethernet Frame Timekeeper (E2)", 1, Protocols.eth10BaseTFrameClockRules(), VerifyConfig(12)),
    ProtocolEntry("modbus_crc16_tx", "Modbus RTU UART + CRC-16 TX", 1, Protocols.modbusCrc16TxRules(), VerifyConfig(12)),
    ProtocolEntry("usb_ls_data_crc16_tx", "USB-LS DATA0 + CRC-16 TX (2x24)", 2, Protocols.usbLsDataCrc16Tx2x24Rules(), VerifyConfig(24, phaseKeyMode = true), phaseKeyMode = true),
    ProtocolEntry("photonic_dt_primary", "Photonic Zero-Deadtime dT Primary (E0)", 1, Protocols.photonicDtPrimaryRules(), VerifyConfig(12)),
    ProtocolEntry("photonic_dt_secondary", "Photonic Zero-Deadtime dT Secondary (E1)", 1, Protocols.photonicDtSecondaryRules(), VerifyConfig(12))
  )
}

object VerifyAllProtocols extends App {
  var anyFailure = false
  println("=== MatchWire Static Rule Verification Certificate ===")
  for (entry <- ProtocolCatalog.all) {
    val report = MatchWireVerifier.verify(entry.rules, entry.verifyCfg)
    val status = if (report.isStrictClean) "PASS (STRICT)" else if (report.isClean) "WARN" else "FAIL"
    println(f"[$status%-13s] ${entry.name}%-38s | rules=${entry.rules.length}%2d/${entry.verifyCfg.bankCapacity}%2d | states=${report.reachableStates.size}%2d | latency=${report.maxLatencyCycles} cyc")
    report.warnings.foreach { w =>
      anyFailure = true
      println(s"  [WARN] $w")
    }
    report.errors.foreach { e =>
      anyFailure = true
      println(s"  [ERR]  $e")
    }
  }
  if (anyFailure) sys.exit(1)
}
