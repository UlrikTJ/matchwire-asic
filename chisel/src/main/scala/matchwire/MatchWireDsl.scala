package matchwire

/**
 * Scala pattern-matching DSL for MatchWire TCAM rules and Host SPI programming frames.
 */
object MatchWireDsl {
  import MatchWireSpec._

  case class Key(
    state:     Option[Int] = None,
    stateMask: Option[Int] = None,
    inA:       Option[Int] = None,
    inARise:   Option[Int] = None,
    inAFall:   Option[Int] = None,
    inB:       Option[Int] = None,
    inBRise:   Option[Int] = None,
    inBFall:   Option[Int] = None,
    timerZero: Option[Int] = None,
    cntZero:   Option[Int] = None,
    txValid:   Option[Int] = None,
    rxReady:   Option[Int] = None,
    srBit:     Option[Int] = None,
    sameBit:   Option[Int] = None,
    auxZero:   Option[Int] = None,
    evIn:      Option[Int] = None,
    evInMask:  Option[Int] = None
  ) {
    def encode: (Int, Int) = {
      var v = 0
      var m = 0

      def putField(shift: Int, width: Int, opt: Option[Int]): Unit = opt.foreach { x =>
        val mask = (1 << width) - 1
        require((x & ~mask) == 0, s"Value $x out of range for $width-bit field")
        v |= (x & mask) << shift
        m |= mask << shift
      }

      require(state.isDefined || stateMask.isEmpty, "stateMask requires state to be set")
      state.foreach { s =>
        val sm = stateMask.getOrElse(0x1f)
        require((s & ~0x1f) == 0, s"Value $s out of range for 5-bit state")
        require((sm & ~0x1f) == 0, s"Mask $sm out of range for 5-bit stateMask")
        v |= (s & sm)
        m |= sm
      }
      putField(5, 1, inA)
      putField(6, 1, inARise)
      putField(7, 1, inAFall)
      putField(8, 1, inB)
      putField(9, 1, inBRise)
      putField(10, 1, inBFall)
      putField(11, 1, timerZero)
      putField(12, 1, cntZero)
      putField(13, 1, txValid)
      putField(14, 1, rxReady)
      putField(15, 1, srBit)
      putField(16, 1, sameBit)
      putField(17, 1, auxZero)
      require(evIn.isDefined || evInMask.isEmpty, "evInMask requires evIn to be set")
      evIn.foreach { e =>
        val em = evInMask.getOrElse(0x03)
        require((e & ~0x03) == 0, s"Value $e out of range for 2-bit evIn")
        require((em & ~0x03) == 0, s"Mask $em out of range for 2-bit evInMask")
        v |= (e & em) << 18
        m |= em << 18
      }
      (v, m)
    }
  }

  case class Act(
    nextState: Int,
    outA:      Int = OutOp.Hold,
    outB:      Int = OutOp.Hold,
    outC:      Int = OutCOp.Hold,
    timer:     Int = TimerOp.AutoDec,
    cnt:       Int = CntOp.Hold,
    sr:        Int = SrOp.Hold,
    fifo:      Int = FifoOp.None,
    aux:       Int = AuxOp.Hold,
    crc:       Int = CrcOp.Hold,
    evOut:     Int = EvOutOp.None
  ) {
    def encode: Int = {
      require(nextState >= 0 && nextState < 32)
      require(outA >= 0 && outA < 8)
      require(outB >= 0 && outB < 8)
      require(outC >= 0 && outC < 4)
      require(timer >= 0 && timer < 4)
      require(cnt >= 0 && cnt < 4)
      require(sr >= 0 && sr < 8)
      require(fifo >= 0 && fifo < 4)
      require(aux >= 0 && aux < 4)
      require(crc >= 0 && crc < 4)
      require(evOut >= 0 && evOut < 4)

      (nextState & 0x1f) |
      ((outA & 0x7) << 5) |
      ((outB & 0x7) << 8) |
      ((outC & 0x3) << 11) |
      ((timer & 0x3) << 13) |
      ((cnt & 0x3) << 15) |
      ((sr & 0x7) << 17) |
      ((fifo & 0x3) << 20) |
      ((aux & 0x3) << 22) |
      ((crc & 0x3) << 24) |
      ((evOut & 0x3) << 26)
    }
  }

  case class Rule(key: Key, act: Act, valid: Boolean = true, name: String = "") {
    def pack69: BigInt = {
      val (kv, km) = key.encode
      val av       = act.encode
      val vBit     = if (valid) BigInt(1) else BigInt(0)
      BigInt(kv) | (BigInt(km) << 20) | (vBit << 40) | (BigInt(av) << 41)
    }

    /** 9 big-endian bytes for Host SPI 0x01 WRITE_STAGING */
    def stagingBytes: Seq[Int] = {
      val packed = pack69
      (8 to 0 by -1).map(b => ((packed >> (b * 8)) & 0xff).toInt)
    }
  }
}
