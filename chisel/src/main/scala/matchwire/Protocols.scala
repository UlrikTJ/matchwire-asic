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

  /** UART RX (LSB-first, 8N1, T1 = half-bit start centering + glitch filter, T0 = 1.0T). */
  def uartRxRules(): Seq[Rule] = {
    val IDLE       = 0
    val HALF_START = 1
    val DATA       = 2
    val STOP       = 3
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
           Act(STOP, timer = TimerOp.LoadT1, sr = SrOp.Shift, fifo = FifoOp.PushRx),
           name = "uart_rx_push_byte"),
      Rule(Key(state = Some(STOP), timerZero = Some(1)),
           Act(IDLE),
           name = "uart_rx_stop_done")
    )
  }

  /** Full-duplex SPI Master (MSB-first, Mode 0 or Mode 3). outA=MOSI, outB=SCLK, outC=CS_N, inA=MISO. */
  def spiMasterRules(mode3: Boolean = false): Seq[Rule] = {
    val IDLE     = 0
    val SCLK_LO  = 1
    val SCLK_HI  = 2
    val CS_HOLD  = 3

    if (!mode3) {
      // Mode 0 (CPOL=0, CPHA=0): drive bit 7 on CS fall, sample MISO & update MOSI on falling edge
      Seq(
        Rule(Key(state = Some(IDLE), txValid = Some(1)),
             Act(SCLK_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, outC = OutCOp.Drive0,
                 timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, sr = SrOp.LoadTx, fifo = FifoOp.PopTx),
             name = "spi0_start"),
        Rule(Key(state = Some(IDLE)),
             Act(IDLE, outB = OutOp.Drive0, outC = OutCOp.Drive1),
             name = "spi0_idle"),
        Rule(Key(state = Some(SCLK_LO), timerZero = Some(1)),
             Act(SCLK_HI, outB = OutOp.Drive1, timer = TimerOp.LoadT0),
             name = "spi0_rise"),
        Rule(Key(state = Some(SCLK_HI), timerZero = Some(1), cntZero = Some(0)),
             Act(SCLK_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0,
                 timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift),
             name = "spi0_fall_shift"),
        Rule(Key(state = Some(SCLK_HI), timerZero = Some(1), cntZero = Some(1)),
             Act(CS_HOLD, outB = OutOp.Drive0, timer = TimerOp.LoadT0, sr = SrOp.Shift, fifo = FifoOp.PushRx),
             name = "spi0_last_push"),
        Rule(Key(state = Some(CS_HOLD), timerZero = Some(1)),
             Act(IDLE, outC = OutCOp.Drive1),
             name = "spi0_cs_release")
      )
    } else {
      // Mode 3 (CPOL=1, CPHA=1): drive MOSI on leading falling edge, sample MISO on trailing rising edge
      Seq(
        Rule(Key(state = Some(IDLE), txValid = Some(1)),
             Act(SCLK_LO, outB = OutOp.Drive1, outC = OutCOp.Drive0,
                 timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, sr = SrOp.LoadTx, fifo = FifoOp.PopTx),
             name = "spi3_start"),
        Rule(Key(state = Some(IDLE)),
             Act(IDLE, outB = OutOp.Drive1, outC = OutCOp.Drive1),
             name = "spi3_idle"),
        Rule(Key(state = Some(SCLK_LO), timerZero = Some(1)),
             Act(SCLK_HI, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, timer = TimerOp.LoadT0),
             name = "spi3_fall_drive"),
        Rule(Key(state = Some(SCLK_HI), timerZero = Some(1), cntZero = Some(0)),
             Act(SCLK_LO, outA = OutOp.Hold, outB = OutOp.Drive1,
                 timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift),
             name = "spi3_rise_shift"),
        Rule(Key(state = Some(SCLK_HI), timerZero = Some(1), cntZero = Some(1)),
             Act(CS_HOLD, outA = OutOp.Hold, outB = OutOp.Drive1,
                 timer = TimerOp.LoadT0, sr = SrOp.Shift, fifo = FifoOp.PushRx),
             name = "spi3_last_push"),
        Rule(Key(state = Some(CS_HOLD), timerZero = Some(1)),
             Act(IDLE, outC = OutCOp.Drive1),
             name = "spi3_cs_release")
      )
    }
  }

  /**
   * I2C Master 1-byte TX transaction (START -> 8 data bits -> ACK sample -> STOP).
   * Uses true open-drain (odMask on SDA=outA/inA, SCL=outB/inB) and supports slave clock stretching!
   * T0 = quarter/half low period, T1 >= 4 cycles (respects 2-FF sync self-readback window).
   * Pushes 1 byte to RX FIFO holding {7'b0, ack_bit} (0=ACK, 1=NACK).
   */
  def i2cMasterTxRules(): Seq[Rule] = {
    val IDLE         = 0
    val START_HOLD   = 1
    val BIT_LOW      = 2
    val BIT_SETUP    = 3
    val BIT_WAIT_SCL = 4
    val BIT_HIGH     = 5
    val ACK_LOW      = 6
    val ACK_SETUP    = 7
    val ACK_WAIT_SCL = 8
    val ACK_HIGH     = 9
    val STOP_1       = 10
    val STOP_2       = 11

    Seq(
      // Idle: release SDA=1, SCL=1; start when tx_valid=1
      Rule(Key(state = Some(IDLE), txValid = Some(1)),
           Act(START_HOLD, outA = OutOp.Drive0, outB = OutOp.Drive1, timer = TimerOp.LoadT0,
               cnt = CntOp.LoadNCfg, sr = SrOp.LoadTx, fifo = FifoOp.PopTx),
           name = "i2c_start"),
      Rule(Key(state = Some(IDLE)),
           Act(IDLE, outA = OutOp.Drive1, outB = OutOp.Drive1),
           name = "i2c_idle"),
      // START hold -> pull SCL low, drive first bit on SDA
      Rule(Key(state = Some(START_HOLD), timerZero = Some(1)),
           Act(BIT_LOW, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "i2c_scl_fall_start"),
      // Hold SCL low for T0, then release SCL (wait T1 >= 4 cycles before sampling SCL for stretch)
      Rule(Key(state = Some(BIT_LOW), timerZero = Some(1)),
           Act(BIT_SETUP, outB = OutOp.Drive1, timer = TimerOp.LoadT1),
           name = "i2c_bit_scl_rel"),
      Rule(Key(state = Some(BIT_SETUP), timerZero = Some(1)),
           Act(BIT_WAIT_SCL, timer = TimerOp.Pause),
           name = "i2c_bit_sync_wait"),
      // Clock stretching: pause here until external SCL (inB) reads 1
      Rule(Key(state = Some(BIT_WAIT_SCL), inB = Some(1)),
           Act(BIT_HIGH, timer = TimerOp.LoadT0),
           name = "i2c_bit_scl_high"),
      // After SCL high for T0: next bit or ACK phase
      Rule(Key(state = Some(BIT_HIGH), timerZero = Some(1), cntZero = Some(0)),
           Act(BIT_LOW, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, timer = TimerOp.LoadT0,
               cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "i2c_next_bit"),
      Rule(Key(state = Some(BIT_HIGH), timerZero = Some(1), cntZero = Some(1)),
           Act(ACK_LOW, outA = OutOp.Drive1, outB = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "i2c_ack_phase"),
      // ACK cycle: release SCL, wait T1, wait for stretch, sample SDA into sr + push RX
      Rule(Key(state = Some(ACK_LOW), timerZero = Some(1)),
           Act(ACK_SETUP, outB = OutOp.Drive1, timer = TimerOp.LoadT1),
           name = "i2c_ack_scl_rel"),
      Rule(Key(state = Some(ACK_SETUP), timerZero = Some(1)),
           Act(ACK_WAIT_SCL, timer = TimerOp.Pause),
           name = "i2c_ack_sync_wait"),
      Rule(Key(state = Some(ACK_WAIT_SCL), inB = Some(1)),
           Act(ACK_HIGH, timer = TimerOp.LoadT0),
           name = "i2c_ack_scl_high"),
      Rule(Key(state = Some(ACK_HIGH), timerZero = Some(1)),
           Act(STOP_1, outA = OutOp.Drive0, outB = OutOp.Drive0, timer = TimerOp.LoadT0,
               sr = SrOp.Shift, fifo = FifoOp.PushRx),
           name = "i2c_ack_sample_stop1"),
      // STOP: SCL rises first, then SDA rises
      Rule(Key(state = Some(STOP_1), timerZero = Some(1)),
           Act(STOP_2, outA = OutOp.Drive0, outB = OutOp.Drive1, timer = TimerOp.LoadT0),
           name = "i2c_stop_scl_high"),
      Rule(Key(state = Some(STOP_2), timerZero = Some(1)),
           Act(IDLE, outA = OutOp.Drive1, outB = OutOp.Drive1),
           name = "i2c_stop_done")
    )
  }

  /**
   * Photonic Coincidence Detector + 1-Cycle Feed-Forward Strobe.
   * Detects arrival of edges on inA and inB within window T0 (or simultaneous),
   * fires outA strobe for T1 cycles + Ev0 trigger + increments aux coincidence counter.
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
   * 1-Wire Open-Drain Master TX (Reset + Presence Sample -> 1-Byte LSB-first Write).
   * Pushes presence sample byte to RX FIFO (bit 7 = sampled bus: 0x00=present, 0x80=absent).
   */
  def oneWireMasterTxRules(): Seq[Rule] = {
    val IDLE          = 0
    val RST_LO        = 1
    val RST_PRES_WAIT = 2
    val RST_REC       = 3
    val SLOT_LO       = 4
    val SLOT_BODY     = 5
    val SLOT_REC      = 6
    Seq(
      Rule(Key(state = Some(IDLE), txValid = Some(1)),
           Act(RST_LO, outA = OutOp.Drive0, timer = TimerOp.LoadT0, aux = AuxOp.LoadAuxCfg),
           name = "ow_reset_start"),
      Rule(Key(state = Some(IDLE)),
           Act(IDLE, outA = OutOp.Drive1),
           name = "ow_idle"),
      Rule(Key(state = Some(RST_LO), timerZero = Some(1), auxZero = Some(0)),
           Act(RST_LO, outA = OutOp.Drive0, timer = TimerOp.LoadT0, aux = AuxOp.Dec),
           name = "ow_reset_hold"),
      Rule(Key(state = Some(RST_LO), timerZero = Some(1), auxZero = Some(1)),
           Act(RST_PRES_WAIT, outA = OutOp.Drive1, timer = TimerOp.LoadT1),
           name = "ow_reset_rel"),
      Rule(Key(state = Some(RST_PRES_WAIT), timerZero = Some(1)),
           Act(RST_REC, outA = OutOp.Drive1, timer = TimerOp.LoadT0, sr = SrOp.Shift, fifo = FifoOp.PushRx),
           name = "ow_sample_presence"),
      Rule(Key(state = Some(RST_REC), timerZero = Some(1), txValid = Some(1)),
           Act(SLOT_LO, outA = OutOp.Drive0, timer = TimerOp.LoadT1, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg),
           name = "ow_start_byte"),
      Rule(Key(state = Some(RST_REC), timerZero = Some(1)),
           Act(IDLE, outA = OutOp.Drive1),
           name = "ow_abort_empty"),
      Rule(Key(state = Some(SLOT_LO), timerZero = Some(1), srBit = Some(1)),
           Act(SLOT_BODY, outA = OutOp.Drive1, timer = TimerOp.LoadT0),
           name = "ow_write1_rel"),
      Rule(Key(state = Some(SLOT_LO), timerZero = Some(1), srBit = Some(0)),
           Act(SLOT_BODY, outA = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "ow_write0_hold"),
      Rule(Key(state = Some(SLOT_BODY), timerZero = Some(1)),
           Act(SLOT_REC, outA = OutOp.Drive1, timer = TimerOp.LoadT1),
           name = "ow_slot_rec"),
      Rule(Key(state = Some(SLOT_REC), timerZero = Some(1), cntZero = Some(0)),
           Act(SLOT_LO, outA = OutOp.Drive0, timer = TimerOp.LoadT1, sr = SrOp.Shift, cnt = CntOp.Dec),
           name = "ow_next_bit"),
      Rule(Key(state = Some(SLOT_REC), timerZero = Some(1), cntZero = Some(1)),
           Act(IDLE, outA = OutOp.Drive1),
           name = "ow_done")
    )
  }

  /** PS/2 Synchronous Device-to-Host Frame RX (inA=DATA, inB=PS2_CLK falling-edge sampled, LSB-first). */
  def ps2RxRules(): Seq[Rule] = {
    val IDLE   = 0
    val DATA   = 1
    val PARITY = 2
    val STOP   = 3
    Seq(
      Rule(Key(state = Some(IDLE), inBFall = Some(1), inA = Some(0)),
           Act(DATA, timer = TimerOp.Pause, cnt = CntOp.LoadNCfg),
           name = "ps2_start"),
      Rule(Key(state = Some(DATA), inBFall = Some(1), cntZero = Some(0)),
           Act(DATA, timer = TimerOp.Pause, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "ps2_data_bit"),
      Rule(Key(state = Some(DATA), inBFall = Some(1), cntZero = Some(1)),
           Act(PARITY, timer = TimerOp.Pause, sr = SrOp.Shift, fifo = FifoOp.PushRx),
           name = "ps2_data_push"),
      Rule(Key(state = Some(PARITY), inBFall = Some(1)),
           Act(STOP, timer = TimerOp.Pause),
           name = "ps2_parity"),
      Rule(Key(state = Some(STOP), inBFall = Some(1)),
           Act(IDLE),
           name = "ps2_stop")
    )
  }

  /**
   * Photonic Coincidence + Atomic 16-bit Timestamp Capture (tsCaptureMode = 1).
   * Pushes t_A[7:0], t_A[15:8] on Detector A arrival; if Detector B arrives within T0 cycles,
   * fires switch strobe (T1) + Ev0 + aux++ and pushes t_B[7:0], t_B[15:8] with zero rollover tearing.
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
      // Bank 1 (indices 16..18) in 2x32 ganged mode:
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
   * 42-Rule Bidirectional I2C Master across all 4 TCAM banks (1x48 ganged, mergeAll=merge01=merge23=1).
   *   - auxCfg = 0: Multi-byte Write (START -> all TX FIFO bytes w/ ACK check -> STOP)
   *   - auxCfg > 0: Write-then-Repeated-START Read (START -> TX FIFO bytes -> RSTART -> constCfg[addr+R] ->
   *                 read auxCfg bytes into RX FIFO with Master ACK/NACK -> STOP)
   * Separates every SCL-fall and SDA-change into distinct states (guaranteeing non-zero tHD;DAT and tSU;DAT),
   * uses glitch-free OutOp.HiZ open-drain releases alongside odMask[1:0] on SDA=outA/inA and SCL=outB/inB,
   * respects 2-FF sync (T1 >= 4), supports slave clock stretching across every data bit, slave ACK, RSTART, and STOP (Master ACK omits a stretch wait state to fit within the 32-state 5-bit FSM budget), and fires IRQ on NACK.
   */
  def i2cMasterBidir1x48Rules(): Seq[Rule] = {
    val IDLE               = 0
    val START_HOLD         = 1
    val TX_SCL_LO          = 2
    val TX_BIT_LOW         = 3
    val TX_BIT_WAIT_SCL    = 4
    val TX_BIT_HIGH        = 5
    val TX_ACK_SCL_LO      = 6
    val TX_ACK_LOW         = 7
    val TX_ACK_WAIT_SCL    = 8
    val TX_ACK_HIGH        = 9
    val RSTART_SCL_LO      = 10
    val RSTART_LOW         = 11
    val RSTART_WAIT_SCL    = 12
    val RSTART_HOLD        = 13
    val RADDR_SCL_LO       = 14
    val RADDR_BIT_LOW      = 15
    val RADDR_BIT_WAIT_SCL = 16
    val RADDR_BIT_HIGH     = 17
    val RADDR_ACK_SCL_LO   = 18
    val RADDR_ACK_LOW      = 19
    val RADDR_ACK_WAIT_SCL = 20
    val RADDR_ACK_HIGH     = 21
    val RX_SCL_LO          = 22
    val RX_BIT_LOW         = 23
    val RX_BIT_WAIT_SCL    = 24
    val RX_BIT_HIGH        = 25
    val MACK_SCL_LO        = 26
    val MACK_LOW           = 27
    val MACK_HIGH          = 28
    val STOP_0             = 29
    val STOP_1             = 30
    val STOP_WAIT_SCL      = 31

    Seq(
      // Bank 0 (rules 0..11)
      Rule(Key(state = Some(IDLE), txValid = Some(1)),
           Act(START_HOLD, outA = OutOp.Drive0, outB = OutOp.HiZ, timer = TimerOp.LoadT0,
               cnt = CntOp.LoadNCfg, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, aux = AuxOp.LoadAuxCfg),
           name = "bi2c_start"),
      Rule(Key(state = Some(IDLE)),
           Act(IDLE, outA = OutOp.HiZ, outB = OutOp.HiZ),
           name = "bi2c_idle"),
      Rule(Key(state = Some(START_HOLD), timerZero = Some(1)),
           Act(TX_SCL_LO, outA = OutOp.Hold, outB = OutOp.Drive0, timer = TimerOp.LoadT0),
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
      Rule(Key(state = Some(TX_ACK_HIGH), timerZero = Some(1), inA = Some(0), txValid = Some(1)),
           Act(TX_SCL_LO, outA = OutOp.Hold, outB = OutOp.Drive0, timer = TimerOp.LoadT0,
               cnt = CntOp.LoadNCfg, sr = SrOp.LoadTx, fifo = FifoOp.PopTx),
           name = "bi2c_tx_next_byte"),

      // Bank 1 (rules 12..23)
      Rule(Key(state = Some(TX_ACK_HIGH), timerZero = Some(1), inA = Some(0), txValid = Some(0), auxZero = Some(0)),
           Act(RSTART_SCL_LO, outA = OutOp.Hold, outB = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "bi2c_tx_to_rstart"),
      Rule(Key(state = Some(TX_ACK_HIGH), timerZero = Some(1), inA = Some(0), txValid = Some(0), auxZero = Some(1)),
           Act(STOP_0, outA = OutOp.Hold, outB = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "bi2c_tx_done_stop"),
      Rule(Key(state = Some(TX_ACK_HIGH), timerZero = Some(1), inA = Some(1)),
           Act(STOP_0, outA = OutOp.Hold, outB = OutOp.Drive0, timer = TimerOp.LoadT0, evOut = EvOutOp.FireHostIrq),
           name = "bi2c_tx_nack_abort"),
      Rule(Key(state = Some(RSTART_SCL_LO), timerZero = Some(1)),
           Act(RSTART_LOW, outA = OutOp.HiZ, timer = TimerOp.LoadT0),
           name = "bi2c_rstart_sda_rel"),
      Rule(Key(state = Some(RSTART_LOW), timerZero = Some(1)),
           Act(RSTART_WAIT_SCL, outB = OutOp.HiZ, timer = TimerOp.LoadT1),
           name = "bi2c_rstart_scl_rel"),
      Rule(Key(state = Some(RSTART_WAIT_SCL), timerZero = Some(1), inB = Some(1)),
           Act(RSTART_HOLD, outA = OutOp.Drive0, timer = TimerOp.LoadT0,
               cnt = CntOp.LoadNCfg, sr = SrOp.LoadConst, aux = AuxOp.Dec),
           name = "bi2c_rstart_sda_fall"),
      Rule(Key(state = Some(RSTART_HOLD), timerZero = Some(1)),
           Act(RADDR_SCL_LO, outA = OutOp.Hold, outB = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "bi2c_raddr_scl_fall"),
      Rule(Key(state = Some(RADDR_SCL_LO), timerZero = Some(1)),
           Act(RADDR_BIT_LOW, outA = OutOp.DriveSrBit, timer = TimerOp.LoadT0),
           name = "bi2c_raddr_sda_set"),
      Rule(Key(state = Some(RADDR_BIT_LOW), timerZero = Some(1)),
           Act(RADDR_BIT_WAIT_SCL, outB = OutOp.HiZ, timer = TimerOp.LoadT1),
           name = "bi2c_raddr_scl_rel"),
      Rule(Key(state = Some(RADDR_BIT_WAIT_SCL), timerZero = Some(1), inB = Some(1)),
           Act(RADDR_BIT_HIGH, timer = TimerOp.LoadT0),
           name = "bi2c_raddr_scl_high"),
      Rule(Key(state = Some(RADDR_BIT_HIGH), timerZero = Some(1), cntZero = Some(0)),
           Act(RADDR_SCL_LO, outA = OutOp.Hold, outB = OutOp.Drive0, timer = TimerOp.LoadT0,
               cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "bi2c_raddr_next_bit"),
      Rule(Key(state = Some(RADDR_BIT_HIGH), timerZero = Some(1), cntZero = Some(1)),
           Act(RADDR_ACK_SCL_LO, outA = OutOp.Hold, outB = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "bi2c_raddr_ack_scl_fall"),

      // Bank 2 (rules 24..35)
      Rule(Key(state = Some(RADDR_ACK_SCL_LO), timerZero = Some(1)),
           Act(RADDR_ACK_LOW, outA = OutOp.HiZ, timer = TimerOp.LoadT0),
           name = "bi2c_raddr_ack_sda_rel"),
      Rule(Key(state = Some(RADDR_ACK_LOW), timerZero = Some(1)),
           Act(RADDR_ACK_WAIT_SCL, outB = OutOp.HiZ, timer = TimerOp.LoadT1),
           name = "bi2c_raddr_ack_scl_rel"),
      Rule(Key(state = Some(RADDR_ACK_WAIT_SCL), timerZero = Some(1), inB = Some(1)),
           Act(RADDR_ACK_HIGH, timer = TimerOp.LoadT0),
           name = "bi2c_raddr_ack_high"),
      Rule(Key(state = Some(RADDR_ACK_HIGH), timerZero = Some(1), inA = Some(0)),
           Act(RX_SCL_LO, outA = OutOp.Hold, outB = OutOp.Drive0, timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg),
           name = "bi2c_raddr_acked"),
      Rule(Key(state = Some(RADDR_ACK_HIGH), timerZero = Some(1), inA = Some(1)),
           Act(STOP_0, outA = OutOp.Hold, outB = OutOp.Drive0, timer = TimerOp.LoadT0, evOut = EvOutOp.FireHostIrq),
           name = "bi2c_raddr_nack_abort"),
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
           Act(RX_BIT_LOW, outA = OutOp.HiZ, outB = OutOp.Drive0, timer = TimerOp.LoadT0,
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

      // Bank 3 (rules 36..41)
      Rule(Key(state = Some(MACK_LOW), timerZero = Some(1)),
           Act(MACK_HIGH, outB = OutOp.HiZ, timer = TimerOp.LoadT0),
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
           Act(IDLE, outA = OutOp.HiZ, outB = OutOp.HiZ),
           name = "bi2c_stop_done")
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
   * 10-Rule DMX512 Stage-Lighting TX (fits in 1x12 bank, LSB-first, 8N2).
   * T0 = 1 bit cell (4 us nominal), T1 = 2 bit cells (MAB + 2 stop bits),
   * auxCfg = BREAK repeats minus 1, constCfg = DMX Start Code (0x00).
   */
  def dmx512TxRules(): Seq[Rule] = {
    val IDLE      = 0
    val BREAK     = 1
    val MAB       = 2
    val START_BIT = 3
    val DATA      = 4
    val STOP2     = 5
    Seq(
      Rule(Key(state = Some(IDLE), txValid = Some(1)),
           Act(BREAK, outA = OutOp.Drive0, timer = TimerOp.LoadT0, aux = AuxOp.LoadAuxCfg),
           name = "dmx_break_start"),
      Rule(Key(state = Some(IDLE)),
           Act(IDLE, outA = OutOp.Drive1),
           name = "dmx_idle"),
      Rule(Key(state = Some(BREAK), timerZero = Some(1), auxZero = Some(0)),
           Act(BREAK, outA = OutOp.Drive0, timer = TimerOp.LoadT0, aux = AuxOp.Dec),
           name = "dmx_break_hold"),
      Rule(Key(state = Some(BREAK), timerZero = Some(1), auxZero = Some(1)),
           Act(MAB, outA = OutOp.Drive1, timer = TimerOp.LoadT1, sr = SrOp.LoadConst, cnt = CntOp.LoadNCfg),
           name = "dmx_mab"),
      Rule(Key(state = Some(MAB), timerZero = Some(1)),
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
   * 12-Rule NEC Infrared Pulse-Distance RX (fits in 1x12 bank, LSB-first).
   * inA = active-low demodulated IR sensor. T0 validates the 9 ms LOW leader burst,
   * T1 thresholds short (0) vs long (1) HIGH spaces so SrOp.Shift directly samples
   * inA=1 at T1 timeout or inA=0 on early falling edge. auxCfg = byte count - 1 (3 for 32-bit NEC).
   */
  def necIrRxRules(): Seq[Rule] = {
    val IDLE       = 0
    val LEAD_CHK   = 1
    val LEAD_GAP   = 2
    val MARK       = 3
    val SPACE_WAIT = 4
    val SPACE_1    = 5
    Seq(
      Rule(Key(state = Some(IDLE), inAFall = Some(1)),
           Act(LEAD_CHK, timer = TimerOp.LoadT0, aux = AuxOp.LoadAuxCfg),
           name = "nec_lead_start"),
      Rule(Key(state = Some(LEAD_CHK), inA = Some(1)),
           Act(IDLE),
           name = "nec_lead_glitch_reject"),
      Rule(Key(state = Some(LEAD_CHK), timerZero = Some(1), inA = Some(0)),
           Act(LEAD_GAP, timer = TimerOp.Pause),
           name = "nec_lead_valid"),
      Rule(Key(state = Some(LEAD_GAP), inAFall = Some(1)),
           Act(MARK, timer = TimerOp.Pause, cnt = CntOp.LoadNCfg),
           name = "nec_first_mark"),
      Rule(Key(state = Some(MARK), inARise = Some(1)),
           Act(SPACE_WAIT, timer = TimerOp.LoadT1),
           name = "nec_space_start"),
      Rule(Key(state = Some(SPACE_WAIT), inAFall = Some(1), cntZero = Some(0)),
           Act(MARK, timer = TimerOp.Pause, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "nec_bit0_mid"),
      Rule(Key(state = Some(SPACE_WAIT), inAFall = Some(1), cntZero = Some(1), auxZero = Some(0)),
           Act(MARK, timer = TimerOp.Pause, cnt = CntOp.LoadNCfg, sr = SrOp.Shift, fifo = FifoOp.PushRx, aux = AuxOp.Dec),
           name = "nec_bit0_byte"),
      Rule(Key(state = Some(SPACE_WAIT), inAFall = Some(1), cntZero = Some(1), auxZero = Some(1)),
           Act(IDLE, sr = SrOp.Shift, fifo = FifoOp.PushRx, evOut = EvOutOp.FireHostIrq),
           name = "nec_bit0_done"),
      Rule(Key(state = Some(SPACE_WAIT), timerZero = Some(1), inA = Some(1)),
           Act(SPACE_1, timer = TimerOp.Pause, sr = SrOp.Shift),
           name = "nec_bit1_latched"),
      Rule(Key(state = Some(SPACE_1), inAFall = Some(1), cntZero = Some(0)),
           Act(MARK, timer = TimerOp.Pause, cnt = CntOp.Dec),
           name = "nec_bit1_mid"),
      Rule(Key(state = Some(SPACE_1), inAFall = Some(1), cntZero = Some(1), auxZero = Some(0)),
           Act(MARK, timer = TimerOp.Pause, cnt = CntOp.LoadNCfg, fifo = FifoOp.PushRx, aux = AuxOp.Dec),
           name = "nec_bit1_byte"),
      Rule(Key(state = Some(SPACE_1), inAFall = Some(1), cntZero = Some(1), auxZero = Some(1)),
           Act(IDLE, fifo = FifoOp.PushRx, evOut = EvOutOp.FireHostIrq),
           name = "nec_bit1_done")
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
      Rule(Key(state = Some(IDLE), evIn = Some(1), txValid = Some(1)),
           Act(SCLK_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, outC = OutCOp.Drive0,
               timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, sr = SrOp.LoadTx, fifo = FifoOp.PopTx),
           name = "evspi_start_fifo"),
      Rule(Key(state = Some(IDLE), evIn = Some(1)),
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
}
