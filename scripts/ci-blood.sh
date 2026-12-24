#!/bin/sh
# Fetch Blood for the current GitHub-hosted runner and verify before unpacking.
set -eu
version=0.0.21
case "$(uname -s)-$(uname -m)" in
  Darwin-arm64)
    platform=macos-arm64
    digest=6e9ab48ee402bbec2d22ac5fcf414ab01d2fe5faec5a52c6204df1d299245f5a ;;
  Linux-aarch64)
    platform=linux-arm64
    digest=6b64e1616218c160e4d42788cf559bff881f454b457e60e7df96f60ffa298870 ;;
  Linux-x86_64)
    platform=linux-x86_64
    digest=d04da5052614a835d88a8b8f8e6a49d1a0351bdb8d20b0428f71d397247ab53c ;;
  *) echo 'Unsupported host' >&2; exit 1 ;;
esac
toolchain=$(mktemp -d "${RUNNER_TEMP:?}/blood.XXXXXXXX")
archive="$toolchain/blood.tar.gz"
curl -fsSL --retry 3 "https://github.com/anomalyco/blood/releases/download/v$version/blood-$version-$platform.tar.gz" -o "$archive"
if command -v sha256sum >/dev/null; then
  actual=$(sha256sum "$archive")
else
  actual=$(shasum -a 256 "$archive")
fi
test "${actual%% *}" = "$digest"
tar -xzf "$archive" -C "$toolchain"
"$toolchain/blood" --version
echo "$toolchain" >> "${GITHUB_PATH:?}"
