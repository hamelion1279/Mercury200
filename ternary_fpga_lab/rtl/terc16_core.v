// ============================================================================
// Ternary Epistemic Reasoning Core (TERC-16) — Synthesizable RTL for FPGA
// ============================================================================
// Encoding (Belnap Bilattice / Kleene K3 + Priest LP Contradiction State):
//   Bit [0] = pos_ev : Presence of positive confirmation (+1)
//   Bit [1] = neg_ev : Presence of negative refutation  (-1)
//
//   2'b00 = U (0)   : Unknown / No information
//   2'b01 = T (+1)  : Confirmed True
//   2'b10 = F (-1)  : Confirmed False / Refuted
//   2'b11 = C (⊥)   : Contradiction / Paradox (both +1 and -1 evidence!)
//
//Notice the hardware elegance of this 2-wire dual-rail encoding:
//  - Epistemic Merge (⊕, Belnap information join):  A | B  (1 LUT per wire!)
//  - Kleene Negation (¬):  swap(pos, neg)           (0 LUTs! Pure routing!)
//  - Contradiction check:  pos & neg                (1 AND gate!)
// ============================================================================

`default_nettype none

// Combinational Ternary/Bilattice Epistemic ALU for a single proposition
module ternary_alu (
    input  wire [1:0] a,
    input  wire [1:0] b,
    output wire [1:0] neg_a,      // Logical negation ¬a
    output wire [1:0] k_and,      // Kleene/Belnap strong conjunction (a ∧ b)
    output wire [1:0] k_or,       // Kleene/Belnap strong disjunction (a ∨ b)
    output wire [1:0] k_imp,      // Implication (¬a ∨ b)
    output wire [1:0] info_merge, // Epistemic knowledge merge (a ⊕ b)
    output wire       is_contra   // Contradiction detector on merged state
);
    // Dual-rail decomposition: [0] = +1 rail, [1] = -1 rail
    wire a_pos = a[0];
    wire a_neg = a[1];
    wire b_pos = b[0];
    wire b_neg = b[1];

    // Negation simply swaps the +1 and -1 rails (zero logic gates!)
    assign neg_a = {a_pos, a_neg};

    // Strong Conjunction (Belnap/Kleene ∧):
    // True (+1) iff both have +1; False (-1) iff either has -1
    assign k_and[0] = a_pos & b_pos;
    assign k_and[1] = a_neg | b_neg;

    // Strong Disjunction (Belnap/Kleene ∨):
    // True (+1) iff either has +1; False (-1) iff both have -1
    assign k_or[0]  = a_pos | b_pos;
    assign k_or[1]  = a_neg & b_neg;

    // Implication (¬a ∨ b): neg_a = {a_pos, a_neg} -> pos rail is a_neg, neg rail is a_pos
    assign k_imp[0] = a_neg | b_pos;
    assign k_imp[1] = a_pos & b_neg;

    // Monotonic Epistemic Information Merge (⊕): accumulates both +1 and -1 evidence
    assign info_merge = a | b;
    assign is_contra  = info_merge[0] & info_merge[1];
endmodule


// ============================================================================
// TERC-16: 16-Node Hardware Epistemic Inference & Contradiction Engine
// ============================================================================
// Stores 16 propositions (32 bits state) and up to 16 Horn/Literal rules:
// Each rule i has:
//   - valid      : 1 bit
//   - src1       : 4 bits (index 0..15)
//   - src1_pol   : 1 bit  (0 = require +1 on src1, 1 = require -1 on src1)
//   - use_src2   : 1 bit  (0 = unary rule, 1 = binary conjunction rule)
//   - src2       : 4 bits (index 0..15)
//   - src2_pol   : 1 bit  (0 = require +1 on src2, 1 = require -1 on src2)
//   - dst        : 4 bits (target node 0..15)
//   - dst_effect : 2 bits (2'b01 = assert +1, 2'b10 = assert -1)
//
// Supports single-cycle parallel rule firing + contrapositive propagation!
// ============================================================================
module terc16_core (
    input  wire        clk,
    input  wire        rst,

    // Command interface (from CPU / LLM Host Controller / UART bridge)
    // cmd:
    //   3'd0 : NOP
    //   3'd1 : CLEAR_ALL (reset knowledge & rules)
    //   3'd2 : ASSERT_EVIDENCE (merge obs_val into node[node_idx])
    //   3'd3 : LOAD_RULE (write rule[rule_idx])
    //   3'd4 : STEP_INFERENCE (execute 1 parallel hardware propagation wave)
    //   3'd5 : CLEAR_FACTS_KEEP_RULES (reset only node states for new query)
    input  wire [2:0]  cmd,
    input  wire [3:0]  node_idx,
    input  wire [1:0]  obs_val,

    input  wire [3:0]  rule_idx,
    input  wire [17:0] rule_word,
    // rule_word layout:
    //   [17]    valid
    //   [16:13] src1
    //   [12]    src1_pol (0: +1, 1: -1)
    //   [11]    use_src2
    //   [10:7]  src2
    //   [6]     src2_pol (0: +1, 1: -1)
    //   [5:2]   dst
    //   [1:0]   dst_effect (01: +1, 10: -1)

    // Outputs & Telemetry
    output wire [31:0] flat_states,       // All 16 nodes * 2 bits
    output wire [1:0]  query_state,       // Current state of node[node_idx]
    output wire [15:0] contradiction_mask,// Bitmask of nodes in state 2'b11 (⊥)
    output wire [15:0] unknown_mask,      // Bitmask of nodes in state 2'b00 (0)
    output wire        any_contradiction, // Global paradox alarm!
    output wire        fixed_point,       // 1 when inference wave causes 0 state changes
    output reg  [7:0]  infer_cycles       // Hardware cycle counter for inference steps
);

    reg [1:0]  state_mem [0:15];
    reg [17:0] rule_mem  [0:15];

    integer i, r;

    // Combinational parallel inference network across all 16 rules -> 16 nodes
    reg [1:0] next_wave [0:15];

    // Unpack rule fields helper wires in combinational block
    reg        r_valid;
    reg [3:0]  r_src1;
    reg        r_s1_pol;
    reg        r_use2;
    reg [3:0]  r_src2;
    reg        r_s2_pol;
    reg [3:0]  r_dst;
    reg [1:0]  r_eff;

    reg        s1_match;
    reg        s2_match;
    reg        dst_contra_eff;
    reg [1:0]  contra_s1_eff;
    reg [1:0]  contra_s2_eff;

    always @(*) begin
        for (i = 0; i < 16; i = i + 1) begin
            next_wave[i] = state_mem[i];
        end

        for (r = 0; r < 16; r = r + 1) begin
            r_valid  = rule_mem[r][17];
            r_src1   = rule_mem[r][16:13];
            r_s1_pol = rule_mem[r][12];
            r_use2   = rule_mem[r][11];
            r_src2   = rule_mem[r][10:7];
            r_s2_pol = rule_mem[r][6];
            r_dst    = rule_mem[r][5:2];
            r_eff    = rule_mem[r][1:0];

            if (r_valid) begin
                // Check if src1 has the required rail active (+1 if pol==0, -1 if pol==1)
                s1_match = r_s1_pol ? state_mem[r_src1][1] : state_mem[r_src1][0];
                s2_match = r_use2 ? (r_s2_pol ? state_mem[r_src2][1] : state_mem[r_src2][0]) : 1'b1;

                // 1) Forward Modus Ponens: (src1 [& src2]) => dst_eff
                if (s1_match && s2_match) begin
                    next_wave[r_dst] = next_wave[r_dst] | r_eff;
                end

                // 2) Contrapositive / Modus Tollens!
                // If dst has the OPPOSITE rail confirmed, then premise cannot hold!
                // Opposite of r_eff (01 <-> 10):
                dst_contra_eff = (r_eff == 2'b01) ? state_mem[r_dst][1] :
                                 (r_eff == 2'b10) ? state_mem[r_dst][0] : 1'b0;

                contra_s1_eff = r_s1_pol ? 2'b01 : 2'b10;
                contra_s2_eff = r_s2_pol ? 2'b01 : 2'b10;

                if (dst_contra_eff) begin
                    if (!r_use2) begin
                        // Unary rule: dst opposite => src1 opposite
                        next_wave[r_src1] = next_wave[r_src1] | contra_s1_eff;
                    end else begin
                        // Binary rule (A & B => C): if ~C and A holds, then ~B!
                        if (s1_match) begin
                            next_wave[r_src2] = next_wave[r_src2] | contra_s2_eff;
                        end
                        if (s2_match) begin
                            next_wave[r_src1] = next_wave[r_src1] | contra_s1_eff;
                        end
                    end
                end
            end
        end
    end

    // Detect fixed point (whether next_wave == state_mem for all 16 nodes)
    wire [15:0] node_changed;
    genvar g;
    generate
        for (g = 0; g < 16; g = g + 1) begin : gen_status
            assign flat_states[g*2 +: 2] = state_mem[g];
            assign contradiction_mask[g] = state_mem[g][0] & state_mem[g][1];
            assign unknown_mask[g]       = ~(state_mem[g][0] | state_mem[g][1]);
            assign node_changed[g]       = (next_wave[g] != state_mem[g]);
        end
    endgenerate

    assign query_state       = state_mem[node_idx];
    assign any_contradiction = |contradiction_mask;
    assign fixed_point       = ~(|node_changed);

    // Sequential state transition
    integer k;
    always @(posedge clk) begin
        if (rst || cmd == 3'd1) begin
            infer_cycles <= 8'd0;
            for (k = 0; k < 16; k = k + 1) begin
                state_mem[k] <= 2'b00;
                rule_mem[k]  <= 18'd0;
            end
        end else begin
            case (cmd)
                3'd2: begin // ASSERT_EVIDENCE (monotonic epistemic join)
                    state_mem[node_idx] <= state_mem[node_idx] | obs_val;
                end
                3'd3: begin // LOAD_RULE
                    rule_mem[rule_idx] <= rule_word;
                end
                3'd4: begin // STEP_INFERENCE
                    for (k = 0; k < 16; k = k + 1) begin
                        state_mem[k] <= next_wave[k];
                    end
                    if (!fixed_point) begin
                        infer_cycles <= infer_cycles + 8'd1;
                    end
                end
                3'd5: begin // CLEAR_FACTS_KEEP_RULES
                    infer_cycles <= 8'd0;
                    for (k = 0; k < 16; k = k + 1) begin
                        state_mem[k] <= 2'b00;
                    end
                end
                default: ; // NOP
            endcase
        end
    end

endmodule
