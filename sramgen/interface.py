"""Names and size limits shared by the array layout and its schematic. Structure is not shared."""


def array_name(rows: int, cols: int) -> str:
    return f"array_{rows}x{cols}"


def check_size(b, rows: int, cols: int) -> None:
    for label, value in (("rows", rows), ("cols", cols)):
        if type(value) is not int or value < 1:
            raise ValueError(f"{label} must be a positive integer, got {value!r}")
    if rows % b.rows_multiple_of:
        raise ValueError(f"rows must be a multiple of {b.rows_multiple_of} for {b.name}, got {rows}")


def net_name(b, port: str, row: int, col: int, rows: int) -> str:
    """Bitlines belong to a column, wordlines to a row, power and ground are shared.

    Wordlines outside the array belong to the end rows: 0 below, 1 above.
    """
    role, access = b.role(port)
    if role == "wordline":
        return f"wl{access}_{row}" if 0 <= row < rows else f"dwl{access}_{int(row >= rows)}"
    return {"bitline": f"bl{access}_{col}", "bitline_bar": f"br{access}_{col}", "power": "vdd", "ground": "gnd"}[role]
