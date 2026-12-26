"""Fetch the foundry SRAM cells at a pinned commit and check their hashes."""
import hashlib
import subprocess
from pathlib import Path

URL = "https://foss-eda-tools.googlesource.com/skywater-pdk/libs/sky130_fd_bd_sram"
COMMIT = "be33adbcf188fdeab5c061699847d9d440f7a084"
ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "third_party" / "bitcells"
MANIFEST = ROOT / "third_party" / "bitcells.sha256"


def verify(dest: Path, manifest: Path) -> None:
    for line in Path(manifest).read_text().splitlines():
        expected, name = line.split()
        path = Path(dest) / name
        if not path.is_file():
            raise ValueError(f"missing bitcell file: {name}")
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"hash mismatch: {name}")


def fetch(dest: Path = DEST) -> None:
    if not (dest / ".git").is_dir():
        subprocess.run(["git", "clone", "-q", "-c", "core.autocrlf=false", URL, str(dest)], check=True)
    subprocess.run(["git", "-C", str(dest), "checkout", "-q", COMMIT], check=True)
    verify(dest, MANIFEST)


if __name__ == "__main__":
    fetch()
