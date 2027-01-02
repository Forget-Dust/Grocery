include $(TOPDIR)/rules.mk

PKG_NAME:=luci-app-lucky
PKG_VERSION:=3.0.3
PKG_RELEASE:=15
LUCKY_VERSION?=latest
LUCKY_VARIANT?=lucky
LUCKY_REPO:=gdy666/lucky

LUCI_TITLE:=LuCI Support for Lucky
LUCI_DEPENDS:=+luci-base +lucky
LUCI_PKGARCH:=all

LUCKY_SUFFIX:=$(if $(filter lucky,$(LUCKY_VARIANT)),,_$(LUCKY_VARIANT))
# CI evaluates _TARBALL with ARCH:=<goarch>; in the SDK ARCH_PACKAGES holds the same value.
LUCKY_TARGET_ARCH:=$(if $(ARCH_PACKAGES),$(ARCH_PACKAGES),$(ARCH))
LUCKY_UPSTREAM_ARCH:=$(if $(filter aarch64%,$(LUCKY_TARGET_ARCH)),arm64,$(if $(filter arm%,$(LUCKY_TARGET_ARCH)),armv7,$(if $(filter mipsel%,$(LUCKY_TARGET_ARCH)),mipsle_softfloat,$(if $(filter mips%,$(LUCKY_TARGET_ARCH)),mips_softfloat,$(LUCKY_TARGET_ARCH)))))
LUCKY_TARBALL:=lucky_$(LUCKY_VERSION)_Linux_$(LUCKY_UPSTREAM_ARCH)$(LUCKY_SUFFIX).tar.gz
LUCKY_URL:=https://github.com/gdy666/lucky/releases/download/v$(LUCKY_VERSION)/$(LUCKY_TARBALL)
# Evaluated by the workflow prefetch step (make print VAR=<NAME>_URL); never fetched inside the SDK.

define Build/Prepare/luci-app-lucky
	mkdir -p $(PKG_BUILD_DIR)/usr/bin
	[ -f $(PKG_BUILD_DIR)/$(LUCKY_TARBALL) ] || \
		{ cp /feed/.sdk/tarballs/$(LUCKY_TARBALL) $(PKG_BUILD_DIR)/ || \
		{ echo "::error::core tarball $(LUCKY_TARBALL) not prefetched"; exit 1; }; }
	tar -xzf $(PKG_BUILD_DIR)/$(LUCKY_TARBALL) -C $(PKG_BUILD_DIR)/usr/bin || exit 1
	rm -rf $(PKG_BUILD_DIR)/root/etc
endef

define Package/lucky
  SECTION:=net
  CATEGORY:=Network
  TITLE:=Lucky core ($(LUCKY_VARIANT) $(LUCKY_VERSION))
  VERSION:=$(LUCKY_VERSION)
  PKGARCH:=$(ARCH_PACKAGES)
endef

define Package/lucky/conffiles
/etc/config/lucky
/etc/lucky/*
endef

define Package/lucky/install
	$(INSTALL_DIR) $(1)/usr/bin $(1)/etc/init.d $(1)/etc/config $(1)/etc/uci-defaults $(1)/usr/share/lucky
	$(INSTALL_BIN) $(PKG_BUILD_DIR)/usr/bin/lucky $(1)/usr/bin/lucky
	$(INSTALL_BIN) $(CURDIR)/root/etc/init.d/lucky $(1)/etc/init.d/lucky
	$(INSTALL_BIN) $(CURDIR)/root/etc/uci-defaults/luci-app-lucky $(1)/etc/uci-defaults/luci-app-lucky
	$(INSTALL_CONF) $(CURDIR)/root/etc/config/lucky $(1)/etc/config/lucky
	printf '%s\n' '$(LUCKY_VARIANT)' > $(1)/usr/share/lucky/variant
endef

define Package/luci-app-lucky/postinst
[ -n "$${IPKG_INSTROOT}" ] || {
	rm -f /tmp/luci-indexcache.*; rm -rf /tmp/luci-modulecache/
	/etc/init.d/rpcd reload 2>/dev/null
	[ -x /etc/init.d/lucky ] && /etc/init.d/lucky restart >/dev/null 2>&1
	exit 0
}
endef

include $(TOPDIR)/feeds/luci/luci.mk
$(eval $(call BuildPackage,lucky))
