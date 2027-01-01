#!/usr/bin/env bash
# Fetch the four OpenWrt SDK archives used by Build Openwrt Packages, verify
# their sha256sums, and drop the artifacts into BUILD_OUT_DIR. Publishing is
# done by the Run Script workflow's Release step.
set -euo pipefail

OUT="${BUILD_OUT_DIR:-out}"
mkdir -p "$OUT"

# Pin to stable releases. Set VER_2410=24.10-SNAPSHOT / VER_2512=25.12-SNAPSHOT
# to track the daily builds instead (mirrors do not carry SNAPSHOT, the official
# host at the end of SOURCES is the fallback).
VER_2410="${VER_2410:-24.10.8}"
VER_2512="${VER_2512:-25.12.7}"
# Full URL prefixes, tried in order. A group always takes sha256sums and the
# archive from the SAME source. Override with SOURCES="https://host/prefix ...".
SOURCES="${SOURCES:-https://mirrors.cloud.tencent.com/openwrt https://mirror.sjtu.edu.cn/openwrt https://mirror.sustech.edu.cn/openwrt https://downloads.cdn.openwrt.org https://downloads.openwrt.org}"
# Drop a source whose speed falls to this level, then try the next one.
MIN_SPEED="${MIN_SPEED:-100K}"

ARIA=(aria2c --console-log-level=warn --summary-interval=0 -x 4 -s 4 -k 1M -c
      --max-tries=5 --retry-wait=5 --timeout=60 --connect-timeout=30
      --lowest-speed-limit="$MIN_SPEED" --file-allocation=none
      --allow-overwrite=true --auto-file-renaming=false)

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
: > "$TMP/manifest"

while read -r id ver target; do
  [ -n "$id" ] || continue
  d="$TMP/$id"; mkdir -p "$d"; ok=0
  for src in $SOURCES; do
    base="$src/releases/$ver/targets/$target"
    rm -f "$d/sha256sums" "$d"/*.aria2 "$d"/*.tar.zst "$d"/*.tar.xz
    "${ARIA[@]}" -d "$d" -o sha256sums "$base/sha256sums" || continue
    name=$(awk -F'*' '/\*openwrt-sdk.*\.tar\.(xz|zst)$/{print $2; exit}' "$d/sha256sums")
    [ -n "$name" ] || { echo "::warning::$id: no SDK entry in sha256sums ($src)"; continue; }
    grep -F "*$name" "$d/sha256sums" > "$d/sums"
    "${ARIA[@]}" -d "$d" -o "$name" "$base/$name" || continue
    (cd "$d" && sha256sum -c sums) || continue
    sum=$(cut -d' ' -f1 "$d/sums")
    echo "$id  $ver  $target  $name  $sum  $src" >> "$TMP/manifest"
    cp -f "$d/$name" "$OUT/${id}__${name}"
    cp -f "$d/sums"  "$OUT/${id}__sums"
    echo "$id: $name verified ($src)"
    ok=1; break
  done
  [ "$ok" = 1 ] || { echo "::error::SDK download/verify failed for $id"; exit 1; }
done <<EOF
x86_64_openwrt-24.10 $VER_2410 x86/64
aarch64_generic_openwrt-24.10 $VER_2410 armsr/armv8
x86_64_openwrt-25.12 $VER_2512 x86/64
aarch64_generic_openwrt-25.12 $VER_2512 armsr/armv8
EOF

{
  echo "# OpenWrt SDK cache"
  echo "# generated: $(date -u '+%Y-%m-%dT%H:%M:%SZ')"
  echo "# id  version  target  archive  sha256  source"
  cat "$TMP/manifest"
} > "$OUT/sdk-cache.txt"

echo "Artifacts in $OUT:"
ls -1 "$OUT"
