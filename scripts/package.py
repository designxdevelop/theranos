"""Create a deterministic archive of the verified native build for this host."""
import gzip
import platform
import re
import subprocess
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLATFORMS = {
    ("Darwin", "arm64"): "macos-arm64",
    ("Linux", "aarch64"): "linux-arm64",
    ("Linux", "x86_64"): "linux-x86_64",
}
CONTENTS = ("theranos", "LICENSE", "README.md", "third-party/blood/LICENSE",
            "third-party/blood/THIRD-PARTY-NOTICES.md", "third-party/blood/UNICODE-LICENSE.txt")


def version():
    value = subprocess.check_output([ROOT / "theranos", "--version"], text=True).strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+", value):
        raise ValueError("Invalid CLI version")
    if f'version: "{value}"' not in (ROOT / "package.blood").read_text():
        raise ValueError("package.blood and CLI disagree")
    if f"\n  version={value}\n" not in (ROOT / "install.sh").read_text():
        raise ValueError("install.sh and CLI disagree")
    return value


def bundle():
    target = PLATFORMS[platform.system(), platform.machine()]
    path = ROOT / "dist" / f"theranos-v{version()}-{target}.tar.gz"
    path.parent.mkdir(exist_ok=True)
    with path.open("wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as stream:
        with tarfile.open(fileobj=stream, mode="w") as archive:
            for name in CONTENTS:
                file = ROOT / name
                info = tarfile.TarInfo(name)
                info.size = file.stat().st_size
                info.mode = 0o755 if name == "theranos" else 0o644
                with file.open("rb") as src:
                    archive.addfile(info, src)
    print(path.name)


if __name__ == "__main__":
    bundle()
