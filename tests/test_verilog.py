"""The Verilog model against a march test, and against what the extracted memory was seen to do."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from sramgen.characterize_macro import expected_reads
from sramgen.verify.common import run_tool
from sramgen.verilog import write_verilog
from test_macro_sim import full_program, program, widen

SIZES = pytest.mark.parametrize("rows,words", [(16, 2), (64, 32)])
MARCH = """
module bench;
    localparam A = {address}, D = {words}, N = 1 << A;
    reg clk = 0, csb = 1, web = 1;
    reg [A-1:0] a = 0;
    reg [D-1:0] din = 0;
    wire [D-1:0] dout;
    integer errors = 0, n;
    {name} memory (.clk(clk), .csb(csb), .web(web), .a(a), .din(din), .dout(dout));

    task cycle(input c, input w, input [A-1:0] at, input [D-1:0] data);
        begin
            csb = c; web = w; a = at; din = data;
            #5 clk = 1;
            #1 csb = 1'bx; web = 1'bx; a = {{A{{1'bx}}}}; din = {{D{{1'bx}}}};  // sampled at the edge only
            #4 clk = 0; csb = 1; web = 1;
        end
    endtask
    task expect_word(input [A-1:0] at, input [D-1:0] data);
        begin
            cycle(0, 1, at, {{D{{1'bx}}}});
            if (dout !== data) errors = errors + 1;
        end
    endtask
    // March C-: up w0; up r0 w1; up r1 w0; down r0 w1; down r1 w0; down r0. The background tells neighbouring bits apart
    task march(input [D-1:0] zero);
        begin
            for (n = 0; n < N; n = n + 1) cycle(0, 0, n, zero);
            for (n = 0; n < N; n = n + 1) begin expect_word(n, zero); cycle(0, 0, n, ~zero); end
            for (n = 0; n < N; n = n + 1) begin expect_word(n, ~zero); cycle(0, 0, n, zero); end
            for (n = N - 1; n >= 0; n = n - 1) begin expect_word(n, zero); cycle(0, 0, n, ~zero); end
            for (n = N - 1; n >= 0; n = n - 1) begin expect_word(n, ~zero); cycle(0, 0, n, zero); end
            for (n = N - 1; n >= 0; n = n - 1) expect_word(n, zero);
        end
    endtask
    initial begin
        march({{D{{1'b0}}}});
        march({{(D/2){{2'b01}}}});
        $display("errors %0d", errors);
        $finish;
    end
endmodule
"""


def model(folder, rows, words, change=()):
    macro = SimpleNamespace(name=f"sram_{4 * rows}x{words}", rows=rows, words=words)
    write_verilog(macro, folder / "model.v")
    if change:
        text = (folder / "model.v").read_text()
        assert text.count(change[0]) == 1
        (folder / "model.v").write_text(text.replace(*change))
    return macro.name


def simulate(folder, bench: str) -> str:
    (folder / "bench.v").write_text(bench)
    out = run_tool(["iverilog", "-g2005-sv", "-Wall", "-Wno-timescale", "-o", "bench.vvp", "model.v", "bench.v"], folder)
    assert "model.v" not in out, out
    return run_tool(["vvp", "bench.vvp"], folder)


def march(folder, rows, words, change=()) -> int:
    name = model(folder, rows, words, change)
    out = simulate(folder, MARCH.format(name=name, address=(4 * rows).bit_length() - 1, words=words))
    return int(next(line for line in out.splitlines() if line.startswith("errors ")).split()[1])


@SIZES
def test_model_passes_a_march_test(rows, words, tmp_path):
    assert march(tmp_path, rows, words) == 0


@pytest.mark.parametrize("change", [
    ("memory[a] <=", "memory[a & ~1] <="),  # an address bit without effect
    (" ? din :", " ? {din[1], din[1:0] >> 1} :"),
    ("? memory[a] :", "? memory[a] | 1 :"),
], ids=["address", "data", "stuck"])
def test_the_march_test_notices_a_fault(change, tmp_path):
    assert march(tmp_path, 16, 2, change) > 0


def shown(folder, rows, words, operations, change=()) -> list:
    """`dout` at the end of each cycle, None if any bit is unknown."""
    name, address = model(folder, rows, words, change), (4 * rows).bit_length() - 1
    lines = [f"module bench; reg clk = 0, csb = 1, web = 1; reg [{address - 1}:0] a = 0; reg [{words - 1}:0] din = 0;",
             f"wire [{words - 1}:0] dout; {name} memory (.clk(clk), .csb(csb), .web(web), .a(a), .din(din), .dout(dout)); initial begin"]
    for kind, at, data in operations:
        value = "'bx" if data is None else f"{words}'h{data:x}"
        where = at if isinstance(at, str) else f"{address}'d{at or 0}"
        controls = {"read": (0, 1), "write": (0, 0), "idle": (1, 0), "unknown": ("1'bx", 1), "unsure": (0, "1'bx"), "maybe": ("1'bx", 0)}[kind]
        lines.append(f"csb = {controls[0]}; web = {controls[1]}; a = {where}; din = {value}; #5 clk = 1; #5 clk = 0; $display(\"dout %b\", dout);")
    out = simulate(folder, "\n".join([*lines, "$finish; end endmodule", ""]))
    return [None if "x" in line else int(line.split()[1], 2) for line in out.splitlines() if line.startswith("dout ")]


@pytest.mark.parametrize("rows,words,operations", [(16, 2, program(16)), (64, 32, widen(program(64), 32)), (64, 32, full_program(64, 32))],
                         ids=["small", "wide", "full"])
def test_model_does_what_the_extracted_memory_does(rows, words, operations, tmp_path):
    """The same accesses as in test_macro_sim, where the simulated netlist has to show the same words."""
    assert shown(tmp_path, rows, words, operations) == expected_reads(operations)


def test_what_is_not_allowed_gives_unknown_data(tmp_path):
    w = lambda at, data: ("write", at, data)
    r = lambda at: ("read", at, None)
    assert shown(tmp_path, 16, 2, [r(1), w(1, 2), r(1), w(2, 1), r(3), r(1)]) == [None, None, 2, 2, None, 2]
    assert shown(tmp_path, 16, 2, [w(1, 2), w("6'bx", 1), r(1)]) == [None, None, None]  # any word may be lost
    assert shown(tmp_path, 16, 2, [w(1, 2), r("6'bx"), r(1)]) == [None, None, 2]
    assert shown(tmp_path, 16, 2, [w(1, 2), r(1), ("unknown", 1, None), r(1)]) == [None, 2, None, 2]  # at most a read
    assert shown(tmp_path, 16, 2, [w(1, 2), w(2, 1), ("unsure", 1, 2), r(1), r(2)]) == [None, None, None, None, 1]
    assert shown(tmp_path, 16, 2, [w(1, 2), r(1), ("maybe", 1, 1), r(1)]) == [None, 2, 2, None]


CLOCKS = """
module bench;
    reg clk = 0, csb = 1, web = 1;
    reg [5:0] a = 0;
    reg [1:0] din = 0, seen;
    wire [1:0] dout;
    {name} memory (.clk(clk), .csb(csb), .web(web), .a(a), .din(din), .dout(dout){power});
    always @(posedge clk) seen <= dout;  // a flip-flop of the chip on the same clock
    initial begin
        csb = 0; web = 0; a = 1; din = 1; #5 clk = 1; #5 clk = 0;
        a = 2; din = 2; #5 clk = 1; #5 clk = 0;
        web = 1; a = 1; #5 clk = 1; #5 clk = 0;
        a = 2; #5 clk = 1; #1 $display("after %b %b", seen, dout); #4 clk = 0; #1 $display("low %b %b", seen, dout); #4
        {more}
        $finish;
    end
endmodule
"""


def clocked(folder, more="", change=(), power="") -> list:
    return [line.split() for line in simulate(folder, CLOCKS.format(name=model(folder, 16, 2, change), more=more, power=power)).splitlines()
            if line.split()[0] in ("after", "low", "then")]


def test_the_output_changes_just_after_the_rising_edge(tmp_path):
    right = [["after", "01", "10"], ["low", "01", "10"]]
    assert clocked(tmp_path) == right
    assert clocked(tmp_path, change=("@(posedge clk) begin", "@(negedge clk) begin")) != right


def test_an_unknown_clock_is_no_good_edge(tmp_path):
    show = '$display("then %b", dout);'
    read = f"web = 1; #5 clk = 1; #1 {show} #4 clk = 0;"
    # A write whose clock becomes unknown on its way up may be a write, twice, or none
    assert clocked(tmp_path, f"web = 0; din = 1; #5 clk = 1'bx; #1 clk = 1; #4 clk = 0; {read}")[2:] == [["then", "xx"]]
    # One that stays high but is unknown for a while may have had a second edge
    assert clocked(tmp_path, f"#5 clk = 1; #1 web = 0; din = 1; clk = 1'bx; #1 clk = 1; #4 clk = 0; {read}")[2:] == [["then", "xx"]]
    # Unknown on its way down is no edge
    assert clocked(tmp_path, f"web = 0; din = 1; #5 clk = 1; #4 clk = 1'bx; #1 clk = 0; {read}")[2:] == [["then", "01"]]


def test_without_supplies_there_is_no_access(tmp_path):
    (tmp_path / "bad").mkdir()
    more = '#5 clk = 1; #1 $display("then %b", dout);'
    for folder, vdd, seen in ((tmp_path, "1'b1", "10"), (tmp_path / "bad", "1'bz", "xx")):
        name = model(folder, 16, 2)
        (folder / "model.v").write_text("`define USE_POWER_PINS\n" + (folder / "model.v").read_text())
        bench = CLOCKS.format(name=name, more=more, power=", .vdd(vdd), .gnd(gnd)")
        bench = bench.replace("module bench;", f"module bench; wire vdd = {vdd}, gnd = 1'b0;")
        assert f"then {seen}" in simulate(folder, bench)


@SIZES
def test_model_has_no_lint(rows, words, tmp_path):
    name = model(tmp_path, rows, words)
    for power in ([], ["-DUSE_POWER_PINS"]):
        run_tool(["verilator", "--lint-only", "-Wall", "-Wno-DECLFILENAME", "-Wno-UNUSEDSIGNAL", *power, "--top-module", name, "model.v"], tmp_path)
