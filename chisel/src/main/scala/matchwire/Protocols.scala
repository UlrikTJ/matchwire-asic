package matchwire

object Protocols {
  import MatchWireDsl._
  import MatchWireSpec._

  /** UART TX (LSB-first, 8N1, zero jitter, back-to-back exact bit period T0+1). */
  def uartTxRules(): Seq[Rule] = {
    val IDLE  = 0
    val START = 1
    val DATA  = 2
    val STOP  = 3
    Seq(
      Rule(Key(state = Some(IDLE), txValid = Some(1)),
           Act(START, outA = OutOp.Drive0, timer = TimerOp.LoadT0, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg),
           name = "uart_tx_start"),
      Rule(Key(state = Some(IDLE)),
           Act(IDLE, outA = OutOp.Drive1),
           name = "uart_tx_idle_high"),
      Rule(Key(state = Some(START), timerZero = Some(1)),
           Act(DATA, outA = OutOp.DriveSrBit, timer = TimerOp.LoadT0),
           name = "uart_tx_bit0"),
      Rule(Key(state = Some(DATA), timerZero = Some(1), cntZero = Some(0)),
           Act(DATA, outA = OutOp.DriveSrBit, timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "uart_tx_next_bit"),
      Rule(Key(state = Some(DATA), timerZero = Some(1), cntZero = Some(1)),
           Act(STOP, outA = OutOp.Drive1, timer = TimerOp.LoadT0),
           name = "uart_tx_stop"),
      Rule(Key(state = Some(STOP), timerZero = Some(1), txValid = Some(1)),
           Act(START, outA = OutOp.Drive0, timer = TimerOp.LoadT0, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg),
           name = "uart_tx_back_to_back"),
      Rule(Key(state = Some(STOP), timerZero = Some(1)),
           Act(IDLE, outA = OutOp.Drive1),
           name = "uart_tx_done")
    )
  }

  /** UART RX (LSB-first, 8N1, T1 = half-bit start centering + glitch filter, T0 = 1.0T, stop-bit + break check). */
  def uartRxRules(): Seq[Rule] = {
    val IDLE       = 0
    val HALF_START = 1
    val DATA       = 2
    val STOP       = 3
    val BREAK_WAIT = 4
    Seq(
      Rule(Key(state = Some(IDLE), inAFall = Some(1)),
           Act(HALF_START, timer = TimerOp.LoadT1, cnt = CntOp.LoadNCfg),
           name = "uart_rx_start_edge"),
      Rule(Key(state = Some(HALF_START), timerZero = Some(1), inA = Some(1)),
           Act(IDLE),
           name = "uart_rx_glitch_reject"),
      Rule(Key(state = Some(HALF_START), timerZero = Some(1), inA = Some(0)),
           Act(DATA, timer = TimerOp.LoadT0),
           name = "uart_rx_start_valid"),
      Rule(Key(state = Some(DATA), timerZero = Some(1), cntZero = Some(0)),
           Act(DATA, timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "uart_rx_sample_bit"),
      Rule(Key(state = Some(DATA), timerZero = Some(1), cntZero = Some(1)),
           Act(STOP, timer = TimerOp.LoadT0, sr = SrOp.Shift),
           name = "uart_rx_wait_stop"),
      Rule(Key(state = Some(STOP), timerZero = Some(1), inA = Some(1)),
           Act(IDLE, fifo = FifoOp.PushRx),
           name = "uart_rx_stop_ok"),
      Rule(Key(state = Some(STOP), timerZero = Some(1), inA = Some(0)),
           Act(BREAK_WAIT, evOut = EvOutOp.FireHostIrq),
           name = "uart_rx_frame_err"),
      Rule(Key(state = Some(BREAK_WAIT), inA = Some(1)),
           Act(IDLE),
           name = "uart_rx_break_rel")
    )
  }

  /**
   * 7-Rule Full-duplex SPI Master across all 4 modes (CPOL/CPHA, MSB-first). outA=MOSI, outB=SCLK, outC=CS_N, inA=MISO.
   * SCLK half period is T0 + 1 cycles. CS_N stays low while the TX FIFO has bytes: after each byte the engine
   * waits one half period with SCLK idle, then either starts the next byte in the same frame or raises CS_N.
   * So a multi-byte command is one frame as long as the host keeps the FIFO from running empty.
   */
  def spiMasterRules(cpol: Boolean, cpha: Boolean): Seq[Rule] = {
    val IDLE       = 0
    val SCLK_LEAD  = 1
    val SCLK_TRAIL = 2
    val CS_HOLD    = 3
    val modeId     = (if (cpol) 2 else 0) | (if (cpha) 1 else 0)
    val idleClk    = if (cpol) OutOp.Drive1 else OutOp.Drive0
    val activeClk  = if (cpol) OutOp.Drive0 else OutOp.Drive1

    if (!cpha) {
      // CPHA=0 (Modes 0 & 2): sample on leading edge (idle->active), drive next bit on trailing edge (active->idle)
      Seq(
        Rule(Key(state = Some(IDLE), txValid = Some(1)),
             Act(SCLK_LEAD, outA = OutOp.DriveSrBit, outB = idleClk, outC = OutCOp.Drive0,
                 timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, sr = SrOp.LoadTx, fifo = FifoOp.PopTx),
             name = s"spi${modeId}_start"),
        Rule(Key(state = Some(IDLE)),
             Act(IDLE, outB = idleClk, outC = OutCOp.Drive1),
             name = s"spi${modeId}_idle"),
        Rule(Key(state = Some(SCLK_LEAD), timerZero = Some(1)),
             Act(SCLK_TRAIL, outB = activeClk, timer = TimerOp.LoadT0),
             name = s"spi${modeId}_lead"),
        Rule(Key(state = Some(SCLK_TRAIL), timerZero = Some(1), cntZero = Some(0)),
             Act(SCLK_LEAD, outA = OutOp.DriveSrBit, outB = idleClk,
                 timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift),
             name = s"spi${modeId}_trail_shift"),
        Rule(Key(state = Some(SCLK_TRAIL), timerZero = Some(1), cntZero = Some(1)),
             Act(CS_HOLD, outB = idleClk, timer = TimerOp.LoadT0, sr = SrOp.Shift, fifo = FifoOp.PushRx),
             name = s"spi${modeId}_last_push"),
        Rule(Key(state = Some(CS_HOLD), timerZero = Some(1), txValid = Some(1)),
             Act(SCLK_LEAD, outA = OutOp.DriveSrBit, timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg,
                 sr = SrOp.LoadTx, fifo = FifoOp.PopTx),
             name = s"spi${modeId}_next_byte"),
        Rule(Key(state = Some(CS_HOLD), timerZero = Some(1), txValid = Some(0)),
             Act(IDLE, outC = OutCOp.Drive1),
             name = s"spi${modeId}_cs_release")
      )
    } else {
      // CPHA=1 (Modes 1 & 3): drive on leading edge (idle->active), sample/shift on trailing edge (active->idle)
      Seq(
        Rule(Key(state = Some(IDLE), txValid = Some(1)),
             Act(SCLK_LEAD, outB = idleClk, outC = OutCOp.Drive0,
                 timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, sr = SrOp.LoadTx, fifo = FifoOp.PopTx),
             name = s"spi${modeId}_start"),
        Rule(Key(state = Some(IDLE)),
             Act(IDLE, outB = idleClk, outC = OutCOp.Drive1),
             name = s"spi${modeId}_idle"),
        Rule(Key(state = Some(SCLK_LEAD), timerZero = Some(1)),
             Act(SCLK_TRAIL, outA = OutOp.DriveSrBit, outB = activeClk, timer = TimerOp.LoadT0),
             name = s"spi${modeId}_lead_drive"),
        Rule(Key(state = Some(SCLK_TRAIL), timerZero = Some(1), cntZero = Some(0)),
             Act(SCLK_LEAD, outA = OutOp.Hold, outB = idleClk,
                 timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift),
             name = s"spi${modeId}_trail_shift"),
        Rule(Key(state = Some(SCLK_TRAIL), timerZero = Some(1), cntZero = Some(1)),
             Act(CS_HOLD, outA = OutOp.Hold, outB = idleClk,
                 timer = TimerOp.LoadT0, sr = SrOp.Shift, fifo = FifoOp.PushRx),
             name = s"spi${modeId}_last_push"),
        Rule(Key(state = Some(CS_HOLD), timerZero = Some(1), txValid = Some(1)),
             Act(SCLK_LEAD, timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, sr = SrOp.LoadTx, fifo = FifoOp.PopTx),
             name = s"spi${modeId}_next_byte"),
        Rule(Key(state = Some(CS_HOLD), timerZero = Some(1), txValid = Some(0)),
             Act(IDLE, outC = OutCOp.Drive1),
             name = s"spi${modeId}_cs_release")
      )
    }
  }

  def spiMasterRules(mode3: Boolean = false): Seq[Rule] = {
    spiMasterRules(cpol = mode3, cpha = mode3)
  }

  /**
   * 24-Rule I2C Master write (2x24 ganged, open drain on SDA = outA/inA and SCL = outB/inB, MSB first).
   * START, then every byte in the TX FIFO with the slave's ACK checked after each, then STOP once the FIFO
   * is empty, so a register write (address, register, data...) is one transaction. On a NACK it raises the
   * host IRQ, drops everything left in the TX FIFO and sends STOP. Nothing goes to the RX FIFO.
   * SCL low is 2 * (T0 + 1) cycles with SDA changing halfway; SCL high is at least T1 + 1 + T0 + 1 cycles and
   * waits for SCL to read high, so slaves can stretch any bit. START hold, STOP setup and the bus-free time
   * after STOP are each 2 * (T0 + 1) cycles, counted with outC as a phase bit (phaseKeyMode: Key[16] = outC),
   * so a T0 that meets UM10204's tLOW meets them too. Lines are released with HiZ; data bits use DriveSrBit,
   * so the open-drain mask is still needed. Requires odMask = 0x03, msbFirst = 1, nCfg = 7,
   * OffMatchMode = 0x08, T1 >= 4.
   */
  def i2cMasterTxRules(): Seq[Rule] = {
    val IDLE          = 0
    val START_HOLD    = 1
    val SCL_LO        = 2
    val BIT_LOW       = 3
    val BIT_WAIT_SCL  = 4
    val BIT_HIGH      = 5
    val ACK_SCL_LO    = 6
    val ACK_LOW       = 7
    val ACK_WAIT_SCL  = 8
    val ACK_HIGH      = 9
    val STOP_0        = 10
    val STOP_1        = 11
    val STOP_WAIT_SCL = 12
    val STOP_SETUP    = 13
    val BUS_FREE      = 14
    val NACK_DRAIN    = 15

    Seq(
      Rule(Key(state = Some(IDLE), txValid = Some(1)),
           Act(START_HOLD, outA = OutOp.Drive0, outB = OutOp.HiZ, outC = OutCOp.Drive0, timer = TimerOp.LoadT0,
               cnt = CntOp.LoadNCfg, sr = SrOp.LoadTx, fifo = FifoOp.PopTx),
           name = "i2c_start"),
      Rule(Key(state = Some(IDLE)),
           Act(IDLE, outA = OutOp.HiZ, outB = OutOp.HiZ, outC = OutCOp.Drive0),
           name = "i2c_idle"),
      // START hold: two T0 periods with SDA low and SCL high
      Rule(Key(state = Some(START_HOLD), timerZero = Some(1), sameBit = Some(0)),
           Act(START_HOLD, outC = OutCOp.Drive1, timer = TimerOp.LoadT0),
           name = "i2c_start_hold_2"),
      Rule(Key(state = Some(START_HOLD), timerZero = Some(1), sameBit = Some(1)),
           Act(SCL_LO, outB = OutOp.Drive0, outC = OutCOp.Drive0, timer = TimerOp.LoadT0),
           name = "i2c_start_scl_fall"),
      // Data bit: SCL low for T0+1, SDA changes, SCL low for T0+1 more, release SCL and wait for it to read high
      Rule(Key(state = Some(SCL_LO), timerZero = Some(1)),
           Act(BIT_LOW, outA = OutOp.DriveSrBit, timer = TimerOp.LoadT0),
           name = "i2c_bit_sda_set"),
      Rule(Key(state = Some(BIT_LOW), timerZero = Some(1)),
           Act(BIT_WAIT_SCL, outB = OutOp.HiZ, timer = TimerOp.LoadT1),
           name = "i2c_bit_scl_rel"),
      Rule(Key(state = Some(BIT_WAIT_SCL), timerZero = Some(1), inB = Some(1)),
           Act(BIT_HIGH, timer = TimerOp.LoadT0),
           name = "i2c_bit_scl_high"),
      Rule(Key(state = Some(BIT_HIGH), timerZero = Some(1), cntZero = Some(0)),
           Act(SCL_LO, outB = OutOp.Drive0, timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "i2c_next_bit"),
      Rule(Key(state = Some(BIT_HIGH), timerZero = Some(1), cntZero = Some(1)),
           Act(ACK_SCL_LO, outB = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "i2c_ack_scl_fall"),
      // ACK bit: release SDA while SCL is low, then clock it like a data bit and sample SDA at the end
      Rule(Key(state = Some(ACK_SCL_LO), timerZero = Some(1)),
           Act(ACK_LOW, outA = OutOp.HiZ, timer = TimerOp.LoadT0),
           name = "i2c_ack_sda_rel"),
      Rule(Key(state = Some(ACK_LOW), timerZero = Some(1)),
           Act(ACK_WAIT_SCL, outB = OutOp.HiZ, timer = TimerOp.LoadT1),
           name = "i2c_ack_scl_rel"),
      Rule(Key(state = Some(ACK_WAIT_SCL), timerZero = Some(1), inB = Some(1)),
           Act(ACK_HIGH, timer = TimerOp.LoadT0),
           name = "i2c_ack_scl_high"),
      Rule(Key(state = Some(ACK_HIGH), timerZero = Some(1), inA = Some(0), txValid = Some(1)),
           Act(SCL_LO, outB = OutOp.Drive0, timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, sr = SrOp.LoadTx, fifo = FifoOp.PopTx),
           name = "i2c_next_byte"),
      Rule(Key(state = Some(ACK_HIGH), timerZero = Some(1), inA = Some(0), txValid = Some(0)),
           Act(STOP_0, outB = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "i2c_last_byte_stop"),
      Rule(Key(state = Some(ACK_HIGH), timerZero = Some(1), inA = Some(1)),
           Act(NACK_DRAIN, outB = OutOp.Drive0, timer = TimerOp.LoadT0, evOut = EvOutOp.FireHostIrq),
           name = "i2c_nack_abort"),
      // STOP: SDA low while SCL is low, release SCL, wait for it to read high, two T0 periods, release SDA
      Rule(Key(state = Some(STOP_0), timerZero = Some(1)),
           Act(STOP_1, outA = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "i2c_stop_sda_low"),
      Rule(Key(state = Some(STOP_1), timerZero = Some(1)),
           Act(STOP_WAIT_SCL, outB = OutOp.HiZ, timer = TimerOp.LoadT1),
           name = "i2c_stop_scl_rel"),
      Rule(Key(state = Some(STOP_WAIT_SCL), timerZero = Some(1), inB = Some(1)),
           Act(STOP_SETUP, outC = OutCOp.Drive0, timer = TimerOp.LoadT0),
           name = "i2c_stop_scl_high"),
      Rule(Key(state = Some(STOP_SETUP), timerZero = Some(1), sameBit = Some(0)),
           Act(STOP_SETUP, outC = OutCOp.Drive1, timer = TimerOp.LoadT0),
           name = "i2c_stop_setup_2"),
      Rule(Key(state = Some(STOP_SETUP), timerZero = Some(1), sameBit = Some(1)),
           Act(BUS_FREE, outA = OutOp.HiZ, outC = OutCOp.Drive0, timer = TimerOp.LoadT0),
           name = "i2c_stop_sda_rise"),
      // Bus free time before the next START
      Rule(Key(state = Some(BUS_FREE), timerZero = Some(1), sameBit = Some(0)),
           Act(BUS_FREE, outC = OutCOp.Drive1, timer = TimerOp.LoadT0),
           name = "i2c_bus_free_2"),
      Rule(Key(state = Some(BUS_FREE), timerZero = Some(1), sameBit = Some(1)),
           Act(IDLE, outA = OutOp.HiZ, outB = OutOp.HiZ, outC = OutCOp.Drive0),
           name = "i2c_stop_done"),
      // NACK: drop the rest of the TX FIFO (SCL held low), then STOP
      Rule(Key(state = Some(NACK_DRAIN), txValid = Some(1)),
           Act(NACK_DRAIN, fifo = FifoOp.PopTx),
           name = "i2c_nack_drain"),
      Rule(Key(state = Some(NACK_DRAIN), txValid = Some(0)),
           Act(STOP_0, timer = TimerOp.LoadT0),
           name = "i2c_nack_stop")
    )
  }

  /**
   * Photonic Coincidence Detector + 1-Cycle Feed-Forward Strobe.
   * Detects arrival of edges on inA and inB within T0 + 1 cycles of each other (or simultaneous),
   * fires outA strobe for T1 + 1 cycles + Ev0 trigger + increments aux coincidence counter.
   */
  def photonicCoincidenceRules(): Seq[Rule] = {
    val IDLE   = 0
    val WAIT_B = 1
    val WAIT_A = 2
    val STROBE = 3
    Seq(
      // Simultaneous rising edges -> immediate strobe + EV0
      Rule(Key(state = Some(IDLE), inARise = Some(1), inBRise = Some(1)),
           Act(STROBE, outA = OutOp.Drive1, timer = TimerOp.LoadT1, aux = AuxOp.Inc, evOut = EvOutOp.FireEv0),
           name = "photonic_simul"),
      // A arrives alone -> open window T0 waiting for B
      Rule(Key(state = Some(IDLE), inARise = Some(1)),
           Act(WAIT_B, timer = TimerOp.LoadT0),
           name = "photonic_a_first"),
      // B arrives alone -> open window T0 waiting for A
      Rule(Key(state = Some(IDLE), inBRise = Some(1)),
           Act(WAIT_A, timer = TimerOp.LoadT0),
           name = "photonic_b_first"),
      // B arrives inside A's window -> coincidence!
      Rule(Key(state = Some(WAIT_B), inBRise = Some(1)),
           Act(STROBE, outA = OutOp.Drive1, timer = TimerOp.LoadT1, aux = AuxOp.Inc, evOut = EvOutOp.FireEv0),
           name = "photonic_coinc_ab"),
      // A arrives inside B's window -> coincidence!
      Rule(Key(state = Some(WAIT_A), inARise = Some(1)),
           Act(STROBE, outA = OutOp.Drive1, timer = TimerOp.LoadT1, aux = AuxOp.Inc, evOut = EvOutOp.FireEv0),
           name = "photonic_coinc_ba"),
      // Window timeout -> back to IDLE (only if matching photon did not arrive on boundary cycle)
      Rule(Key(state = Some(WAIT_B), timerZero = Some(1), inBRise = Some(0)),
           Act(IDLE),
           name = "photonic_timeout_b"),
      Rule(Key(state = Some(WAIT_A), timerZero = Some(1), inARise = Some(0)),
           Act(IDLE),
           name = "photonic_timeout_a"),
      // End of strobe pulse
      Rule(Key(state = Some(STROBE), timerZero = Some(1)),
           Act(IDLE, outA = OutOp.Drive0),
           name = "photonic_strobe_end")
    )
  }

  /**
   * WS2812B-style Pulse-Width Modulation TX (MSB-first, constant period = T0 + T1).
   * Logic 1 = High(T0) + Low(T1); Logic 0 = High(T1) + Low(T0).
   */
  def ws2812bTxRules(): Seq[Rule] = {
    val IDLE       = 0
    val BIT_START  = 1
    val HIGH_PHASE = 2
    val LOW_PHASE  = 3
    val LOW_LAST   = 4
    Seq(
      Rule(Key(state = Some(IDLE), txValid = Some(1)),
           Act(BIT_START, outA = OutOp.Drive0, timer = TimerOp.Pause, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg),
           name = "ws2812_start"),
      Rule(Key(state = Some(IDLE)),
           Act(IDLE, outA = OutOp.Drive0),
           name = "ws2812_idle"),
      Rule(Key(state = Some(BIT_START), srBit = Some(1)),
           Act(HIGH_PHASE, outA = OutOp.Drive1, timer = TimerOp.LoadT0),
           name = "ws2812_first_hi1"),
      Rule(Key(state = Some(BIT_START), srBit = Some(0)),
           Act(HIGH_PHASE, outA = OutOp.Drive1, timer = TimerOp.LoadT1),
           name = "ws2812_first_hi0"),
      Rule(Key(state = Some(HIGH_PHASE), timerZero = Some(1), srBit = Some(1), cntZero = Some(0)),
           Act(LOW_PHASE, outA = OutOp.Drive0, timer = TimerOp.LoadT1, sr = SrOp.Shift, cnt = CntOp.Dec),
           name = "ws2812_lo1_shift"),
      Rule(Key(state = Some(HIGH_PHASE), timerZero = Some(1), srBit = Some(0), cntZero = Some(0)),
           Act(LOW_PHASE, outA = OutOp.Drive0, timer = TimerOp.LoadT0, sr = SrOp.Shift, cnt = CntOp.Dec),
           name = "ws2812_lo0_shift"),
      Rule(Key(state = Some(HIGH_PHASE), timerZero = Some(1), srBit = Some(1), cntZero = Some(1)),
           Act(LOW_LAST, outA = OutOp.Drive0, timer = TimerOp.LoadT1),
           name = "ws2812_lo1_last"),
      Rule(Key(state = Some(HIGH_PHASE), timerZero = Some(1), srBit = Some(0), cntZero = Some(1)),
           Act(LOW_LAST, outA = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "ws2812_lo0_last"),
      Rule(Key(state = Some(LOW_PHASE), timerZero = Some(1), srBit = Some(1)),
           Act(HIGH_PHASE, outA = OutOp.Drive1, timer = TimerOp.LoadT0),
           name = "ws2812_next_hi1"),
      Rule(Key(state = Some(LOW_PHASE), timerZero = Some(1), srBit = Some(0)),
           Act(HIGH_PHASE, outA = OutOp.Drive1, timer = TimerOp.LoadT1),
           name = "ws2812_next_hi0"),
      Rule(Key(state = Some(LOW_LAST), timerZero = Some(1), txValid = Some(1)),
           Act(BIT_START, outA = OutOp.Drive0, timer = TimerOp.Pause, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg),
           name = "ws2812_next_byte"),
      Rule(Key(state = Some(LOW_LAST), timerZero = Some(1)),
           Act(IDLE, outA = OutOp.Drive0),
           name = "ws2812_done")
    )
  }

  /** IEEE 802.3 Bi-Phase Manchester TX: first half !bit, second half bit (T0 = half-bit). */
  def manchesterTxRules(): Seq[Rule] = {
    val IDLE   = 0
    val HALF_1 = 1
    val HALF_2 = 2
    Seq(
      Rule(Key(state = Some(IDLE), txValid = Some(1)),
           Act(HALF_1, outA = OutOp.DriveInvSr, timer = TimerOp.LoadT0, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg),
           name = "manch_start"),
      Rule(Key(state = Some(IDLE)),
           Act(IDLE, outA = OutOp.Drive0),
           name = "manch_idle"),
      Rule(Key(state = Some(HALF_1), timerZero = Some(1)),
           Act(HALF_2, outA = OutOp.DriveSrBit, timer = TimerOp.LoadT0),
           name = "manch_mid_edge"),
      Rule(Key(state = Some(HALF_2), timerZero = Some(1), cntZero = Some(0)),
           Act(HALF_1, outA = OutOp.DriveInvSr, timer = TimerOp.LoadT0, sr = SrOp.Shift, cnt = CntOp.Dec),
           name = "manch_next_bit"),
      Rule(Key(state = Some(HALF_2), timerZero = Some(1), cntZero = Some(1), txValid = Some(1)),
           Act(HALF_1, outA = OutOp.DriveInvSr, timer = TimerOp.LoadT0, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg),
           name = "manch_next_byte"),
      Rule(Key(state = Some(HALF_2), timerZero = Some(1), cntZero = Some(1)),
           Act(IDLE, outA = OutOp.Drive0),
           name = "manch_done")
    )
  }

  /**
   * 12-Rule 1-Wire Open-Drain Master (1x12; outA/inA = the bus with the open-drain mask on, LSB first).
   * Each batch of bytes in the TX FIFO is one transaction: a reset, a presence check, then one slot per bit
   * for every byte until the FIFO is empty. The RX FIFO gets a presence byte first (0x00 = a device answered,
   * 0x80 = nobody), then one byte per byte sent, as sampled on the bus: the byte itself for a write, the
   * device's answer for a read (send 0xFF; a read slot is a write-1 slot).
   * Timing, with T0 + 1 = short time (6 us), T1 + 1 = long time (70 us) and aux_cfg = 6:
   *   reset low (aux_cfg + 1)(T1 + 1) = 490 us; presence sampled T1 + 1 = 70 us after release; then
   *   (aux_cfg + 1)(T1 + 1) = 490 us of recovery. Each slot is low for T0 + 1 (write 1 or read) or
   *   2(T0 + 1) + T1 + 1 (write 0), samples the bus 2(T0 + 1) = 12 us after it starts, and lasts
   *   3(T0 + 1) + T1 + 1 = 88 us with T0 + 1 of recovery. At 50 MHz: T0 = 299, T1 = 3499.
   * REC (4) and SLOT_REC (5) share the rules that start a byte or end the batch (stateMask 0x1E): cnt is
   * cleared at the reset and aux is 0 after the recovery, so both states look alike at a byte boundary.
   */
  def oneWireMasterTxRules(): Seq[Rule] = {
    val IDLE        = 0
    val RST_LO      = 1
    val PRES_WAIT   = 2
    val SLOT_LO     = 3
    val RST_REC     = 4
    val SLOT_REC    = 5
    val SLOT_SAMPLE = 6
    val SLOT_REST   = 7
    Seq(
      // Reset: low for (aux_cfg + 1) long times. cnt is cleared and sr zeroed (the timer is 0 in IDLE)
      Rule(Key(state = Some(IDLE), txValid = Some(1)),
           Act(RST_LO, outA = OutOp.Drive0, timer = TimerOp.LoadT1, aux = AuxOp.LoadAuxCfg, cnt = CntOp.Clear,
               sr = SrOp.LoadTimerLo),
           name = "ow_reset_start"),
      Rule(Key(state = Some(RST_LO), timerZero = Some(1), auxZero = Some(0)),
           Act(RST_LO, timer = TimerOp.LoadT1, aux = AuxOp.Dec),
           name = "ow_reset_hold"),
      Rule(Key(state = Some(RST_LO), timerZero = Some(1), auxZero = Some(1)),
           Act(PRES_WAIT, outA = OutOp.HiZ, timer = TimerOp.LoadT1),
           name = "ow_reset_release"),
      // Presence: shift the bus into sr bit 7 and push it (0x00 = present, 0x80 = nobody), then recover
      Rule(Key(state = Some(PRES_WAIT), timerZero = Some(1)),
           Act(RST_REC, timer = TimerOp.LoadT1, aux = AuxOp.LoadAuxCfg, sr = SrOp.Shift, fifo = FifoOp.PushRx),
           name = "ow_presence_sample"),
      Rule(Key(state = Some(RST_REC), timerZero = Some(1), auxZero = Some(0)),
           Act(RST_REC, timer = TimerOp.LoadT1, aux = AuxOp.Dec),
           name = "ow_reset_recover"),
      // Slot: low for a short time, then the bit (a 1 or a read releases the bus, a 0 keeps it low)
      Rule(Key(state = Some(SLOT_LO), timerZero = Some(1)),
           Act(SLOT_SAMPLE, outA = OutOp.DriveSrBit, timer = TimerOp.LoadT0),
           name = "ow_slot_bit"),
      // Sample the bus another short time later; the last bit of a byte pushes it
      Rule(Key(state = Some(SLOT_SAMPLE), timerZero = Some(1), cntZero = Some(0)),
           Act(SLOT_REST, timer = TimerOp.LoadT1, sr = SrOp.Shift),
           name = "ow_sample"),
      Rule(Key(state = Some(SLOT_SAMPLE), timerZero = Some(1), cntZero = Some(1)),
           Act(SLOT_REST, timer = TimerOp.LoadT1, sr = SrOp.Shift, fifo = FifoOp.PushRx),
           name = "ow_sample_push"),
      Rule(Key(state = Some(SLOT_REST), timerZero = Some(1)),
           Act(SLOT_REC, outA = OutOp.HiZ, timer = TimerOp.LoadT0),
           name = "ow_slot_release"),
      Rule(Key(state = Some(SLOT_REC), timerZero = Some(1), cntZero = Some(0)),
           Act(SLOT_LO, outA = OutOp.Drive0, timer = TimerOp.LoadT0, cnt = CntOp.Dec),
           name = "ow_next_bit"),
      // At a byte boundary (after the reset's recovery or a byte's last slot): next byte, or done
      Rule(Key(state = Some(RST_REC), stateMask = Some(0x1e), timerZero = Some(1), auxZero = Some(1), cntZero = Some(1),
               txValid = Some(1)),
           Act(SLOT_LO, outA = OutOp.Drive0, timer = TimerOp.LoadT0, sr = SrOp.LoadTx, fifo = FifoOp.PopTx,
               cnt = CntOp.LoadNCfg),
           name = "ow_next_byte"),
      Rule(Key(state = Some(RST_REC), stateMask = Some(0x1e), timerZero = Some(1), auxZero = Some(1), cntZero = Some(1),
               txValid = Some(0)),
           Act(IDLE, outA = OutOp.HiZ),
           name = "ow_done")
    )
  }

  /**
   * 12-Rule PS/2 Device-to-Host Frame RX (inA = DATA, inB = PS2_CLK sampled on its falling edge, LSB first).
   * Checks the start bit, odd parity and the stop bit: a good frame pushes its byte; a parity or stop-bit error
   * drops it and raises the host IRQ. Every falling edge restarts a T0 + 1 cycle timeout, and a frame that stops
   * part way (a lost clock edge, a glitch) times out back to IDLE with the IRQ, so the next frame starts clean.
   * The running parity of the data bits is kept in outC (phaseKeyMode: Key[16] = outC); outC isn't a PS/2 line.
   * Requires msbFirst = 0, nCfg = 7, OffMatchMode = 0x08, T0 + 1 longer than a clock period (200 us: T0 = 9999
   * at 50 MHz).
   */
  def ps2RxRules(): Seq[Rule] = {
    val IDLE   = 0
    val STOP   = 4
    val PARITY = 5
    val DATA   = 6
    Seq(
      Rule(Key(state = Some(IDLE), inBFall = Some(1), inA = Some(0)),
           Act(DATA, outC = OutCOp.Drive0, timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg),
           name = "ps2_start"),
      // Data bits: shift in, and flip the parity in outC on every 1
      Rule(Key(state = Some(DATA), inBFall = Some(1), cntZero = Some(0), inA = Some(0)),
           Act(DATA, timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "ps2_data_0"),
      Rule(Key(state = Some(DATA), inBFall = Some(1), cntZero = Some(0), inA = Some(1), sameBit = Some(0)),
           Act(DATA, outC = OutCOp.Drive1, timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "ps2_data_1_odd"),
      Rule(Key(state = Some(DATA), inBFall = Some(1), cntZero = Some(0), inA = Some(1), sameBit = Some(1)),
           Act(DATA, outC = OutCOp.Drive0, timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "ps2_data_1_even"),
      Rule(Key(state = Some(DATA), inBFall = Some(1), cntZero = Some(1), inA = Some(0)),
           Act(PARITY, timer = TimerOp.LoadT0, sr = SrOp.Shift),
           name = "ps2_last_0"),
      Rule(Key(state = Some(DATA), inBFall = Some(1), cntZero = Some(1), inA = Some(1), sameBit = Some(0)),
           Act(PARITY, outC = OutCOp.Drive1, timer = TimerOp.LoadT0, sr = SrOp.Shift),
           name = "ps2_last_1_odd"),
      Rule(Key(state = Some(DATA), inBFall = Some(1), cntZero = Some(1), inA = Some(1), sameBit = Some(1)),
           Act(PARITY, outC = OutCOp.Drive0, timer = TimerOp.LoadT0, sr = SrOp.Shift),
           name = "ps2_last_1_even"),
      // Odd parity: the parity bit must differ from the data bits' parity
      Rule(Key(state = Some(PARITY), inBFall = Some(1), inA = Some(1), sameBit = Some(0)),
           Act(STOP, timer = TimerOp.LoadT0),
           name = "ps2_parity_ok_1"),
      Rule(Key(state = Some(PARITY), inBFall = Some(1), inA = Some(0), sameBit = Some(1)),
           Act(STOP, timer = TimerOp.LoadT0),
           name = "ps2_parity_ok_0"),
      Rule(Key(state = Some(STOP), inBFall = Some(1), inA = Some(1)),
           Act(IDLE, fifo = FifoOp.PushRx),
           name = "ps2_stop_ok"),
      // Any other edge in PARITY (a parity error) or STOP (a stop bit of 0) drops the byte
      Rule(Key(state = Some(STOP), stateMask = Some(0x1e), inBFall = Some(1)),
           Act(IDLE, evOut = EvOutOp.FireHostIrq),
           name = "ps2_frame_err"),
      // No clock edge for T0 + 1 cycles in the middle of a frame
      Rule(Key(state = Some(STOP), stateMask = Some(0x1c), timerZero = Some(1), inBFall = Some(0)),
           Act(IDLE, evOut = EvOutOp.FireHostIrq),
           name = "ps2_timeout")
    )
  }

  /**
   * Photonic Coincidence + Atomic 16-bit Timestamp Capture (tsCaptureMode = 1).
   * Pushes t_A[7:0], t_A[15:8] on Detector A arrival; if Detector B arrives within T0 + 1 cycles,
   * fires switch strobe (T1 + 1 cycles) + Ev0 + aux++ and pushes t_B[7:0], t_B[15:8] with zero rollover tearing.
   */
  def photonicTimestampRules(): Seq[Rule] = {
    val IDLE           = 0
    val CAP_A_HI       = 1
    val WAIT_B         = 2
    val CAP_B_HI       = 3
    val STROBE         = 4
    val CAP_A_HI_SIMUL = 5
    val CAP_A_THEN_B   = 6
    val CAP_B_LO       = 7
    Seq(
      Rule(Key(state = Some(IDLE), inARise = Some(1), inBRise = Some(1)),
           Act(CAP_A_HI_SIMUL, outA = OutOp.Drive1, timer = TimerOp.LoadT1, sr = SrOp.LoadTimerLo, fifo = FifoOp.PushRx, aux = AuxOp.Inc, evOut = EvOutOp.FireEv0),
           name = "pt_simul_a_lo"),
      Rule(Key(state = Some(IDLE), inARise = Some(1)),
           Act(CAP_A_HI, timer = TimerOp.LoadT0, sr = SrOp.LoadTimerLo, fifo = FifoOp.PushRx),
           name = "pt_a_lo"),
      Rule(Key(state = Some(CAP_A_HI_SIMUL)),
           Act(CAP_B_LO, sr = SrOp.LoadTimerHi, fifo = FifoOp.PushRx),
           name = "pt_simul_a_hi"),
      Rule(Key(state = Some(CAP_A_HI), inBRise = Some(1)),
           Act(CAP_A_THEN_B, outA = OutOp.Drive1, timer = TimerOp.LoadT1, sr = SrOp.LoadTimerHi, fifo = FifoOp.PushRx, aux = AuxOp.Inc, evOut = EvOutOp.FireEv0),
           name = "pt_a_hi_b_arrived"),
      Rule(Key(state = Some(CAP_A_HI)),
           Act(WAIT_B, sr = SrOp.LoadTimerHi, fifo = FifoOp.PushRx),
           name = "pt_a_hi"),
      Rule(Key(state = Some(CAP_A_THEN_B)),
           Act(CAP_B_HI, sr = SrOp.LoadTimerLo, fifo = FifoOp.PushRx),
           name = "pt_b_lo_fast"),
      Rule(Key(state = Some(CAP_B_LO)),
           Act(CAP_B_HI, sr = SrOp.LoadTimerLo, fifo = FifoOp.PushRx),
           name = "pt_b_lo"),
      Rule(Key(state = Some(WAIT_B), inBRise = Some(1)),
           Act(CAP_B_HI, outA = OutOp.Drive1, timer = TimerOp.LoadT1, sr = SrOp.LoadTimerLo, fifo = FifoOp.PushRx, aux = AuxOp.Inc, evOut = EvOutOp.FireEv0),
           name = "pt_coinc_b_lo"),
      Rule(Key(state = Some(WAIT_B), timerZero = Some(1), inBRise = Some(0)),
           Act(IDLE),
           name = "pt_timeout"),
      Rule(Key(state = Some(CAP_B_HI)),
           Act(STROBE, sr = SrOp.LoadTimerHi, fifo = FifoOp.PushRx),
           name = "pt_b_hi"),
      Rule(Key(state = Some(STROBE), timerZero = Some(1)),
           Act(IDLE, outA = OutOp.Drive0),
           name = "pt_strobe_end")
    )
  }

  /**
   * 11-Rule Primary Engine (E0, 6 states) for 2-Engine Zero-Deadtime Photonic dT Timestamping (1x12).
   * Pairs with photonicDtSecondaryRules() on E1 for signed 1-clock (20 ns @ 50 MHz) dT across 0/1/2-cycle gaps.
   * Requires tsCaptureMode=1 (OffCtrlEv[6]). inA=detA, inB=detB, outA=coincidence strobe.
   * Fires outA strobe (width T1+1 cycles) and Ev0 for every pair with |dT| <= T0 (including -k, 0, +1, +k).
   */
  def photonicDtPrimaryRules(): Seq[Rule] = Seq(
    Rule(Key(state = Some(0), inARise = Some(1), inBRise = Some(1)),
         Act(1, outA = OutOp.Drive1, timer = TimerOp.LoadT1, sr = SrOp.LoadTimerLo, fifo = FifoOp.PushRx, evOut = EvOutOp.FireEv0),
         name = "pdt0_simul_lo"),
    Rule(Key(state = Some(0), inARise = Some(1), inBRise = Some(0)),
         Act(2, timer = TimerOp.LoadT0, sr = SrOp.LoadTimerLo, fifo = FifoOp.PushRx),
         name = "pdt0_a_lo"),
    Rule(Key(state = Some(0), inARise = Some(0), inBRise = Some(1)),
         Act(5, timer = TimerOp.LoadT0),
         name = "pdt0_b_first"),
    Rule(Key(state = Some(1)),
         Act(4, sr = SrOp.LoadTimerHi, fifo = FifoOp.PushRx),
         name = "pdt0_simul_hi"),
    Rule(Key(state = Some(2), inBRise = Some(1)),
         Act(4, outA = OutOp.Drive1, timer = TimerOp.LoadT1, sr = SrOp.LoadTimerHi, fifo = FifoOp.PushRx, evOut = EvOutOp.FireEv0),
         name = "pdt0_a_hi_coinc_b"),
    Rule(Key(state = Some(2), inBRise = Some(0)),
         Act(3, sr = SrOp.LoadTimerHi, fifo = FifoOp.PushRx),
         name = "pdt0_a_hi"),
    Rule(Key(state = Some(3), inBRise = Some(1)),
         Act(4, outA = OutOp.Drive1, timer = TimerOp.LoadT1, evOut = EvOutOp.FireEv0),
         name = "pdt0_coinc_b"),
    Rule(Key(state = Some(3), timerZero = Some(1), inBRise = Some(0)),
         Act(0),
         name = "pdt0_timeout"),
    Rule(Key(state = Some(4), timerZero = Some(1)),
         Act(0, outA = OutOp.Drive0),
         name = "pdt0_strobe_end"),
    Rule(Key(state = Some(5), inARise = Some(1)),
         Act(1, outA = OutOp.Drive1, timer = TimerOp.LoadT1, sr = SrOp.LoadTimerLo, fifo = FifoOp.PushRx, evOut = EvOutOp.FireEv0),
         name = "pdt0_coinc_a_lo"),
    Rule(Key(state = Some(5), timerZero = Some(1), inARise = Some(0)),
         Act(0),
         name = "pdt0_b_timeout")
  )

  /**
   * 2-Rule Secondary Engine (E1) for 2-Engine Zero-Deadtime Photonic dT Timestamping (1x12).
   * Requires tsCaptureMode=1 (OffCtrlEv[6]). inA=detB; captures raw 16-bit t_B with zero dead-time.
   */
  def photonicDtSecondaryRules(): Seq[Rule] = Seq(
    Rule(Key(state = Some(0), inARise = Some(1)),
         Act(1, sr = SrOp.LoadTimerLo, fifo = FifoOp.PushRx),
         name = "pdt1_b_lo"),
    Rule(Key(state = Some(1)),
         Act(0, sr = SrOp.LoadTimerHi, fifo = FifoOp.PushRx),
         name = "pdt1_b_hi")
  )

  /**
   * 19-Rule Framed Packet TX + Hardware CRC-16 (requires 2x24 ganged banks, merge01 = 1).
   * Sends [constCfg=SOF] [auxCfg+1 TX FIFO bytes w/ CRC-16] [CRC_HI] [CRC_LO] [constCfg=EOF] over SPI Mode 0,
   * then fires Host IRQ.
   */
  def framedCrc16Tx2x24Rules(): Seq[Rule] = {
    val IDLE     = 0
    val SOF_LO   = 1
    val SOF_HI   = 2
    val PAY_LO   = 3
    val PAY_HI   = 4
    val CRCHI_LO = 5
    val CRCHI_HI = 6
    val CRCLO_LO = 7
    val CRCLO_HI = 8
    val EOF_LO   = 9
    val EOF_HI   = 10
    val CS_HOLD  = 11
    Seq(
      Rule(Key(state = Some(IDLE), txValid = Some(1)),
           Act(SOF_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, outC = OutCOp.Drive0,
               timer = TimerOp.LoadT0, sr = SrOp.LoadConst, cnt = CntOp.LoadNCfg, aux = AuxOp.LoadAuxCfg, crc = CrcOp.Reset),
           name = "pkt_start_sof"),
      Rule(Key(state = Some(IDLE)),
           Act(IDLE, outB = OutOp.Drive0, outC = OutCOp.Drive1),
           name = "pkt_idle"),
      Rule(Key(state = Some(SOF_LO), timerZero = Some(1)),
           Act(SOF_HI, outB = OutOp.Drive1, timer = TimerOp.LoadT0),
           name = "pkt_sof_hi"),
      Rule(Key(state = Some(SOF_HI), timerZero = Some(1), cntZero = Some(0)),
           Act(SOF_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, timer = TimerOp.LoadT0, sr = SrOp.Shift, cnt = CntOp.Dec),
           name = "pkt_sof_next"),
      Rule(Key(state = Some(SOF_HI), timerZero = Some(1), cntZero = Some(1)),
           Act(PAY_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, timer = TimerOp.LoadT0, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg),
           name = "pkt_pay_first"),
      Rule(Key(state = Some(PAY_LO), timerZero = Some(1)),
           Act(PAY_HI, outB = OutOp.Drive1, timer = TimerOp.LoadT0, crc = CrcOp.StepSrBit),
           name = "pkt_pay_hi_crc"),
      Rule(Key(state = Some(PAY_HI), timerZero = Some(1), cntZero = Some(0)),
           Act(PAY_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, timer = TimerOp.LoadT0, sr = SrOp.Shift, cnt = CntOp.Dec),
           name = "pkt_pay_bit"),
      Rule(Key(state = Some(PAY_HI), timerZero = Some(1), cntZero = Some(1), auxZero = Some(0)),
           Act(PAY_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, timer = TimerOp.LoadT0, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg, aux = AuxOp.Dec),
           name = "pkt_pay_next_byte"),
      Rule(Key(state = Some(PAY_HI), timerZero = Some(1), cntZero = Some(1), auxZero = Some(1)),
           Act(CRCHI_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, timer = TimerOp.LoadT0, sr = SrOp.LoadCrcHi, cnt = CntOp.LoadNCfg),
           name = "pkt_crc_hi_start"),
      Rule(Key(state = Some(CRCHI_LO), timerZero = Some(1)),
           Act(CRCHI_HI, outB = OutOp.Drive1, timer = TimerOp.LoadT0),
           name = "pkt_crc_hi_clk"),
      Rule(Key(state = Some(CRCHI_HI), timerZero = Some(1), cntZero = Some(0)),
           Act(CRCHI_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, timer = TimerOp.LoadT0, sr = SrOp.Shift, cnt = CntOp.Dec),
           name = "pkt_crc_hi_next"),
      Rule(Key(state = Some(CRCHI_HI), timerZero = Some(1), cntZero = Some(1)),
           Act(CRCLO_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, timer = TimerOp.LoadT0, sr = SrOp.LoadCrcLo, cnt = CntOp.LoadNCfg),
           name = "pkt_crc_lo_start"),
      Rule(Key(state = Some(CRCLO_LO), timerZero = Some(1)),
           Act(CRCLO_HI, outB = OutOp.Drive1, timer = TimerOp.LoadT0),
           name = "pkt_crc_lo_clk"),
      Rule(Key(state = Some(CRCLO_HI), timerZero = Some(1), cntZero = Some(0)),
           Act(CRCLO_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, timer = TimerOp.LoadT0, sr = SrOp.Shift, cnt = CntOp.Dec),
           name = "pkt_crc_lo_next"),
      Rule(Key(state = Some(CRCLO_HI), timerZero = Some(1), cntZero = Some(1)),
           Act(EOF_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, timer = TimerOp.LoadT0, sr = SrOp.LoadConst, cnt = CntOp.LoadNCfg),
           name = "pkt_eof_start"),
      Rule(Key(state = Some(EOF_LO), timerZero = Some(1)),
           Act(EOF_HI, outB = OutOp.Drive1, timer = TimerOp.LoadT0),
           name = "pkt_eof_hi"),
      // Bank 1 (indices 16..18) in 2x24 ganged mode:
      Rule(Key(state = Some(EOF_HI), timerZero = Some(1), cntZero = Some(0)),
           Act(EOF_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, timer = TimerOp.LoadT0, sr = SrOp.Shift, cnt = CntOp.Dec),
           name = "pkt_eof_next"),
      Rule(Key(state = Some(EOF_HI), timerZero = Some(1), cntZero = Some(1)),
           Act(CS_HOLD, outB = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "pkt_cs_hold"),
      Rule(Key(state = Some(CS_HOLD), timerZero = Some(1)),
           Act(IDLE, outC = OutCOp.Drive1, evOut = EvOutOp.FireHostIrq),
           name = "pkt_done_irq")
    )
  }

  /**
   * USB-LS NRZI + 6-Consecutive-1s Bit-Stuffing TX (outA = D+, T0 = bit_cell - 2, auxCfg = 5, N_cfg = 7).
   * Idle = 1 (J). NRZI: '0' = toggle, '1' = hold. After 6 consecutive '1's, inserts a stuffed '0' (toggle)
   * with identical (T0 + 2)-cycle cell width before continuing, ending with a 1-cell Drive0 EOP -> Idle(1).
   */
  def usbNrziStuffTxRules(): Seq[Rule] = {
    val IDLE            = 0
    val PREP_BIT        = 1
    val BIT_WAIT        = 2
    val BIT_WAIT_6TH    = 3
    val STUFF_PREP      = 4
    val BIT_WAIT_STUFF  = 5
    val STUFF_LAST      = 6
    val LAST_STUFF_WAIT = 7
    val EOP_WAIT        = 8
    Seq(
      Rule(Key(state = Some(IDLE), txValid = Some(1)),
           Act(PREP_BIT, outA = OutOp.Drive1, timer = TimerOp.Pause, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg, aux = AuxOp.LoadAuxCfg),
           name = "usb_start"),
      Rule(Key(state = Some(IDLE)),
           Act(IDLE, outA = OutOp.Drive1),
           name = "usb_idle_j"),
      Rule(Key(state = Some(PREP_BIT), srBit = Some(0)),
           Act(BIT_WAIT, outA = OutOp.Toggle, timer = TimerOp.LoadT0, aux = AuxOp.LoadAuxCfg),
           name = "usb_tx_zero"),
      Rule(Key(state = Some(PREP_BIT), srBit = Some(1), auxZero = Some(0)),
           Act(BIT_WAIT, outA = OutOp.Hold, timer = TimerOp.LoadT0, aux = AuxOp.Dec),
           name = "usb_tx_one"),
      Rule(Key(state = Some(PREP_BIT), srBit = Some(1), auxZero = Some(1)),
           Act(BIT_WAIT_6TH, outA = OutOp.Hold, timer = TimerOp.LoadT0),
           name = "usb_tx_sixth_one"),
      Rule(Key(state = Some(BIT_WAIT), timerZero = Some(1), cntZero = Some(0)),
           Act(PREP_BIT, timer = TimerOp.Pause, sr = SrOp.Shift, cnt = CntOp.Dec),
           name = "usb_next_bit"),
      Rule(Key(state = Some(BIT_WAIT), timerZero = Some(1), cntZero = Some(1), txValid = Some(1)),
           Act(PREP_BIT, timer = TimerOp.Pause, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg),
           name = "usb_next_byte"),
      Rule(Key(state = Some(BIT_WAIT), timerZero = Some(1), cntZero = Some(1)),
           Act(EOP_WAIT, outA = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "usb_eop"),
      Rule(Key(state = Some(BIT_WAIT_6TH), timerZero = Some(1), cntZero = Some(0)),
           Act(STUFF_PREP, timer = TimerOp.Pause, sr = SrOp.Shift, cnt = CntOp.Dec),
           name = "usb_stuff_mid"),
      Rule(Key(state = Some(BIT_WAIT_6TH), timerZero = Some(1), cntZero = Some(1), txValid = Some(1)),
           Act(STUFF_PREP, timer = TimerOp.Pause, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg),
           name = "usb_stuff_byte_end"),
      Rule(Key(state = Some(BIT_WAIT_6TH), timerZero = Some(1), cntZero = Some(1)),
           Act(STUFF_LAST, timer = TimerOp.Pause),
           name = "usb_stuff_pkt_end"),
      Rule(Key(state = Some(STUFF_PREP)),
           Act(BIT_WAIT_STUFF, outA = OutOp.Toggle, timer = TimerOp.LoadT0, aux = AuxOp.LoadAuxCfg),
           name = "usb_emit_stuff"),
      Rule(Key(state = Some(BIT_WAIT_STUFF), timerZero = Some(1)),
           Act(PREP_BIT, timer = TimerOp.Pause),
           name = "usb_resume_after_stuff"),
      Rule(Key(state = Some(STUFF_LAST)),
           Act(LAST_STUFF_WAIT, outA = OutOp.Toggle, timer = TimerOp.LoadT0, aux = AuxOp.LoadAuxCfg),
           name = "usb_emit_last_stuff"),
      Rule(Key(state = Some(LAST_STUFF_WAIT), timerZero = Some(1)),
           Act(EOP_WAIT, outA = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "usb_last_stuff_eop"),
      Rule(Key(state = Some(EOP_WAIT), timerZero = Some(1)),
           Act(IDLE, outA = OutOp.Drive1),
           name = "usb_eop_done")
    )
  }

  /**
   * 44-Rule Bidirectional I2C Master across all 4 TCAM banks (1x48 ganged, mergeAll=merge01=merge23=1):
   * Write -> Repeated-START -> Read with Master ACK/NACK and clock stretching.
   *   - auxCfg = 0: Multi-byte Write (START -> all TX FIFO bytes w/ ACK check -> STOP)
   *   - auxCfg > 0: Write-then-Repeated-START Read (START -> TX FIFO bytes -> RSTART -> constCfg[addr+R] ->
   *                 read auxCfg bytes into RX FIFO with Master ACK/NACK -> STOP)
   * Separates every SCL-fall and SDA-change into distinct states (non-zero tHD;DAT and tSU;DAT), releases
   * lines with OutOp.HiZ alongside odMask[1:0] on SDA=outA/inA and SCL=outB/inB, respects the 2-FF sync
   * (T1 >= 4), and after every SCL release waits for SCL to read high, so a slave can stretch any bit:
   * data, ACK, Master ACK, repeated START and STOP.
   * Uses OffMatchMode[3]=1 (phaseKeyMode: Key[16]=outC) + state[0..25] so TX payload and RADDR
   * share one unified byte-shift + ACK subroutine (42 rules and 32 states down to 34 and 25; the NACK
   * drain below adds 2 rules and 1 state).
   * On a slave NACK it raises the host IRQ, discards everything left in the TX FIFO (NACK_DRAIN),
   * including any transfer queued behind this one, then sends STOP. Without the drain, the leftover
   * bytes would start new transfers with a data byte in the address slot.
   * START hold (tHD;STA), repeated-START setup (tSU;STA), STOP setup (tSU;STO) and the bus-free time
   * after STOP (tBUF) are each two T0 periods, 2 * (T0 + 1) cycles, the same as SCL's low time. UM10204's
   * minimum low time is at least as long as all four in every speed mode, so a T0 that meets tLOW meets
   * them too. The setup times count from when SCL reads high, so they also hold after a stretch. The two
   * periods are counted with outC as a phase bit (outC only means "address byte" at TX_ACK_HIGH).
   * Requires odMask=0x03, outA=SDA, outB=SCL, msbFirst=1, constCfg=((addr<<1)|1), auxCfg=readLen.
   */
  def i2cMasterBidir1x48Rules(): Seq[Rule] = {
    val IDLE            = 0
    val START_HOLD      = 1
    val TX_SCL_LO       = 2
    val TX_BIT_LOW      = 3
    val TX_BIT_WAIT_SCL = 4
    val TX_BIT_HIGH     = 5
    val TX_ACK_SCL_LO   = 6
    val TX_ACK_LOW      = 7
    val TX_ACK_WAIT_SCL = 8
    val TX_ACK_HIGH     = 9
    val RSTART_SCL_LO   = 10
    val RSTART_LOW      = 11
    val RSTART_WAIT_SCL = 12
    val RSTART_HOLD     = 13
    val RX_SCL_LO       = 14
    val RX_BIT_LOW      = 15
    val RX_BIT_WAIT_SCL = 16
    val RX_BIT_HIGH     = 17
    val MACK_SCL_LO     = 18
    val MACK_LOW        = 19
    val MACK_WAIT_SCL   = 20
    val MACK_HIGH       = 21
    val STOP_0          = 22
    val STOP_1          = 23
    val STOP_WAIT_SCL   = 24
    val NACK_DRAIN      = 25
    val RSTART_SETUP    = 26
    val STOP_SETUP      = 27
    val BUS_FREE        = 28

    Seq(
      Rule(Key(state = Some(IDLE), txValid = Some(1)),
           Act(START_HOLD, outA = OutOp.Drive0, outB = OutOp.HiZ, outC = OutCOp.Drive0, timer = TimerOp.LoadT0,
               cnt = CntOp.LoadNCfg, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, aux = AuxOp.LoadAuxCfg),
           name = "bi2c_start"),
      Rule(Key(state = Some(IDLE)),
           Act(IDLE, outA = OutOp.HiZ, outB = OutOp.HiZ, outC = OutCOp.Drive0),
           name = "bi2c_idle"),
      Rule(Key(state = Some(START_HOLD), timerZero = Some(1), sameBit = Some(0)),
           Act(START_HOLD, outC = OutCOp.Drive1, timer = TimerOp.LoadT0),
           name = "bi2c_start_hold_2"),
      Rule(Key(state = Some(START_HOLD), timerZero = Some(1), sameBit = Some(1)),
           Act(TX_SCL_LO, outA = OutOp.Hold, outB = OutOp.Drive0, outC = OutCOp.Drive0, timer = TimerOp.LoadT0),
           name = "bi2c_start_scl_fall"),
      Rule(Key(state = Some(TX_SCL_LO), timerZero = Some(1)),
           Act(TX_BIT_LOW, outA = OutOp.DriveSrBit, timer = TimerOp.LoadT0),
           name = "bi2c_tx_sda_set"),
      Rule(Key(state = Some(TX_BIT_LOW), timerZero = Some(1)),
           Act(TX_BIT_WAIT_SCL, outB = OutOp.HiZ, timer = TimerOp.LoadT1),
           name = "bi2c_tx_scl_rel"),
      Rule(Key(state = Some(TX_BIT_WAIT_SCL), timerZero = Some(1), inB = Some(1)),
           Act(TX_BIT_HIGH, timer = TimerOp.LoadT0),
           name = "bi2c_tx_scl_high"),
      Rule(Key(state = Some(TX_BIT_HIGH), timerZero = Some(1), cntZero = Some(0)),
           Act(TX_SCL_LO, outA = OutOp.Hold, outB = OutOp.Drive0, timer = TimerOp.LoadT0,
               cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "bi2c_tx_next_bit"),
      Rule(Key(state = Some(TX_BIT_HIGH), timerZero = Some(1), cntZero = Some(1)),
           Act(TX_ACK_SCL_LO, outA = OutOp.Hold, outB = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "bi2c_tx_ack_scl_fall"),
      Rule(Key(state = Some(TX_ACK_SCL_LO), timerZero = Some(1)),
           Act(TX_ACK_LOW, outA = OutOp.HiZ, timer = TimerOp.LoadT0),
           name = "bi2c_tx_ack_sda_rel"),
      Rule(Key(state = Some(TX_ACK_LOW), timerZero = Some(1)),
           Act(TX_ACK_WAIT_SCL, outB = OutOp.HiZ, timer = TimerOp.LoadT1),
           name = "bi2c_tx_ack_scl_rel"),
      Rule(Key(state = Some(TX_ACK_WAIT_SCL), timerZero = Some(1), inB = Some(1)),
           Act(TX_ACK_HIGH, timer = TimerOp.LoadT0),
           name = "bi2c_tx_ack_high"),
      Rule(Key(state = Some(TX_ACK_HIGH), timerZero = Some(1), inA = Some(0), sameBit = Some(0), txValid = Some(1)),
           Act(TX_SCL_LO, outA = OutOp.Hold, outB = OutOp.Drive0, timer = TimerOp.LoadT0,
               cnt = CntOp.LoadNCfg, sr = SrOp.LoadTx, fifo = FifoOp.PopTx),
           name = "bi2c_tx_next_byte"),

      Rule(Key(state = Some(TX_ACK_HIGH), timerZero = Some(1), inA = Some(0), sameBit = Some(0), txValid = Some(0), auxZero = Some(0)),
           Act(RSTART_SCL_LO, outA = OutOp.Hold, outB = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "bi2c_tx_to_rstart"),
      Rule(Key(state = Some(TX_ACK_HIGH), timerZero = Some(1), inA = Some(0), sameBit = Some(0), txValid = Some(0), auxZero = Some(1)),
           Act(STOP_0, outA = OutOp.Hold, outB = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "bi2c_tx_done_stop"),
      Rule(Key(state = Some(TX_ACK_HIGH), timerZero = Some(1), inA = Some(0), sameBit = Some(1)),
           Act(RX_SCL_LO, outA = OutOp.Hold, outB = OutOp.Drive0, timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg),
           name = "bi2c_raddr_to_rx"),
      Rule(Key(state = Some(TX_ACK_HIGH), timerZero = Some(1), inA = Some(1)),
           Act(NACK_DRAIN, outA = OutOp.Hold, outB = OutOp.Drive0, timer = TimerOp.LoadT0, evOut = EvOutOp.FireHostIrq),
           name = "bi2c_tx_nack_abort"),
      Rule(Key(state = Some(RSTART_SCL_LO), timerZero = Some(1)),
           Act(RSTART_LOW, outA = OutOp.HiZ, timer = TimerOp.LoadT0),
           name = "bi2c_rstart_sda_rel"),
      Rule(Key(state = Some(RSTART_LOW), timerZero = Some(1)),
           Act(RSTART_WAIT_SCL, outB = OutOp.HiZ, timer = TimerOp.LoadT1),
           name = "bi2c_rstart_scl_rel"),
      Rule(Key(state = Some(RSTART_WAIT_SCL), timerZero = Some(1), inB = Some(1)),
           Act(RSTART_SETUP, outC = OutCOp.Drive0, timer = TimerOp.LoadT0),
           name = "bi2c_rstart_scl_high"),
      Rule(Key(state = Some(RSTART_SETUP), timerZero = Some(1), sameBit = Some(0)),
           Act(RSTART_SETUP, outC = OutCOp.Drive1, timer = TimerOp.LoadT0),
           name = "bi2c_rstart_setup_2"),
      Rule(Key(state = Some(RSTART_SETUP), timerZero = Some(1), sameBit = Some(1)),
           Act(RSTART_HOLD, outA = OutOp.Drive0, outC = OutCOp.Drive0, timer = TimerOp.LoadT0,
               cnt = CntOp.LoadNCfg, sr = SrOp.LoadConst, aux = AuxOp.Dec),
           name = "bi2c_rstart_sda_fall"),
      Rule(Key(state = Some(RSTART_HOLD), timerZero = Some(1), sameBit = Some(0)),
           Act(RSTART_HOLD, outC = OutCOp.Drive1, timer = TimerOp.LoadT0),
           name = "bi2c_rstart_hold_2"),
      // outC stays 1 from here: the next byte is the read address
      Rule(Key(state = Some(RSTART_HOLD), timerZero = Some(1), sameBit = Some(1)),
           Act(TX_SCL_LO, outA = OutOp.Hold, outB = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "bi2c_rstart_scl_fall"),
      Rule(Key(state = Some(RX_SCL_LO), timerZero = Some(1)),
           Act(RX_BIT_LOW, outA = OutOp.HiZ, timer = TimerOp.LoadT0),
           name = "bi2c_rx_sda_rel"),
      Rule(Key(state = Some(RX_BIT_LOW), timerZero = Some(1)),
           Act(RX_BIT_WAIT_SCL, outB = OutOp.HiZ, timer = TimerOp.LoadT1),
           name = "bi2c_rx_scl_rel"),
      Rule(Key(state = Some(RX_BIT_WAIT_SCL), timerZero = Some(1), inB = Some(1)),
           Act(RX_BIT_HIGH, timer = TimerOp.LoadT0),
           name = "bi2c_rx_scl_high"),
      Rule(Key(state = Some(RX_BIT_HIGH), timerZero = Some(1), cntZero = Some(0)),
           Act(RX_SCL_LO, outA = OutOp.HiZ, outB = OutOp.Drive0, timer = TimerOp.LoadT0,
               cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "bi2c_rx_sample_bit"),

      Rule(Key(state = Some(RX_BIT_HIGH), timerZero = Some(1), cntZero = Some(1)),
           Act(MACK_SCL_LO, outA = OutOp.Hold, outB = OutOp.Drive0, timer = TimerOp.LoadT0,
               sr = SrOp.Shift, fifo = FifoOp.PushRx),
           name = "bi2c_rx_push_byte"),
      Rule(Key(state = Some(MACK_SCL_LO), timerZero = Some(1), auxZero = Some(0)),
           Act(MACK_LOW, outA = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "bi2c_mack_sda_zero"),
      Rule(Key(state = Some(MACK_SCL_LO), timerZero = Some(1), auxZero = Some(1)),
           Act(MACK_LOW, outA = OutOp.HiZ, timer = TimerOp.LoadT0),
           name = "bi2c_mack_sda_one"),
      Rule(Key(state = Some(MACK_LOW), timerZero = Some(1)),
           Act(MACK_WAIT_SCL, outB = OutOp.HiZ, timer = TimerOp.LoadT1),
           name = "bi2c_mack_scl_rel"),
      Rule(Key(state = Some(MACK_WAIT_SCL), timerZero = Some(1), inB = Some(1)),
           Act(MACK_HIGH, timer = TimerOp.LoadT0),
           name = "bi2c_mack_scl_high"),
      Rule(Key(state = Some(MACK_HIGH), timerZero = Some(1), auxZero = Some(0)),
           Act(RX_SCL_LO, outA = OutOp.Hold, outB = OutOp.Drive0, timer = TimerOp.LoadT0,
               cnt = CntOp.LoadNCfg, aux = AuxOp.Dec),
           name = "bi2c_rx_next_byte"),
      Rule(Key(state = Some(MACK_HIGH), timerZero = Some(1), auxZero = Some(1)),
           Act(STOP_0, outA = OutOp.Hold, outB = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "bi2c_rx_last_stop"),
      Rule(Key(state = Some(STOP_0), timerZero = Some(1)),
           Act(STOP_1, outA = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "bi2c_stop_sda_low"),
      Rule(Key(state = Some(STOP_1), timerZero = Some(1)),
           Act(STOP_WAIT_SCL, outB = OutOp.HiZ, timer = TimerOp.LoadT1),
           name = "bi2c_stop_scl_rel"),
      Rule(Key(state = Some(STOP_WAIT_SCL), timerZero = Some(1), inB = Some(1)),
           Act(STOP_SETUP, outC = OutCOp.Drive0, timer = TimerOp.LoadT0),
           name = "bi2c_stop_scl_high"),
      Rule(Key(state = Some(STOP_SETUP), timerZero = Some(1), sameBit = Some(0)),
           Act(STOP_SETUP, outC = OutCOp.Drive1, timer = TimerOp.LoadT0),
           name = "bi2c_stop_setup_2"),
      Rule(Key(state = Some(STOP_SETUP), timerZero = Some(1), sameBit = Some(1)),
           Act(BUS_FREE, outA = OutOp.HiZ, outB = OutOp.HiZ, outC = OutCOp.Drive0, timer = TimerOp.LoadT0),
           name = "bi2c_stop_sda_rise"),
      Rule(Key(state = Some(BUS_FREE), timerZero = Some(1), sameBit = Some(0)),
           Act(BUS_FREE, outC = OutCOp.Drive1, timer = TimerOp.LoadT0),
           name = "bi2c_bus_free_2"),
      Rule(Key(state = Some(BUS_FREE), timerZero = Some(1), sameBit = Some(1)),
           Act(IDLE, outA = OutOp.HiZ, outB = OutOp.HiZ, outC = OutCOp.Drive0),
           name = "bi2c_stop_done"),
      // NACK: drop the rest of this transfer (SCL held low), then STOP
      Rule(Key(state = Some(NACK_DRAIN), txValid = Some(1)),
           Act(NACK_DRAIN, fifo = FifoOp.PopTx),
           name = "bi2c_nack_drain"),
      Rule(Key(state = Some(NACK_DRAIN), txValid = Some(0)),
           Act(STOP_0, timer = TimerOp.LoadT0),
           name = "bi2c_nack_stop")
    )
  }

  /**
   * 10-Rule Left-Justified I2S Stereo Audio TX (fits in 1x12 bank, MSB-first).
   * outA = SD, outB = BCLK, outC = LRCLK (0 = Left, 1 = Right).
   * Pops alternating [L0, R0, L1, R1, ...] samples from TX FIFO with back-to-back zero-gap framing.
   */
  def i2sStereoTxRules(): Seq[Rule] = {
    val IDLE = 0
    val L_LO = 1
    val L_HI = 2
    val R_LO = 3
    val R_HI = 4
    Seq(
      Rule(Key(state = Some(IDLE), txValid = Some(1)),
           Act(L_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, outC = OutCOp.Drive0,
               timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, sr = SrOp.LoadTx, fifo = FifoOp.PopTx),
           name = "i2s_start_left"),
      Rule(Key(state = Some(IDLE)),
           Act(IDLE, outA = OutOp.Drive0, outB = OutOp.Drive0, outC = OutCOp.Drive0),
           name = "i2s_idle"),
      Rule(Key(state = Some(L_LO), timerZero = Some(1)),
           Act(L_HI, outB = OutOp.Drive1, timer = TimerOp.LoadT0),
           name = "i2s_left_rise"),
      Rule(Key(state = Some(L_HI), timerZero = Some(1), cntZero = Some(0)),
           Act(L_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "i2s_left_next"),
      Rule(Key(state = Some(L_HI), timerZero = Some(1), cntZero = Some(1), txValid = Some(1)),
           Act(R_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, outC = OutCOp.Drive1,
               timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, sr = SrOp.LoadTx, fifo = FifoOp.PopTx),
           name = "i2s_to_right"),
      Rule(Key(state = Some(L_HI), timerZero = Some(1), cntZero = Some(1)),
           Act(IDLE, outA = OutOp.Drive0, outB = OutOp.Drive0, outC = OutCOp.Drive0),
           name = "i2s_left_done"),
      Rule(Key(state = Some(R_LO), timerZero = Some(1)),
           Act(R_HI, outB = OutOp.Drive1, timer = TimerOp.LoadT0),
           name = "i2s_right_rise"),
      Rule(Key(state = Some(R_HI), timerZero = Some(1), cntZero = Some(0)),
           Act(R_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "i2s_right_next"),
      Rule(Key(state = Some(R_HI), timerZero = Some(1), cntZero = Some(1), txValid = Some(1)),
           Act(L_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, outC = OutCOp.Drive0,
               timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, sr = SrOp.LoadTx, fifo = FifoOp.PopTx),
           name = "i2s_next_frame"),
      Rule(Key(state = Some(R_HI), timerZero = Some(1), cntZero = Some(1)),
           Act(IDLE, outA = OutOp.Drive0, outB = OutOp.Drive0, outC = OutCOp.Drive0),
           name = "i2s_done")
    )
  }

  /**
   * 7-Rule Full-Duplex SPI Mode 0 Slave (fits in 1x12 bank, MSB-first).
   * inA = MOSI, inB = external SCLK, outA = MISO.
   * Pre-stages first TX byte from TX FIFO onto MISO, samples MOSI on SCLK rising edge,
   * updates MISO on SCLK falling edge, and streams multi-byte frames back-to-back.
   */
  def spiSlaveMode0Rules(): Seq[Rule] = {
    val IDLE      = 0
    val WAIT_RISE = 1
    val WAIT_FALL = 2
    val LAST_FALL = 3
    Seq(
      Rule(Key(state = Some(IDLE), txValid = Some(1)),
           Act(WAIT_RISE, outA = OutOp.DriveSrBit, timer = TimerOp.Pause,
               sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg),
           name = "spis_arm_tx"),
      Rule(Key(state = Some(IDLE)),
           Act(IDLE, outA = OutOp.Drive0, timer = TimerOp.Pause),
           name = "spis_idle"),
      Rule(Key(state = Some(WAIT_RISE), inBRise = Some(1), cntZero = Some(0)),
           Act(WAIT_FALL, timer = TimerOp.Pause, sr = SrOp.Shift),
           name = "spis_sample_mid"),
      Rule(Key(state = Some(WAIT_RISE), inBRise = Some(1), cntZero = Some(1)),
           Act(LAST_FALL, timer = TimerOp.Pause, sr = SrOp.Shift, fifo = FifoOp.PushRx),
           name = "spis_sample_last"),
      Rule(Key(state = Some(WAIT_FALL), inBFall = Some(1)),
           Act(WAIT_RISE, outA = OutOp.DriveSrBit, timer = TimerOp.Pause, cnt = CntOp.Dec),
           name = "spis_fall_drive"),
      Rule(Key(state = Some(LAST_FALL), inBFall = Some(1), txValid = Some(1)),
           Act(WAIT_RISE, outA = OutOp.DriveSrBit, timer = TimerOp.Pause,
               sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg),
           name = "spis_next_byte"),
      Rule(Key(state = Some(LAST_FALL), inBFall = Some(1)),
           Act(IDLE, outA = OutOp.Drive0, evOut = EvOutOp.FireHostIrq),
           name = "spis_done")
    )
  }

  /**
   * 12-Rule SPI Mode 0 Slave with Hardware CS_N Gating (v1.4 OffEvPinSel, fits in 1x12 bank).
   * inA = MOSI, inB = SCLK, evIn[0] = CS_N (active low), outA = MISO (Hi-Z when deselected).
   * Preserves a preloaded TX byte across CS_N deassertion between 1-byte frames (IDLE_PRE / WAIT_B0_TX).
   */
  def spiSlaveCsMode0Rules(): Seq[Rule] = {
    val IDLE       = 0
    val IDLE_PRE   = 1
    val WAIT_B0_TX = 2
    val LAST_FALL  = 4
    val WAIT_RISE  = 5
    val WAIT_FALL  = 6
    Seq(
      Rule(Key(state = Some(IDLE), evIn = Some(0), evInMask = Some(1), txValid = Some(1)),
           Act(WAIT_B0_TX, outA = OutOp.DriveSrBit, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg),
           name = "spis_cs_arm_tx"),
      Rule(Key(state = Some(IDLE), evIn = Some(0), evInMask = Some(1)),
           Act(WAIT_RISE, outA = OutOp.DriveSrBit, sr = SrOp.LoadConst, cnt = CntOp.LoadNCfg),
           name = "spis_cs_arm_const"),
      Rule(Key(state = Some(IDLE)),
           Act(IDLE, outA = OutOp.HiZ),
           name = "spis_cs_idle_hiz"),
      Rule(Key(state = Some(IDLE_PRE), evIn = Some(0), evInMask = Some(1)),
           Act(WAIT_B0_TX, outA = OutOp.DriveSrBit, cnt = CntOp.LoadNCfg),
           name = "spis_cs_rearm_pre"),
      Rule(Key(state = Some(WAIT_B0_TX), evIn = Some(1), evInMask = Some(1)),
           Act(IDLE_PRE, outA = OutOp.HiZ),
           name = "spis_cs_save_pre"),
      Rule(Key(state = Some(WAIT_B0_TX), evIn = Some(0), evInMask = Some(1), inBRise = Some(1)),
           Act(WAIT_FALL, sr = SrOp.Shift),
           name = "spis_cs_sample_b0"),
      Rule(Key(state = Some(4), stateMask = Some(0x1c), evIn = Some(1), evInMask = Some(1)),
           Act(IDLE, outA = OutOp.HiZ),
           name = "spis_cs_abort_active"),
      Rule(Key(state = Some(WAIT_RISE), evIn = Some(0), evInMask = Some(1), inBRise = Some(1), cntZero = Some(0)),
           Act(WAIT_FALL, sr = SrOp.Shift),
           name = "spis_cs_sample_mid"),
      Rule(Key(state = Some(WAIT_RISE), evIn = Some(0), evInMask = Some(1), inBRise = Some(1), cntZero = Some(1)),
           Act(LAST_FALL, sr = SrOp.Shift, fifo = FifoOp.PushRx, evOut = EvOutOp.FireHostIrq),
           name = "spis_cs_sample_last"),
      Rule(Key(state = Some(WAIT_FALL), evIn = Some(0), evInMask = Some(1), inBFall = Some(1)),
           Act(WAIT_RISE, outA = OutOp.DriveSrBit, cnt = CntOp.Dec),
           name = "spis_cs_fall_drive"),
      Rule(Key(state = Some(LAST_FALL), evIn = Some(0), evInMask = Some(1), inBFall = Some(1), txValid = Some(1)),
           Act(WAIT_B0_TX, outA = OutOp.DriveSrBit, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg),
           name = "spis_cs_next_tx"),
      Rule(Key(state = Some(LAST_FALL), evIn = Some(0), evInMask = Some(1), inBFall = Some(1)),
           Act(WAIT_RISE, outA = OutOp.DriveSrBit, sr = SrOp.LoadConst, cnt = CntOp.LoadNCfg),
           name = "spis_cs_next_const")
    )
  }

  /**
   * 8-Rule Left-Justified I2S Stereo Audio RX (v1.4 OffEvPinSel, fits in 1x12 bank, MSB-first).
   * inA = SD, inB = BCLK, evIn[0] = LRCLK (0 = Left, 1 = Right). Requires nCfg = 6 (7 remaining shifts after entry).
   */
  def i2sStereoRxRules(): Seq[Rule] = {
    val IDLE   = 0
    val CAP_L  = 1
    val WAIT_R = 2
    val CAP_R  = 3
    Seq(
      Rule(Key(state = Some(IDLE), evIn = Some(0), evInMask = Some(1), inBRise = Some(1)),
           Act(CAP_L, cnt = CntOp.LoadNCfg, sr = SrOp.Shift),
           name = "i2srx_l_start"),
      Rule(Key(state = Some(CAP_L), evIn = Some(0), evInMask = Some(1), inBRise = Some(1), cntZero = Some(0)),
           Act(CAP_L, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "i2srx_l_bit"),
      Rule(Key(state = Some(CAP_L), evIn = Some(0), evInMask = Some(1), inBRise = Some(1), cntZero = Some(1)),
           Act(WAIT_R, sr = SrOp.Shift, fifo = FifoOp.PushRx),
           name = "i2srx_l_push"),
      Rule(Key(state = Some(CAP_L), evIn = Some(1), evInMask = Some(1)),
           Act(IDLE),
           name = "i2srx_l_abort"),
      Rule(Key(state = Some(WAIT_R), evIn = Some(1), evInMask = Some(1), inBRise = Some(1)),
           Act(CAP_R, cnt = CntOp.LoadNCfg, sr = SrOp.Shift),
           name = "i2srx_r_start"),
      Rule(Key(state = Some(CAP_R), evIn = Some(1), evInMask = Some(1), inBRise = Some(1), cntZero = Some(0)),
           Act(CAP_R, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "i2srx_r_bit"),
      Rule(Key(state = Some(CAP_R), evIn = Some(1), evInMask = Some(1), inBRise = Some(1), cntZero = Some(1)),
           Act(IDLE, sr = SrOp.Shift, fifo = FifoOp.PushRx, evOut = EvOutOp.FireHostIrq),
           name = "i2srx_r_push"),
      Rule(Key(state = Some(CAP_R), evIn = Some(0), evInMask = Some(1)),
           Act(IDLE),
           name = "i2srx_r_abort")
    )
  }

  /**
   * 11-Rule DMX512 Stage-Lighting TX (fits in 1x12 bank, LSB-first, 8N2).
   * T0 = 1 bit cell (4 us nominal), T1 = 2 bit cells (2 stop bits), constCfg = DMX Start Code (0x00).
   * BREAK = (auxCfg + 1) x (T1 + 1) cycles: auxCfg = 11 gives 96 us (E1.11: at least 92 us from a
   * transmitter). MAB = (T1 + 1) + (T0 + 1) = 3 cells = 12 us (E1.11 transmitter minimum).
   */
  def dmx512TxRules(): Seq[Rule] = {
    val IDLE      = 0
    val BREAK     = 1
    val MAB       = 2
    val START_BIT = 3
    val DATA      = 4
    val STOP2     = 5
    val MAB2      = 6
    Seq(
      Rule(Key(state = Some(IDLE), txValid = Some(1)),
           Act(BREAK, outA = OutOp.Drive0, timer = TimerOp.LoadT1, aux = AuxOp.LoadAuxCfg),
           name = "dmx_break_start"),
      Rule(Key(state = Some(IDLE)),
           Act(IDLE, outA = OutOp.Drive1),
           name = "dmx_idle"),
      Rule(Key(state = Some(BREAK), timerZero = Some(1), auxZero = Some(0)),
           Act(BREAK, outA = OutOp.Drive0, timer = TimerOp.LoadT1, aux = AuxOp.Dec),
           name = "dmx_break_hold"),
      Rule(Key(state = Some(BREAK), timerZero = Some(1), auxZero = Some(1)),
           Act(MAB, outA = OutOp.Drive1, timer = TimerOp.LoadT1, sr = SrOp.LoadConst, cnt = CntOp.LoadNCfg),
           name = "dmx_mab"),
      Rule(Key(state = Some(MAB), timerZero = Some(1)),
           Act(MAB2, timer = TimerOp.LoadT0),
           name = "dmx_mab_extend"),
      Rule(Key(state = Some(MAB2), timerZero = Some(1)),
           Act(START_BIT, outA = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "dmx_start_code"),
      Rule(Key(state = Some(START_BIT), timerZero = Some(1)),
           Act(DATA, outA = OutOp.DriveSrBit, timer = TimerOp.LoadT0),
           name = "dmx_bit0"),
      Rule(Key(state = Some(DATA), timerZero = Some(1), cntZero = Some(0)),
           Act(DATA, outA = OutOp.DriveSrBit, timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "dmx_next_bit"),
      Rule(Key(state = Some(DATA), timerZero = Some(1), cntZero = Some(1)),
           Act(STOP2, outA = OutOp.Drive1, timer = TimerOp.LoadT1),
           name = "dmx_stop2"),
      Rule(Key(state = Some(STOP2), timerZero = Some(1), txValid = Some(1)),
           Act(START_BIT, outA = OutOp.Drive0, timer = TimerOp.LoadT0,
               sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg),
           name = "dmx_next_slot"),
      Rule(Key(state = Some(STOP2), timerZero = Some(1)),
           Act(IDLE, outA = OutOp.Drive1, evOut = EvOutOp.FireHostIrq),
           name = "dmx_done")
    )
  }

  /**
   * 21-Rule NEC Infrared Pulse-Distance RX (2x24 ganged, LSB first). inA = active-low demodulated IR sensor.
   * T0 + 1 cycles is the shortest leader low accepted (a glitch filter; the 16-bit timer can't time the whole
   * 9 ms). T1 + 1 cycles (about 1.125 ms) separates a 0 space (562 us) from a 1 space (1687 us), and is also the
   * unit for the other limits: after the leader, a high of under aux_cfg x (T1 + 1) (3.4 ms with aux_cfg = 3)
   * followed by a short mark is a repeat code (2.25 ms), which raises the host IRQ without pushing anything;
   * a longer one (4.5 ms) starts a frame, whose aux_cfg + 1 bytes are pushed with the IRQ after the last.
   * A mark longer than T1 + 1, a space longer than 2(T1 + 1) or a leader space longer than (aux_cfg + 2)(T1 + 1)
   * drops back to IDLE, so a cut-off frame or noise can't leave the receiver out of step.
   */
  def necIrRxRules(): Seq[Rule] = {
    val IDLE        = 0
    val LEAD_CHK    = 1
    val LEAD_LOW    = 2
    val REPEAT_MARK = 3
    val LEAD_SPACE  = 4
    val LEAD_LONG   = 5
    val MARK        = 6
    val SPACE_WAIT  = 7
    val SPACE_1     = 8
    Seq(
      // Leader: low for at least T0 + 1 cycles, then time the high that follows in T1 periods (aux counts them)
      Rule(Key(state = Some(IDLE), inAFall = Some(1)),
           Act(LEAD_CHK, timer = TimerOp.LoadT0),
           name = "nec_lead_start"),
      Rule(Key(state = Some(LEAD_CHK), inA = Some(1)),
           Act(IDLE),
           name = "nec_lead_glitch_reject"),
      Rule(Key(state = Some(LEAD_CHK), timerZero = Some(1), inA = Some(0)),
           Act(LEAD_LOW, timer = TimerOp.Pause),
           name = "nec_lead_valid"),
      Rule(Key(state = Some(LEAD_LOW), inARise = Some(1)),
           Act(LEAD_SPACE, timer = TimerOp.LoadT1, aux = AuxOp.LoadAuxCfg),
           name = "nec_lead_space"),
      Rule(Key(state = Some(LEAD_SPACE), inAFall = Some(1), auxZero = Some(0)),
           Act(REPEAT_MARK, timer = TimerOp.LoadT1),
           name = "nec_repeat_code"),
      Rule(Key(state = Some(LEAD_SPACE), stateMask = Some(0x1e), inAFall = Some(1), auxZero = Some(1)),
           Act(MARK, timer = TimerOp.LoadT1, cnt = CntOp.LoadNCfg, aux = AuxOp.LoadAuxCfg),
           name = "nec_first_mark"),
      Rule(Key(state = Some(LEAD_SPACE), timerZero = Some(1), auxZero = Some(0), inAFall = Some(0)),
           Act(LEAD_SPACE, timer = TimerOp.LoadT1, aux = AuxOp.Dec),
           name = "nec_lead_space_count"),
      Rule(Key(state = Some(LEAD_SPACE), timerZero = Some(1), auxZero = Some(1), inAFall = Some(0)),
           Act(LEAD_LONG, timer = TimerOp.LoadT1),
           name = "nec_lead_space_long"),
      Rule(Key(state = Some(LEAD_LONG), timerZero = Some(1), inAFall = Some(0)),
           Act(IDLE),
           name = "nec_lead_space_timeout"),
      // Repeat code: the short mark after a 2.25 ms space
      Rule(Key(state = Some(REPEAT_MARK), inARise = Some(1)),
           Act(IDLE, evOut = EvOutOp.FireHostIrq),
           name = "nec_repeat_done"),
      Rule(Key(state = Some(REPEAT_MARK), timerZero = Some(1), inARise = Some(0)),
           Act(IDLE),
           name = "nec_repeat_timeout"),
      // Bits: a 562 us mark, then the space decides 0 (falls before T1 runs out) or 1
      Rule(Key(state = Some(MARK), inARise = Some(1)),
           Act(SPACE_WAIT, timer = TimerOp.LoadT1),
           name = "nec_space_start"),
      Rule(Key(state = Some(MARK), timerZero = Some(1), inARise = Some(0)),
           Act(IDLE),
           name = "nec_mark_timeout"),
      Rule(Key(state = Some(SPACE_WAIT), inAFall = Some(1), cntZero = Some(0)),
           Act(MARK, timer = TimerOp.LoadT1, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "nec_bit0_mid"),
      Rule(Key(state = Some(SPACE_WAIT), inAFall = Some(1), cntZero = Some(1), auxZero = Some(0)),
           Act(MARK, timer = TimerOp.LoadT1, cnt = CntOp.LoadNCfg, sr = SrOp.Shift, fifo = FifoOp.PushRx, aux = AuxOp.Dec),
           name = "nec_bit0_byte"),
      Rule(Key(state = Some(SPACE_WAIT), inAFall = Some(1), cntZero = Some(1), auxZero = Some(1)),
           Act(IDLE, sr = SrOp.Shift, fifo = FifoOp.PushRx, evOut = EvOutOp.FireHostIrq),
           name = "nec_bit0_done"),
      Rule(Key(state = Some(SPACE_WAIT), timerZero = Some(1), inA = Some(1)),
           Act(SPACE_1, timer = TimerOp.LoadT1, sr = SrOp.Shift),
           name = "nec_bit1_latched"),
      Rule(Key(state = Some(SPACE_1), inAFall = Some(1), cntZero = Some(0)),
           Act(MARK, timer = TimerOp.LoadT1, cnt = CntOp.Dec),
           name = "nec_bit1_mid"),
      Rule(Key(state = Some(SPACE_1), inAFall = Some(1), cntZero = Some(1), auxZero = Some(0)),
           Act(MARK, timer = TimerOp.LoadT1, cnt = CntOp.LoadNCfg, fifo = FifoOp.PushRx, aux = AuxOp.Dec),
           name = "nec_bit1_byte"),
      Rule(Key(state = Some(SPACE_1), inAFall = Some(1), cntZero = Some(1), auxZero = Some(1)),
           Act(IDLE, fifo = FifoOp.PushRx, evOut = EvOutOp.FireHostIrq),
           name = "nec_bit1_done"),
      Rule(Key(state = Some(SPACE_1), timerZero = Some(1), inAFall = Some(0)),
           Act(IDLE),
           name = "nec_space_timeout")
    )
  }

  /**
   * 7-Rule Event-Triggered SPI Mode 0 DAC Feed-Forward Responder (fits in 1x12 bank, MSB-first).
   * Fires in 1 cycle on evIn == 1 (evBus[0] from photonic coincidence engine),
   * popping next DAC word from TX FIFO (or falling back to constCfg if FIFO empty).
   */
  def eventSpiDacTxRules(): Seq[Rule] = {
    val IDLE    = 0
    val SCLK_LO = 1
    val SCLK_HI = 2
    val CS_HOLD = 3
    Seq(
      Rule(Key(state = Some(IDLE), evIn = Some(1), evInMask = Some(1), txValid = Some(1)),
           Act(SCLK_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, outC = OutCOp.Drive0,
               timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, sr = SrOp.LoadTx, fifo = FifoOp.PopTx),
           name = "evspi_start_fifo"),
      Rule(Key(state = Some(IDLE), evIn = Some(1), evInMask = Some(1)),
           Act(SCLK_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, outC = OutCOp.Drive0,
               timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, sr = SrOp.LoadConst),
           name = "evspi_start_const"),
      Rule(Key(state = Some(IDLE)),
           Act(IDLE, outB = OutOp.Drive0, outC = OutCOp.Drive1),
           name = "evspi_idle"),
      Rule(Key(state = Some(SCLK_LO), timerZero = Some(1)),
           Act(SCLK_HI, outB = OutOp.Drive1, timer = TimerOp.LoadT0),
           name = "evspi_rise"),
      Rule(Key(state = Some(SCLK_HI), timerZero = Some(1), cntZero = Some(0)),
           Act(SCLK_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0,
               timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "evspi_fall_shift"),
      Rule(Key(state = Some(SCLK_HI), timerZero = Some(1), cntZero = Some(1)),
           Act(CS_HOLD, outB = OutOp.Drive0, timer = TimerOp.LoadT0, sr = SrOp.Shift, fifo = FifoOp.PushRx),
           name = "evspi_last_push"),
      Rule(Key(state = Some(CS_HOLD), timerZero = Some(1)),
           Act(IDLE, outC = OutCOp.Drive1, evOut = EvOutOp.FireEv0),
           name = "evspi_cs_release")
    )
  }

  /**
   * 24-Rule Bidirectional I2C Target/Slave with Hardware 7-bit Address Match (fits in 2x24 ganged banks).
   * Requires srEqMode=1, srEq7Bit=1, msbFirst=1, constCfg=(addr7 << 1), nCfg=7, auxCfg=0, t0=4, odMask=0x01.
   * Responds to matching 7-bit Write/Read transactions (NACKing wrong addresses without CPU intervention),
   * pushes Write bytes into RX FIFO, serves Read bytes from TX FIFO until Master NACK, and supports Repeated-START.
   */
  def i2cTargetSlave2x24Rules(): Seq[Rule] = {
    val IDLE          = 0
    val ADDR_BIT      = 1
    val ADDR_CHK_WR   = 2
    val ADDR_CHK_RD   = 3
    val ACK_WAIT_RISE = 4
    val ACK_WAIT_FALL = 5
    val REL_TO_RX     = 6
    val RX_BIT        = 7
    val TX_BIT_RISE   = 8
    val ACK_DAT_PREP  = 9
    val TX_BIT_FALL   = 10
    val TX_DONE_FALL  = 11
    val TX_MACK_REL   = 12
    Seq(
      Rule(Key(state = Some(IDLE), inB = Some(1), inBRise = Some(0), inAFall = Some(1)),
           Act(ADDR_BIT, timer = TimerOp.Pause, cnt = CntOp.LoadNCfg, aux = AuxOp.LoadAuxCfg),
           name = "i2ct_start"),

      Rule(Key(state = Some(ADDR_BIT), inB = Some(1), inBRise = Some(0), inAFall = Some(1)),
           Act(ADDR_BIT, timer = TimerOp.Pause, cnt = CntOp.LoadNCfg),
           name = "i2ct_addr_rstart"),
      Rule(Key(state = Some(ADDR_BIT), inBRise = Some(1), cntZero = Some(0)),
           Act(ADDR_BIT, timer = TimerOp.Pause, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "i2ct_addr_bit"),
      Rule(Key(state = Some(ADDR_BIT), inBRise = Some(1), cntZero = Some(1), inA = Some(0)),
           Act(ADDR_CHK_WR, timer = TimerOp.Pause, sr = SrOp.Shift),
           name = "i2ct_addr_last_wr"),
      Rule(Key(state = Some(ADDR_BIT), inBRise = Some(1), cntZero = Some(1), inA = Some(1)),
           Act(ADDR_CHK_RD, timer = TimerOp.Pause, sr = SrOp.Shift),
           name = "i2ct_addr_last_rd"),

      Rule(Key(state = Some(ADDR_CHK_WR), inBFall = Some(1), rxReady = Some(1)),
           Act(ACK_WAIT_RISE, outA = OutOp.Drive0, timer = TimerOp.Pause, cnt = CntOp.LoadNCfg),
           name = "i2ct_wr_addr_match"),
      Rule(Key(state = Some(ADDR_CHK_WR), inBFall = Some(1)),
           Act(IDLE),
           name = "i2ct_wr_addr_nack"),

      Rule(Key(state = Some(ADDR_CHK_RD), inBFall = Some(1), rxReady = Some(1), txValid = Some(1)),
           Act(ACK_WAIT_RISE, outA = OutOp.Drive0, timer = TimerOp.Pause,
               cnt = CntOp.LoadNCfg, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, aux = AuxOp.Inc),
           name = "i2ct_rd_addr_match"),
      Rule(Key(state = Some(ADDR_CHK_RD), inBFall = Some(1)),
           Act(IDLE),
           name = "i2ct_rd_addr_nack"),

      Rule(Key(state = Some(ACK_WAIT_RISE), inBRise = Some(1)),
           Act(ACK_WAIT_FALL, timer = TimerOp.Pause),
           name = "i2ct_ack_rise"),
      Rule(Key(state = Some(ACK_WAIT_FALL), inBFall = Some(1), auxZero = Some(1)),
           Act(REL_TO_RX, outA = OutOp.HiZ, timer = TimerOp.LoadT0),
           name = "i2ct_ack_fall_to_rx"),
      Rule(Key(state = Some(ACK_WAIT_FALL), inBFall = Some(1), auxZero = Some(0)),
           Act(TX_BIT_RISE, outA = OutOp.DriveSrBit, timer = TimerOp.Pause),
           name = "i2ct_ack_fall_to_tx"),
      Rule(Key(state = Some(REL_TO_RX), timerZero = Some(1)),
           Act(RX_BIT, timer = TimerOp.Pause),
           name = "i2ct_rel_rx_ready"),

      Rule(Key(state = Some(RX_BIT), inB = Some(1), inBRise = Some(0), inAFall = Some(1)),
           Act(ADDR_BIT, timer = TimerOp.Pause, cnt = CntOp.LoadNCfg),
           name = "i2ct_rx_rstart"),
      Rule(Key(state = Some(RX_BIT), inB = Some(1), inBRise = Some(0), inARise = Some(1)),
           Act(IDLE, evOut = EvOutOp.FireHostIrq),
           name = "i2ct_rx_stop"),
      Rule(Key(state = Some(RX_BIT), inBRise = Some(1), cntZero = Some(0)),
           Act(RX_BIT, timer = TimerOp.Pause, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "i2ct_rx_bit"),
      Rule(Key(state = Some(RX_BIT), inBRise = Some(1), cntZero = Some(1)),
           Act(ACK_DAT_PREP, timer = TimerOp.Pause, sr = SrOp.Shift, fifo = FifoOp.PushRx),
           name = "i2ct_rx_byte_push"),
      Rule(Key(state = Some(ACK_DAT_PREP), inBFall = Some(1)),
           Act(ACK_WAIT_RISE, outA = OutOp.Drive0, timer = TimerOp.Pause, cnt = CntOp.LoadNCfg),
           name = "i2ct_rx_ack_pull"),

      Rule(Key(state = Some(TX_BIT_RISE), inBRise = Some(1), cntZero = Some(0)),
           Act(TX_BIT_FALL, timer = TimerOp.Pause, cnt = CntOp.Dec),
           name = "i2ct_tx_rise_mid"),
      Rule(Key(state = Some(TX_BIT_RISE), inBRise = Some(1), cntZero = Some(1)),
           Act(TX_DONE_FALL, timer = TimerOp.Pause),
           name = "i2ct_tx_rise_last"),
      Rule(Key(state = Some(TX_BIT_FALL), inBFall = Some(1)),
           Act(TX_BIT_RISE, outA = OutOp.DriveSrBit, timer = TimerOp.Pause, sr = SrOp.Shift),
           name = "i2ct_tx_fall_next"),
      Rule(Key(state = Some(TX_DONE_FALL), inBFall = Some(1)),
           Act(TX_MACK_REL, outA = OutOp.HiZ, timer = TimerOp.LoadT0),
           name = "i2ct_tx_release_sda"),
      Rule(Key(state = Some(TX_MACK_REL), timerZero = Some(1), inBRise = Some(1), inA = Some(0), txValid = Some(1)),
           Act(ACK_WAIT_FALL, timer = TimerOp.Pause, cnt = CntOp.LoadNCfg, sr = SrOp.LoadTx, fifo = FifoOp.PopTx),
           name = "i2ct_tx_mack_next"),
      Rule(Key(state = Some(TX_MACK_REL), timerZero = Some(1), inBRise = Some(1)),
           Act(IDLE, aux = AuxOp.LoadAuxCfg, evOut = EvOutOp.FireHostIrq),
           name = "i2ct_tx_mnack_done")
    )
  }

  /**
   * 10-Rule Passive SPI Bus Snooper + 1-Cycle Byte Match Trigger (fits in 1x12 bank).
   * inA = MOSI, inB = SCLK. Requires srEqMode=1, msbFirst=1, nCfg=7, t0=idle_timeout.
   * Logs every byte to RX FIFO and pulses EvOutOp.FireEv0 in 1 internal cycle whenever sr == constCfg.
   */
  def spiSnoopTriggerRules(): Seq[Rule] = {
    val IDLE            = 0
    val WAIT_FALL_FIRST = 1
    val WAIT_RISE       = 2
    val CHECK_MATCH     = 3
    val WAIT_FALL       = 4
    Seq(
      Rule(Key(state = Some(IDLE), inBRise = Some(1)),
           Act(WAIT_FALL_FIRST, timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, sr = SrOp.Shift),
           name = "snoop_first_bit"),
      Rule(Key(state = Some(WAIT_FALL_FIRST), inBFall = Some(1)),
           Act(WAIT_RISE, timer = TimerOp.LoadT0, cnt = CntOp.Dec),
           name = "snoop_first_fall"),
      Rule(Key(state = Some(WAIT_FALL_FIRST), inBFall = Some(0), timerZero = Some(1)),
           Act(IDLE),
           name = "snoop_first_timeout"),
      Rule(Key(state = Some(WAIT_FALL), inBFall = Some(1)),
           Act(WAIT_RISE, timer = TimerOp.LoadT0),
           name = "snoop_sclk_fall"),
      Rule(Key(state = Some(WAIT_FALL), inBFall = Some(0), timerZero = Some(1)),
           Act(IDLE),
           name = "snoop_hi_timeout"),
      Rule(Key(state = Some(WAIT_RISE), inBRise = Some(1), cntZero = Some(0)),
           Act(WAIT_FALL, timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "snoop_bit"),
      Rule(Key(state = Some(WAIT_RISE), inBRise = Some(1), cntZero = Some(1)),
           Act(CHECK_MATCH, timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, sr = SrOp.Shift, fifo = FifoOp.PushRx),
           name = "snoop_byte_done"),
      Rule(Key(state = Some(WAIT_RISE), inBRise = Some(0), timerZero = Some(1)),
           Act(IDLE),
           name = "snoop_lo_timeout"),
      Rule(Key(state = Some(CHECK_MATCH), rxReady = Some(1)),
           Act(WAIT_FALL, timer = TimerOp.LoadT0, evOut = EvOutOp.FireEv0),
           name = "snoop_pattern_hit"),
      Rule(Key(state = Some(CHECK_MATCH)),
           Act(WAIT_FALL, timer = TimerOp.LoadT0),
           name = "snoop_pattern_miss")
    )
  }

  /**
   * 4-Rule Deterministic Fault Injector & Scope Trigger (fits in 1x12 bank).
   * Fires on evIn == 1 (e.g. evBus[0] from spi_snoop_trigger): asserts outB=1 scope trigger immediately,
   * waits T0+1 cycles, pulls open-drain outA LOW for T1+1 cycles, then releases Hi-Z + FireHostIrq.
   */
  def faultInjectorRules(): Seq[Rule] = {
    val IDLE   = 0
    val ARMED  = 1
    val GLITCH = 2
    Seq(
      Rule(Key(state = Some(IDLE), evIn = Some(1), evInMask = Some(1)),
           Act(ARMED, outA = OutOp.HiZ, outB = OutOp.Drive1, timer = TimerOp.LoadT0),
           name = "inj_arm_trigger"),
      Rule(Key(state = Some(IDLE)),
           Act(IDLE, outA = OutOp.HiZ, outB = OutOp.Drive0),
           name = "inj_idle"),
      Rule(Key(state = Some(ARMED), timerZero = Some(1)),
           Act(GLITCH, outA = OutOp.Drive0, outB = OutOp.Drive0, timer = TimerOp.LoadT1),
           name = "inj_inject_glitch"),
      Rule(Key(state = Some(GLITCH), timerZero = Some(1)),
           Act(IDLE, outA = OutOp.HiZ, outB = OutOp.Drive0, evOut = EvOutOp.FireHostIrq),
           name = "inj_release")
    )
  }

  /**
   * 8-Rule Self-Clocking IEEE 802.3 Manchester RX (fits in 1x12 bank, msbFirst=1, nCfg=7).
   * Expects preamble MSB=1 (first Rise = bit 7 mid-bit). T0 = 1.5*half_bit - 1 locks out half-bit edges;
   * T1 = 2.5*half_bit detects end-of-frame idle and fires Host IRQ.
   */
  def manchesterRxRules(): Seq[Rule] = {
    val IDLE         = 0
    val LOCKOUT_INIT = 1
    val LOCKOUT      = 2
    val WAIT_EDGE    = 3
    Seq(
      Rule(Key(state = Some(IDLE), inARise = Some(1)),
           Act(LOCKOUT_INIT, timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, sr = SrOp.Shift),
           name = "mrx_first_rise"),
      Rule(Key(state = Some(LOCKOUT_INIT), timerZero = Some(1)),
           Act(WAIT_EDGE, timer = TimerOp.LoadT1, cnt = CntOp.Dec),
           name = "mrx_init_ready"),
      Rule(Key(state = Some(LOCKOUT), timerZero = Some(1)),
           Act(WAIT_EDGE, timer = TimerOp.LoadT1),
           name = "mrx_lockout_done"),
      Rule(Key(state = Some(WAIT_EDGE), inARise = Some(1), cntZero = Some(0)),
           Act(LOCKOUT, timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "mrx_one_mid"),
      Rule(Key(state = Some(WAIT_EDGE), inAFall = Some(1), cntZero = Some(0)),
           Act(LOCKOUT, timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "mrx_zero_mid"),
      Rule(Key(state = Some(WAIT_EDGE), inARise = Some(1), cntZero = Some(1)),
           Act(LOCKOUT, timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, sr = SrOp.Shift, fifo = FifoOp.PushRx),
           name = "mrx_one_push"),
      Rule(Key(state = Some(WAIT_EDGE), inAFall = Some(1), cntZero = Some(1)),
           Act(LOCKOUT, timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, sr = SrOp.Shift, fifo = FifoOp.PushRx),
           name = "mrx_zero_push"),
      Rule(Key(state = Some(WAIT_EDGE), timerZero = Some(1), inARise = Some(0), inAFall = Some(0)),
           Act(IDLE, evOut = EvOutOp.FireHostIrq),
           name = "mrx_eof")
    )
  }

  /**
   * 16-Rule USB-LS NRZI Decode + 6-Ones Bit-Unstuffing RX (fits in 2x24 ganged banks).
   * Requires msbFirst=0, srEqMode=1, nrziRxMode=1 (OffMatchMode=0x05), constCfg=0x80 (SYNC), nCfg=7, auxCfg=5,
   * T0 = cell_cycles - 1 (bit spacing), T1 = (cell_cycles / 2) - 1 (half-cell initial lock).
   * It only sees one line, so the end of packet shows up as a seventh 1 in a row. The 1-bit EOP that
   * usbNrziStuffTxRules sends and the idle J after it always decode as two bits and then six 1s, which
   * fill exactly one byte after the last real one. So a byte that ends on a sixth 1 is held back until
   * the next bit: a stuffed 0 means it was data and it's pushed; a seventh 1 means it was the end of
   * packet and it's dropped. Standard USB has a 2-bit EOP, which decodes as one more bit and usually
   * leaves a stray byte; use usbLsDpllRx2x24Rules for that.
   */
  def usbNrziUnstuffRx2x24Rules(): Seq[Rule] = {
    val IDLE         = 0
    val SYNC_SAMPLE  = 1
    val SYNC_CHK     = 2
    val SYNC_WAIT    = 3
    val DATA_BIT     = 4
    val UNSTUFF_WAIT = 5
    val UNSTUFF_PUSH = 6
    Seq(
      Rule(Key(state = Some(IDLE), inAFall = Some(1)),
           Act(SYNC_SAMPLE, timer = TimerOp.LoadT1, cnt = CntOp.LoadNCfg),
           name = "urx_sync_edge"),
      Rule(Key(state = Some(IDLE), inA = Some(1)),
           Act(IDLE, timer = TimerOp.Pause, aux = AuxOp.LoadAuxCfg),
           name = "urx_idle_track_j"),

      Rule(Key(state = Some(SYNC_SAMPLE), timerZero = Some(1)),
           Act(SYNC_CHK, timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "urx_sync_first_bit"),
      Rule(Key(state = Some(SYNC_CHK), cntZero = Some(1), rxReady = Some(1)),
           Act(DATA_BIT, cnt = CntOp.LoadNCfg, aux = AuxOp.Dec),
           name = "urx_sync_matched"),
      Rule(Key(state = Some(SYNC_CHK)),
           Act(SYNC_WAIT),
           name = "urx_sync_continue"),
      Rule(Key(state = Some(SYNC_WAIT), timerZero = Some(1)),
           Act(SYNC_CHK, timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "urx_sync_sample_next"),

      Rule(Key(state = Some(DATA_BIT), timerZero = Some(1), sameBit = Some(0), cntZero = Some(0)),
           Act(DATA_BIT, timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift, aux = AuxOp.LoadAuxCfg),
           name = "urx_zero_mid"),
      Rule(Key(state = Some(DATA_BIT), timerZero = Some(1), sameBit = Some(0), cntZero = Some(1)),
           Act(DATA_BIT, timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, sr = SrOp.Shift, fifo = FifoOp.PushRx, aux = AuxOp.LoadAuxCfg),
           name = "urx_zero_push"),
      Rule(Key(state = Some(DATA_BIT), timerZero = Some(1), sameBit = Some(1), auxZero = Some(0), cntZero = Some(0)),
           Act(DATA_BIT, timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift, aux = AuxOp.Dec),
           name = "urx_one_mid"),
      Rule(Key(state = Some(DATA_BIT), timerZero = Some(1), sameBit = Some(1), auxZero = Some(0), cntZero = Some(1)),
           Act(DATA_BIT, timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, sr = SrOp.Shift, fifo = FifoOp.PushRx, aux = AuxOp.Dec),
           name = "urx_one_push"),
      Rule(Key(state = Some(DATA_BIT), timerZero = Some(1), sameBit = Some(1), auxZero = Some(1), cntZero = Some(0)),
           Act(UNSTUFF_WAIT, timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "urx_sixth_one_mid"),
      Rule(Key(state = Some(DATA_BIT), timerZero = Some(1), sameBit = Some(1), auxZero = Some(1), cntZero = Some(1)),
           Act(UNSTUFF_PUSH, timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, sr = SrOp.Shift),
           name = "urx_sixth_one_hold"),

      Rule(Key(state = Some(UNSTUFF_WAIT), timerZero = Some(1), sameBit = Some(0)),
           Act(DATA_BIT, timer = TimerOp.LoadT0, aux = AuxOp.LoadAuxCfg),
           name = "urx_drop_stuffed_zero"),
      Rule(Key(state = Some(UNSTUFF_WAIT), timerZero = Some(1), sameBit = Some(1)),
           Act(IDLE, evOut = EvOutOp.FireHostIrq),
           name = "urx_eop_done"),
      // A byte that ended on a sixth 1: push it if a stuffed 0 follows, drop it at the end of packet
      Rule(Key(state = Some(UNSTUFF_PUSH), timerZero = Some(1), sameBit = Some(0)),
           Act(DATA_BIT, timer = TimerOp.LoadT0, fifo = FifoOp.PushRx, aux = AuxOp.LoadAuxCfg),
           name = "urx_push_after_stuff"),
      Rule(Key(state = Some(UNSTUFF_PUSH), timerZero = Some(1), sameBit = Some(1)),
           Act(IDLE, evOut = EvOutOp.FireHostIrq),
           name = "urx_eop_drop_tail")
    )
  }

  /**
   * 24-Rule USB-LS Differential DPLL-Resynced NRZI + Bit-Unstuffing RX (fits in 2x24 ganged banks).
   * inA = D- (idle 1 = J), inB = D+ (idle 0 = J). Requires msbFirst=0, srEqMode=1, nrziRxMode=1
   * (OffMatchMode=0x05), constCfg=0x80 (USB SYNC), nCfg=7, auxCfg=5, T0 = bit_cell - 1 (32 @ 50 MHz),
   * T1 = (bit_cell / 2) - 2 (15 @ 50 MHz). Any D- transition while waiting reloads T1 to phase-lock
   * across fractional 33.33 clocks/bit, detects SE0 (inA=0, inB=0) -> J, and pulses Ev0. Edges are keyed
   * on D- alone: during a low-speed transition both lines may sit low for up to 210 ns, which must not
   * count as SE0 or break the edge match; SE0 is only checked at the sample point.
   */
  def usbLsDpllRx2x24Rules(): Seq[Rule] = {
    val IDLE         = 0
    val SYNC_WAIT    = 1
    val SYNC_CHK     = 2
    val DATA_WAIT    = 3
    val DATA_SAMPLE  = 4
    val UNSTUFF_WAIT = 5
    val UNSTUFF_DROP = 6
    val EOP_WAIT_J   = 7
    Seq(
      Rule(Key(state = Some(IDLE), inAFall = Some(1)),
           Act(SYNC_WAIT, timer = TimerOp.LoadT1, cnt = CntOp.LoadNCfg),
           name = "urxd_sync_start"),
      Rule(Key(state = Some(IDLE), inA = Some(1), inB = Some(0)),
           Act(IDLE, timer = TimerOp.Pause, aux = AuxOp.LoadAuxCfg),
           name = "urxd_idle_j"),

      Rule(Key(state = Some(SYNC_WAIT), timerZero = Some(0), inARise = Some(1)),
           Act(SYNC_WAIT, timer = TimerOp.LoadT1),
           name = "urxd_sync_resync_j"),
      Rule(Key(state = Some(SYNC_WAIT), timerZero = Some(0), inAFall = Some(1)),
           Act(SYNC_WAIT, timer = TimerOp.LoadT1),
           name = "urxd_sync_resync_k"),
      Rule(Key(state = Some(SYNC_WAIT), timerZero = Some(1), inA = Some(0), inB = Some(0)),
           Act(IDLE),
           name = "urxd_sync_se0_abort"),
      Rule(Key(state = Some(SYNC_WAIT), timerZero = Some(1)),
           Act(SYNC_CHK, timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "urxd_sync_sample"),
      Rule(Key(state = Some(SYNC_CHK), cntZero = Some(1), rxReady = Some(1)),
           Act(DATA_WAIT, cnt = CntOp.LoadNCfg, aux = AuxOp.Dec),
           name = "urxd_sync_matched"),
      Rule(Key(state = Some(SYNC_CHK)),
           Act(SYNC_WAIT),
           name = "urxd_sync_cont"),

      Rule(Key(state = Some(DATA_WAIT), timerZero = Some(0), inARise = Some(1)),
           Act(DATA_WAIT, timer = TimerOp.LoadT1),
           name = "urxd_dpll_j"),
      Rule(Key(state = Some(DATA_WAIT), timerZero = Some(0), inAFall = Some(1)),
           Act(DATA_WAIT, timer = TimerOp.LoadT1),
           name = "urxd_dpll_k"),
      Rule(Key(state = Some(DATA_WAIT), timerZero = Some(1), inA = Some(0), inB = Some(0)),
           Act(EOP_WAIT_J, timer = TimerOp.Pause),
           name = "urxd_se0"),
      Rule(Key(state = Some(DATA_WAIT), timerZero = Some(1)),
           Act(DATA_SAMPLE, timer = TimerOp.LoadT0),
           name = "urxd_sample_go"),

      Rule(Key(state = Some(DATA_SAMPLE), sameBit = Some(0), cntZero = Some(0)),
           Act(DATA_WAIT, cnt = CntOp.Dec, sr = SrOp.Shift, aux = AuxOp.LoadAuxCfg),
           name = "urxd_zero_mid"),
      Rule(Key(state = Some(DATA_SAMPLE), sameBit = Some(0), cntZero = Some(1)),
           Act(DATA_WAIT, cnt = CntOp.LoadNCfg, sr = SrOp.Shift, fifo = FifoOp.PushRx, aux = AuxOp.LoadAuxCfg),
           name = "urxd_zero_push"),
      Rule(Key(state = Some(DATA_SAMPLE), sameBit = Some(1), auxZero = Some(0), cntZero = Some(0)),
           Act(DATA_WAIT, cnt = CntOp.Dec, sr = SrOp.Shift, aux = AuxOp.Dec),
           name = "urxd_one_mid"),
      Rule(Key(state = Some(DATA_SAMPLE), sameBit = Some(1), auxZero = Some(0), cntZero = Some(1)),
           Act(DATA_WAIT, cnt = CntOp.LoadNCfg, sr = SrOp.Shift, fifo = FifoOp.PushRx, aux = AuxOp.Dec),
           name = "urxd_one_push"),
      Rule(Key(state = Some(DATA_SAMPLE), sameBit = Some(1), auxZero = Some(1), cntZero = Some(0)),
           Act(UNSTUFF_WAIT, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "urxd_sixth_mid"),
      Rule(Key(state = Some(DATA_SAMPLE), sameBit = Some(1), auxZero = Some(1), cntZero = Some(1)),
           Act(UNSTUFF_WAIT, cnt = CntOp.LoadNCfg, sr = SrOp.Shift, fifo = FifoOp.PushRx),
           name = "urxd_sixth_push"),

      Rule(Key(state = Some(UNSTUFF_WAIT), timerZero = Some(0), inARise = Some(1)),
           Act(UNSTUFF_WAIT, timer = TimerOp.LoadT1),
           name = "urxd_unstuff_dpll_j"),
      Rule(Key(state = Some(UNSTUFF_WAIT), timerZero = Some(0), inAFall = Some(1)),
           Act(UNSTUFF_WAIT, timer = TimerOp.LoadT1),
           name = "urxd_unstuff_dpll_k"),
      Rule(Key(state = Some(UNSTUFF_WAIT), timerZero = Some(1), inA = Some(0), inB = Some(0)),
           Act(EOP_WAIT_J, timer = TimerOp.Pause),
           name = "urxd_unstuff_se0"),
      Rule(Key(state = Some(UNSTUFF_WAIT), timerZero = Some(1)),
           Act(UNSTUFF_DROP, timer = TimerOp.LoadT0),
           name = "urxd_unstuff_go"),
      Rule(Key(state = Some(UNSTUFF_DROP)),
           Act(DATA_WAIT, aux = AuxOp.LoadAuxCfg),
           name = "urxd_unstuff_drop"),
      Rule(Key(state = Some(EOP_WAIT_J), inA = Some(1), inB = Some(0)),
           Act(IDLE, aux = AuxOp.LoadAuxCfg, evOut = EvOutOp.FireEv0),
           name = "urxd_eop_done")
    )
  }

  /**
   * 18-Rule Event-Triggered USB-LS Differential NRZI + 6-Ones Bit-Stuffing TX (fits in 2x24 ganged banks).
   * outA = D- (J = 1), outB = D+ (J = 0). Triggered on event input 0 (evIn1 is ignored), T0 = bit_cell - 2,
   * T1 = 2 * bit_cell - 1 (true 2-bit SE0 EOP), auxCfg = 5, nCfg = 7, msbFirst = 0.
   * Both lines are released (HiZ) while idle, so the pins can be shared with a receiver: the device's pull-up
   * holds J. On the trigger it waits T1 + 1 cycles (two bit times, USB's minimum inter-packet delay, counted from
   * the event at the end of the host's EOP), drives J for a cycle, sends SYNC and the bytes, then a 2-bit SE0,
   * one bit of driven J, and releases the lines.
   */
  def usbLsDiffTx2x24Rules(): Seq[Rule] = {
    val IDLE            = 0
    val PREP_BIT        = 1
    val BIT_WAIT        = 2
    val BIT_WAIT_6TH    = 3
    val STUFF_PREP      = 4
    val BIT_WAIT_STUFF  = 5
    val STUFF_LAST      = 6
    val LAST_STUFF_WAIT = 7
    val EOP_WAIT        = 8
    val TURNAROUND      = 9
    val EOP_J           = 10
    Seq(
      Rule(Key(state = Some(IDLE), evIn = Some(1), evInMask = Some(1), txValid = Some(1)),
           Act(TURNAROUND, outA = OutOp.HiZ, outB = OutOp.HiZ, timer = TimerOp.LoadT1,
               sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg, aux = AuxOp.LoadAuxCfg),
           name = "utxd_start"),
      Rule(Key(state = Some(IDLE)),
           Act(IDLE, outA = OutOp.HiZ, outB = OutOp.HiZ),
           name = "utxd_idle_released"),
      Rule(Key(state = Some(TURNAROUND), timerZero = Some(1)),
           Act(PREP_BIT, outA = OutOp.Drive1, outB = OutOp.Drive0, timer = TimerOp.Pause),
           name = "utxd_drive_j"),
      Rule(Key(state = Some(PREP_BIT), srBit = Some(0)),
           Act(BIT_WAIT, outA = OutOp.Toggle, outB = OutOp.Toggle, timer = TimerOp.LoadT0, aux = AuxOp.LoadAuxCfg),
           name = "utxd_tx_zero"),
      Rule(Key(state = Some(PREP_BIT), srBit = Some(1), auxZero = Some(0)),
           Act(BIT_WAIT, outA = OutOp.Hold, outB = OutOp.Hold, timer = TimerOp.LoadT0, aux = AuxOp.Dec),
           name = "utxd_tx_one"),
      Rule(Key(state = Some(PREP_BIT), srBit = Some(1), auxZero = Some(1)),
           Act(BIT_WAIT_6TH, outA = OutOp.Hold, outB = OutOp.Hold, timer = TimerOp.LoadT0),
           name = "utxd_tx_sixth_one"),
      Rule(Key(state = Some(BIT_WAIT), timerZero = Some(1), cntZero = Some(0)),
           Act(PREP_BIT, timer = TimerOp.Pause, sr = SrOp.Shift, cnt = CntOp.Dec),
           name = "utxd_next_bit"),
      Rule(Key(state = Some(BIT_WAIT), timerZero = Some(1), cntZero = Some(1), txValid = Some(1)),
           Act(PREP_BIT, timer = TimerOp.Pause, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg),
           name = "utxd_next_byte"),
      Rule(Key(state = Some(BIT_WAIT), timerZero = Some(1), cntZero = Some(1)),
           Act(EOP_WAIT, outA = OutOp.Drive0, outB = OutOp.Drive0, timer = TimerOp.LoadT1),
           name = "utxd_eop"),
      Rule(Key(state = Some(BIT_WAIT_6TH), timerZero = Some(1), cntZero = Some(0)),
           Act(STUFF_PREP, timer = TimerOp.Pause, sr = SrOp.Shift, cnt = CntOp.Dec),
           name = "utxd_stuff_mid"),
      Rule(Key(state = Some(BIT_WAIT_6TH), timerZero = Some(1), cntZero = Some(1), txValid = Some(1)),
           Act(STUFF_PREP, timer = TimerOp.Pause, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg),
           name = "utxd_stuff_byte_end"),
      Rule(Key(state = Some(BIT_WAIT_6TH), timerZero = Some(1), cntZero = Some(1)),
           Act(STUFF_LAST, timer = TimerOp.Pause),
           name = "utxd_stuff_pkt_end"),
      Rule(Key(state = Some(STUFF_PREP)),
           Act(BIT_WAIT_STUFF, outA = OutOp.Toggle, outB = OutOp.Toggle, timer = TimerOp.LoadT0, aux = AuxOp.LoadAuxCfg),
           name = "utxd_emit_stuff"),
      Rule(Key(state = Some(BIT_WAIT_STUFF), timerZero = Some(1)),
           Act(PREP_BIT, timer = TimerOp.Pause),
           name = "utxd_resume_after_stuff"),
      Rule(Key(state = Some(STUFF_LAST)),
           Act(LAST_STUFF_WAIT, outA = OutOp.Toggle, outB = OutOp.Toggle, timer = TimerOp.LoadT0, aux = AuxOp.LoadAuxCfg),
           name = "utxd_emit_last_stuff"),
      Rule(Key(state = Some(LAST_STUFF_WAIT), timerZero = Some(1)),
           Act(EOP_WAIT, outA = OutOp.Drive0, outB = OutOp.Drive0, timer = TimerOp.LoadT1),
           name = "utxd_last_stuff_eop"),
      Rule(Key(state = Some(EOP_WAIT), timerZero = Some(1)),
           Act(EOP_J, outA = OutOp.Drive1, outB = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "utxd_eop_j"),
      Rule(Key(state = Some(EOP_J), timerZero = Some(1)),
           Act(IDLE, outA = OutOp.HiZ, outB = OutOp.HiZ, evOut = EvOutOp.FireHostIrq),
           name = "utxd_eop_done")
    )
  }

  /**
   * 8-Rule 10BASE-T Ethernet Differential Manchester TX (fits in 1x12 bank, LSB-first).
   * outA = TD+, outB = TD-. At 50 MHz: T0 = 1 (2 cyc = 40 ns), T1 = 2 (3 cyc = 60 ns) -> exact 100.00 ns
   * (10.000 Mbps, 0 ppm) per bit, followed by IEEE 802.3i TP_IDL pulse of (auxCfg+1)*(T1+1) cycles (300 ns for auxCfg=4).
   */
  def eth10BaseTTxRules(): Seq[Rule] = {
    val IDLE   = 0
    val HALF_1 = 1
    val HALF_2 = 2
    val TP_IDL = 3
    Seq(
      Rule(Key(state = Some(IDLE), txValid = Some(1)),
           Act(HALF_1, outA = OutOp.DriveInvSr, outB = OutOp.DriveSrBit, timer = TimerOp.LoadT0,
               sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg, aux = AuxOp.LoadAuxCfg),
           name = "eth_tx_start"),
      Rule(Key(state = Some(IDLE)),
           Act(IDLE, outA = OutOp.Drive0, outB = OutOp.Drive0),
           name = "eth_tx_idle"),
      Rule(Key(state = Some(HALF_1), timerZero = Some(1)),
           Act(HALF_2, outA = OutOp.DriveSrBit, outB = OutOp.DriveInvSr, timer = TimerOp.LoadT1),
           name = "eth_tx_mid_edge"),
      Rule(Key(state = Some(HALF_2), timerZero = Some(1), cntZero = Some(0)),
           Act(HALF_1, outA = OutOp.DriveInvSr, outB = OutOp.DriveSrBit, timer = TimerOp.LoadT0, sr = SrOp.Shift, cnt = CntOp.Dec),
           name = "eth_tx_next_bit"),
      Rule(Key(state = Some(HALF_2), timerZero = Some(1), cntZero = Some(1), txValid = Some(1)),
           Act(HALF_1, outA = OutOp.DriveInvSr, outB = OutOp.DriveSrBit, timer = TimerOp.LoadT0,
               sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg),
           name = "eth_tx_next_byte"),
      Rule(Key(state = Some(HALF_2), timerZero = Some(1), cntZero = Some(1)),
           Act(TP_IDL, outA = OutOp.Drive1, outB = OutOp.Drive0, timer = TimerOp.LoadT1),
           name = "eth_tx_tp_idl_start"),
      Rule(Key(state = Some(TP_IDL), timerZero = Some(1), auxZero = Some(0)),
           Act(TP_IDL, outA = OutOp.Drive1, outB = OutOp.Drive0, timer = TimerOp.LoadT1, aux = AuxOp.Dec),
           name = "eth_tx_tp_idl_hold"),
      Rule(Key(state = Some(TP_IDL), timerZero = Some(1), auxZero = Some(1)),
           Act(IDLE, outA = OutOp.Drive0, outB = OutOp.Drive0, evOut = EvOutOp.FireHostIrq),
           name = "eth_tx_done")
    )
  }

  /**
   * 4-Rule IEEE 802.3i 10BASE-T Normal Link Pulse (NLP) Keepalive Generator (fits in 1x12 bank).
   * outA = TD+, outB = TD-. T0 = 65535 & auxCfg = 11 produces a 15.73 ms heartbeat at 50 MHz with
   * T1 = 4 (100 ns positive differential NLP pulse) and EvOutOp.FireEv0 strobe.
   */
  def eth10BaseTNlpRules(): Seq[Rule] = {
    val IDLE          = 0
    val WAIT_INTERVAL = 1
    val PULSE         = 2
    Seq(
      Rule(Key(state = Some(IDLE)),
           Act(WAIT_INTERVAL, outA = OutOp.Drive0, outB = OutOp.Drive0, timer = TimerOp.LoadT0, aux = AuxOp.LoadAuxCfg),
           name = "nlp_start"),
      Rule(Key(state = Some(WAIT_INTERVAL), timerZero = Some(1), auxZero = Some(0)),
           Act(WAIT_INTERVAL, outA = OutOp.Drive0, outB = OutOp.Drive0, timer = TimerOp.LoadT0, aux = AuxOp.Dec),
           name = "nlp_tick"),
      Rule(Key(state = Some(WAIT_INTERVAL), timerZero = Some(1), auxZero = Some(1)),
           Act(PULSE, outA = OutOp.Drive1, outB = OutOp.Drive0, timer = TimerOp.LoadT1, evOut = EvOutOp.FireEv0),
           name = "nlp_pulse_on"),
      Rule(Key(state = Some(PULSE), timerZero = Some(1)),
           Act(IDLE, outA = OutOp.Drive0, outB = OutOp.Drive0),
           name = "nlp_pulse_off")
    )
  }

  /**
   * 12-Rule 10BASE-T Manchester SFD (0xD5) Snooper + Payload RX (fits in 1x12 bank, LSB-first).
   * Requires msbFirst=0, srEqMode=1, constCfg=0xD5, nCfg=7, T0=2 (3-cycle lockout rejecting 60 ns
   * boundary transitions while capturing 100 ns mid-bit transitions @ 50 MHz), T1=4 (TP_IDL EOF).
   * Pulses Ev0 on exact 0xD5 SFD recognition, then streams payload bytes into RX FIFO + Host IRQ.
   * Both ways back to IDLE clear the shift register (LoadTimerLo with the timer at 0), so the tail of
   * one frame (e.g. ...0xAB) can't combine with the next preamble's first edge into a false 0xD5.
   */
  def eth10BaseTSfdRxRules(): Seq[Rule] = {
    val IDLE         = 0
    val LOCKOUT_HUNT = 1
    val HUNT_EDGE    = 2
    val LOCKOUT_DATA = 3
    val WAIT_EDGE    = 4
    Seq(
      Rule(Key(state = Some(IDLE), inARise = Some(1)),
           Act(LOCKOUT_HUNT, timer = TimerOp.LoadT0, sr = SrOp.Shift),
           name = "ethrx_start"),
      Rule(Key(state = Some(LOCKOUT_HUNT), timerZero = Some(1), rxReady = Some(1)),
           Act(WAIT_EDGE, timer = TimerOp.LoadT1, cnt = CntOp.LoadNCfg, evOut = EvOutOp.FireEv0),
           name = "ethrx_sfd_hit"),
      Rule(Key(state = Some(LOCKOUT_HUNT), timerZero = Some(1), rxReady = Some(0)),
           Act(HUNT_EDGE, timer = TimerOp.LoadT1),
           name = "ethrx_sfd_miss"),
      Rule(Key(state = Some(HUNT_EDGE), inARise = Some(1)),
           Act(LOCKOUT_HUNT, timer = TimerOp.LoadT0, sr = SrOp.Shift),
           name = "ethrx_hunt_one"),
      Rule(Key(state = Some(HUNT_EDGE), inAFall = Some(1)),
           Act(LOCKOUT_HUNT, timer = TimerOp.LoadT0, sr = SrOp.Shift),
           name = "ethrx_hunt_zero"),
      Rule(Key(state = Some(HUNT_EDGE), timerZero = Some(1), inARise = Some(0), inAFall = Some(0)),
           Act(IDLE, sr = SrOp.LoadTimerLo),
           name = "ethrx_hunt_timeout"),
      Rule(Key(state = Some(LOCKOUT_DATA), timerZero = Some(1)),
           Act(WAIT_EDGE, timer = TimerOp.LoadT1),
           name = "ethrx_data_lockout"),
      Rule(Key(state = Some(WAIT_EDGE), inARise = Some(1), cntZero = Some(0)),
           Act(LOCKOUT_DATA, timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "ethrx_one_mid"),
      Rule(Key(state = Some(WAIT_EDGE), inAFall = Some(1), cntZero = Some(0)),
           Act(LOCKOUT_DATA, timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "ethrx_zero_mid"),
      Rule(Key(state = Some(WAIT_EDGE), inARise = Some(1), cntZero = Some(1)),
           Act(LOCKOUT_DATA, timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, sr = SrOp.Shift, fifo = FifoOp.PushRx),
           name = "ethrx_one_push"),
      Rule(Key(state = Some(WAIT_EDGE), inAFall = Some(1), cntZero = Some(1)),
           Act(LOCKOUT_DATA, timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, sr = SrOp.Shift, fifo = FifoOp.PushRx),
           name = "ethrx_zero_push"),
      Rule(Key(state = Some(WAIT_EDGE), timerZero = Some(1), inARise = Some(0), inAFall = Some(0)),
           Act(IDLE, sr = SrOp.LoadTimerLo, evOut = EvOutOp.FireHostIrq),
           name = "ethrx_eof")
    )
  }

  /**
   * 37-Rule CAN 2.0A Open-Drain TX + 5-Same-Bit Stuffing + Arbitration + 12-Bit Bus-Idle Monitor (1x48 mode).
   * Requires odMask on outA/inA, msbFirst=1, nrziRxMode=1 (OffMatchMode=0x04 so AuxOp.LoadAuxCfg snapshots
   * lastSampledBit without shifting sr), nCfg=7, auxCfg=3 (5 consecutive identical bits), T0 >= 3, T1 >= 3.
   * Waits 12 consecutive recessive bit times before SOF and drains remaining TX FIFO bytes cleanly on arb loss.
   * When the last bit of the last byte completes a run of five, a final stuff bit goes out before the
   * bus is released (ISO 11898 stuffs through the end of the CRC sequence).
   */
  def can20aTxArb1x48Rules(): Seq[Rule] = {
    val IDLE             = 0
    val SOF_SAMPLE       = 1
    val SEG2_NEXT        = 2
    val BIT_DOM_SAMPLE   = 3
    val BIT_REC_SAMPLE   = 4
    val BIT_CHECK        = 5
    val SEG2_STUFF       = 6
    val STUFF_REC_SAMPLE = 7
    val STUFF_DOM_SAMPLE = 8
    val EOF_WAIT         = 9
    val ARB_DRAIN        = 10
    val EOF_REL          = 11
    val BUS_IDLE_A0      = 12
    val BUS_IDLE_A1      = 13
    val BUS_IDLE_B0      = 14
    val BUS_IDLE_B1      = 15
    val FINAL_STUFF      = 16
    val FINAL_REC_SAMPLE = 17
    val FINAL_DOM_SAMPLE = 18
    Seq(
      // ISO 11898 12-bit continuous recessive bus-idle monitor (states 12..15 matched via stateMask=0x1C)
      Rule(Key(state = Some(IDLE), txValid = Some(1)),
           Act(BUS_IDLE_A0, timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg),
           name = "can_idle_start"),
      Rule(Key(state = Some(12), stateMask = Some(0x1c), inA = Some(0)),
           Act(BUS_IDLE_A0, timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg),
           name = "can_bus_busy"),
      Rule(Key(state = Some(BUS_IDLE_A0), inA = Some(1), timerZero = Some(1)),
           Act(BUS_IDLE_A1, timer = TimerOp.LoadT1),
           name = "can_idle_a0"),
      Rule(Key(state = Some(BUS_IDLE_A1), inA = Some(1), timerZero = Some(1), cntZero = Some(0)),
           Act(BUS_IDLE_A0, timer = TimerOp.LoadT0, cnt = CntOp.Dec),
           name = "can_idle_a1_dec"),
      Rule(Key(state = Some(BUS_IDLE_A1), inA = Some(1), timerZero = Some(1), cntZero = Some(1)),
           Act(BUS_IDLE_B0, timer = TimerOp.LoadT0, aux = AuxOp.LoadAuxCfg),
           name = "can_idle_a1_next"),
      Rule(Key(state = Some(BUS_IDLE_B0), inA = Some(1), timerZero = Some(1)),
           Act(BUS_IDLE_B1, timer = TimerOp.LoadT1),
           name = "can_idle_b0"),
      Rule(Key(state = Some(BUS_IDLE_B1), inA = Some(1), timerZero = Some(1), auxZero = Some(0)),
           Act(BUS_IDLE_B0, timer = TimerOp.LoadT0, aux = AuxOp.Dec),
           name = "can_idle_b1_dec"),
      Rule(Key(state = Some(BUS_IDLE_B1), inA = Some(1), timerZero = Some(1), auxZero = Some(1), txValid = Some(1)),
           Act(SOF_SAMPLE, outA = OutOp.Drive0, timer = TimerOp.LoadT0,
               sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg, aux = AuxOp.LoadAuxCfg),
           name = "can_sof_drive"),
      Rule(Key(state = Some(BUS_IDLE_B1), inA = Some(1), timerZero = Some(1), auxZero = Some(1), txValid = Some(0)),
           Act(IDLE),
           name = "can_idle_abort"),

      // SOF + Data + Arbitration
      Rule(Key(state = Some(SOF_SAMPLE), timerZero = Some(1)),
           Act(SEG2_NEXT, timer = TimerOp.LoadT1, aux = AuxOp.LoadAuxCfg),
           name = "can_sof_sample"),
      Rule(Key(state = Some(SEG2_NEXT), timerZero = Some(1), srBit = Some(0)),
           Act(BIT_DOM_SAMPLE, outA = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "can_drive_dom"),
      Rule(Key(state = Some(SEG2_NEXT), timerZero = Some(1), srBit = Some(1)),
           Act(BIT_REC_SAMPLE, outA = OutOp.HiZ, timer = TimerOp.LoadT0),
           name = "can_drive_rec"),
      Rule(Key(state = Some(BIT_DOM_SAMPLE), timerZero = Some(1)),
           Act(BIT_CHECK, timer = TimerOp.LoadT1),
           name = "can_dom_ok"),
      Rule(Key(state = Some(BIT_REC_SAMPLE), timerZero = Some(1), inA = Some(0)),
           Act(ARB_DRAIN, evOut = EvOutOp.FireEv0),
           name = "can_rec_arb_lost"),
      Rule(Key(state = Some(BIT_REC_SAMPLE), timerZero = Some(1), inA = Some(1)),
           Act(BIT_CHECK, timer = TimerOp.LoadT1),
           name = "can_rec_won"),

      Rule(Key(state = Some(BIT_CHECK), sameBit = Some(0), cntZero = Some(0)),
           Act(SEG2_NEXT, timer = TimerOp.AutoDec, cnt = CntOp.Dec, sr = SrOp.Shift, aux = AuxOp.LoadAuxCfg),
           name = "can_diff_mid"),
      Rule(Key(state = Some(BIT_CHECK), sameBit = Some(0), cntZero = Some(1), txValid = Some(1)),
           Act(SEG2_NEXT, timer = TimerOp.AutoDec, cnt = CntOp.LoadNCfg, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, aux = AuxOp.LoadAuxCfg),
           name = "can_diff_next_byte"),
      Rule(Key(state = Some(BIT_CHECK), sameBit = Some(1), auxZero = Some(0), cntZero = Some(0)),
           Act(SEG2_NEXT, timer = TimerOp.AutoDec, cnt = CntOp.Dec, sr = SrOp.Shift, aux = AuxOp.Dec),
           name = "can_same_mid"),
      Rule(Key(state = Some(BIT_CHECK), sameBit = Some(1), auxZero = Some(0), cntZero = Some(1), txValid = Some(1)),
           Act(SEG2_NEXT, timer = TimerOp.AutoDec, cnt = CntOp.LoadNCfg, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, aux = AuxOp.Dec),
           name = "can_same_next_byte"),
      Rule(Key(state = Some(BIT_CHECK), sameBit = Some(1), auxZero = Some(1), cntZero = Some(0)),
           Act(SEG2_STUFF, timer = TimerOp.AutoDec, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "can_fifth_mid"),
      Rule(Key(state = Some(BIT_CHECK), sameBit = Some(1), auxZero = Some(1), cntZero = Some(1), txValid = Some(1)),
           Act(SEG2_STUFF, timer = TimerOp.AutoDec, cnt = CntOp.LoadNCfg, sr = SrOp.LoadTx, fifo = FifoOp.PopTx),
           name = "can_fifth_next_byte"),
      Rule(Key(state = Some(BIT_CHECK), sameBit = Some(1), auxZero = Some(1), cntZero = Some(1), txValid = Some(0)),
           Act(FINAL_STUFF, timer = TimerOp.AutoDec),
           name = "can_fifth_last"),
      Rule(Key(state = Some(BIT_CHECK), cntZero = Some(1), txValid = Some(0)),
           Act(EOF_WAIT, timer = TimerOp.AutoDec),
           name = "can_eof_all"),

      Rule(Key(state = Some(SEG2_STUFF), timerZero = Some(1), inA = Some(0)),
           Act(STUFF_REC_SAMPLE, outA = OutOp.HiZ, timer = TimerOp.LoadT0),
           name = "can_stuff_rec"),
      Rule(Key(state = Some(SEG2_STUFF), timerZero = Some(1), inA = Some(1)),
           Act(STUFF_DOM_SAMPLE, outA = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "can_stuff_dom"),
      Rule(Key(state = Some(STUFF_REC_SAMPLE), timerZero = Some(1), inA = Some(0)),
           Act(ARB_DRAIN, evOut = EvOutOp.FireEv0),
           name = "can_stuff_rec_err"),
      Rule(Key(state = Some(STUFF_REC_SAMPLE), timerZero = Some(1), inA = Some(1)),
           Act(SEG2_NEXT, timer = TimerOp.LoadT1, aux = AuxOp.LoadAuxCfg),
           name = "can_stuff_rec_ok"),
      Rule(Key(state = Some(STUFF_DOM_SAMPLE), timerZero = Some(1)),
           Act(SEG2_NEXT, timer = TimerOp.LoadT1, aux = AuxOp.LoadAuxCfg),
           name = "can_stuff_dom_ok"),

      // Stuff bit after the last data bit: same checks as a mid-frame stuff bit, then end of frame
      Rule(Key(state = Some(FINAL_STUFF), timerZero = Some(1), inA = Some(0)),
           Act(FINAL_REC_SAMPLE, outA = OutOp.HiZ, timer = TimerOp.LoadT0),
           name = "can_final_stuff_rec"),
      Rule(Key(state = Some(FINAL_STUFF), timerZero = Some(1), inA = Some(1)),
           Act(FINAL_DOM_SAMPLE, outA = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "can_final_stuff_dom"),
      Rule(Key(state = Some(FINAL_REC_SAMPLE), timerZero = Some(1), inA = Some(0)),
           Act(ARB_DRAIN, evOut = EvOutOp.FireEv0),
           name = "can_final_stuff_err"),
      Rule(Key(state = Some(FINAL_REC_SAMPLE), timerZero = Some(1), inA = Some(1)),
           Act(EOF_WAIT, timer = TimerOp.LoadT1),
           name = "can_final_stuff_rec_ok"),
      Rule(Key(state = Some(FINAL_DOM_SAMPLE), timerZero = Some(1)),
           Act(EOF_WAIT, timer = TimerOp.LoadT1),
           name = "can_final_stuff_dom_ok"),

      Rule(Key(state = Some(EOF_WAIT), timerZero = Some(1)),
           Act(EOF_REL, outA = OutOp.HiZ, timer = TimerOp.LoadT1),
           name = "can_eof_rel"),
      Rule(Key(state = Some(EOF_REL), timerZero = Some(1)),
           Act(IDLE, evOut = EvOutOp.FireHostIrq),
           name = "can_eof_done"),

      // Drain remaining aborted TX frame cleanly without driving the bus
      // (every entry into ARB_DRAIN already released outA = HiZ at least T0+1 cycles earlier)
      Rule(Key(state = Some(ARB_DRAIN), txValid = Some(1)),
           Act(ARB_DRAIN, fifo = FifoOp.PopTx),
           name = "can_arb_drain_pop"),
      Rule(Key(state = Some(ARB_DRAIN), txValid = Some(0)),
           Act(IDLE, evOut = EvOutOp.FireHostIrq),
           name = "can_arb_drain_done")
    )
  }

  /**
   * 48-Rule ARM Serial Wire Debug (SWD ADIv5) Master (1x48 mode, bidir SWDIO + SWCLK, LSB-first).
   * outA/inA = SWDIO, outB = SWCLK. Requires lsbFirst=1, nCfg=7, auxCfg=3, OffMatchMode=0x08 (phaseKeyMode=1),
   * crcPoly=0x0001, CrcCtrl=0x04 (crcReflect=1, initOnes=0 -> bit 0 is exact running 32-bit even parity!), T0 >= 4.
   * Samples SWDIO just before SWCLK rise (ADIv5 spec timing), latches RnW into outC/phaseKeyMode (no bus
   * contention on back-to-back queued requests), checks the 3-bit ACK (aborts, drains write bytes and fires
   * FireHostIrq on WAIT/FAULT), counts the 4 read bytes with aux, and runs a line reset when req[0] == 0:
   *   - Push [0x00] for an ADIv5 line reset (112 HIGH SWCLKs + 8 LOW SWCLKs)
   *   - Push [req] for a 32-bit read: 4 RDATA bytes go to the RX FIFO; FireHostIrq on bad ACK or parity
   *   - Push [req, w0, w1, w2, w3] for a 32-bit write with hardware parity; nothing goes to the RX FIFO on OK
   * On WAIT/FAULT the raw ACK byte (ACK in bits [7:5]) is pushed and FireHostIrq fires. E0's RX FIFO is 4 deep,
   * so the host must pop each read's 4 bytes (and any bad-ACK byte) before the next read finishes.
   * The JTAG-to-SWD select sequence (0xE79E) is not built in: send it with spi_master_mode0 LSB-first, then swap.
   */
  def swdMaster1x48Rules(): Seq[Rule] = {
    val IDLE       = 0
    val REQ_CHK    = 1
    val HDR0_LO    = 2
    val HDR0_HI    = 3
    val HDR1_LO    = 4
    val HDR1_HI    = 5
    val TRN1_LO    = 6
    val TRN1_HI    = 7
    val ACK0_LO    = 8
    val ACK_LO     = 9
    val ACK_HI     = 10
    val WR_DRAIN   = 11
    val RD_LO      = 12
    val RD_HI      = 13
    val RDPAR_LO   = 14
    val RDPAR_HI   = 15
    val RDPAR_EVAL = 16
    val TRN2_LO    = 17
    val TRN2_HI    = 18
    val WR_LO      = 19
    val WR_HI      = 20
    val WRPAR_LO   = 21
    val WRPAR_HI   = 22
    val END_LO     = 23
    val END_HI     = 24
    val LRST_LO    = 25
    val LRST_HI    = 26
    Seq(
      Rule(Key(state = Some(IDLE), txValid = Some(1)),
           Act(REQ_CHK, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg, aux = AuxOp.LoadAuxCfg),
           name = "swd_start"),
      Rule(Key(state = Some(IDLE)),
           Act(IDLE, outA = OutOp.HiZ, outB = OutOp.Drive0),
           name = "swd_idle"),
      Rule(Key(state = Some(REQ_CHK), srBit = Some(1)),
           Act(HDR0_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, timer = TimerOp.LoadT0, aux = AuxOp.Dec),
           name = "swd_req_hdr"),
      Rule(Key(state = Some(REQ_CHK), srBit = Some(0)),
           Act(LRST_LO, outA = OutOp.Drive1, outB = OutOp.Drive0, outC = OutCOp.Drive0, timer = TimerOp.LoadT0),
           name = "swd_req_lrst"),
      Rule(Key(state = Some(HDR0_LO), timerZero = Some(1)),
           Act(HDR0_HI, outB = OutOp.Drive1, timer = TimerOp.LoadT0),
           name = "swd_hdr0_rise"),
      Rule(Key(state = Some(HDR0_HI), timerZero = Some(1), auxZero = Some(0)),
           Act(HDR0_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, timer = TimerOp.LoadT0,
               sr = SrOp.Shift, cnt = CntOp.Dec, aux = AuxOp.Dec),
           name = "swd_hdr0_bit"),
      Rule(Key(state = Some(HDR0_HI), timerZero = Some(1), auxZero = Some(1), srBit = Some(1)),
           Act(HDR1_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, outC = OutCOp.Drive1,
               timer = TimerOp.LoadT0, sr = SrOp.Shift, cnt = CntOp.Dec),
           name = "swd_hdr0_rnw_read"),
      Rule(Key(state = Some(HDR0_HI), timerZero = Some(1), auxZero = Some(1), srBit = Some(0)),
           Act(HDR1_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, outC = OutCOp.Drive0,
               timer = TimerOp.LoadT0, sr = SrOp.Shift, cnt = CntOp.Dec),
           name = "swd_hdr0_rnw_write"),
      Rule(Key(state = Some(HDR1_LO), timerZero = Some(1)),
           Act(HDR1_HI, outB = OutOp.Drive1, timer = TimerOp.LoadT0),
           name = "swd_hdr1_rise"),
      Rule(Key(state = Some(HDR1_HI), timerZero = Some(1), cntZero = Some(0)),
           Act(HDR1_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, timer = TimerOp.LoadT0,
               sr = SrOp.Shift, cnt = CntOp.Dec),
           name = "swd_hdr1_bit"),
      Rule(Key(state = Some(HDR1_HI), timerZero = Some(1), cntZero = Some(1)),
           Act(TRN1_LO, outA = OutOp.HiZ, outB = OutOp.Drive0, timer = TimerOp.LoadT0, aux = AuxOp.LoadAuxCfg),
           name = "swd_hdr_to_trn"),
      Rule(Key(state = Some(TRN1_LO), timerZero = Some(1)),
           Act(TRN1_HI, outB = OutOp.Drive1, timer = TimerOp.LoadT0),
           name = "swd_trn1_rise"),
      Rule(Key(state = Some(TRN1_HI), timerZero = Some(1)),
           Act(ACK0_LO, outB = OutOp.Drive0, timer = TimerOp.LoadT0, aux = AuxOp.Dec, crc = CrcOp.Reset),
           name = "swd_trn1_fall"),
      Rule(Key(state = Some(ACK0_LO), timerZero = Some(1), inA = Some(1)),
           Act(ACK_HI, outB = OutOp.Drive1, timer = TimerOp.LoadT0, sr = SrOp.Shift, cnt = CntOp.LoadNCfg),
           name = "swd_ack0_one"),
      Rule(Key(state = Some(ACK0_LO), timerZero = Some(1), inA = Some(0)),
           Act(ACK_HI, outB = OutOp.Drive1, timer = TimerOp.LoadT0, sr = SrOp.Shift, cnt = CntOp.Clear),
           name = "swd_ack0_bad"),
      Rule(Key(state = Some(ACK_LO), timerZero = Some(1), inA = Some(0)),
           Act(ACK_HI, outB = OutOp.Drive1, timer = TimerOp.LoadT0, sr = SrOp.Shift),
           name = "swd_ack_zero"),
      Rule(Key(state = Some(ACK_LO), timerZero = Some(1), inA = Some(1)),
           Act(ACK_HI, outB = OutOp.Drive1, timer = TimerOp.LoadT0, sr = SrOp.Shift, cnt = CntOp.Clear),
           name = "swd_ack_bad"),
      Rule(Key(state = Some(ACK_HI), timerZero = Some(1), auxZero = Some(0)),
           Act(ACK_LO, outB = OutOp.Drive0, timer = TimerOp.LoadT0, aux = AuxOp.Dec),
           name = "swd_ack_next"),
      Rule(Key(state = Some(ACK_HI), timerZero = Some(1), auxZero = Some(1), cntZero = Some(0), sameBit = Some(1)),
           Act(RD_LO, outB = OutOp.Drive0, timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, aux = AuxOp.LoadAuxCfg),
           name = "swd_ack_ok_read"),
      Rule(Key(state = Some(ACK_HI), timerZero = Some(1), auxZero = Some(1), cntZero = Some(0), sameBit = Some(0)),
           Act(TRN2_LO, outB = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "swd_ack_ok_write"),
      Rule(Key(state = Some(ACK_HI), timerZero = Some(1), auxZero = Some(1), cntZero = Some(1), sameBit = Some(1)),
           Act(END_LO, outA = OutOp.HiZ, outB = OutOp.Drive0, timer = TimerOp.LoadT0,
               fifo = FifoOp.PushRx, evOut = EvOutOp.FireHostIrq),
           name = "swd_ack_bad_read"),
      Rule(Key(state = Some(ACK_HI), timerZero = Some(1), auxZero = Some(1), cntZero = Some(1), sameBit = Some(0)),
           Act(WR_DRAIN, outA = OutOp.HiZ, outB = OutOp.Drive0, timer = TimerOp.LoadT0,
               aux = AuxOp.LoadAuxCfg, fifo = FifoOp.PushRx, evOut = EvOutOp.FireHostIrq),
           name = "swd_ack_bad_write"),
      Rule(Key(state = Some(WR_DRAIN), txValid = Some(1), auxZero = Some(0)),
           Act(WR_DRAIN, outA = OutOp.HiZ, fifo = FifoOp.PopTx, aux = AuxOp.Dec),
           name = "swd_wr_drain_pop"),
      Rule(Key(state = Some(WR_DRAIN), txValid = Some(1), auxZero = Some(1)),
           Act(END_LO, outA = OutOp.HiZ, timer = TimerOp.LoadT0, fifo = FifoOp.PopTx),
           name = "swd_wr_drain_last"),
      Rule(Key(state = Some(WR_DRAIN), txValid = Some(0)),
           Act(END_LO, outA = OutOp.HiZ, timer = TimerOp.LoadT0),
           name = "swd_wr_drain_done"),

      // 32-bit Read + Hardware Even-Parity Verification (aux counts the 4 data bytes)
      Rule(Key(state = Some(RD_LO), timerZero = Some(1)),
           Act(RD_HI, outB = OutOp.Drive1, timer = TimerOp.LoadT0, sr = SrOp.Shift, crc = CrcOp.StepInA),
           name = "swd_rd_rise"),
      Rule(Key(state = Some(RD_HI), timerZero = Some(1), cntZero = Some(0)),
           Act(RD_LO, outB = OutOp.Drive0, timer = TimerOp.LoadT0, cnt = CntOp.Dec),
           name = "swd_rd_bit"),
      Rule(Key(state = Some(RD_HI), timerZero = Some(1), cntZero = Some(1), auxZero = Some(0)),
           Act(RD_LO, outB = OutOp.Drive0, timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, aux = AuxOp.Dec, fifo = FifoOp.PushRx),
           name = "swd_rd_push_next"),
      Rule(Key(state = Some(RD_HI), timerZero = Some(1), cntZero = Some(1), auxZero = Some(1)),
           Act(RDPAR_LO, outB = OutOp.Drive0, timer = TimerOp.LoadT0, fifo = FifoOp.PushRx),
           name = "swd_rd_push_par"),
      Rule(Key(state = Some(RDPAR_LO), timerZero = Some(1)),
           Act(RDPAR_HI, outB = OutOp.Drive1, timer = TimerOp.LoadT0, crc = CrcOp.StepInA),
           name = "swd_rdpar_rise"),
      Rule(Key(state = Some(RDPAR_HI), timerZero = Some(1)),
           Act(RDPAR_EVAL, outB = OutOp.Drive0, sr = SrOp.LoadCrcLo),
           name = "swd_rdpar_load"),
      Rule(Key(state = Some(RDPAR_EVAL), srBit = Some(0)),
           Act(END_LO, timer = TimerOp.LoadT0),
           name = "swd_rdpar_ok"),
      Rule(Key(state = Some(RDPAR_EVAL), srBit = Some(1)),
           Act(END_LO, timer = TimerOp.LoadT0, evOut = EvOutOp.FireHostIrq),
           name = "swd_rdpar_err"),

      // Turnaround + 32-bit Write + Hardware Even-Parity Generation
      Rule(Key(state = Some(TRN2_LO), timerZero = Some(1)),
           Act(TRN2_HI, outB = OutOp.Drive1, timer = TimerOp.LoadT0),
           name = "swd_trn2_rise"),
      Rule(Key(state = Some(TRN2_HI), timerZero = Some(1)),
           Act(WR_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, timer = TimerOp.LoadT0,
               sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg, aux = AuxOp.LoadAuxCfg, crc = CrcOp.StepSrBit),
           name = "swd_trn2_fall"),
      Rule(Key(state = Some(WR_LO), timerZero = Some(1)),
           Act(WR_HI, outB = OutOp.Drive1, timer = TimerOp.LoadT0),
           name = "swd_wr_rise"),
      Rule(Key(state = Some(WR_HI), timerZero = Some(1), cntZero = Some(0)),
           Act(WR_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, timer = TimerOp.LoadT0,
               sr = SrOp.Shift, cnt = CntOp.Dec, crc = CrcOp.StepSrBit),
           name = "swd_wr_bit"),
      Rule(Key(state = Some(WR_HI), timerZero = Some(1), cntZero = Some(1), auxZero = Some(0)),
           Act(WR_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, timer = TimerOp.LoadT0,
               sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg, aux = AuxOp.Dec, crc = CrcOp.StepSrBit),
           name = "swd_wr_next_byte"),
      Rule(Key(state = Some(WR_HI), timerZero = Some(1), cntZero = Some(1), auxZero = Some(1)),
           Act(WRPAR_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, timer = TimerOp.LoadT0, sr = SrOp.LoadCrcLo),
           name = "swd_wr_to_par"),
      Rule(Key(state = Some(WRPAR_LO), timerZero = Some(1)),
           Act(WRPAR_HI, outB = OutOp.Drive1, timer = TimerOp.LoadT0),
           name = "swd_wrpar_rise"),
      // After a write there's no turnaround: the target samples SWDIO on the next rising edge as
      // the first bit of a new packet, so the extra END clock must see an idle 0, not a released
      // (pulled-up) line that reads as a start bit.
      Rule(Key(state = Some(WRPAR_HI), timerZero = Some(1)),
           Act(END_LO, outA = OutOp.Drive0, outB = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "swd_wrpar_done"),

      Rule(Key(state = Some(END_LO), timerZero = Some(1)),
           Act(END_HI, outB = OutOp.Drive1, timer = TimerOp.LoadT0),
           name = "swd_end_rise"),
      Rule(Key(state = Some(END_HI), timerZero = Some(1)),
           Act(IDLE, outA = OutOp.HiZ, outB = OutOp.Drive0),
           name = "swd_end_done"),

      // ADIv5 Line Reset (112 HIGH SWCLKs + 8 LOW SWCLKs) triggered by 0x00 request byte
      Rule(Key(state = Some(LRST_LO), timerZero = Some(1)),
           Act(LRST_HI, outB = OutOp.Drive1, timer = TimerOp.LoadT0),
           name = "swd_lrst_rise"),
      Rule(Key(state = Some(LRST_HI), timerZero = Some(1), cntZero = Some(0)),
           Act(LRST_LO, outB = OutOp.Drive0, timer = TimerOp.LoadT0, cnt = CntOp.Dec),
           name = "swd_lrst_bit"),
      Rule(Key(state = Some(LRST_HI), timerZero = Some(1), cntZero = Some(1), sameBit = Some(0), auxZero = Some(0)),
           Act(LRST_LO, outB = OutOp.Drive0, timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, aux = AuxOp.Inc),
           name = "swd_lrst_high_chunk"),
      Rule(Key(state = Some(LRST_HI), timerZero = Some(1), cntZero = Some(1), sameBit = Some(0), auxZero = Some(1)),
           Act(LRST_LO, outA = OutOp.Drive0, outB = OutOp.Drive0, outC = OutCOp.Drive1,
               timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg),
           name = "swd_lrst_low_start"),
      Rule(Key(state = Some(LRST_HI), timerZero = Some(1), cntZero = Some(1), sameBit = Some(1)),
           Act(IDLE, outA = OutOp.HiZ, outB = OutOp.Drive0, outC = OutCOp.Drive0),
           name = "swd_lrst_done")
    )
  }

  /**
   * 16-Rule IEEE 1149.1 JTAG TAP Master (fits in 2x24 ganged banks, LSB-first).
   * outA = TMS, outB = TDI, outC = TCK, inA = TDO. msbFirst=0, nCfg=7, T0 >= 3, T1 >= 1.
   * constCfg & auxCfg program the TMS navigation sequence from Run-Test/Idle:
   *   - Shift-DR: constCfg = 0x01, auxCfg = 2 (TMS = 1,0,0 -> Select-DR -> Capture-DR -> Shift-DR)
   *   - Shift-IR: constCfg = 0x03, auxCfg = 3 (TMS = 1,1,0,0 -> Select-DR -> Select-IR -> Capture-IR -> Shift-IR)
   * Streams TX FIFO bytes onto TDI while capturing TDO into RX FIFO, then exits Shift->Exit1->Update->RTI + Host IRQ.
   */
  def jtagTapMaster2x24Rules(): Seq[Rule] = {
    val IDLE       = 0
    val NAV_LO     = 1
    val NAV_HI     = 2
    val SHIFT_LO   = 3
    val SHIFT_HI   = 4
    val BYTE_LOAD  = 5
    val LAST_RISE  = 6
    val LAST_HI    = 7
    val UPD_LO     = 8
    val UPD_HI     = 9
    val RTI_LO     = 10
    val RTI_HI     = 11
    Seq(
      Rule(Key(state = Some(IDLE), txValid = Some(1)),
           Act(NAV_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, outC = OutCOp.Drive0,
               timer = TimerOp.LoadT0, sr = SrOp.LoadConst, aux = AuxOp.LoadAuxCfg),
           name = "jtag_start"),
      Rule(Key(state = Some(IDLE)),
           Act(IDLE, outA = OutOp.Drive0, outC = OutCOp.Drive0),
           name = "jtag_idle"),
      Rule(Key(state = Some(NAV_LO), timerZero = Some(1)),
           Act(NAV_HI, outC = OutCOp.Drive1, timer = TimerOp.LoadT0),
           name = "jtag_nav_rise"),
      Rule(Key(state = Some(NAV_HI), timerZero = Some(1), auxZero = Some(0)),
           Act(NAV_LO, outA = OutOp.DriveSrBit, outC = OutCOp.Drive0, timer = TimerOp.LoadT0, sr = SrOp.Shift, aux = AuxOp.Dec),
           name = "jtag_nav_next"),
      Rule(Key(state = Some(NAV_HI), timerZero = Some(1), auxZero = Some(1)),
           Act(SHIFT_LO, outA = OutOp.Drive0, outB = OutOp.DriveSrBit, outC = OutCOp.Drive0,
               timer = TimerOp.LoadT0, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg),
           name = "jtag_enter_shift"),
      Rule(Key(state = Some(SHIFT_LO), timerZero = Some(1), cntZero = Some(1), txValid = Some(0)),
           Act(LAST_RISE, outA = OutOp.Drive1, timer = TimerOp.LoadT1),
           name = "jtag_last_tms"),
      Rule(Key(state = Some(SHIFT_LO), timerZero = Some(1)),
           Act(SHIFT_HI, outC = OutCOp.Drive1, timer = TimerOp.LoadT0),
           name = "jtag_shift_rise"),
      Rule(Key(state = Some(SHIFT_HI), timerZero = Some(1), cntZero = Some(0)),
           Act(SHIFT_LO, outB = OutOp.DriveSrBit, outC = OutCOp.Drive0, timer = TimerOp.LoadT0, sr = SrOp.Shift, cnt = CntOp.Dec),
           name = "jtag_shift_bit"),
      Rule(Key(state = Some(SHIFT_HI), timerZero = Some(1), cntZero = Some(1)),
           Act(BYTE_LOAD, outC = OutCOp.Drive0, timer = TimerOp.Pause, sr = SrOp.Shift, fifo = FifoOp.PushRx),
           name = "jtag_shift_byte_push"),
      Rule(Key(state = Some(BYTE_LOAD)),
           Act(SHIFT_LO, outB = OutOp.DriveSrBit, timer = TimerOp.LoadT0, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg),
           name = "jtag_shift_byte_load"),
      Rule(Key(state = Some(LAST_RISE), timerZero = Some(1)),
           Act(LAST_HI, outC = OutCOp.Drive1, timer = TimerOp.LoadT0),
           name = "jtag_last_rise"),
      Rule(Key(state = Some(LAST_HI), timerZero = Some(1)),
           Act(UPD_LO, outA = OutOp.Drive1, outC = OutCOp.Drive0, timer = TimerOp.LoadT0, sr = SrOp.Shift, fifo = FifoOp.PushRx),
           name = "jtag_last_fall_push"),
      Rule(Key(state = Some(UPD_LO), timerZero = Some(1)),
           Act(UPD_HI, outC = OutCOp.Drive1, timer = TimerOp.LoadT0),
           name = "jtag_upd_rise"),
      Rule(Key(state = Some(UPD_HI), timerZero = Some(1)),
           Act(RTI_LO, outA = OutOp.Drive0, outC = OutCOp.Drive0, timer = TimerOp.LoadT0),
           name = "jtag_rti_lo"),
      Rule(Key(state = Some(RTI_LO), timerZero = Some(1)),
           Act(RTI_HI, outC = OutCOp.Drive1, timer = TimerOp.LoadT0),
           name = "jtag_rti_rise"),
      Rule(Key(state = Some(RTI_HI), timerZero = Some(1)),
           Act(IDLE, outA = OutOp.Drive0, outC = OutCOp.Drive0, evOut = EvOutOp.FireHostIrq),
           name = "jtag_done")
    )
  }

  /**
   * 15-Rule 10BASE-T Ethernet (2+3 10.000 Mbps TX) with E0 Hardware IEEE 802.3 FCS-32 (fits in 2x24).
   * Requires E0 crc32Mode=1, crcInitOnes=1, crcXorout=1 (CrcCtrl=0x0B), constCfg=0xD5 (SFD),
   * msbFirst=0, nCfg=7, auxCfg=3 (4 FCS bytes; the same count makes TP_IDL (3+1)*(T1+1) = 240 ns, a little under the
   * 250 ns minimum), T0=1 (40 ns), T1=2 (60 ns).
   * Sends [0xD5 SFD] + [TX FIFO bytes...] + [4-byte FCS-32 via auto-shifting LoadCrcLo] + [TP_IDL].
   */
  def eth10BaseTFcs32Tx2x24Rules(): Seq[Rule] = {
    val IDLE   = 0
    val SFD_H1 = 1
    val SFD_H2 = 2
    val PAY_H1 = 3
    val PAY_H2 = 4
    val FCS_H1 = 5
    val FCS_H2 = 6
    val TP_IDL = 7
    Seq(
      Rule(Key(state = Some(IDLE), txValid = Some(1)),
           Act(SFD_H1, outA = OutOp.DriveInvSr, outB = OutOp.DriveSrBit, timer = TimerOp.LoadT0,
               sr = SrOp.LoadConst, cnt = CntOp.LoadNCfg, crc = CrcOp.Reset),
           name = "efcs_start"),
      Rule(Key(state = Some(IDLE)),
           Act(IDLE, outA = OutOp.Drive0, outB = OutOp.Drive0),
           name = "efcs_idle"),
      Rule(Key(state = Some(SFD_H1), timerZero = Some(1)),
           Act(SFD_H2, outA = OutOp.DriveSrBit, outB = OutOp.DriveInvSr, timer = TimerOp.LoadT1),
           name = "efcs_sfd_h2"),
      Rule(Key(state = Some(SFD_H2), timerZero = Some(1), cntZero = Some(0)),
           Act(SFD_H1, outA = OutOp.DriveInvSr, outB = OutOp.DriveSrBit, timer = TimerOp.LoadT0, sr = SrOp.Shift, cnt = CntOp.Dec),
           name = "efcs_sfd_bit"),
      Rule(Key(state = Some(SFD_H2), timerZero = Some(1), cntZero = Some(1)),
           Act(PAY_H1, outA = OutOp.DriveInvSr, outB = OutOp.DriveSrBit, timer = TimerOp.LoadT0,
               sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg),
           name = "efcs_sfd_to_pay"),
      Rule(Key(state = Some(PAY_H1), timerZero = Some(1)),
           Act(PAY_H2, outA = OutOp.DriveSrBit, outB = OutOp.DriveInvSr, timer = TimerOp.LoadT1, crc = CrcOp.StepSrBit),
           name = "efcs_pay_h2"),
      Rule(Key(state = Some(PAY_H2), timerZero = Some(1), cntZero = Some(0)),
           Act(PAY_H1, outA = OutOp.DriveInvSr, outB = OutOp.DriveSrBit, timer = TimerOp.LoadT0, sr = SrOp.Shift, cnt = CntOp.Dec),
           name = "efcs_pay_bit"),
      Rule(Key(state = Some(PAY_H2), timerZero = Some(1), cntZero = Some(1), txValid = Some(1)),
           Act(PAY_H1, outA = OutOp.DriveInvSr, outB = OutOp.DriveSrBit, timer = TimerOp.LoadT0,
               sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg),
           name = "efcs_pay_next"),
      Rule(Key(state = Some(PAY_H2), timerZero = Some(1), cntZero = Some(1)),
           Act(FCS_H1, outA = OutOp.DriveInvSr, outB = OutOp.DriveSrBit, timer = TimerOp.LoadT0,
               sr = SrOp.LoadCrcLo, cnt = CntOp.LoadNCfg, aux = AuxOp.LoadAuxCfg),
           name = "efcs_pay_to_fcs"),
      Rule(Key(state = Some(FCS_H1), timerZero = Some(1)),
           Act(FCS_H2, outA = OutOp.DriveSrBit, outB = OutOp.DriveInvSr, timer = TimerOp.LoadT1),
           name = "efcs_fcs_h2"),
      Rule(Key(state = Some(FCS_H2), timerZero = Some(1), cntZero = Some(0)),
           Act(FCS_H1, outA = OutOp.DriveInvSr, outB = OutOp.DriveSrBit, timer = TimerOp.LoadT0, sr = SrOp.Shift, cnt = CntOp.Dec),
           name = "efcs_fcs_bit"),
      Rule(Key(state = Some(FCS_H2), timerZero = Some(1), cntZero = Some(1), auxZero = Some(0)),
           Act(FCS_H1, outA = OutOp.DriveInvSr, outB = OutOp.DriveSrBit, timer = TimerOp.LoadT0,
               sr = SrOp.LoadCrcLo, cnt = CntOp.LoadNCfg, aux = AuxOp.Dec),
           name = "efcs_fcs_next"),
      Rule(Key(state = Some(FCS_H2), timerZero = Some(1), cntZero = Some(1), auxZero = Some(1)),
           Act(TP_IDL, outA = OutOp.Drive1, outB = OutOp.Drive0, timer = TimerOp.LoadT1, aux = AuxOp.LoadAuxCfg),
           name = "efcs_to_tp_idl"),
      Rule(Key(state = Some(TP_IDL), timerZero = Some(1), auxZero = Some(0)),
           Act(TP_IDL, outA = OutOp.Drive1, outB = OutOp.Drive0, timer = TimerOp.LoadT1, aux = AuxOp.Dec),
           name = "efcs_tp_idl_hold"),
      Rule(Key(state = Some(TP_IDL), timerZero = Some(1), auxZero = Some(1)),
           Act(IDLE, outA = OutOp.Drive0, outB = OutOp.Drive0, evOut = EvOutOp.FireHostIrq),
           name = "efcs_done")
    )
  }

  /**
   * 24-Rule 10BASE-T transmitter for whole Ethernet frames (2x24 on E0, needs eth10BaseTFrameClockRules on E2).
   * Sends [7 x 0x55] + [0xD5 SFD] + [TX FIFO bytes, then zeros up to 60 bytes] + [FCS-32] + [TP_IDL], waits out the
   * gap between frames and raises the IRQ. While idle it sends a link pulse on every 7th tick from E2.
   * Requires E0 CrcCtrl=0x0B, constCfg=0xD5, msbFirst=0, nCfg=7, auxCfg=6 (7 preamble bytes, 7 x (T0+1) cycles of
   * TP_IDL and 7 link ticks), inA on constant 0 (the padding shifts it in), evIn0/evIn1 = E2's Ev0/Ev1 and
   * phaseKeyMode: outC marks that padding has begun.
   * E2 times the frame: its Ev0 lands on the byte boundary after the 60th byte and on every one after that, after the
   * 4th FCS byte and at the end of the gap. The frame ends at the first of those boundaries with an empty FIFO.
   * A byte that shows up after padding began means the host was too slow. The frame is cut there with no FCS, and
   * the engine waits in GAP, silent, because GAP only ends with an empty FIFO. The watchdog then reports it.
   */
  def eth10BaseTFrameTx2x24Rules(): Seq[Rule] = {
    val IDLE    = 0
    val PRE_H1  = 1
    val PRE_H2  = 2
    val DATA_H1 = 3
    val DATA_H2 = 4
    val FCS_H1  = 5
    val FCS_H2  = 6
    val TP_IDL  = 7
    val GAP     = 8
    val LINK_1  = 9
    val LINK_2  = 10
    Seq(
      Rule(Key(state = Some(IDLE), txValid = Some(1)),
           Act(PRE_H1, outA = OutOp.Drive0, outB = OutOp.Drive1, outC = OutCOp.Drive0, timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, aux = AuxOp.LoadAuxCfg, evOut = EvOutOp.FireEv0),
           name = "efr_start"),
      Rule(Key(state = Some(IDLE), txValid = Some(0), auxZero = Some(1), evIn = Some(2), evInMask = Some(2)),
           Act(LINK_1, outA = OutOp.Drive1, outB = OutOp.Drive0, timer = TimerOp.LoadT0, aux = AuxOp.LoadAuxCfg),
           name = "efr_link_pulse"),
      Rule(Key(state = Some(IDLE), txValid = Some(0), evIn = Some(2), evInMask = Some(2)),
           Act(IDLE, outA = OutOp.Drive0, outB = OutOp.Drive0, aux = AuxOp.Dec),
           name = "efr_link_tick"),
      Rule(Key(state = Some(IDLE)),
           Act(IDLE, outA = OutOp.Drive0, outB = OutOp.Drive0),
           name = "efr_idle"),
      Rule(Key(state = Some(PRE_H1), timerZero = Some(1)),
           Act(PRE_H2, outA = OutOp.Toggle, outB = OutOp.Toggle, timer = TimerOp.LoadT1),
           name = "efr_pre_h2"),
      Rule(Key(state = Some(PRE_H2), timerZero = Some(1), cntZero = Some(0)),
           Act(PRE_H1, timer = TimerOp.LoadT0, cnt = CntOp.Dec),
           name = "efr_pre_bit"),
      Rule(Key(state = Some(PRE_H2), auxZero = Some(0), timerZero = Some(1), cntZero = Some(1)),
           Act(PRE_H1, timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, aux = AuxOp.Dec),
           name = "efr_pre_byte"),
      Rule(Key(state = Some(PRE_H2), auxZero = Some(1), timerZero = Some(1), cntZero = Some(1)),
           Act(DATA_H1, outA = OutOp.DriveInvSr, outB = OutOp.DriveSrBit, timer = TimerOp.LoadT0, sr = SrOp.LoadConst, cnt = CntOp.LoadNCfg),
           name = "efr_sfd"),
      Rule(Key(state = Some(DATA_H1), timerZero = Some(1)),
           Act(DATA_H2, outA = OutOp.DriveSrBit, outB = OutOp.DriveInvSr, timer = TimerOp.LoadT1, crc = CrcOp.StepSrBit),
           name = "efr_data_h2"),
      Rule(Key(state = Some(DATA_H2), timerZero = Some(1), cntZero = Some(0)),
           Act(DATA_H1, outA = OutOp.DriveInvSr, outB = OutOp.DriveSrBit, timer = TimerOp.LoadT0, sr = SrOp.Shift, cnt = CntOp.Dec),
           name = "efr_data_bit"),
      Rule(Key(state = Some(DATA_H2), auxZero = Some(1), timerZero = Some(1), cntZero = Some(1)),
           Act(DATA_H1, outA = OutOp.DriveInvSr, outB = OutOp.DriveSrBit, timer = TimerOp.LoadT0, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg, aux = AuxOp.LoadAuxCfg, crc = CrcOp.Reset),
           name = "efr_first_byte"),
      Rule(Key(state = Some(DATA_H2), auxZero = Some(0), txValid = Some(1), sameBit = Some(0), timerZero = Some(1), cntZero = Some(1)),
           Act(DATA_H1, outA = OutOp.DriveInvSr, outB = OutOp.DriveSrBit, timer = TimerOp.LoadT0, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg),
           name = "efr_next_byte"),
      Rule(Key(state = Some(DATA_H2), auxZero = Some(0), txValid = Some(1), sameBit = Some(1), timerZero = Some(1), cntZero = Some(1)),
           Act(GAP, outA = OutOp.Drive0, outB = OutOp.Drive0),
           name = "efr_late_byte"),
      Rule(Key(state = Some(DATA_H2), auxZero = Some(0), txValid = Some(0), timerZero = Some(1), cntZero = Some(1), evIn = Some(1), evInMask = Some(1)),
           Act(FCS_H1, outA = OutOp.DriveInvSr, outB = OutOp.DriveSrBit, timer = TimerOp.LoadT0, sr = SrOp.LoadCrcLo, cnt = CntOp.LoadNCfg, evOut = EvOutOp.FireEv0),
           name = "efr_fcs"),
      Rule(Key(state = Some(DATA_H2), timerZero = Some(1), cntZero = Some(1)),
           Act(DATA_H1, outA = OutOp.DriveInvSr, outB = OutOp.DriveSrBit, timer = TimerOp.LoadT0, outC = OutCOp.Drive1, sr = SrOp.Shift, cnt = CntOp.LoadNCfg),
           name = "efr_pad_byte"),
      Rule(Key(state = Some(FCS_H1), timerZero = Some(1)),
           Act(FCS_H2, outA = OutOp.DriveSrBit, outB = OutOp.DriveInvSr, timer = TimerOp.LoadT1),
           name = "efr_fcs_h2"),
      Rule(Key(state = Some(FCS_H2), timerZero = Some(1), cntZero = Some(0)),
           Act(FCS_H1, outA = OutOp.DriveInvSr, outB = OutOp.DriveSrBit, timer = TimerOp.LoadT0, sr = SrOp.Shift, cnt = CntOp.Dec),
           name = "efr_fcs_bit"),
      Rule(Key(state = Some(FCS_H2), timerZero = Some(1), cntZero = Some(1), evIn = Some(1), evInMask = Some(1)),
           Act(TP_IDL, outA = OutOp.Drive1, outB = OutOp.Drive0, timer = TimerOp.LoadT0, aux = AuxOp.LoadAuxCfg),
           name = "efr_tp_idl"),
      Rule(Key(state = Some(FCS_H2), timerZero = Some(1), cntZero = Some(1)),
           Act(FCS_H1, outA = OutOp.DriveInvSr, outB = OutOp.DriveSrBit, timer = TimerOp.LoadT0, sr = SrOp.LoadCrcLo, cnt = CntOp.LoadNCfg),
           name = "efr_fcs_byte"),
      Rule(Key(state = Some(TP_IDL), timerZero = Some(1), auxZero = Some(0)),
           Act(TP_IDL, timer = TimerOp.LoadT0, aux = AuxOp.Dec),
           name = "efr_tp_idl_hold"),
      Rule(Key(state = Some(TP_IDL), timerZero = Some(1), auxZero = Some(1)),
           Act(GAP, outA = OutOp.Drive0, outB = OutOp.Drive0),
           name = "efr_gap"),
      Rule(Key(state = Some(GAP), txValid = Some(0), evIn = Some(1), evInMask = Some(1)),
           Act(IDLE, outA = OutOp.Drive0, outB = OutOp.Drive0, aux = AuxOp.LoadAuxCfg, evOut = EvOutOp.FireHostIrq),
           name = "efr_done"),
      Rule(Key(state = Some(LINK_1), timerZero = Some(1)),
           Act(LINK_2, timer = TimerOp.LoadT1),
           name = "efr_link_hold"),
      Rule(Key(state = Some(LINK_2), timerZero = Some(1)),
           Act(IDLE, outA = OutOp.Drive0, outB = OutOp.Drive0),
           name = "efr_link_end")
    )
  }

  /**
   * 10-Rule timekeeper for eth10BaseTFrameTx2x24Rules (1x12, on E2; drives no pins). evIn0 = E0's Ev0, which E0 fires
   * as a frame starts and as its FCS starts. T1 = one byte time - 1. T0 = 68 byte times - 5 (preamble, SFD and 60
   * bytes, less the event latency). nCfg = 12 makes the gap 13 byte times; auxCfg = 3 counts the 4 FCS bytes.
   * With no frame on the wire it fires Ev1 every (T0+1) x 13 x 4 cycles (2.8 ms), from which E0 times its link pulses.
   */
  def eth10BaseTFrameClockRules(): Seq[Rule] = {
    val LINK  = 0
    val BYTES = 1
    val FCS   = 2
    val GAP   = 3
    Seq(
      Rule(Key(state = Some(LINK), evIn = Some(1), evInMask = Some(1)),
           Act(BYTES, timer = TimerOp.LoadT0),
           name = "efc_frame_start"),
      Rule(Key(state = Some(LINK), timerZero = Some(1), cntZero = Some(0), evIn = Some(0), evInMask = Some(1)),
           Act(LINK, timer = TimerOp.LoadT0, cnt = CntOp.Dec),
           name = "efc_link_t0"),
      Rule(Key(state = Some(LINK), timerZero = Some(1), cntZero = Some(1), auxZero = Some(0), evIn = Some(0), evInMask = Some(1)),
           Act(LINK, timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, aux = AuxOp.Dec),
           name = "efc_link_cnt"),
      Rule(Key(state = Some(LINK), timerZero = Some(1), cntZero = Some(1), auxZero = Some(1), evIn = Some(0), evInMask = Some(1)),
           Act(LINK, timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, aux = AuxOp.LoadAuxCfg, evOut = EvOutOp.FireEv1),
           name = "efc_link_tick"),
      Rule(Key(state = Some(BYTES), evIn = Some(1), evInMask = Some(1)),
           Act(FCS, aux = AuxOp.LoadAuxCfg),
           name = "efc_fcs_start"),
      Rule(Key(state = Some(BYTES), timerZero = Some(1), evIn = Some(0), evInMask = Some(1)),
           Act(BYTES, timer = TimerOp.LoadT1, evOut = EvOutOp.FireEv0),
           name = "efc_byte"),
      Rule(Key(state = Some(FCS), timerZero = Some(1), auxZero = Some(0)),
           Act(FCS, timer = TimerOp.LoadT1, aux = AuxOp.Dec),
           name = "efc_fcs_byte"),
      Rule(Key(state = Some(FCS), timerZero = Some(1), auxZero = Some(1)),
           Act(GAP, timer = TimerOp.LoadT1, cnt = CntOp.LoadNCfg, evOut = EvOutOp.FireEv0),
           name = "efc_fcs_end"),
      Rule(Key(state = Some(GAP), timerZero = Some(1), cntZero = Some(0)),
           Act(GAP, timer = TimerOp.LoadT1, cnt = CntOp.Dec),
           name = "efc_gap"),
      Rule(Key(state = Some(GAP), timerZero = Some(1), cntZero = Some(1)),
           Act(LINK, timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, aux = AuxOp.LoadAuxCfg, evOut = EvOutOp.FireEv0),
           name = "efc_gap_end")
    )
  }

  /**
   * 12-Rule Modbus RTU UART TX with Hardware Reflected CRC-16 (fits in 1x12 bank).
   * Requires crcReflect=1, crcInitOnes=1, crcXorout=0 (CrcCtrl=0x05), crcPoly=0xA001,
   * msbFirst=0, nCfg=7, auxCfg=1 (2 CRC bytes: Lo then Hi).
   * Start and data bits last T0 + 1 cycles, the stop bits T1 + 1 together: T1 = 2 x bit - 1 gives the 8N2
   * framing Modbus RTU asks for when there's no parity bit; T1 = T0 gives 8N1.
   */
  def modbusCrc16TxRules(): Seq[Rule] = {
    val IDLE      = 0
    val START     = 1
    val DATA      = 2
    val STOP      = 3
    val CRC_START = 4
    val CRC_DATA  = 5
    val CRC_STOP  = 6
    Seq(
      Rule(Key(state = Some(IDLE), txValid = Some(1)),
           Act(START, outA = OutOp.Drive0, timer = TimerOp.LoadT0,
               sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg, crc = CrcOp.Reset),
           name = "mb_start"),
      Rule(Key(state = Some(IDLE)),
           Act(IDLE, outA = OutOp.Drive1),
           name = "mb_idle"),
      Rule(Key(state = Some(START), timerZero = Some(1)),
           Act(DATA, outA = OutOp.DriveSrBit, timer = TimerOp.LoadT0, crc = CrcOp.StepSrBit),
           name = "mb_bit0"),
      Rule(Key(state = Some(DATA), timerZero = Some(1), cntZero = Some(0)),
           Act(DATA, outA = OutOp.DriveSrBit, timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift, crc = CrcOp.StepSrBit),
           name = "mb_next_bit"),
      Rule(Key(state = Some(DATA), timerZero = Some(1), cntZero = Some(1)),
           Act(STOP, outA = OutOp.Drive1, timer = TimerOp.LoadT1),
           name = "mb_stop"),
      Rule(Key(state = Some(STOP), timerZero = Some(1), txValid = Some(1)),
           Act(START, outA = OutOp.Drive0, timer = TimerOp.LoadT0, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg),
           name = "mb_next_byte"),
      Rule(Key(state = Some(STOP), timerZero = Some(1)),
           Act(CRC_START, outA = OutOp.Drive0, timer = TimerOp.LoadT0, sr = SrOp.LoadCrcLo, cnt = CntOp.LoadNCfg, aux = AuxOp.LoadAuxCfg),
           name = "mb_to_crclo"),
      Rule(Key(state = Some(CRC_START), timerZero = Some(1)),
           Act(CRC_DATA, outA = OutOp.DriveSrBit, timer = TimerOp.LoadT0),
           name = "mb_crc_bit0"),
      Rule(Key(state = Some(CRC_DATA), timerZero = Some(1), cntZero = Some(0)),
           Act(CRC_DATA, outA = OutOp.DriveSrBit, timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "mb_crc_bit"),
      Rule(Key(state = Some(CRC_DATA), timerZero = Some(1), cntZero = Some(1)),
           Act(CRC_STOP, outA = OutOp.Drive1, timer = TimerOp.LoadT1),
           name = "mb_crc_stop"),
      Rule(Key(state = Some(CRC_STOP), timerZero = Some(1), auxZero = Some(0)),
           Act(CRC_START, outA = OutOp.Drive0, timer = TimerOp.LoadT0, sr = SrOp.LoadCrcHi, cnt = CntOp.LoadNCfg, aux = AuxOp.Dec),
           name = "mb_to_crchi"),
      Rule(Key(state = Some(CRC_STOP), timerZero = Some(1), auxZero = Some(1)),
           Act(IDLE, outA = OutOp.Drive1, evOut = EvOutOp.FireHostIrq),
           name = "mb_done")
    )
  }

  /**
   * 24-Rule USB Low-Speed Differential DATA0/DATA1 Packet TX with Hardware Reflected CRC-16/USB
   * (fits cleanly in 2x24 bank mode, 10 states).
   * Emits SYNC (0x80) -> PID (constCfg, e.g. 0xC3 DATA0) -> TX FIFO payload (1..N bytes) ->
   * 16-bit reflected CRC-16/USB (Lo then Hi) -> 2-bit SE0 EOP -> J idle + Host IRQ, with
   * 6-consecutive-1s NRZI zero-bit stuffing in the payload and CRC bytes. The run of 1s is counted
   * from the end of SYNC through the PID, but no stuff bit is inserted inside the PID: a valid PID
   * (low nibble, then its complement) can't reach six 1s, so only a constCfg that isn't a PID could.
   * Requires CrcPoly=0xA001, CrcCtrl=0x07 (initOnes=1, xorout=1, reflect=1),
   * OffMatchMode=0x08 (phaseKeyMode=1: Key[16]=outC), constCfg=PID, nCfg=7, auxCfg=5, msbFirst=0,
   * T0=bit_cell-2 (31 @ 50 MHz), T1=bit_cell-1 (32 @ 50 MHz). Every bit lasts T0 + 2 = T1 + 1 cycles: SYNC and
   * PID bits and the sixth 1 before a stuff bit are timed with T1, the other payload and CRC bits with a
   * one-cycle decision state plus T0. The last CRC bit is one cycle shorter (20 ns at 50 MHz, inside USB's
   * jitter budget). The SE0 of the EOP is two T1 periods.
   */
  def usbLsDataCrc16Tx2x24Rules(): Seq[Rule] = {
    val IDLE       = 0
    val SYNC_W     = 1
    val PID_W      = 2
    val DATA_PREP  = 4
    val DATA_W     = 5
    val DATA_STUFF = 6
    val CRC_PREP   = 7
    val CRC_W      = 8
    val CRC_STUFF  = 9
    val EOP_W      = 10
    Seq(
      Rule(Key(state = Some(IDLE), txValid = Some(1)),
           Act(SYNC_W, outA = OutOp.Drive1, outB = OutOp.Drive0, outC = OutCOp.Drive0,
               timer = TimerOp.Pause, cnt = CntOp.LoadNCfg, crc = CrcOp.Reset),
           name = "udtx_start"),
      Rule(Key(state = Some(IDLE)),
           Act(IDLE, outA = OutOp.Drive1, outB = OutOp.Drive0, outC = OutCOp.Drive0),
           name = "udtx_idle_j"),
      Rule(Key(state = Some(SYNC_W), timerZero = Some(1), cntZero = Some(0)),
           Act(SYNC_W, outA = OutOp.Toggle, outB = OutOp.Toggle,
               timer = TimerOp.LoadT1, cnt = CntOp.Dec, aux = AuxOp.LoadAuxCfg),
           name = "udtx_sync_zero"),
      Rule(Key(state = Some(SYNC_W), timerZero = Some(1), cntZero = Some(1)),
           Act(PID_W, outA = OutOp.Hold, outB = OutOp.Hold,
               timer = TimerOp.LoadT1, cnt = CntOp.LoadNCfg, sr = SrOp.LoadConst, aux = AuxOp.Dec),
           name = "udtx_sync_one"),
      Rule(Key(state = Some(PID_W), timerZero = Some(1), srBit = Some(0), cntZero = Some(0)),
           Act(PID_W, outA = OutOp.Toggle, outB = OutOp.Toggle,
               timer = TimerOp.LoadT1, sr = SrOp.Shift, cnt = CntOp.Dec, aux = AuxOp.LoadAuxCfg),
           name = "udtx_pid_zero"),
      Rule(Key(state = Some(PID_W), timerZero = Some(1), srBit = Some(1), cntZero = Some(0)),
           Act(PID_W, outA = OutOp.Hold, outB = OutOp.Hold,
               timer = TimerOp.LoadT1, sr = SrOp.Shift, cnt = CntOp.Dec, aux = AuxOp.Dec),
           name = "udtx_pid_one"),
      // Last PID bit: on to DATA_W with cnt = 0, whose end-of-byte rules load the first payload byte
      Rule(Key(state = Some(PID_W), timerZero = Some(1), srBit = Some(0), cntZero = Some(1)),
           Act(DATA_W, outA = OutOp.Toggle, outB = OutOp.Toggle, outC = OutCOp.Drive0,
               timer = TimerOp.LoadT0, aux = AuxOp.LoadAuxCfg),
           name = "udtx_pid_end_zero"),
      Rule(Key(state = Some(PID_W), timerZero = Some(1), srBit = Some(1), cntZero = Some(1)),
           Act(DATA_W, outA = OutOp.Hold, outB = OutOp.Hold, outC = OutCOp.Drive0,
               timer = TimerOp.LoadT0, aux = AuxOp.Dec),
           name = "udtx_pid_end_one"),
      Rule(Key(state = Some(DATA_PREP), srBit = Some(0)),
           Act(DATA_W, outA = OutOp.Toggle, outB = OutOp.Toggle,
               timer = TimerOp.LoadT0, aux = AuxOp.LoadAuxCfg, crc = CrcOp.StepSrBit),
           name = "udtx_data_zero"),
      Rule(Key(state = Some(DATA_PREP), srBit = Some(1), auxZero = Some(0)),
           Act(DATA_W, outA = OutOp.Hold, outB = OutOp.Hold,
               timer = TimerOp.LoadT0, aux = AuxOp.Dec, crc = CrcOp.StepSrBit),
           name = "udtx_data_one"),
      Rule(Key(state = Some(DATA_PREP), srBit = Some(1), auxZero = Some(1)),
           Act(DATA_STUFF, outA = OutOp.Hold, outB = OutOp.Hold,
               timer = TimerOp.LoadT1, crc = CrcOp.StepSrBit),
           name = "udtx_data_sixth_one"),

      Rule(Key(state = Some(DATA_STUFF), timerZero = Some(1)),
           Act(DATA_W, outA = OutOp.Toggle, outB = OutOp.Toggle,
               timer = TimerOp.LoadT0, aux = AuxOp.LoadAuxCfg),
           name = "udtx_data_stuff"),
      Rule(Key(state = Some(DATA_W), timerZero = Some(1), cntZero = Some(0)),
           Act(DATA_PREP, timer = TimerOp.Pause, sr = SrOp.Shift, cnt = CntOp.Dec),
           name = "udtx_data_next_bit"),
      Rule(Key(state = Some(DATA_W), timerZero = Some(1), cntZero = Some(1), txValid = Some(1)),
           Act(DATA_PREP, timer = TimerOp.Pause, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg),
           name = "udtx_data_next_byte"),
      Rule(Key(state = Some(DATA_W), timerZero = Some(1), cntZero = Some(1), txValid = Some(0)),
           Act(CRC_PREP, outC = OutCOp.Drive0, timer = TimerOp.Pause, sr = SrOp.LoadCrcLo, cnt = CntOp.LoadNCfg),
           name = "udtx_to_crc_lo"),
      Rule(Key(state = Some(CRC_PREP), srBit = Some(0)),
           Act(CRC_W, outA = OutOp.Toggle, outB = OutOp.Toggle,
               timer = TimerOp.LoadT0, aux = AuxOp.LoadAuxCfg),
           name = "udtx_crc_zero"),
      Rule(Key(state = Some(CRC_PREP), srBit = Some(1), auxZero = Some(0)),
           Act(CRC_W, outA = OutOp.Hold, outB = OutOp.Hold,
               timer = TimerOp.LoadT0, aux = AuxOp.Dec),
           name = "udtx_crc_one"),
      Rule(Key(state = Some(CRC_PREP), srBit = Some(1), auxZero = Some(1)),
           Act(CRC_STUFF, outA = OutOp.Hold, outB = OutOp.Hold, timer = TimerOp.LoadT1),
           name = "udtx_crc_sixth_one"),
      Rule(Key(state = Some(CRC_STUFF), timerZero = Some(1)),
           Act(CRC_W, outA = OutOp.Toggle, outB = OutOp.Toggle,
               timer = TimerOp.LoadT0, aux = AuxOp.LoadAuxCfg),
           name = "udtx_crc_stuff"),
      Rule(Key(state = Some(CRC_W), timerZero = Some(1), cntZero = Some(0)),
           Act(CRC_PREP, timer = TimerOp.Pause, sr = SrOp.Shift, cnt = CntOp.Dec),
           name = "udtx_crc_next_bit"),
      Rule(Key(state = Some(CRC_W), timerZero = Some(1), cntZero = Some(1), sameBit = Some(0)),
           Act(CRC_PREP, outC = OutCOp.Drive1, timer = TimerOp.Pause, sr = SrOp.LoadCrcHi, cnt = CntOp.LoadNCfg),
           name = "udtx_to_crc_hi"),
      Rule(Key(state = Some(CRC_W), timerZero = Some(1), cntZero = Some(1), sameBit = Some(1)),
           Act(EOP_W, outA = OutOp.Drive0, outB = OutOp.Drive0, timer = TimerOp.LoadT1),
           name = "udtx_eop"),
      // SE0 lasts two T1 periods (2 bit times); outC is 1 on entry and counts the second
      Rule(Key(state = Some(EOP_W), timerZero = Some(1), sameBit = Some(1)),
           Act(EOP_W, outC = OutCOp.Drive0, timer = TimerOp.LoadT1),
           name = "udtx_eop_2"),
      Rule(Key(state = Some(EOP_W), timerZero = Some(1), sameBit = Some(0)),
           Act(IDLE, outA = OutOp.Drive1, outB = OutOp.Drive0, outC = OutCOp.Drive0, evOut = EvOutOp.FireHostIrq),
           name = "udtx_done")
    )
  }
}
