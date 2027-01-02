#!/bin/bash
#set -euo pipefail

Init() {
	Work_Dir=$(pwd)
	Versions=(24 25)
	Targets=(x86/64 armsr/armv8)
	Releases_Url="https://mirrors.tuna.tsinghua.edu.cn/openwrt/releases"
	Sdk_Release_Tag="Fetch_Openwrt_SDK--06205639"
	Sdk_Mirrors="https://mirrors.cloud.tencent.com/openwrt/releases https://mirror.sjtu.edu.cn/openwrt/releases https://mirror.sustech.edu.cn/openwrt/releases https://downloads.cdn.openwrt.org/releases https://downloads.openwrt.org/releases"
	Third_Party_I18n="luci-i18n-argon-config-zh-cn luci-i18n-quickstart-zh-cn luci-i18n-diskman-zh-cn"
	Curl="curl -sfSL --retry 3 --retry-all-errors --retry-delay 5"; Make="make -j$(nproc)"; D=$(TZ='CST-8' date +%y.%m.%d)
	Download="aria2c -c -R -x 16 -s 16 -j 10 --file-allocation=none --check-certificate=false --max-tries=0 --retry-wait=5 --timeout=30 --connect-timeout=15 --lowest-speed-limit=1K --max-file-not-found=3 --auto-file-renaming=false --disable-ipv6 --min-split-size=4M"
	Online_Packages="luci luci-ssl luci-compat luci-i18n-base-zh-cn luci-i18n-package-manager-zh-cn luci-i18n-dockerman-zh-cn"
	Packages=(build-essential file libncurses-dev zlib1g-dev gawk git gettext libssl-dev xsltproc rsync wget unzip python3 zstd aria2)
	Third_Party_List="luci-theme-argon luci-app-quickstart quickstart luci-app-store luci-lib-xterm luci-lib-taskd taskd luci-app-diskman"
}

Download_Imagebuilder() {
	echo "====》Download Imagebuilder..."
	cd "${Work_Dir}"; ${Download} ${Releases_Url}/${Version}/targets/${Target}/${Imagebuilder}
}

Unpack_Imagebuilder() {
	echo "====》Unpack Imagebuilder..."
	rm -rf ${Imagebuilder%.tar.zst}; tar -axf ${Imagebuilder} || return 1; cd ${Imagebuilder%.tar.zst} || { echo "Directory not found"; exit 1; }
}

Dynamic_Custom() {
	echo "====》Dynamic Custom"
	mkdir -p files/etc/uci-defaults
	cat > files/etc/uci-defaults/98_Version << EOF && echo "	====》Version ${Version} ${D}"
#!/bin/sh
sed -i "s/^DISTRIB_REVISION=.*/DISTRIB_REVISION='${D}'/;s/^DISTRIB_DESCRIPTION=.*/DISTRIB_DESCRIPTION='OpenWrt ${Version}'/" /etc/openwrt_release
sed -i "s/^BUILD_ID=.*/BUILD_ID='${D}'/;s/^PRETTY_NAME=.*/PRETTY_NAME='OpenWrt ${Version}'/;s/^OPENWRT_RELEASE=.*/OPENWRT_RELEASE='OpenWrt ${Version} ${D}'/" /usr/lib/os-release
exit 0
EOF
	cat > files/etc/uci-defaults/99_Diy << 'EOF' && echo "	====》Network Dhcp"
#!/bin/sh
# ===== 重建网络 =====
uci -q delete network.lan
uci -q delete network.lan6
uci set network.lan='interface'
uci set network.lan6='interface'
uci set network.lan.proto='dhcp'
uci set network.lan6.proto='dhcpv6'
uci set network.lan.device='br-lan'
uci set network.lan6.device='br-lan'
uci commit && for svc in network; do service $svc restart; done
exit 0
EOF
	cat > files/etc/banner << EOF && echo "	====》Banner ${Version} ${D}"
  _______                     ________        __
 |       |.-----.-----.-----.|  |  |  |.----.|  |_
 |   -   ||  _  |  -__|     ||  |  |  ||   _||   _|
 |_______||   __|_____|__|__||________||__|  |____|
          |__| W I R E L E S S   F R E E D O M
 -----------------------------------------------------
 OpenWrt ${Version} ${D}
 -----------------------------------------------------
EOF
}

Compile_Third_Party_Packages() {
	local Sdk Cache="${Work_Dir}/.third_party_${Key}" Sdk_Dir="${Work_Dir}/.sdk_${Key}" Feed="${Work_Dir}/.feeds_${Version}" Old="$(pwd)" List Dir Id Arch Rel Tmp Src Ok; [[ -n "$(ls -A "${Cache}" 2>/dev/null)" ]] && return 0
	cd "${Work_Dir}" || return 1
	case "${Target}" in x86/64) Arch=x86_64 ;; armsr/armv8) Arch=aarch64_generic ;; *) Arch="" ;; esac
	Id="${Arch}_openwrt-${Version%.*}"; Ok=0; Tmp=".sdk_sums_${Key}"
	if [ -n "${Arch}" ] && [ -n "${GITHUB_REPOSITORY:-}" ]; then
		Rel="https://github.com/${GITHUB_REPOSITORY}/releases/download/${Sdk_Release_Tag}"
		if timeout 600 ${Download} -d "${Work_Dir}" -o "${Tmp}" "${Rel}/${Id}__sums"; then
			Sdk=$(awk -F'*' '/\*openwrt-sdk.*\.tar\.(xz|zst)$/{print $2; exit}' "${Tmp}")
			case "${Sdk}" in openwrt-sdk-${Version}-*) ;; *) Sdk="" ;; esac
			if [ -n "${Sdk}" ]; then
				rm -f "${Sdk}" "${Sdk}.aria2"
				timeout 600 ${Download} -d "${Work_Dir}" -o "${Sdk}" "${Rel}/${Id}__${Sdk}" && grep -F "*${Sdk}" "${Tmp}" | sha256sum -c - && Ok=1 && echo "====》SDK 来自仓库发行版: ${Id}__${Sdk}"
			fi
		fi
	fi
	rm -f "${Tmp}"
	if [ "${Ok}" = 0 ]; then
		Dir="${Work_Dir}/.dir_${Key}"
		for Src in ${Sdk_Mirrors} "${Releases_Url}"; do
			[[ -s "${Dir}" ]] || ${Curl} "${Src}/${Version}/targets/${Target}" > "${Dir}"
			Sdk=$(grep -oP 'href="\Kopenwrt-sdk[^"]+\.tar\.zst' "${Dir}" | head -1)
			[ -n "${Sdk}" ] || { rm -f "${Dir}"; continue; }
			rm -f "${Sdk}" "${Sdk}.aria2"
			timeout 600 ${Download} -d "${Work_Dir}" -o "${Sdk}" "${Src}/${Version}/targets/${Target}/${Sdk}" && { Ok=1; echo "====》SDK 来自镜像: ${Src}"; break; }
		done
	fi
	[[ "${Ok}" = 1 ]] || { echo "====》第三方包: SDK 获取失败，跳过"; cd "${Old}"; return 1; }
	mkdir -p "${Sdk_Dir}"; tar -axf "${Sdk}" --strip-components=1 -C "${Sdk_Dir}"; rm -f "${Sdk}"; cd "${Sdk_Dir}" || { cd "${Old}"; return 1; }
	echo -e "\nsrc-git kenzo https://github.com/kenzok8/small-package;main" >> feeds.conf.default; [[ -f "${Feed}/kenzo.index" ]] && cp -a "${Feed}/." feeds/ || { ./scripts/feeds update -a >feeds_update.log 2>&1 || tail -30 feeds_update.log; mkdir -p "${Feed}"; cp -a feeds/. "${Feed}/"; }
	[[ "${Target}" == "armsr/armv8" ]] && List=quickstart || List="${Third_Party_List}"; ./scripts/feeds install -d y -p kenzo ${List}; make defconfig; ${Make} $(printf 'package/feeds/kenzo/%s/compile ' ${List}); mkdir -p "${Cache}"; find bin -type f \( -name '*.ipk' -o -name '*.apk' \) -exec cp -f {} "${Cache}/" \; ; rm -rf "${Sdk_Dir}"; cd "${Old}"
}

Download_Third_Party_Packages() {
	Third_Party_Packages=""; local Ext Assets Url Pkg Base="${Work_Dir}/.third_party_${Version}_x86_64" Cache="${Work_Dir}/.third_party_${Key}"; [[ -f repositories.conf ]] && Ext=ipk || Ext=apk
	Compile_Third_Party_Packages || return 0; Assets=$(find "${Cache}" -type f -name "quickstart*.${Ext}" 2>/dev/null; find "${Base}" -type f -name "*.${Ext}" 2>/dev/null); [[ -z "${Assets}" ]] && { echo "====》第三方包: 编译产物为空，跳过"; return 0; }
	mkdir -p packages; for Pkg in $(printf '%s\n' ${Third_Party_List} ${Third_Party_I18n} | awk '{print length($0), $0}' | sort -nr | awk '{print $2}'); do Url=$(echo "${Assets}" | grep -E "/${Pkg}[^/]*\.${Ext}$" | head -1); [[ -n "${Url}" ]] && cp -f "${Url}" "packages/$(basename "${Url}")" && Third_Party_Packages+=" ${Pkg}" && echo "====》已加入本地源 packages/: ${Pkg}" || echo "====》${Pkg} 编译产物缺失，跳过"; done
}

Build_Image() {
	echo "====》Start Imagebuilder"
	Download_Third_Party_Packages; sed -i 's|downloads.openwrt.org|mirrors.tuna.tsinghua.edu.cn/openwrt|g' repositories*
	${Make} image ROOTFS_PARTSIZE=512 FILES="files" BIN_DIR="${Work_Dir}/out/" PACKAGES="${Online_Packages} ${Third_Party_Packages}"
}

Build() {
	rm -rf "${Work_Dir}/out"; mkdir -p "${Work_Dir}/out"
	echo "====》Install Packages..."; apt-get install -fy --fix-missing ${Packages[@]}
	Vers=$(${Curl} "${Releases_Url}" | grep -oP 'href="\K\d+\.\d+\.\d+'); for ver in "${Versions[@]}"; do Ver[$ver]=$(echo "${Vers}" | grep -E "^${ver}" | sort -V |tail -1); ( Version=${Ver[$ver]}; Target=x86/64; Key="${Version}_${Target//\//_}"; Compile_Third_Party_Packages ) & done; wait
	pids=(); rc=0
	for Target in "${Targets[@]}"; do ( for ver in "${Versions[@]}"; do Version=${Ver[$ver]}; Dir="${Work_Dir}/.dir_${Version}_${Target//\//_}"; [[ -s "${Dir}" ]] || ${Curl} "${Releases_Url}/${Version}/targets/${Target}" > "${Dir}" || exit 1; Imagebuilder=$(grep -oP 'href="\Kopenwrt-imagebuilder[^"]+\.tar\.zst' "${Dir}"); [[ -z "${Version}" || -z "${Imagebuilder}" ]] && { echo "====》[错误] 解析失败: ver=${ver} target=${Target}" >&2; exit 1; }; Key="${Version}_${Target//\//_}"
	echo "====》Start Build OpenWrt Image..."; Download_Imagebuilder || exit 1; Unpack_Imagebuilder || exit 1; Dynamic_Custom || exit 1; Build_Image || exit 1; echo "====》Build Completed!"; rm -rf ${Work_Dir}/${Imagebuilder%.tar.zst}; done ) & pids+=($!); done; for pid in "${pids[@]}"; do wait "$pid" || rc=1; done
	[[ ${rc} -eq 0 ]] || { echo "====》[错误] 构建失败，清空产物，禁止发布" >&2; rm -rf "${Work_Dir}/out"; exit 1; }
	find "${Work_Dir}/out" -maxdepth 1 -type f ! -name '*generic-squashfs-combined-efi.img.gz' -delete
}

Init; Build
