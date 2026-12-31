set -e
TARGET="${TARGET:-x86/64}"
VERSION_PATH="${VERSION_PATH:-snapshots}"
FILE_HOST="${UPSTREAM_URL:-${FILE_HOST:-https://downloads.openwrt.org}}"
DOWNLOAD_FILE="${DOWNLOAD_FILE:-imagebuilder-.*x86_64.tar.[xz|zst]}"
DOWNLOAD_PATH="$VERSION_PATH/targets/$TARGET"
WGET="wget -nv -T 60 -t 3"
$WGET "$FILE_HOST/$DOWNLOAD_PATH/sha256sums" -O sha256sums
$WGET "$FILE_HOST/$DOWNLOAD_PATH/sha256sums.asc" -O sha256sums.asc
gpg --import /builder/keys/*.asc && rm -rf /builder/keys/
gpg --with-fingerprint --verify sha256sums.asc sha256sums
file_name="$(grep "$DOWNLOAD_FILE" sha256sums | cut -d "*" -f 2)"
[ -n "$file_name" ] || { echo "No file matching '$DOWNLOAD_FILE' found in sha256sums" >&2; exit 1; }
$WGET --continue "$FILE_HOST/$DOWNLOAD_PATH/$file_name" || \
  $WGET --continue "https://downloads.openwrt.org/$DOWNLOAD_PATH/$file_name"
grep "$file_name" sha256sums > sha256sums_min
cat sha256sums_min
sha256sum -c sha256sums_min
rm -vrf sha256sums{,_min,.asc} keys/
tar xf "$file_name" --strip=1 --no-same-owner -C .
rm -vrf "$file_name"
