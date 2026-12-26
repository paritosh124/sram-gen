"""Fetch the third-party files this project uses, at pinned commits, and check their hashes."""
import hashlib
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "third_party"
SOURCES = {  # folder -> (repository, commit); <folder>.sha256 lists the files in use
    "bitcells": ("https://foss-eda-tools.googlesource.com/skywater-pdk/libs/sky130_fd_bd_sram",
                 "be33adbcf188fdeab5c061699847d9d440f7a084"),
    "cf_precheck": ("https://github.com/chipfoundry/cf-precheck",
                    "053b6d269a4dab940318fbb1c856d2f409d82340"),
}


def verify(dest: Path, manifest: Path) -> None:
    lines = Path(manifest).read_text().splitlines()
    if not lines:
        raise ValueError(f"empty manifest: {manifest}")
    for line in lines:
        expected, name = line.split()
        path = Path(dest) / name
        if not path.is_file():
            raise ValueError(f"missing file: {name}")
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"hash mismatch: {name} (delete {dest} to fetch it again)")


def fetch(name: str) -> None:
    url, commit = SOURCES[name]
    dest = ROOT / name
    if not (dest / ".git").is_dir():
        subprocess.run(["git", "clone", "-q", "-c", "core.autocrlf=false", url, str(dest)], check=True)
    git = ["git", "-C", str(dest)]
    if subprocess.run([*git, "cat-file", "-e", f"{commit}^{{commit}}"], capture_output=True).returncode:
        subprocess.run([*git, "fetch", "-q", "origin"], check=True)
    subprocess.run([*git, "checkout", "-q", commit], check=True)
    verify(dest, ROOT / f"{name}.sha256")


if __name__ == "__main__":
    for source in SOURCES:
        fetch(source)
