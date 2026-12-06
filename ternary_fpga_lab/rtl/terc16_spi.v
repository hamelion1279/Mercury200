// ============================================================================
// TERC-16 SPI Register Slave (Protocol v2.0)
// ============================================================================
// Register-mapped SPI peripheral wrapping `terc16_bram_core`
// (dual-rail Belnap four-valued epistemic core: 00=Unknown, 01=+1,
//  10=-1, 11=Contradiction/Both).
//
// Full specification: ternary_fpga_lab/docs/SPI_PROTOCOL.md
//
// SPI electrical/protocol summary:
//   * SPI mode 0 (CPOL=0, CPHA=0), MSB first, CS active-low.
//   * This slave is *oversampled* by the system clock `clk`: all SPI inputs
//     pass through 2-flop synchronisers and edges are detected in the `clk`
//     domain. Therefore the host MUST obey:
//         f_SCK <= f_CLK / 12        (e.g. 1 MHz SCK at 12 MHz sysclk)
//         SCK high time >= 6 clk, SCK low time >= 6 clk, CS setup/hold >= 8 clk
//   * Transaction: byte0 = {R/W, ADDR[6:0]} (R=1 read), then data bytes with
//     address auto-increment. During byte0 the slave returns STATUS on MISO.
//   * Writes to CONTROL / ASSERT_EVIDENCE / RULE_CTRL are rejected (and flag
//     ERR_BUSY_WRITE) while the core is busy. Always poll STATUS.BUSY=0 first.
// ============================================================================
`default_nettype none

module terc16_spi_regs (
    input  wire        clk,
    input  wire        rst,            // synchronous, active-high
    input  wire        spi_sck,
    input  wire        spi_cs_n,
    input  wire        spi_mosi,
    output wire        spi_miso,       // driven at this level; board top tri-states with CS
    output wire        busy_o,
    output wire        fixed_point_o,
    output wire        any_contra_o
);

    // ------------------------------------------------------------------
    // Register address map (7-bit)
    // ------------------------------------------------------------------
    localparam [6:0] ADDR_ID0         = 7'h00; // RO  'T' (0x54)
    localparam [6:0] ADDR_ID1         = 7'h01; // RO  'C' (0x43)
    localparam [6:0] ADDR_VERSION     = 7'h02; // RO  0x20 = protocol v2.0
    localparam [6:0] ADDR_STATUS      = 7'h03; // RO  status byte (see below)
    localparam [6:0] ADDR_CONTROL     = 7'h04; // WO  01=CLEAR_ALL 02=CLEAR_FACTS 03=RUN 04=SOFT_RESET
    localparam [6:0] ADDR_QUERY_IDX   = 7'h05; // RW  node index for QUERY_STATE
    localparam [6:0] ADDR_QUERY_STATE = 7'h06; // RO  {6'b0, trit of QUERY_IDX node}
    localparam [6:0] ADDR_CYCLES_LO   = 7'h07; // RO  hw_clk_cycles[7:0]
    localparam [6:0] ADDR_CYCLES_HI   = 7'h08; // RO  {4'b0, hw_clk_cycles[11:8]}
    localparam [6:0] ADDR_SWEEPS      = 7'h09; // RO  {2'b0, sweep_passes}
    localparam [6:0] ADDR_CONTRA_LO   = 7'h0A; // RO  contradiction_mask[7:0]
    localparam [6:0] ADDR_CONTRA_HI   = 7'h0B; // RO  contradiction_mask[15:8]
    localparam [6:0] ADDR_UNKNOWN_LO  = 7'h0C; // RO  unknown_mask[7:0]
    localparam [6:0] ADDR_UNKNOWN_HI  = 7'h0D; // RO  unknown_mask[15:8]
    localparam [6:0] ADDR_ERR_FLAGS   = 7'h0E; // RW1C sticky error flags
    localparam [6:0] ADDR_SCRATCH     = 7'h0F; // RW  plain storage (SPI loopback bring-up test)
    localparam [6:0] ADDR_STATES0     = 7'h10; // RO  states of nodes 0..3   (0x10..0x13, burst)
    localparam [6:0] ADDR_ASSERT      = 7'h20; // WO  {2'b00, trit[1:0], node[3:0]} -> ASSERT_EVIDENCE
    localparam [6:0] ADDR_RULE_IDX    = 7'h28; // RW  rule slot 0..31
    localparam [6:0] ADDR_RULE_W0     = 7'h29; // RW  rule_word[7:0]
    localparam [6:0] ADDR_RULE_W1     = 7'h2A; // RW  rule_word[15:8]
    localparam [6:0] ADDR_RULE_W2     = 7'h2B; // RW  {6'b0, rule_word[17:16]}
    localparam [6:0] ADDR_RULE_CTRL   = 7'h2C; // WO  write 0x01 -> LOAD_RULE commit

    // Error flag bits (ADDR_ERR_FLAGS):
    //   [0] ERR_BAD_CMD    invalid CONTROL / RULE_CTRL value
    //   [1] ERR_BAD_RULE   rule_idx > 31 or dst effect not in {01,10} for a valid rule
    //   [2] ERR_BAD_FACT   ASSERT trit not in {01,10} or reserved bits set
    //   [3] ERR_BUSY_WRITE core command attempted while BUSY (command ignored)
    //   [4] ERR_FRAMING    CS deasserted in the middle of a byte

    // ------------------------------------------------------------------
    // Core instance
    // ------------------------------------------------------------------
    reg        core_cmd_strobe;
    reg  [2:0] pend_cmd;
    reg  [3:0] pend_node;
    reg  [1:0] pend_val;
    reg  [5:0] pend_ridx;
    reg  [17:0] pend_rword;
    reg  [3:0] soft_rst_cnt;

    reg  [3:0] query_idx_r;
    reg  [5:0] rule_idx_r;
    reg  [17:0] rule_word_r;
    reg  [4:0] err_flags_r;
    reg  [7:0] scratch_r;

    wire        core_rst = rst | (soft_rst_cnt != 4'd0);
    wire [31:0] flat_states;
    wire [1:0]  query_state;
    wire [15:0] contradiction_mask;
    wire [15:0] unknown_mask;
    wire        any_contradiction;
    wire        core_busy;
    wire        fixed_point;
    wire [11:0] hw_clk_cycles;
    wire [5:0]  sweep_passes;

    wire busy_i = core_busy | (soft_rst_cnt != 4'd0);

    terc16_bram_core #(.NUM_RULES(32)) u_core (
        .clk               (clk),
        .rst               (core_rst),
        .cmd               (core_cmd_strobe ? pend_cmd : 3'd0),
        .node_idx          ((core_cmd_strobe && pend_cmd == 3'd2) ? pend_node : query_idx_r),
        .obs_val           (pend_val),
        .rule_idx          (pend_ridx),
        .rule_word         (pend_rword),
        .flat_states       (flat_states),
        .query_state       (query_state),
        .contradiction_mask(contradiction_mask),
        .unknown_mask      (unknown_mask),
        .any_contradiction (any_contradiction),
        .busy              (core_busy),
        .fixed_point       (fixed_point),
        .hw_clk_cycles     (hw_clk_cycles),
        .sweep_passes      (sweep_passes)
    );

    assign busy_o        = busy_i;
    assign fixed_point_o = fixed_point;
    assign any_contra_o  = any_contradiction;

    // STATUS bit layout: [0]=BUSY [1]=FIXED_POINT [2]=ANY_CONTRADICTION
    //                    [3]=0    [4]=HAS_ERROR   [7:5]=0
    wire [7:0] status_byte = {3'b000, (|err_flags_r), 1'b0,
                              any_contradiction, fixed_point, busy_i};

    // ------------------------------------------------------------------
    // Register read mux
    // ------------------------------------------------------------------
    function [7:0] reg_read;
        input [6:0] a;
        begin
            case (a)
                ADDR_ID0:         reg_read = 8'h54; // 'T'
                ADDR_ID1:         reg_read = 8'h43; // 'C'
                ADDR_VERSION:     reg_read = 8'h20;
                ADDR_STATUS:      reg_read = status_byte;
                ADDR_QUERY_IDX:   reg_read = {4'b0, query_idx_r};
                ADDR_QUERY_STATE: reg_read = {6'b0, query_state};
                ADDR_CYCLES_LO:   reg_read = hw_clk_cycles[7:0];
                ADDR_CYCLES_HI:   reg_read = {4'b0, hw_clk_cycles[11:8]};
                ADDR_SWEEPS:      reg_read = {2'b0, sweep_passes};
                ADDR_CONTRA_LO:   reg_read = contradiction_mask[7:0];
                ADDR_CONTRA_HI:   reg_read = contradiction_mask[15:8];
                ADDR_UNKNOWN_LO:  reg_read = unknown_mask[7:0];
                ADDR_UNKNOWN_HI:  reg_read = unknown_mask[15:8];
                ADDR_ERR_FLAGS:   reg_read = {3'b0, err_flags_r};
                ADDR_SCRATCH:     reg_read = scratch_r;
                7'h10, 7'h11, 7'h12, 7'h13:
                                  reg_read = flat_states[(a[1:0]) * 8 +: 8];
                ADDR_RULE_IDX:    reg_read = {2'b0, rule_idx_r};
                ADDR_RULE_W0:     reg_read = rule_word_r[7:0];
                ADDR_RULE_W1:     reg_read = rule_word_r[15:8];
                ADDR_RULE_W2:     reg_read = {6'b0, rule_word_r[17:16]};
                default:          reg_read = 8'h00;
            endcase
        end
    endfunction

    // ------------------------------------------------------------------
    // SPI input synchronisers (clk domain)
    // ------------------------------------------------------------------
    reg [2:0] sck_sync;
    reg [2:0] cs_sync;
    reg [1:0] mosi_sync;

    always @(posedge clk) begin
        if (rst) begin
            sck_sync  <= 3'b000;
            cs_sync   <= 3'b111;
            mosi_sync <= 2'b00;
        end else begin
            sck_sync  <= {sck_sync[1:0], spi_sck};
            cs_sync   <= {cs_sync[1:0], spi_cs_n};
            mosi_sync <= {mosi_sync[0], spi_mosi};
        end
    end

    wire cs_start =  cs_sync[2] & ~cs_sync[1];   // CS just asserted (fell)
    wire cs_end   = ~cs_sync[2] &  cs_sync[1];   // CS just deasserted (rose)
    wire cs_act   = ~cs_sync[1];
    wire sck_rise = ~sck_sync[2] &  sck_sync[1];

    // ------------------------------------------------------------------
    // SPI slave + register file (single clk-domain always block)
    // ------------------------------------------------------------------
    reg        hdr_phase;      // 1 = next byte is the header byte
    reg        rw_r;
    reg  [6:0] addr_ptr;
    reg  [2:0] bit_cnt;
    reg  [7:0] rx_shift;
    reg  [7:0] tx_shift;
    reg        miso_r;

    assign spi_miso = miso_r;

    // Byte being completed on this SCK rising edge and the MISO byte to load
    // next are pure combinational functions of current state (no temporaries
    // assigned with blocking statements inside the clocked block).
    wire [7:0] rx_byte = {rx_shift[6:0], mosi_sync[1]};
    reg  [7:0] next_tx;
    always @* begin
        if (hdr_phase) begin
            next_tx = rx_byte[7] ? reg_read(rx_byte[6:0]) : status_byte;
        end else if (rw_r) begin
            next_tx = reg_read(addr_ptr + 7'd1);
        end else begin
            next_tx = status_byte;
        end
    end

    always @(posedge clk) begin
        if (rst) begin
            hdr_phase       <= 1'b1;
            rw_r            <= 1'b0;
            addr_ptr        <= 7'd0;
            bit_cnt         <= 3'd0;
            rx_shift        <= 8'd0;
            tx_shift        <= 8'd0;
            miso_r          <= 1'b0;
            core_cmd_strobe <= 1'b0;
            pend_cmd        <= 3'd0;
            pend_node       <= 4'd0;
            pend_val        <= 2'd0;
            pend_ridx       <= 6'd0;
            pend_rword      <= 18'd0;
            soft_rst_cnt    <= 4'd0;
            query_idx_r     <= 4'd0;
            rule_idx_r      <= 6'd0;
            rule_word_r     <= 18'd0;
            err_flags_r     <= 5'd0;
            scratch_r       <= 8'd0;
        end else begin
            // One-cycle core command strobe auto-clear (byte handling below
            // may set it again in the same cycle; later assignment wins).
            if (core_cmd_strobe) core_cmd_strobe <= 1'b0;
            if (soft_rst_cnt != 4'd0) soft_rst_cnt <= soft_rst_cnt - 4'd1;

            if (cs_start) begin
                hdr_phase <= 1'b1;
                bit_cnt   <= 3'd0;
                rx_shift  <= 8'd0;
                // First MISO byte of every transaction is STATUS.
                miso_r    <= status_byte[7];
                tx_shift  <= {status_byte[6:0], 1'b0};
            end else if (cs_end) begin
                if (bit_cnt != 3'd0) err_flags_r[4] <= 1'b1; // ERR_FRAMING
                hdr_phase <= 1'b1;
                bit_cnt   <= 3'd0;
                miso_r    <= 1'b0;
            end else if (cs_act && sck_rise) begin
                if (bit_cnt == 3'd7) begin
                    // ---- byte complete (rx_byte / next_tx are combinational) ----
                    bit_cnt <= 3'd0;
                    rx_shift <= 8'd0;

                    if (hdr_phase) begin
                        hdr_phase <= 1'b0;
                        rw_r      <= rx_byte[7];
                        addr_ptr  <= rx_byte[6:0];
                    end else begin
                        addr_ptr <= addr_ptr + 7'd1;
                        if (!rw_r) begin
                            // ---- register write side effects ----
                            case (addr_ptr)
                                ADDR_CONTROL: begin
                                    case (rx_byte)
                                        8'h01: begin // CLEAR_ALL
                                            if (busy_i) err_flags_r[3] <= 1'b1;
                                            else begin
                                                pend_cmd <= 3'd1; core_cmd_strobe <= 1'b1;
                                            end
                                        end
                                        8'h02: begin // CLEAR_FACTS (keep rules)
                                            if (busy_i) err_flags_r[3] <= 1'b1;
                                            else begin
                                                pend_cmd <= 3'd5; core_cmd_strobe <= 1'b1;
                                            end
                                        end
                                        8'h03: begin // RUN_TO_FIXPOINT
                                            if (busy_i) err_flags_r[3] <= 1'b1;
                                            else begin
                                                pend_cmd <= 3'd4; core_cmd_strobe <= 1'b1;
                                            end
                                        end
                                        8'h04: begin // SOFT_RESET (always allowed)
                                            soft_rst_cnt <= 4'd6;
                                        end
                                        default: err_flags_r[0] <= 1'b1; // ERR_BAD_CMD
                                    endcase
                                end
                                ADDR_QUERY_IDX: query_idx_r <= rx_byte[3:0];
                                ADDR_ERR_FLAGS: err_flags_r <= err_flags_r & ~rx_byte[4:0];
                                ADDR_SCRATCH:   scratch_r <= rx_byte;
                                ADDR_ASSERT: begin
                                    if (busy_i) begin
                                        err_flags_r[3] <= 1'b1; // ERR_BUSY_WRITE
                                    end else if ((rx_byte[7:6] != 2'b00) ||
                                                 (rx_byte[5:4] != 2'b01 && rx_byte[5:4] != 2'b10)) begin
                                        err_flags_r[2] <= 1'b1; // ERR_BAD_FACT
                                    end else begin
                                        pend_cmd        <= 3'd2;
                                        pend_node       <= rx_byte[3:0];
                                        pend_val        <= rx_byte[5:4];
                                        core_cmd_strobe <= 1'b1;
                                    end
                                end
                                ADDR_RULE_IDX: rule_idx_r <= rx_byte[5:0];
                                ADDR_RULE_W0:  rule_word_r[7:0]   <= rx_byte;
                                ADDR_RULE_W1:  rule_word_r[15:8]  <= rx_byte;
                                ADDR_RULE_W2:  rule_word_r[17:16] <= rx_byte[1:0];
                                ADDR_RULE_CTRL: begin
                                    if (rx_byte == 8'h01) begin
                                        if (busy_i) begin
                                            err_flags_r[3] <= 1'b1; // ERR_BUSY_WRITE
                                        end else if ((rule_idx_r > 6'd31) ||
                                                     (rule_word_r[17] &&
                                                      rule_word_r[1:0] != 2'b01 &&
                                                      rule_word_r[1:0] != 2'b10)) begin
                                            err_flags_r[1] <= 1'b1; // ERR_BAD_RULE
                                        end else begin
                                            pend_cmd        <= 3'd3;
                                            pend_ridx       <= rule_idx_r;
                                            pend_rword      <= rule_word_r;
                                            core_cmd_strobe <= 1'b1;
                                        end
                                    end else if (rx_byte != 8'h00) begin
                                        err_flags_r[0] <= 1'b1; // ERR_BAD_CMD
                                    end
                                end
                                default: ; // writes to RO/unmapped regs are ignored
                            endcase
                        end
                    end
                    // Load first bit of the next TX byte.
                    miso_r   <= next_tx[7];
                    tx_shift <= {next_tx[6:0], 1'b0};
                end else begin
                    rx_shift <= {rx_shift[6:0], mosi_sync[1]};
                    bit_cnt  <= bit_cnt + 3'd1;
                    miso_r   <= tx_shift[7];
                    tx_shift <= {tx_shift[6:0], 1'b0};
                end
            end
        end
    end

endmodule
