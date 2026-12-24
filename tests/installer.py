"""Exercise install.sh offline against this host's real release archive."""
import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from package import PLATFORMS, version
from release import verify_archive


def main():
    ver = version()
    target = PLATFORMS[platform.system(), platform.machine()]
    archive = ROOT / "dist" / f"theranos-v{ver}-{target}.tar.gz"
    verify_archive(archive, target)
    with tempfile.TemporaryDirectory(prefix="theranos install ") as tmp:
        root = Path(tmp)
        dest = root / "bin dir"
        dest.mkdir()
        binary = dest / "theranos"
        binary.write_bytes(b"old installation")
        curl = root / "curl"
        curl.write_text("""#!/bin/sh
set -eu
while [ "$#" -gt 0 ]; do
  case "$1" in
    https://github.com/designxdevelop/theranos/releases/download/v"$RELEASE_VERSION"/*)
      file=${1##*/} ;;
    -o) shift; output=$1 ;;
  esac
  shift
done
cp "$RELEASE_DIR/$file" "$output"
""")
        curl.chmod(0o755)
        env = dict(os.environ, THERANOS_INSTALL_DIR=str(dest), RELEASE_DIR=tmp,
                   RELEASE_VERSION=ver, PATH=tmp + os.pathsep + os.environ["PATH"])

        def install():
            proc = subprocess.run(["sh", ROOT / "install.sh"], cwd=root, env=env,
                                  capture_output=True, text=True, timeout=15)
            if list(dest.glob(".theranos.*")):
                raise RuntimeError("Installer left temporary files")
            return proc

        checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
        (root / "SHA256SUMS.txt").write_text(f"{checksum}  {archive.name}\n")
        copy = root / archive.name
        copy.write_bytes(b"truncated transfer")
        bad = install()
        if not bad.returncode or "Checksum mismatch" not in bad.stderr or binary.read_bytes() != b"old installation":
            raise RuntimeError("Checksum failure did not preserve the existing installation")
        shutil.copyfile(archive, copy)
        for _ in range(2):
            run = install()
            if run.returncode:
                raise RuntimeError(run.stderr)
            if binary.read_bytes() != (ROOT / "theranos").read_bytes():
                raise RuntimeError("Installed binary differs from the build")
        subprocess.run([binary, "--", "true"], cwd=root, check=True, timeout=10, stdout=subprocess.DEVNULL)
        print(f"PASS {target}: checksum rejection, preservation, install, reinstall and first run")


if __name__ == "__main__":
    main()
