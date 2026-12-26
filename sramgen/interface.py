"""Names shared by the array layout and its schematic. Structure is not shared."""


def array_name(rows: int, cols: int) -> str:
    return f"array_{rows}x{cols}"


def net_name(b, port: str, row: int, col: int) -> str:
    """Bitlines belong to a column, wordlines to a row, the supplies are shared."""
    return {"bitline": f"bl_{col}", "bitline_bar": f"br_{col}", "wordline": f"wl_{row}",
            "power": "vdd", "ground": "gnd", "well_power": "vpb", "well_ground": "vnb"}[b.roles[port]]
