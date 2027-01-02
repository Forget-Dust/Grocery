#!/usr/bin/env bash
# 内核构建 · 标准流程融合简化版
# 1预检 2依赖 3复检 4解析 5下载 6配置(发行版基线+片段) 7a注入-d 7bindeb-pkg 7b固件 8校验
# 融合点 A: 用 /boot/config-$(uname -r) 做基线，避免 defconfig 极简内核模块过少
# 融合点 B: PATH wrapper 给 dpkg-buildpackage 注入 -d，规避 debhelper-compat 严格版本
set -Eeuo pipefail
shopt -s nullglob

MIRROR="https://tuna.mirrors.cernet.edu.cn/kernel"
BASES=(
	"https://cdn-community-packages.deepin.com/deepin/beige/pool/main/l"
	"https://cdn-community-packages.deepin.com/deepin/beige/pool/commercial/l"
)
DEPS=(build-essential bc gawk zstd flex bison libncurses-dev libelf-dev libssl-dev
	libdw-dev dwarves openssl xz-utils cpio kmod rsync aria2 curl rdfind
	fakeroot dpkg-dev debhelper git)
NEED=(make gcc dpkg dpkg-deb dpkg-buildpackage fakeroot tar xz curl aria2c
	bc awk sort grep find cp mv rm nproc)
ARIA=(aria2c -c -R -x 16 -s 16 -j 10 --file-allocation=none --check-certificate=false
	--max-tries=0 --retry-wait=5 --timeout=30 --connect-timeout=15
	--lowest-speed-limit=1K --max-file-not-found=3 --auto-file-renaming=false
	--disable-ipv6 --min-split-size=4M)

# 在 PATH 被 shim 前置之前解析真实路径，防止 wrapper 递归调用自身
BP="$(command -v dpkg-buildpackage 2>/dev/null || printf '/usr/bin/dpkg-buildpackage')"

PATCH="$PWD"; OUT=""; STAGE=""; CFG=""; CFG_OPT=""
STAMP="$(date +%Y.%m.%d)"; ARCH="$(dpkg --print-architecture)"
JOBS="$(nproc)"; if (( JOBS > 1 )); then JOBS=$((JOBS - 1)); fi
KEEP=0; CLEAN=0; CHECK=0; FB=0; LOCAL=0
LINUX=""; FW=""; SRC=""; FWDIR=""

log()  { printf '[INFO] %s\n' "$*"; }
warn() { printf '[WARN] %s\n' "$*" >&2; }
die()  { printf '[FAIL] %s\n' "$*" >&2; exit 1; }
step() { printf '\n===== %s =====\n' "$*"; }
run()  { log "+ $*"; "$@"; }

usage() {
	cat <<'EOF'
用法: bash 内核构建_融合简化版.sh [选项]        (需 root / 必须用 bash)
  --check        只预检，不联网/不安装/不编译
  --clean-out    清空 deb/ 旧包后重跑（推荐）
  --keep         保留 stage/ 与解压源码树
  --fallback     跳过编译，只抓 deepin 预编译 deb
  --local        只用本地 tarball，不请求镜像索引
  --workdir DIR  工作目录（默认当前目录）
  --config FILE  配置片段（默认 <workdir>/Config）
  --mirror URL   内核镜像根
  --kernel VER   指定版本（7.3.6 或完整 .tar.xz 名）
  --firmware VER 指定固件版本
  --jobs N       并行数（默认 nproc-1）
  -h, --help     本帮助
EOF
}

parse_args() {
	while (( $# )); do
		case "$1" in
			-h|--help)      usage; exit 0 ;;
			--check)        CHECK=1; shift ;;
			--clean-out)    CLEAN=1; shift ;;
			--keep)         KEEP=1; shift ;;
			--fallback)     FB=1; shift ;;
			--local)        LOCAL=1; shift ;;
			--workdir)      PATCH="${2:?--workdir 需要目录}"; shift 2 ;;
			--config)       CFG_OPT="${2:?--config 需要文件}"; shift 2 ;;
			--mirror)       MIRROR="${2:?--mirror 需要 URL}"; shift 2 ;;
			--kernel)
				if [[ "$2" == *.tar.* ]]; then LINUX="$(basename "$2")"
				else LINUX="linux-$2.tar.xz"; fi; shift 2 ;;
			--firmware)
				if [[ "$2" == linux-firmware-*.tar.* ]]; then FW="$(basename "$2")"
				else FW="linux-firmware-$2.tar.xz"; fi; shift 2 ;;
			--jobs)
				[[ "$2" =~ ^[0-9]+$ ]] || die "--jobs 需正整数"
				JOBS=$((10#$2)); (( JOBS > 0 )) || die "--jobs 必须 > 0"; shift 2 ;;
			*) die "未知参数: $1" ;;
		esac
	done
	OUT="${PATCH}/deb"; STAGE="${PATCH}/stage"; CFG="${CFG_OPT:-${PATCH}/Config}"
}

preflight() {
	step "1/8 预检"
	[[ -d "$PATCH" ]] || die "工作目录不存在: $PATCH"
	if (( EUID != 0 )); then
		if (( CHECK )); then warn "非 root（--check 继续）"; else die "请用 root 运行"; fi
	fi
	log "目录=$PATCH 架构=$ARCH 并行=$JOBS 配置=$CFG"
	local c miss=()
	for c in "${NEED[@]}"; do command -v "$c" >/dev/null 2>&1 || miss+=("$c"); done
	if (( ${#miss[@]} )); then warn "缺失命令: ${miss[*]}"; else log "关键命令齐全"; fi
}

install_deps() { step "2/8 安装依赖"; run apt-get update; run apt-get install -y --no-install-recommends "${DEPS[@]}"; }
verify() {
	step "3/8 依赖复检"
	local c
	for c in "${NEED[@]}"; do command -v "$c" >/dev/null 2>&1 || die "仍缺命令: $c"; done
	log "复检通过（dpkg-dev / debhelper / fakeroot 就绪）"
}

prepare() {
	mkdir -p "$OUT" "$STAGE"; rm -rf "$STAGE"; mkdir -p "$STAGE"
	if (( CLEAN )); then log "清理 deb/ 旧包"; rm -f "${OUT}"/linux-*.deb; fi
}

resolve() {
	step "4/8 解析源码版本"
	if [[ -n "$LINUX" && -n "$FW" ]]; then log "使用命令行指定版本"; return 0; fi
	if (( ! LOCAL )); then
		local idx s v
		idx="$(curl -fsSL --max-time 30 "$MIRROR/" || true)"
		if [[ -n "$idx" && "$idx" != *JavaScript* && "$idx" != *正在验证* ]]; then
			s="$(printf '%s' "$idx" | grep -oE 'v[0-9]+\.x/' | sort -Vru | head -2 || true)"
			if [[ -n "$s" ]]; then
				if [[ -z "$LINUX" ]]; then
					LINUX="$(for v in $s; do curl -fsSL --max-time 30 "$MIRROR/$v" || true; done \
						| grep -oE 'linux-[0-9]+\.[0-9]+\.[0-9]+\.tar\.(xz|gz)' | sort -Vr | head -1 || true)"
				fi
				if [[ -z "$FW" ]]; then
					FW="$(curl -fsSL --max-time 30 "$MIRROR/firmware/" \
						| grep -oE 'linux-firmware-[0-9]+\.tar\.(xz|gz)' | sort -Vr | head -1 || true)"
				fi
			fi
		else warn "镜像为验证页/空响应，改用本地归档"; fi
	fi
	local c
	if [[ -z "$LINUX" ]]; then
		c="$(ls -1 "$PATCH"/linux-[0-9]*.tar.* 2>/dev/null | sort -Vr | head -1 || true)"
		if [[ -n "$c" ]]; then LINUX="$(basename "$c")"; fi
	fi
	if [[ -z "$FW" ]]; then
		c="$(ls -1 "$PATCH"/linux-firmware-*.tar.* 2>/dev/null | sort -Vr | head -1 || true)"
		if [[ -n "$c" ]]; then FW="$(basename "$c")"; fi
	fi
	if [[ -z "$LINUX" || -z "$FW" ]]; then warn "未解析到内核/固件归档"; return 1; fi
	log "Linux=$LINUX  Firmware=$FW"
}

fetch_one() {
	local n="$1" u="$2" d="$PATCH/$1"
	if [[ -s "$d" ]] && tar -tf "$d" >/dev/null 2>&1; then log "复用有效归档: $n"; return 0; fi
	log "下载: $u"
	"${ARIA[@]}" -d "$PATCH" -o "$n" "$u" || die "下载失败: $u"
	tar -tf "$d" >/dev/null 2>&1 || die "归档不可解析: $d"
}
fetch() {
	step "5/8 下载并校验归档"
	local m="${LINUX#linux-}"; m="${m%%.*}"
	fetch_one "$LINUX" "$MIRROR/v$m.x/$LINUX"
	fetch_one "$FW" "$MIRROR/firmware/$FW"
}

extract() {
	step "6/8 解压内核源码"
	tar -xf "$PATCH/$LINUX" -C "$PATCH"
	SRC="$PATCH/${LINUX%.tar.*}"
	[[ -d "$SRC" ]] || die "未找到源码目录: $SRC"
}

# 融合点 A：发行版 config 基线。defconfig 只开极少模块，换成在跑内核的完整 config。
configure() {
	step "6/8 配置（发行版基线 + Config 片段）"
	cd "$SRC"
	run make mrproper
	local base="/boot/config-$(uname -r)"
	if [[ -s "$base" ]]; then
		cp "$base" .config
		# vanilla 源码没有 Debian 签名密钥；关 DEBUG_INFO 省时间/空间
		sed -i \
			-e 's|^CONFIG_SYSTEM_TRUSTED_KEYS=.*|CONFIG_SYSTEM_TRUSTED_KEYS=""|' \
			-e 's|^CONFIG_SYSTEM_REVOCATION_KEYS=.*|CONFIG_SYSTEM_REVOCATION_KEYS=""|' \
			-e 's|^CONFIG_MODULE_SIG_KEY=.*|CONFIG_MODULE_SIG_KEY=""|' \
			-e 's|^CONFIG_DEBUG_INFO=y|# CONFIG_DEBUG_INFO is not set|' \
			-e 's|^CONFIG_DEBUG_INFO_BTF=y|# CONFIG_DEBUG_INFO_BTF is not set|' .config
		run make olddefconfig
		log "基线: $base（已清签名密钥 / 关 DEBUG_INFO）"
	else
		warn "无 $base，回退 defconfig（极简内核，模块少）"
		run make defconfig
	fi
	if [[ -s "$CFG" ]]; then
		cp .config .config.base
		run scripts/kconfig/merge_config.sh -m .config.base "$CFG"
		run make olddefconfig
		rm -f .config.base
		log "叠加片段: $CFG"
	fi
}

# 融合点 B：mkdebian 写死 debhelper-compat (=N)，而内核 debian/rules 不用 dh。
# 只跳过 Build-Depends 元数据校验，不改 build/rules 参数，产物不变。
shim() {
	step "7a/8 注入 dpkg-buildpackage -d"
	local b="$STAGE/bin"; mkdir -p "$b"
	printf '#!/bin/sh\nexec %q -d "$@"\n' "$BP" > "$b/dpkg-buildpackage"
	chmod 0755 "$b/dpkg-buildpackage"
	export PATH="$b:$PATH" DEBEMAIL="${DEBEMAIL:-root@kali.local}" DEBFULLNAME="${DEBFULLNAME:-root}"
	log "真实路径=$BP；仅跳过 Build-Depends 校验"
}

build() {
	step "7/8 make bindeb-pkg"
	cd "$SRC"; shim
	log "kernelrelease=$(make kernelrelease) jobs=$JOBS"
	make -j"$JOBS" bindeb-pkg
	local -a i h l
	i=( "$PATCH"/linux-image-*.deb ); h=( "$PATCH"/linux-headers-*.deb ); l=( "$PATCH"/linux-libc-dev_*.deb )
	(( ${#i[@]} )) || die "未生成 linux-image-*.deb"
	(( ${#h[@]} )) || die "未生成 linux-headers-*.deb"
	mv -f "${i[@]}" "${h[@]}" "${l[@]}" "$OUT/"
	log "收集: image=${#i[@]} headers=${#h[@]} libc-dev=${#l[@]}"
}

firmware() {
	step "7b/8 打包固件"
	cd "$PATCH"
	FWDIR="$PATCH/${FW%.tar.*}"
	if [[ ! -d "$FWDIR" ]]; then tar -xf "$PATCH/$FW" -C "$PATCH"; fi
	[[ -d "$FWDIR" ]] || die "未找到固件目录: $FWDIR"
	local s="$STAGE/linux-firmware" v="${FW%.tar.*}"; v="${v#linux-firmware-}"
	rm -rf "$s"; mkdir -p "$s/lib/firmware" "$s/DEBIAN"
	cp -a "$FWDIR/." "$s/lib/firmware/"
	rm -f "$s/lib/firmware"/{WHENCE,*.sh,LICEN*,README*,Makefile*,configure*,COPYING*,GPL*} 2>/dev/null || true
	rm -rf "$s/lib/firmware/.git" "$s/lib/firmware/.github"
	cat > "$s/DEBIAN/control" <<EOF
Package: linux-firmware
Version: ${v}-${STAMP}
Section: kernel
Priority: optional
Architecture: ${ARCH}
Maintainer: Forget-Dust <forget-dust@localhost>
Depends: linux-base
Description: Linux firmware blobs ${v}
EOF
	chmod 0755 "$s/DEBIAN"; chmod 0644 "$s/DEBIAN/control"
	run fakeroot dpkg-deb -b "$s" "$OUT/linux-firmware_${v}-${STAMP}_${ARCH}.deb"
}

fallback() {
	step "回退：收集 deepin 预编译 deb"
	local base sec pat html n d got=0
	for base in "${BASES[@]}"; do
		for sec in linux linux-upstream linux-deepin-hwe linux-deepin-latest linux-base linux-firmware; do
			html="$(curl -fsSL --max-time 30 "$base/$sec/" 2>/dev/null || true)"
			[[ -n "$html" ]] || continue
			for pat in linux-image- linux-headers- linux-base linux-firmware; do
				n="$(printf '%s' "$html" | grep -oE 'href="[^"]+\.deb"' | cut -d'"' -f2 \
					| grep -v / | grep -E "^$pat" | grep -v -- '-dbg_' \
					| grep -E "_(${ARCH}|all)\.deb$" | sort -Vr | head -1 || true)"
				[[ -n "$n" ]] || continue
				d="$OUT/$n"
				if [[ -s "$d" ]] && dpkg-deb -f "$d" Package >/dev/null 2>&1; then got=$((got+1)); continue; fi
				if "${ARIA[@]}" -d "$OUT" -o "$n" "$base/$sec/$n" && dpkg-deb -f "$d" Package >/dev/null 2>&1; then
					log "collected: $n"; got=$((got+1))
				else warn "跳过无效包: $n"; rm -f "$d"; fi
			done
		done
	done
	log "共 $got 个有效 deb"
}

report() {
	step "8/8 产物校验"
	local f n=0 v h list="$STAGE/headers.list"
	for f in "$OUT"/*.deb; do
		[[ -s "$f" ]] || continue
		v="$(dpkg-deb -f "$f" Version 2>/dev/null || printf '?')"
		printf '  %-58s %s\n' "$(basename "$f")" "$v"; n=$((n+1))
	done
	(( n )) || die "deb/ 无可用包"
	local -a hs=( "$OUT"/linux-headers-*.deb )
	(( ${#hs[@]} )) || die "缺少 linux-headers-*.deb，请勿安装"
	h="${hs[0]}"
	dpkg-deb -c "$h" > "$list" 2>/dev/null || true
	if grep -q 'lib/modules/.*/build/Makefile' "$list"; then
		log "校验通过：${n} 个 deb，headers 含 build/Makefile"
	else warn "headers 未检出 build/Makefile，可能无法编译外部模块"; fi
	log "安装: dpkg -i $OUT/linux-image-*.deb $OUT/linux-headers-*.deb"
}

cleanup() {
	local rc=$?; trap - EXIT
	if (( ! KEEP )); then
		[[ -n "$STAGE" && -d "$STAGE" ]] && rm -rf -- "$STAGE" || true
		[[ -n "$SRC" && -d "$SRC" ]] && rm -rf -- "$SRC" || true
		[[ -n "$FWDIR" && -d "$FWDIR" ]] && rm -rf -- "$FWDIR" || true
	else log "保留中间目录(--keep)"; fi
	exit "$rc"
}
trap cleanup EXIT; trap 'exit 130' INT; trap 'exit 143' TERM

main() {
	parse_args "$@"; preflight
	if (( CHECK )); then log "预检完成"; return 0; fi
	install_deps; verify; prepare
	if (( FB )); then fallback
	elif resolve; then fetch; extract; configure; build; firmware
	else warn "解析失败，转回退分支"; fallback; fi
	report
}
main "$@"