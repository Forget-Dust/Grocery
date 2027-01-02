include $(TOPDIR)/rules.mk

PKG_NAME:=luci-app-gately
PKG_VERSION:=0.1.0
PKG_RELEASE:=1
GATELY_VERSION?=latest
GATELY_REPO:=wangwanjie/gately

LUCI_TITLE:=LuCI Support for Gately
LUCI_DEPENDS:=+luci-base +gately
LUCI_PKGARCH:=all

# CI evaluates _TARBALL with ARCH:=<goarch>; in the SDK ARCH_PACKAGES holds the same value.
GATELY_TARGET_ARCH:=$(if $(ARCH_PACKAGES),$(ARCH_PACKAGES),$(ARCH))
GATELY_GOARCH:=$(if $(filter x86_64,$(GATELY_TARGET_ARCH)),amd64,$(if $(filter aarch64%,$(GATELY_TARGET_ARCH)),arm64,$(if $(filter arm%,$(GATELY_TARGET_ARCH)),arm,$(if $(filter mipsel%,$(GATELY_TARGET_ARCH)),mipsle,$(if $(filter mips%,$(GATELY_TARGET_ARCH)),mips,$(GATELY_TARGET_ARCH))))))
GATELY_TARBALL:=gately_v$(GATELY_VERSION)_linux_$(GATELY_GOARCH).tar.gz
GATELY_URL:=https://github.com/wangwanjie/gately/releases/download/v$(GATELY_VERSION)/$(GATELY_TARBALL)
# Evaluated by the workflow prefetch step (make print VAR=<NAME>_URL); never fetched inside the SDK.

define Build/Prepare/luci-app-gately
	mkdir -p $(PKG_BUILD_DIR)/usr/bin
	[ -f $(PKG_BUILD_DIR)/$(GATELY_TARBALL) ] || \
		{ cp /feed/.sdk/tarballs/$(GATELY_TARBALL) $(PKG_BUILD_DIR)/ || \
		{ echo "::error::core tarball $(GATELY_TARBALL) not prefetched"; exit 1; }; }
	tar -xzf $(PKG_BUILD_DIR)/$(GATELY_TARBALL) -C $(PKG_BUILD_DIR)/usr/bin || exit 1
	chmod +x $(PKG_BUILD_DIR)/usr/bin/gately
	rm -rf $(PKG_BUILD_DIR)/root/etc
endef

define Package/gately
  SECTION:=net
  CATEGORY:=Network
  TITLE:=Gately core
  VERSION:=$(GATELY_VERSION)
  PKGARCH:=$(ARCH_PACKAGES)
  DEPENDS:=+ca-bundle
endef

define Package/gately/conffiles
/etc/config/gately
endef

define Package/gately/install
	$(INSTALL_DIR) $(1)/usr/bin $(1)/etc/init.d $(1)/etc/config $(1)/etc/uci-defaults $(1)/usr/lib/upgrade/keep.d
	$(INSTALL_BIN) $(PKG_BUILD_DIR)/usr/bin/gately $(1)/usr/bin/gately
	$(INSTALL_BIN) $(CURDIR)/root/etc/init.d/gately $(1)/etc/init.d/gately
	$(INSTALL_BIN) $(CURDIR)/root/etc/uci-defaults/luci-app-gately $(1)/etc/uci-defaults/luci-app-gately
	$(INSTALL_CONF) $(CURDIR)/root/etc/config/gately $(1)/etc/config/gately
	$(INSTALL_DATA) $(CURDIR)/root/usr/lib/upgrade/keep.d/gately $(1)/usr/lib/upgrade/keep.d/gately
endef

define Package/luci-app-gately/postinst
[ -n "$${IPKG_INSTROOT}" ] || {
	rm -f /tmp/luci-indexcache.*; rm -rf /tmp/luci-modulecache/
	chmod 644 /usr/share/rpcd/ucode/luci.gately
	/etc/init.d/rpcd reload 2>/dev/null
	CONFDIR=/etc/gately
	if [ -x /etc/init.d/gately ] && [ -f "$$CONFDIR/gately.json" ]; then
		port=$$(jsonfilter -i "$$CONFDIR/gately.json" -e '@.listen' 2>/dev/null | sed 's/.*://')
		case "$$port" in ''|*[!0-9]*) ;; *)
			[ "$$(uci -q get gately.main.port)" = "$$port" ] || { uci -q set gately.main.port="$$port"; uci -q commit gately; }
		;; esac
	fi
	exit 0
}
endef

include $(TOPDIR)/feeds/luci/luci.mk
$(eval $(call BuildPackage,gately))
