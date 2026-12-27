// 256 words of 32 bits. One access in each clock cycle, sampled at the rising edge of clk.
// Without delays: the Liberty files have them, and the limits of both clock phases. This model does not check those limits.
// An access that is not allowed gives x: a read before the first write since power-up, or an unknown control, address or
// clock. With USE_POWER_PINS, so does an access without supplies; the model does not forget its contents then.
`timescale 1ns / 1ps
`default_nettype none

module sram_256x32 (
`ifdef USE_POWER_PINS
    inout wire vdd,
    inout wire gnd,
`endif
    input wire clk,
    input wire csb,  // low for an access
    input wire web,  // low for a write
    input wire [7:0] a,
    input wire [31:0] din,
    output reg [31:0] dout  // of the last read
);
    reg [31:0] memory [0:255];
    reg written;  // the replica column that times the reads gets its contents from the first write
    integer i;

    wire may_write = csb !== 1'b1 && web !== 1'b1;
    wire may_read = csb !== 1'b1 && web !== 1'b0;
`ifdef USE_POWER_PINS
    wire powered = vdd === 1'b1 && gnd === 1'b0;
`else
    wire powered = 1'b1;
`endif
    reg blurred;  // the clock was unknown before this change, so its edge may be one too many or have been one before
    wire allowed = powered && !blurred && (csb === 1'b0) && (web === 1'b0 || web === 1'b1);
    wire known = (^a) !== 1'bx;

    initial written = 1'b0;
    initial blurred = 1'b0;

    always @(posedge clk or negedge clk)
        blurred <= (clk !== 1'b0) && (clk !== 1'b1);

    always @(posedge clk) begin
        if (may_write) begin
            if (known)
                memory[a] <= (allowed && clk === 1'b1) ? din : {32{1'bx}};
            else
                for (i = 0; i < 256; i = i + 1)
                    memory[i] <= {32{1'bx}};
            if (allowed && clk === 1'b1)
                written <= 1'b1;
        end
        if (may_read)
            dout <= (allowed && clk === 1'b1 && known && written) ? memory[a] : {32{1'bx}};
    end
endmodule

`default_nettype wire
