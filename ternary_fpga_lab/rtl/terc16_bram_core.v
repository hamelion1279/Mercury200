// ============================================================================
// TERC-16-BRAM: Sequential BRAM-based Ternary Epistemic Reasoning Core
// ============================================================================
// Hardware Architecture Optimization:
//   Instead of unrolling 16x16 all-to-all mux crossbars (10,564 LUTs = 200% of
//   Lattice iCE40UP5K), rules are stored in FPGA Embedded Block RAM (SB_RAM40_4K)
//   and evaluated at 1 rule per clock cycle (up to 64 rules, 16 propositions).
//
//   Dual-Rail Belnap/Kleene Ternary Encoding:
//     2'b00 = 0  (Unknown / Open)
//     2'b01 = +1 (Confirmed True)
//     2'b10 = -1 (Confirmed False)
//     2'b11 = ⊥  (Contradiction / Paradox: both +1 and -1 present!)
// ============================================================================
`default_nettype none

module terc16_bram_core #(
    parameter NUM_RULES = 32
)(
    input  wire        clk,
    input  wire        rst,

    // Host Command Interface:
    //   3'd0 : NOP
    //   3'd1 : CLEAR_ALL
    //   3'd2 : ASSERT_EVIDENCE (node_idx, obs_val)
    //   3'd3 : LOAD_RULE       (rule_idx, rule_word)
    //   3'd4 : RUN_TO_FIXPOINT (hardware autonomous reasoning sweep until settled!)
    //   3'd5 : CLEAR_FACTS_KEEP_RULES
    input  wire [2:0]  cmd,
    input  wire [3:0]  node_idx,
    input  wire [1:0]  obs_val,
    input  wire [5:0]  rule_idx,
    input  wire [17:0] rule_word,

    // Outputs & Hardware Telemetry
    output wire [31:0] flat_states,
    output wire [1:0]  query_state,
    output wire [15:0] contradiction_mask,
    output wire [15:0] unknown_mask,
    output wire        any_contradiction,
    output reg         busy,
    output reg         fixed_point,
    output reg  [11:0] hw_clk_cycles,     // Total hardware clock ticks spent reasoning
    output reg  [5:0]  sweep_passes       // Number of rule-table passes to reach fixpoint
);

    // 16 propositions x 2 bits = 32 flip-flops
    reg [31:0] state_vec;

    // Rule Table in BRAM (up to 64 x 18-bit rules)
    reg [17:0] rule_ram [0:NUM_RULES-1];
    reg [17:0] cur_rule;

    // FSM states for autonomous hardware reasoning
    localparam S_IDLE  = 2'd0;
    localparam S_FETCH = 2'd1;
    localparam S_EVAL  = 2'd2;
    localparam S_CLEAR = 2'd3;

    reg [1:0] fsm;
    reg [5:0] r_ptr;
    reg       wave_changed;

    // Helper: extract 2-bit ternary state for any 4-bit node index
    function [1:0] get_trit(input [31:0] sv, input [3:0] idx);
        begin
            get_trit = sv[idx*2 +: 2];
        end
    endfunction

    // Unpack fetched rule
    wire       r_valid  = cur_rule[17];
    wire [3:0] r_src1   = cur_rule[16:13];
    wire       r_s1_pol = cur_rule[12];
    wire       r_use2   = cur_rule[11];
    wire [3:0] r_src2   = cur_rule[10:7];
    wire       r_s2_pol = cur_rule[6];
    wire [3:0] r_dst    = cur_rule[5:2];
    wire [1:0] r_eff    = cur_rule[1:0];

    wire [1:0] st_s1  = get_trit(state_vec, r_src1);
    wire [1:0] st_s2  = get_trit(state_vec, r_src2);
    wire [1:0] st_dst = get_trit(state_vec, r_dst);

    wire s1_match = r_s1_pol ? st_s1[1] : st_s1[0];
    wire s2_match = r_use2   ? (r_s2_pol ? st_s2[1] : st_s2[0]) : 1'b1;

    // Contrapositive check: does dst carry opposite evidence to r_eff?
    wire dst_contra = (r_eff == 2'b01) ? st_dst[1] :
                      (r_eff == 2'b10) ? st_dst[0] : 1'b0;
    wire [1:0] contra_s1_eff = r_s1_pol ? 2'b01 : 2'b10;
    wire [1:0] contra_s2_eff = r_s2_pol ? 2'b01 : 2'b10;

    // Compute updated 32-bit state vector after evaluating 1 rule
    reg [31:0] updated_vec;
    always @(*) begin
        updated_vec = state_vec;
        if (r_valid) begin
            // Forward Modus Ponens
            if (s1_match && s2_match) begin
                updated_vec[r_dst*2 +: 2] = updated_vec[r_dst*2 +: 2] | r_eff;
            end
            // Backward Contrapositive (Modus Tollens)
            if (dst_contra) begin
                if (!r_use2) begin
                    updated_vec[r_src1*2 +: 2] = updated_vec[r_src1*2 +: 2] | contra_s1_eff;
                end else begin
                    if (s1_match)
                        updated_vec[r_src2*2 +: 2] = updated_vec[r_src2*2 +: 2] | contra_s2_eff;
                    if (s2_match)
                        updated_vec[r_src1*2 +: 2] = updated_vec[r_src1*2 +: 2] | contra_s1_eff;
                end
            end
        end
    end

    // Telemetry wires
    assign flat_states = state_vec;
    assign query_state = get_trit(state_vec, node_idx);

    genvar g;
    generate
        for (g = 0; g < 16; g = g + 1) begin : gen_masks
            assign contradiction_mask[g] = state_vec[g*2] & state_vec[g*2 + 1];
            assign unknown_mask[g]       = ~(state_vec[g*2] | state_vec[g*2 + 1]);
        end
    endgenerate
    assign any_contradiction = |contradiction_mask;

    always @(posedge clk) begin
        if (rst) begin
            state_vec     <= 32'd0;
            fsm           <= S_CLEAR;
            r_ptr         <= 6'd0;
            busy          <= 1'b1;
            fixed_point   <= 1'b0;
            wave_changed  <= 1'b0;
            hw_clk_cycles <= 12'd0;
            sweep_passes  <= 6'd0;
            cur_rule      <= 18'd0;
        end else begin
            case (fsm)
                S_CLEAR: begin
                    rule_ram[r_ptr] <= 18'd0;
                    if (r_ptr == NUM_RULES - 1) begin
                        fsm         <= S_IDLE;
                        busy        <= 1'b0;
                        fixed_point <= 1'b1;
                        r_ptr       <= 6'd0;
                    end else begin
                        r_ptr <= r_ptr + 6'd1;
                    end
                end

                S_IDLE: begin
                    case (cmd)
                        3'd1: begin // CLEAR_ALL
                            state_vec     <= 32'd0;
                            hw_clk_cycles <= 12'd0;
                            sweep_passes  <= 6'd0;
                            r_ptr         <= 6'd0;
                            busy          <= 1'b1;
                            fixed_point   <= 1'b0;
                            fsm           <= S_CLEAR;
                        end
                        3'd2: begin // ASSERT_EVIDENCE
                            state_vec[node_idx*2 +: 2] <= state_vec[node_idx*2 +: 2] | obs_val;
                            fixed_point <= 1'b0;
                        end
                        3'd3: begin // LOAD_RULE into BRAM
                            rule_ram[rule_idx] <= rule_word;
                            fixed_point <= 1'b0;
                        end
                        3'd4: begin // RUN_TO_FIXPOINT
                            r_ptr        <= 6'd0;
                            wave_changed <= 1'b0;
                            busy         <= 1'b1;
                            fixed_point  <= 1'b0;
                            fsm          <= S_FETCH;
                        end
                        3'd5: begin // CLEAR_FACTS_KEEP_RULES
                            state_vec     <= 32'd0;
                            hw_clk_cycles <= 12'd0;
                            sweep_passes  <= 6'd0;
                            fixed_point   <= 1'b1;
                        end
                        default: ;
                    endcase
                end

                S_FETCH: begin
                    cur_rule      <= rule_ram[r_ptr];
                    hw_clk_cycles <= hw_clk_cycles + 12'd1;
                    fsm           <= S_EVAL;
                end

                S_EVAL: begin
                    hw_clk_cycles <= hw_clk_cycles + 12'd1;
                    state_vec     <= updated_vec;
                    if (updated_vec != state_vec) begin
                        wave_changed <= 1'b1;
                    end

                    if (r_ptr == NUM_RULES - 1) begin
                        sweep_passes <= sweep_passes + 6'd1;
                        // If anything changed during this pass, sweep again until fixpoint!
                        if (wave_changed || (updated_vec != state_vec)) begin
                            r_ptr        <= 6'd0;
                            wave_changed <= 1'b0;
                            fsm          <= S_FETCH;
                        end else begin
                            busy        <= 1'b0;
                            fixed_point <= 1'b1;
                            fsm         <= S_IDLE;
                        end
                    end else begin
                        r_ptr <= r_ptr + 6'd1;
                        fsm   <= S_FETCH;
                    end
                end
            endcase
        end
    end

endmodule
