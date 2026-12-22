// Unbounded proof of the host SPI slave (HostSpiSlave in src/MatchWireTop.v, as taped out).
//
// The harness contains its own transaction-level model of the SPI command protocol, written
// from the command table (WRITE_STAGING 0x01, COMMIT_RULE 0x02, WRITE_CFG 0x03, READ_STATUS 0x04,
// PUSH_TX 0x05, POP_RX 0x06), and checks every output port against it on every cycle:
//
//   * the 2-flop input synchronizers (reset values included)
//   * MISO: low while CS is high; during the byte after a READ_STATUS/POP_RX load, the k-th
//     SCLK rising edge sees bit 7-k of the loaded byte; at every other rising edge it is 0
//   * COMMIT_RULE: one ruleWrEn pulse, the cycle after the index byte, with that index
//   * WRITE_CFG: address byte, then one cfgWrEn pulse per data byte with auto-incrementing address
//   * READ_STATUS / POP_RX: the read strobe fires on the cycle the address/engine byte completes,
//     with that address/engine; POP_RX continues while the last bit of each byte is 1
//   * PUSH_TX: one txPushEn pulse per data byte, to the engine named in byte 1
//   * WRITE_STAGING: each data byte shifts the 69-bit staging register left by 8; nothing else
//     (commits, CS edges, other commands) changes it
// Corollaries checked as separate assertions: strobes are single-cycle and mutually exclusive.
//
// Internal registers are exposed (Yosys `expose`) only for the strengthening invariants that
// let k-induction close.
`default_nettype none

module host_spi_formal (
    input wire       clock,
    input wire       reset,
    input wire       io_sclk,
    input wire       io_csN,
    input wire       io_mosi,
    input wire [7:0] io_rxPopData,
    input wire [7:0] io_statusData
);
  wire        io_miso, io_ruleWrEn, io_cfgWrEn, io_txPushEn, io_rxPopEn, io_statusRdEn;
  wire [5:0]  io_ruleWrIdx;
  wire [68:0] io_ruleWrData;
  wire [7:0]  io_cfgWrAddr, io_cfgWrData, io_txPushData, io_statusAddr;
  wire [1:0]  io_txPushEng, io_rxPopEng;
  // exposed internals (proof aids only)
  wire        csSync, csPrev, sclkSync, sclkPrev, mosiSync, misoHold;
  wire [2:0]  bitIdx;
  wire [3:0]  byteIdx;
  wire [6:0]  rxShift;
  wire [7:0]  cmdReg, cfgAddr, misoReg;
  wire [1:0]  engSel;
  wire [68:0] staging;

  HostSpiSlave dut (
      .clock(clock), .reset(reset),
      .io_sclk(io_sclk), .io_csN(io_csN), .io_mosi(io_mosi), .io_miso(io_miso),
      .io_ruleWrEn(io_ruleWrEn), .io_ruleWrIdx(io_ruleWrIdx), .io_ruleWrData(io_ruleWrData),
      .io_cfgWrEn(io_cfgWrEn), .io_cfgWrAddr(io_cfgWrAddr), .io_cfgWrData(io_cfgWrData),
      .io_txPushEn(io_txPushEn), .io_txPushEng(io_txPushEng), .io_txPushData(io_txPushData),
      .io_rxPopEn(io_rxPopEn), .io_rxPopEng(io_rxPopEng), .io_rxPopData(io_rxPopData),
      .io_statusAddr(io_statusAddr), .io_statusData(io_statusData), .io_statusRdEn(io_statusRdEn),
      .csSync(csSync), .csPrev(csPrev), .sclkSync(sclkSync), .sclkPrev(sclkPrev),
      .mosiSync(mosiSync), .misoHold(misoHold), .bitIdx(bitIdx), .byteIdx(byteIdx),
      .rxShift(rxShift), .cmdReg(cmdReg), .cfgAddr(cfgAddr), .misoReg(misoReg),
      .engSel(engSel), .staging(staging)
  );

`ifdef FORMAL
  reg f_init = 1'b1;
  always @(posedge clock) f_init <= 1'b0;
  always @(*) if (f_init) assume (reset);
  wire chk = !f_init && !reset;

  // ---------------- Spec: input synchronizers ----------------
  reg cs1 = 1'b1, cs2 = 1'b1, cs3 = 1'b1, sc1 = 1'b0, sc2 = 1'b0, sc3 = 1'b0, mo1 = 1'b0, mo2 = 1'b0;
  always @(posedge clock) begin
    if (reset) begin
      cs1 <= 1'b1; cs2 <= 1'b1; cs3 <= 1'b1; sc1 <= 1'b0; sc2 <= 1'b0; sc3 <= 1'b0; mo1 <= 1'b0; mo2 <= 1'b0;
    end else begin
      cs1 <= io_csN; cs2 <= cs1; cs3 <= cs2;
      sc1 <= io_sclk; sc2 <= sc1; sc3 <= sc2;
      mo1 <= io_mosi; mo2 <= mo1;
    end
  end

  // A frame is live from the cycle after the synchronized CS falls until it rises again.
  wire live = !cs2 && !cs3;
  wire rise = live && sc2 && !sc3;
  wire fall = live && !sc2 && sc3;

  // ---------------- Spec: byte assembly and command decode ----------------
  localparam [1:0] PH_CMD = 2'd0, PH_ARG = 2'd1, PH_DATA = 2'd2;
  reg [2:0]  s_bits = 3'd0;      // bits received in the current byte
  reg [7:0]  s_shift = 8'd0;     // last bits received (every rise, never cleared)
  reg [1:0]  s_ph = PH_CMD;      // byte 0 = command, byte 1 = argument, bytes 2.. = data
  reg [7:0]  s_cmd = 8'd0;
  reg [7:0]  s_addr = 8'd0;      // WRITE_CFG address
  reg [1:0]  s_eng = 2'd0;       // PUSH_TX / POP_RX engine
  reg [68:0] s_stage = 69'd0;

  wire       done = rise && (s_bits == 3'd7);
  wire [7:0] B    = {s_shift[6:0], mo2};          // the byte completing this cycle
  wire       argb = done && (s_ph == PH_ARG);
  wire       datb = done && (s_ph == PH_DATA);

  // expected strobes
  wire e_status = argb && (s_cmd == 8'h04);
  wire e_pop    = (s_cmd == 8'h06) && (argb || (datb && B[0]));
  wire e_load   = e_status || e_pop;
  reg  e_rule = 1'b0, e_cfg = 1'b0, e_push = 1'b0;
  reg  [5:0] e_ruleIdx = 6'd0;
  reg  [7:0] e_cfgAddr = 8'd0, e_cfgData = 8'd0, e_pushData = 8'd0;
  reg  [1:0] e_pushEng = 2'd0;

  // MISO response tracking: R = byte loaded, m = rising edges since load, f = falling edges since load
  reg [7:0] R = 8'd0;
  reg [3:0] m = 4'd8, f = 4'd9;   // "no response pending" looks like an exhausted one with R = 0

  always @(posedge clock) begin
    e_rule <= 1'b0; e_cfg <= 1'b0; e_push <= 1'b0;
    if (reset) begin
      s_bits <= 0; s_shift <= 0; s_ph <= PH_CMD; s_cmd <= 0; s_addr <= 0; s_eng <= 0; s_stage <= 0;
      e_ruleIdx <= 0; e_cfgAddr <= 0; e_cfgData <= 0; e_pushData <= 0; e_pushEng <= 0;
      R <= 0; m <= 8; f <= 9;
    end else if (!live) begin
      s_bits <= 0; s_ph <= PH_CMD; s_cmd <= 0;
      R <= 0; m <= 8; f <= 9;
    end else begin
      if (rise) begin
        s_shift <= B;
        s_bits  <= s_bits + 3'd1;
        if (m != 4'd8) m <= m + 4'd1;
      end
      if (fall && f != 4'd9) f <= f + 4'd1;
      if (done) begin
        if (s_ph != PH_DATA) s_ph <= s_ph + 2'd1;
        if (s_ph == PH_CMD) s_cmd <= B;
        else case (s_cmd)
          8'h01: s_stage <= {s_stage[60:0], B};
          8'h02: if (s_ph == PH_ARG) begin e_rule <= 1'b1; e_ruleIdx <= B[5:0]; end
          8'h03: if (s_ph == PH_ARG) s_addr <= B;
                 else begin e_cfg <= 1'b1; e_cfgAddr <= s_addr; e_cfgData <= B; s_addr <= s_addr + 8'd1; end
          8'h05: if (s_ph == PH_ARG) s_eng <= B[1:0];
                 else begin e_push <= 1'b1; e_pushEng <= s_eng; e_pushData <= B; end
          8'h06: if (s_ph == PH_ARG) s_eng <= B[1:0];
          default: ;
        endcase
        if (e_load) begin
          R <= e_status ? io_statusData : io_rxPopData;
          m <= 0; f <= 0;
        end
      end
    end
  end

  // ---------------- Port contract ----------------
  always @(*) if (chk) begin
    // synchronizers
    assert (csSync == cs2 && csPrev == cs3 && sclkSync == sc2 && sclkPrev == sc3 && mosiSync == mo2);
    // MISO
    if (cs2) assert (!io_miso);
    if (rise) assert (io_miso == ((m < 4'd8) ? R[3'd7 - m[2:0]] : 1'b0));
    // registered strobes and their payloads
    assert (io_ruleWrEn == e_rule);
    assert (io_cfgWrEn  == e_cfg);
    assert (io_txPushEn == e_push);
    if (io_ruleWrEn) assert (io_ruleWrIdx == e_ruleIdx);
    if (io_cfgWrEn)  assert (io_cfgWrAddr == e_cfgAddr && io_cfgWrData == e_cfgData);
    if (io_txPushEn) assert (io_txPushEng == e_pushEng && io_txPushData == e_pushData);
    assert (io_ruleWrData == s_stage);
    // combinational read strobes
    assert (io_statusRdEn == e_status);
    assert (io_rxPopEn == e_pop);
    if (io_statusRdEn) assert (io_statusAddr == B);
    if (io_rxPopEn) assert (io_rxPopEng == ((s_ph == PH_ARG) ? B[1:0] : s_eng));
    // corollaries (explicit 3-bit width so sum cannot wrap modulo 2)
    assert (({2'd0, io_ruleWrEn} + {2'd0, io_cfgWrEn} + {2'd0, io_txPushEn}
             + {2'd0, io_rxPopEn} + {2'd0, io_statusRdEn}) <= 3'd1);
  end

  reg p_rule = 1'b0, p_cfg = 1'b0, p_push = 1'b0, p_pop = 1'b0, p_stat = 1'b0;
  always @(posedge clock) begin
    p_rule <= io_ruleWrEn; p_cfg <= io_cfgWrEn; p_push <= io_txPushEn; p_pop <= io_rxPopEn; p_stat <= io_statusRdEn;
  end
  always @(*) if (chk) begin
    assert (!(io_ruleWrEn && p_rule) && !(io_cfgWrEn && p_cfg) && !(io_txPushEn && p_push));
    assert (!(io_rxPopEn && p_pop) && !(io_statusRdEn && p_stat));
  end

  // ---------------- Strengthening invariants (internal) ----------------
  wire [7:0] e_miso = (f == 4'd0) ? R : (R << (f - 4'd1));
  always @(*) if (chk) begin
    assert (s_ph <= PH_DATA);
    assert (bitIdx == s_bits);
    assert (rxShift == s_shift[6:0]);
    assert ((byteIdx == 4'd0) == (s_ph == PH_CMD));
    assert ((byteIdx == 4'd1) == (s_ph == PH_ARG));
    assert (cmdReg == s_cmd);
    assert (cfgAddr == s_addr);
    assert (engSel == s_eng);
    assert (staging == s_stage);
    assert (m <= 4'd8 && f <= 4'd9 && (f == m || f == m + 4'd1));
    assert (misoReg == ((m == 4'd8 && f == 4'd9) ? 8'd0 : e_miso));
    assert (misoHold == (f == 4'd0));
    // SCLK edges alternate: after a counted rise SCLK is still high, after a counted fall it is low
    if (m != 4'd8 || f != 4'd9) assert (sc3 == (f == m));
  end

  // ---------------- Covers ----------------
  // Two-byte frames take about 36 cycles through the synchronizers, three-byte frames about 52.
  // CI runs the two-byte set (seconds); the three-byte set (task cover_deep) takes about 17.5 minutes
  // with z3 and is run by hand.
  always @(*) if (chk) begin
    cover (io_ruleWrEn);
    cover (io_statusRdEn);
    cover (io_rxPopEn);
    cover (staging != 69'd0);
`ifdef COVER_DEEP
    cover (io_cfgWrEn);
    cover (io_txPushEn);
    cover (io_rxPopEn && s_ph == PH_DATA);     // POP_RX continuation byte
    cover (rise && m == 4'd0 && R[7]);         // first bit of a loaded response reaches MISO
`endif
  end
`endif
endmodule

`default_nettype wire
