// ============================================================================
// TERC-16 Board Top for Lattice iCE40UP5K-SG48 (reference board: iCEBreaker)
// ============================================================================
// v2.0: The v1 top in this file implemented a bit-banged shift register clocked
//       by the *system* clock (no SPI SCK) and is REPLACED by a real
//       register-mapped SPI slave (`terc16_spi_regs`, protocol v2.0).
//       See ternary_fpga_lab/docs/SPI_PROTOCOL.md — v1 frames are NOT compatible.
//
// Board assumptions (verify against your board schematic before flashing!):
//   * `clk`   : board oscillator (iCEBreaker: 12 MHz).
//   * `rst_n` : active-low user button (iCEBreaker BTN, pin 10), asynchronous
//               assert / synchronous deassert inside this module.
//   * SPI host signals are routed to free GPIO/PMOD pins by the .pcf file.
//   * LEDs on iCEBreaker user LEDs are active-low; set INVERT_LEDS=0 for
//     boards with active-high LEDs.
// ============================================================================
`default_nettype none

module terc16_ice40_top #(
    parameter INVERT_LEDS = 1
)(
    input  wire clk,
    input  wire rst_n,
    input  wire spi_sck,
    input  wire spi_cs_n,
    input  wire spi_mosi,
    output wire spi_miso,
    output wire led_contra,    // ANY_CONTRADICTION (polarity per INVERT_LEDS)
    output wire led_settled    // FIXED_POINT       (polarity per INVERT_LEDS)
);

    // Asynchronous-assert / synchronous-deassert reset from rst_n.
    reg [1:0] rst_sync;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) rst_sync <= 2'b11;
        else        rst_sync <= {rst_sync[0], 1'b0};
    end
    wire rst = rst_sync[1];

    wire miso_drv;
    wire busy;
    wire fixed_point;
    wire any_contradiction;

    terc16_spi_regs u_spi (
        .clk          (clk),
        .rst          (rst),
        .spi_sck      (spi_sck),
        .spi_cs_n     (spi_cs_n),
        .spi_mosi     (spi_mosi),
        .spi_miso     (miso_drv),
        .busy_o       (busy),
        .fixed_point_o(fixed_point),
        .any_contra_o (any_contradiction)
    );

    // Tri-state MISO when this slave is not selected (shared SPI bus).
    assign spi_miso = (!spi_cs_n) ? miso_drv : 1'bz;

    assign led_contra  = INVERT_LEDS ? ~any_contradiction : any_contradiction;
    assign led_settled = INVERT_LEDS ? ~fixed_point       : fixed_point;

endmodule
