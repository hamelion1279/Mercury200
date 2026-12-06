// ============================================================================
// Self-checking Verilog testbench for TERC-16 SPI Protocol v2.0
// ============================================================================
// DUT: `terc16_spi_regs` (the board top `terc16_ice40_top` only adds reset
// synchronisation, LED polarity and MISO tri-state; it is covered by the
// iCE40 synthesis/PnR flow). Test vectors mirror sim/test_spi_link.py, which
// executes the same vectors against the CXXRTL RTL model in CI.
//
// Run with Icarus Verilog:
//   iverilog -g2005 -o build_hw/tb_spi.vvp \
//     ternary_fpga_lab/rtl/terc16_bram_core.v ternary_fpga_lab/rtl/terc16_spi.v \
//     ternary_fpga_lab/sim/tb_terc16_spi_top.v && vvp build_hw/tb_spi.vvp
// Or Verilator (with --timing on v5+) / any event simulator.
//
// Timing: sys clk = 100 MHz in simulation (ratio only matters):
// SCK half-period = 8 clk -> f_SCK = f_CLK/16 <= documented f_CLK/12 limit.
// ============================================================================
`timescale 1ns/1ps
`default_nettype none

module tb_terc16_spi_top;
    reg clk = 0;
    reg rst = 1;
    reg spi_sck = 0;
    reg spi_cs_n = 1;
    reg spi_mosi = 0;
    wire spi_miso;
    wire busy_o, fixed_point_o, any_contra_o;

    integer errors = 0;
    integer i;

    terc16_spi_regs dut (
        .clk(clk), .rst(rst),
        .spi_sck(spi_sck), .spi_cs_n(spi_cs_n), .spi_mosi(spi_mosi),
        .spi_miso(spi_miso),
        .busy_o(busy_o), .fixed_point_o(fixed_point_o), .any_contra_o(any_contra_o)
    );

    always #5 clk = ~clk;

    // ---------------- SPI master (mode 0, MSB first) ----------------
    task spi_begin;
        begin
            spi_cs_n = 0;
            repeat (16) @(negedge clk);
        end
    endtask

    task spi_end;
        begin
            spi_sck = 0;
            repeat (8) @(negedge clk);
            spi_cs_n = 1;
            repeat (16) @(negedge clk);
        end
    endtask

    task spi_byte;
        input  [7:0] tx;
        output [7:0] rx;
        integer b;
        begin
            for (b = 7; b >= 0; b = b - 1) begin
                spi_mosi = tx[b];
                spi_sck = 0;
                repeat (8) @(negedge clk);
                rx[b] = spi_miso;       // sample just before rising edge
                spi_sck = 1;
                repeat (8) @(negedge clk);
            end
            spi_sck = 0;
        end
    endtask

    task spi_read_reg;
        input  [6:0] addr;
        output [7:0] data;
        reg [7:0] dummy;
        begin
            spi_begin;
            spi_byte({1'b1, addr}, dummy);
            spi_byte(8'h00, data);
            spi_end;
        end
    endtask

    task spi_write_reg;
        input [6:0] addr;
        input [7:0] data;
        reg [7:0] dummy;
        begin
            spi_begin;
            spi_byte({1'b0, addr}, dummy);
            spi_byte(data, dummy);
            spi_end;
        end
    endtask

    task spi_partial; // 3 bits then CS up -> ERR_FRAMING
        integer b;
        begin
            spi_begin;
            for (b = 7; b >= 5; b = b - 1) begin
                spi_mosi = 1'b1;
                spi_sck = 0;
                repeat (8) @(negedge clk);
                spi_sck = 1;
                repeat (8) @(negedge clk);
            end
            spi_sck = 0;
            spi_end;
        end
    endtask

    // ---------------- helpers ----------------
    task check;
        input cond;
        input [8*64-1:0] label;
        begin
            if (cond) $display("  [PASS] %0s", label);
            else begin
                $display("  [FAIL] %0s", label);
                errors = errors + 1;
            end
        end
    endtask

    task wait_not_busy;
        reg [7:0] st;
        integer n;
        begin
            st = 8'h01; n = 0;
            while (st[0] && n < 10000) begin
                spi_read_reg(7'h03, st);
                n = n + 1;
            end
            if (st[0]) begin
                $display("  [FAIL] timeout waiting for BUSY=0");
                errors = errors + 1;
            end
        end
    endtask

    task load_rule; // (idx, 18-bit word) via RULE_IDX + W0/W1/W2/CTRL burst as separate writes
        input [5:0] idx;
        input [17:0] word;
        reg [7:0] dummy;
        begin
            wait_not_busy;
            spi_write_reg(7'h28, {2'b00, idx});
            spi_write_reg(7'h29, word[7:0]);
            spi_write_reg(7'h2A, word[15:8]);
            spi_write_reg(7'h2B, {6'b0, word[17:16]});
            spi_write_reg(7'h2C, 8'h01);
        end
    endtask

    task assert_fact;
        input [3:0] node;
        input [1:0] trit;
        begin
            wait_not_busy;
            spi_write_reg(7'h20, {2'b00, trit, node});
        end
    endtask

    task run_and_wait;
        begin
            wait_not_busy;
            spi_write_reg(7'h04, 8'h03); // CONTROL.RUN
            wait_not_busy;
        end
    endtask

    reg [7:0] r0, r1, r2, r3, errf;
    reg [31:0] flat;
    reg [7:0] dummy;

    // Rule words (see docs/SPI_PROTOCOL.md for the 18-bit layout):
    //   R0: node0(+1) & node1(+1) => node2(+1)
    //   R1: node2(+1) => node3(+1)
    //   R2: node4(+1) => node5(+1)
    //   R3: node6(+1) => node2(-1)
    localparam [17:0] RULE0 = 18'b1_0000_0_1_0001_0_0010_01;
    localparam [17:0] RULE1 = 18'b1_0010_0_0_0000_0_0011_01;
    localparam [17:0] RULE2 = 18'b1_0100_0_0_0000_0_0101_01;
    localparam [17:0] RULE3 = 18'b1_0110_0_0_0000_0_0010_10;

    initial begin
        $dumpfile("build_hw/tb_spi_trace.vcd");
        $dumpvars(0, tb_terc16_spi_top);

        repeat (8) @(negedge clk);
        rst = 0;
        repeat (64) @(negedge clk); // power-on rule-RAM clear

        $display("== ID / SCRATCH ==");
        spi_read_reg(7'h00, r0); spi_read_reg(7'h01, r1); spi_read_reg(7'h02, r2);
        check(r0 == 8'h54 && r1 == 8'h43 && r2 == 8'h20, "ID='TC', VERSION=0x20");
        spi_write_reg(7'h0F, 8'hA5);
        spi_read_reg(7'h0F, r0);
        check(r0 == 8'hA5, "SCRATCH loopback 0xA5");

        $display("== Error paths ==");
        spi_partial;
        spi_read_reg(7'h0E, errf);
        check(errf[4] == 1'b1, "ERR_FRAMING set by partial byte");
        spi_write_reg(7'h0E, 8'h1F); // W1C clear
        assert_fact(4'd5, 2'b11);
        spi_read_reg(7'h0E, errf);
        check(errf[2] == 1'b1, "ERR_BAD_FACT set by trit=0b11");
        spi_write_reg(7'h0E, 8'h1F);

        $display("== Deduction with missing premise ==");
        wait_not_busy;
        spi_write_reg(7'h04, 8'h01); // CLEAR_ALL
        wait_not_busy;
        load_rule(6'd0, RULE0);
        load_rule(6'd1, RULE1);
        load_rule(6'd2, RULE2);
        assert_fact(4'd0, 2'b01);
        assert_fact(4'd4, 2'b01);
        run_and_wait;
        spi_begin;
        spi_byte(8'h90, dummy); // read @0x10
        spi_byte(8'h00, r0); spi_byte(8'h00, r1); spi_byte(8'h00, r2); spi_byte(8'h00, r3);
        spi_end;
        flat = {r3, r2, r1, r0};
        check(flat[5:4] == 2'b00 && flat[7:6] == 2'b00, "nodes 2,3 UNKNOWN without premise 1");
        check(flat[11:10] == 2'b01, "node5 = +1 (independent channel)");

        assert_fact(4'd1, 2'b01);
        run_and_wait;
        spi_read_reg(7'h05, dummy); // (QUERY_IDX write below instead)
        spi_write_reg(7'h05, 8'h03);
        spi_read_reg(7'h06, r0);
        check(r0[1:0] == 2'b01, "QUERY_STATE(node3) = +1 after premise asserted");

        $display("== Contradiction + isolation ==");
        load_rule(6'd3, RULE3);
        assert_fact(4'd6, 2'b01);
        run_and_wait;
        spi_begin;
        spi_byte(8'h90, dummy);
        spi_byte(8'h00, r0); spi_byte(8'h00, r1); spi_byte(8'h00, r2); spi_byte(8'h00, r3);
        spi_end;
        flat = {r3, r2, r1, r0};
        check(flat[5:4] == 2'b11, "node2 = CONTRADICTION (0b11)");
        check(flat[11:10] == 2'b01, "node5 still +1 (paraconsistent isolation)");
        check(any_contra_o == 1'b1, "any_contra_o output asserted");

        if (errors == 0) $display("ALL VERILOG TB TESTS PASSED");
        else             $display("VERILOG TB FAILED: %0d error(s)", errors);
        $finish;
    end
endmodule
