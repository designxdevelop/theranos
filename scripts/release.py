"""Assemble the release directory from the three verified platform archives."""
import hashlib
import json
import shutil
import subprocess
import tarfile

from package import CONTENTS, PLATFORMS, ROOT, version


def verify_archive(archive, target):
    """Reject mislabeled builds or a bundle made from stale release files."""
    with tarfile.open(archive) as bundle:
        if tuple(bundle.getnames()) != CONTENTS:
            raise ValueError("Unexpected archive contents: " + archive.name)
        for member in bundle:
            if not member.isfile() or not member.size:
                raise ValueError("Invalid archive entry: " + member.name)
            data = bundle.extractfile(member).read()
            if member.name != "theranos":
                if data != (ROOT / member.name).read_bytes():
                    raise ValueError("Stale file in " + archive.name + ": " + member.name)
                continue
            if target == "macos-arm64":
                valid = data[:8] == bytes.fromhex("cffaedfe0c000001")
            else:
                # ELF64, little endian. e_machine is EM_X86_64 or EM_AARCH64.
                machine = 62 if target == "linux-x86_64" else 183
                valid = data[:6] == b"\x7fELF\x02\x01" and int.from_bytes(data[18:20], "little") == machine
            if not valid or member.mode != 0o755:
                raise ValueError("Invalid executable: " + archive.name)


def main():
    out = ROOT / "dist"
    ver = version()
    assets = []
    for target in PLATFORMS.values():
        archive = out / f"theranos-v{ver}-{target}.tar.gz"
        verify_archive(archive, target)
        assets.append(archive)
    installer = out / "install.sh"
    shutil.copyfile(ROOT / "install.sh", installer)
    assets.append(installer)
    sample = out / "sample-report.html"
    run = subprocess.run([ROOT / "theranos", "--html", sample, "--json", "demo"],
                         capture_output=True, text=True, cwd=ROOT, timeout=30)
    report = json.loads(run.stdout)
    failed = [row for row in report["results"] if row["status"] != "pass"]
    if (run.returncode != 1 or report["passed"] != 11 or len(failed) != 1 or
            failed[0]["check"]["target"] != "JavaScript" or
            failed[0]["attempts"][0]["stdout"].strip() != "9007199254740992"):
        raise RuntimeError("Unexpected demo output")
    assets.append(sample)
    sums = [f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in sorted(assets)]
    (out / "SHA256SUMS.txt").write_text("".join(sums))
    print("".join(sums), end="")


if __name__ == "__main__":
    main()
