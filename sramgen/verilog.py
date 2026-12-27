"""A Verilog model of the memory: what it does in each clock cycle, without delays. Those are in the Liberty files."""

MODEL = """// {words} words of {bits} bits. One access in each clock cycle, sampled at the rising edge of clk.
// Without delays: the Liberty files have them, and the limits of both clock phases. This model does not check those limits.
// An access that is not allowed gives x: a read before the first write since power-up, or an unknown control, address or
// clock. With USE_POWER_PINS, so does an access without supplies; the model does not forget its contents then.
`timescale 1ns / 1ps
`default_nettype none

module {name} (
`ifdef USE_POWER_PINS
    inout wire vdd,
    inout wire gnd,
`endif
    input wire clk,
    input wire csb,  // low for an access
    input wire web,  // low for a write
    input wire [{a}:0] a,
    input wire [{d}:0] din,
    output reg [{d}:0] dout  // of the last read
);
    reg [{d}:0] memory [0:{last}];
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
                memory[a] <= (allowed && clk === 1'b1) ? din : {{{bits}{{1'bx}}}};
            else
                for (i = 0; i < {words}; i = i + 1)
                    memory[i] <= {{{bits}{{1'bx}}}};
            if (allowed && clk === 1'b1)
                written <= 1'b1;
        end
        if (may_read)
            dout <= (allowed && clk === 1'b1 && known && written) ? memory[a] : {{{bits}{{1'bx}}}};
    end
endmodule

`default_nettype wire
"""


def write_verilog(macro, path) -> None:
    words = 4 * macro.rows
    path.write_text(MODEL.format(name=macro.name, words=words, last=words - 1, bits=macro.words, d=macro.words - 1,
                                 a=words.bit_length() - 2))
