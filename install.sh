#!/bin/sh
# Install one release from github.com/designxdevelop/theranos. No sudo.
# Set THERANOS_INSTALL_DIR to override the default ~/.local/bin.
set -eu

die() { printf 'theranos: %s\n' "$*" >&2; exit 1; }

install_theranos() {
  version=0.1.1
  base="https://github.com/designxdevelop/theranos/releases/download/v$version"
  dest=${THERANOS_INSTALL_DIR:-"$HOME/.local/bin"}
  case "$dest" in
    /*) ;;
    *) die "THERANOS_INSTALL_DIR must be an absolute path" ;;
  esac
  case "$(uname -s)-$(uname -m)" in
    Darwin-arm64) platform=macos-arm64 ;;
    Linux-aarch64|Linux-arm64) platform=linux-arm64 ;;
    Linux-x86_64|Linux-amd64) platform=linux-x86_64 ;;
    *) die 'This release supports Apple silicon and Linux on ARM64 or x86-64.' ;;
  esac
  name="theranos-v$version-$platform.tar.gz"
  command -v curl >/dev/null || die 'curl is required'
  command -v tar >/dev/null || die 'tar is required'
  if command -v sha256sum >/dev/null; then
    digest() { sha256sum "$1"; }
  elif command -v shasum >/dev/null; then
    digest() { shasum -a 256 "$1"; }
  else
    die 'sha256sum or shasum is required'
  fi
  mkdir -p "$dest"
  [ ! -d "$dest/theranos" ] || die "$dest/theranos is a directory"
  tmp=$(mktemp -d "$dest/.theranos.XXXXXXXX")
  trap 'rm -rf "$tmp"' EXIT
  trap 'exit 1' HUP INT TERM
  printf 'Downloading Theranos %s for %s…\n' "$version" "$platform"
  for file in SHA256SUMS.txt "$name"; do
    curl --proto '=https' --proto-redir '=https' -fsSL --retry 3 "$base/$file" -o "$tmp/$file"
  done
  expected=$(awk -v file="$name" '$2 == file {print $1}' "$tmp/SHA256SUMS.txt")
  actual=$(digest "$tmp/$name")
  if [ "${#expected}" -ne 64 ] || [ "${actual%% *}" != "$expected" ]; then
    die "Checksum mismatch for $name"
  fi
  tar -xzf "$tmp/$name" -C "$tmp" theranos
  if [ ! -f "$tmp/theranos" ] || [ -L "$tmp/theranos" ]; then
    die "Invalid release archive"
  fi
  chmod 755 "$tmp/theranos"
  [ "$("$tmp/theranos" --version)" = "$version" ] || die "This binary cannot run here. Check OS requirements."
  mv -f "$tmp/theranos" "$dest/theranos"
  printf 'Installed %s/theranos\n' "$dest"
  case ":${PATH:-}:" in
    *":$dest:"*) ;;
    *) printf 'Add %s to your PATH.\n' "$dest" ;;
  esac
  printf 'Try: theranos list\n'
}

install_theranos
