"""Timing and power of the memory for synthesis and timing analysis, from what characterize_ports.py measured.

The measurements have no wire resistance. `with_wires` adds what it costs, taken from smaller memories simulated with and
without it: one of full height, one of full width, and one small in both, whose part is in the other two alike.
"""

SMALL, HIGH, WIDE = "16x8", "64x8", "16x128"
# The clock phases that were simulated at full size, as parts of the longest delay from clock to output, and how much longer
# than those the phases in the Liberty file are
HIGH_PART, LOW_PART, MARGIN = 1.05, 0.75, 1.1
DELAY_MARGIN = 1.03  # the cost of the wires at full size is an estimate


def hold_margin(slew: float) -> float:
    """In ns. The hold time was measured in steps of 0.02 ns on a flip-flop without mismatch, which fails at once below it. The
    part with the transition time is worth a tenth of the supply on the edge of the input."""
    return 0.03 + 0.15 * slew


def longest(m: dict, loads: slice = slice(None)) -> float:
    return max(v for way in ("rise", "fall") for row in m[f"delay_{way}"] for v in row[loads])


def tried_phases(m: dict) -> tuple:
    """Length of the high and the low clock phase for the simulation at the limits, in ns. The outputs do not count with their
    loads, because the latch in front of them ends the access."""
    delay = longest(m, slice(0, 1))
    return HIGH_PART * delay, LOW_PART * delay


def wire_cost(delays: dict, point: str) -> float:
    """What wire resistance adds to the delay of the full size, in ns for a corner that was simulated at all three sizes, else
    as a negative number: minus the largest part of the delay without it. `delays` maps size and corner to a pair of
    delays, without and with resistance."""
    def cost(corner):
        extra = {size: delays[size][corner][1] - delays[size][corner][0] for size in (SMALL, HIGH, WIDE)}
        return extra[HIGH] + extra[WIDE] - extra[SMALL]

    known = [corner for corner in delays[WIDE] if corner in delays[HIGH] and corner in delays[SMALL]]
    if point in known:
        return cost(point)
    return -max(cost(corner) / delays[WIDE][corner][0] for corner in known)


def with_wires(m: dict, wires: dict, point: str) -> dict:
    """The measurements `m` of the corner `point`, corrected for wire resistance, with the limits of the clock."""
    cost = wire_cost(wires["delays"], point)
    share = -cost if cost < 0 else cost / longest(m, slice(0, 2))
    out = dict(m)
    for way in ("rise", "fall"):
        out[f"delay_{way}"] = [[(v + (cost if cost > 0 else share * v)) * DELAY_MARGIN for v in row] for row in m[f"delay_{way}"]]
        out[f"transition_{way}"] = [[v * (1 + share) for v in row] for row in m[f"transition_{way}"]]
        out[f"setup_{way}"] = [[v + wires["input"] for v in row] for row in m[f"setup_{way}"]]
        out[f"hold_{way}"] = [[v + wires["clock"] + hold_margin(slew) for v, slew in zip(row, m["slews"])] for row in m[f"hold_{way}"]]
    out["high"], out["low"] = (phase * MARGIN * (1 + share) for phase in tried_phases(m))
    return out


def corner_name(corner: str, temp: float, vdd: float) -> str:
    """tt_027C_1v80, in the style of the foundry's libraries."""
    return f"{corner}_{f'n{-temp:g}' if temp < 0 else f'{temp:03g}'}C_{vdd:.2f}".replace(".", "v")


def write_liberty(macro, m: dict, corner: str, temp: float, vdd: float, path) -> None:
    """`m` is what with_wires returned, `macro` an Exported layout."""
    name = f"{macro.name}_{corner_name(corner, temp, vdd)}"
    address, bits = (4 * macro.rows).bit_length() - 1, macro.words
    listed = lambda values: ", ".join(f"{v:.5f}" for v in values)
    transitions = m["slews"][-1]

    def table(kind, template, rows):
        return [f"{kind} ({template}) {{", "  values ( \\", *(f'    "{listed(row)}"{", " if i < len(rows) - 1 else " "}\\' for i, row in enumerate(rows)), "  );", "}"]

    def group(head, *parts):
        return [f"{head} {{", *(f"  {line}" for part in parts for line in ([part] if isinstance(part, str) else part)), "}"]

    def bus(kind, width):
        return group(f"type ({kind})", "base_type : array;", "data_type : bit;", f"bit_width : {width};", f"bit_from : {width - 1};",
                     "bit_to : 0;", "downto : true;")

    def template(kind, first, second, columns):
        return group(f"lu_table_template ({kind})", f"variable_1 : {first};", f"variable_2 : {second};", f'index_1 ("{listed(m["slews"])}");',
                     f'index_2 ("{listed(columns)}");')

    supply = ["related_power_pin : vdd;", "related_ground_pin : gnd;"]

    def sampled(net):
        return ["direction : input;", f"capacitance : {m['capacitance'][net]:.5f};", f"max_transition : {transitions:g};", *supply,
                *(line for kind in ("setup", "hold") for line in group("timing ()", 'related_pin : "clk";', f"timing_type : {kind}_rising;", *(
                    table(f"{way}_constraint", "constraint", m[f"{kind}_{way}"]) for way in ("rise", "fall"))))]

    def energy(when, kind):
        return group("internal_power ()", f'when : "{when}";', "related_pg_pin : vdd;",
                     *(group(f"{way}_power (scalar)", f'values ("{value:.4f}");') for way, value in (("rise", m["energy"][kind]), ("fall", 0))))

    cell = group(
        f"cell ({macro.name})", f"area : {macro.size[0] * macro.size[1]:.2f};", "is_macro_cell : true;", "interface_timing : true;", "dont_touch : true;",
        "dont_use : true;", group("memory ()", "type : ram;", f"address_width : {address};", f"word_width : {bits};"),
        *(group(f"pg_pin ({net})", f"voltage_name : {net};", f"pg_type : {kind};") for net, kind in (("vdd", "primary_power"), ("gnd", "primary_ground"))),
        f"cell_leakage_power : {m['leakage']:.1f};", group("leakage_power ()", "related_pg_pin : vdd;", f"value : {m['leakage']:.1f};"),
        group("pin (clk)", "direction : input;", "clock : true;", f"capacitance : {m['capacitance']['clk']:.5f};", f"max_transition : {transitions:g};",
              f"min_pulse_width_high : {m['high']:.3f};", f"min_pulse_width_low : {m['low']:.3f};", f"min_period : {m['high'] + m['low']:.3f};",
              *supply, energy("!csb & web", "read"), energy("!csb & !web", "write"), energy("csb", "idle")),
        *(group(f"pin ({net})", sampled(net)) for net in ("csb", "web")),
        group("bus (a)", "bus_type : address;", sampled("a")),
        group("bus (din)", "bus_type : word;", "memory_write () { address : a; clocked_on : clk; }", sampled("din")),
        group("bus (dout)", "bus_type : word;", "direction : output;", f"max_capacitance : {m['loads'][-1]:g};", *supply, "memory_read () { address : a; }",
              group("timing ()", 'related_pin : "clk";', "timing_type : rising_edge;", "timing_sense : non_unate;",
                    *(table(kind, "output", m[f"{what}_{way}"]) for way in ("rise", "fall")
                      for kind, what in ((f"cell_{way}", "delay"), (f"{way}_transition", "transition"))))))
    lines = group(
        f"library ({name})", "technology (cmos);", "delay_model : table_lookup;", 'bus_naming_style : "%s[%d]";', 'time_unit : "1ns";',
        'voltage_unit : "1V";', 'current_unit : "1mA";', 'leakage_power_unit : "1nW";', 'pulling_resistance_unit : "1kohm";',
        "capacitive_load_unit (1, pf);", "slew_derate_from_library : 1.0;",
        *(f"{edge}_threshold_pct_{way} : 50.0;" for edge in ("input", "output") for way in ("rise", "fall")),
        *(f"slew_{side}_threshold_pct_{way} : {part};" for side, part in (("lower", "20.0"), ("upper", "80.0")) for way in ("rise", "fall")),
        "nom_process : 1.0;", f"nom_temperature : {temp:g};", f"nom_voltage : {vdd:g};",
        group(f"operating_conditions ({corner_name(corner, temp, vdd)})", "process : 1.0;", f"temperature : {temp:g};", f"voltage : {vdd:g};"),
        f"default_operating_conditions : {corner_name(corner, temp, vdd)};", f"voltage_map (vdd, {vdd:g});", "voltage_map (gnd, 0.0);",
        template("output", "input_net_transition", "total_output_net_capacitance", m["loads"]),
        template("constraint", "related_pin_transition", "constrained_pin_transition", m["slews"]),
        bus("address", address), bus("word", bits), cell)
    path.write_text("\n".join([*lines, ""]))
