"""Names shared by the array layout and its schematic. Structure is not shared."""


def array_name(rows: int, cols: int) -> str:
    return f"array_{rows}x{cols}"


def net_name(b, port: str, row: int, col: int) -> str:
    """Bitlines belong to a column, wordlines to a row, the supplies are shared."""
    role = b.roles[port]
    if (row if role == "wordline" else col if role.startswith("bitline") else 0) is None:
        raise ValueError(f"{b.name}: port {port} is a {role}, but its cell is not in a row or column of bits")
    return {"bitline": f"bl_{col}", "bitline_bar": f"br_{col}", "wordline": f"wl_{row}",
            "power": "vdd", "ground": "gnd", "well_power": "vpb", "well_ground": "vnb"}[role]
