"""Schematics of the circuits below a group of four columns. Written from the function, not from the layout."""
from pathlib import Path

from ..netlist import Circuit, write_transistors


def device(t, name, kind, gate, drain, source) -> tuple:
    """One transistor for `write_transistors`, with the size of that name."""
    width, number, *length = t.sizes[name]
    return kind, gate, drain, source, {"n": "gnd", "p": "vdd"}[kind], width, number, length[0] if length else None


def equalize(t, control: str, one: str, other: str) -> list:
    """Both lines to the supply and to each other while `control` is low."""
    return [device(t, "precharge", "p", control, one, "vdd"), device(t, "precharge", "p", control, other, "vdd"),
            device(t, "precharge", "p", control, one, other)]


def column_circuit(t, groups: int, workdir: Path) -> Circuit:
    """All groups side by side, with ports bl_c, br_c, din_g, dout_g, the shared controls and the supplies.
    `pre_b` precharges the bitlines, `pre_d_b` the data lines behind the mux. `dout` keeps the last value read."""
    def inverter(name, into, out):
        return [device(t, f"{name}_{kind}", kind, into, out, supply) for kind, supply in (("n", "gnd"), ("p", "vdd"))]

    def nand(a, b, out):
        return [device(t, "hold_p", "p", a, out, "vdd"), device(t, "hold_p", "p", b, out, "vdd"),
                device(t, "hold_n", "n", a, out, f"{out}_x"), device(t, "hold_n", "n", b, f"{out}_x", "gnd")]

    columns = range(4)
    lines = [f"{side}_{c}" for c in columns for side in ("bl", "br")]
    selects = [f"sel_{c}{suffix}" for c in columns for suffix in ("", "_b")]
    cells = {
        "precharge": (["pre_b", *lines, "vdd"], [d for c in columns for d in equalize(t, "pre_b", f"bl_{c}", f"br_{c}")]),
        "mux": ([*selects, *lines, "dbl", "dbr", "vdd", "gnd"],
                [device(t, f"mux_{kind}", kind, f"sel_{c}{suffix}", f"d{side}", f"{side}_{c}")
                 for c in columns for side in ("bl", "br") for kind, suffix in (("n", ""), ("p", "_b"))]),
        "sense": (["pre_d_b", "se", "dbl", "dbr", "out", "out_b", "vdd", "gnd"],
                  [*equalize(t, "pre_d_b", "dbl", "dbr"),
                   device(t, "sense_pass", "p", "se", "s", "dbl"), device(t, "sense_pass", "p", "se", "s_b", "dbr"),
                   device(t, "sense_p", "p", "s_b", "s", "vdd"), device(t, "sense_p", "p", "s", "s_b", "vdd"),
                   device(t, "sense_n", "n", "s_b", "s", "tail"), device(t, "sense_n", "n", "s", "s_b", "tail"),
                   device(t, "sense_tail", "n", "se", "tail", "gnd"),
                   *inverter("sense_out", "s_b", "out"), *inverter("sense_out", "s", "out_b")]),
        "hold": (["se", "out", "out_b", "dout", "vdd", "gnd"],
                 [d for a, b, y in (("out", "se", "set_b"), ("out_b", "se", "reset_b"), ("set_b", "q_b", "q"),
                                    ("reset_b", "q", "q_b")) for d in nand(a, b, y)] + inverter("hold_out", "q_b", "dout")),
        "write": (["we_b", "din", "dbl", "dbr", "vdd", "gnd"],
                  [*inverter("write_inv", "din", "din_b"),
                   *(d for data, low in (("din", "low_bl"), ("din_b", "low_br")) for d in
                     (device(t, "write_nor_p", "p", "we_b", f"{low}_x", "vdd"), device(t, "write_nor_p", "p", data, low, f"{low}_x"),
                      device(t, "write_nor_n", "n", "we_b", low, "gnd"), device(t, "write_nor_n", "n", data, low, "gnd"))),
                   device(t, "write_pull", "n", "low_bl", "dbl", "gnd"), device(t, "write_pull", "n", "low_br", "dbr", "gnd")]),
    }
    shared = ["pre_b", "pre_d_b", *selects, "se", "we_b", "vdd", "gnd"]
    top = Circuit(f"columns_{4 * groups}", [*(f"{side}_{c}" for c in range(4 * groups) for side in ("bl", "br")),
                                            *(f"{pin}_{g}" for g in range(groups) for pin in ("din", "dout")), *shared])
    for name, (ports, devices) in cells.items():
        write_transistors(Path(workdir) / f"{name}.spice", name, ports, devices, t)
        top.use(Path(workdir) / f"{name}.spice")
    for g in range(groups):
        def net(port):
            if port in shared:
                return port
            if port in lines:
                return f"{port[:3]}{4 * g + int(port[3:])}"
            return f"{port}_{g}"
        for name, (ports, _) in cells.items():
            top.add(f"x{name}_{g}", name, [net(port) for port in ports])
    return top
