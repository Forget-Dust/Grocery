include $(TOPDIR)/rules.mk

PKG_NAME:=luci-app-lucky
PKG_VERSION:=3.0.3
PKG_RELEASE:=15

LUCKY_VERSION?=2.27.2
LUCKY_VARIANT?=lucky_docker

LUCI_TITLE:=LuCI Support for Lucky
LUCI_DEPENDS:=+luci-base +lucky
LUCI_PKGARCH:=all

LUCKY_SUFFIX:=$(if $(filter lucky,$(LUCKY_VARIANT)),,_$(LUCKY_VARIANT))
LUCKY_TARBALL:=lucky_$(LUCKY_VERSION)_Linux_$(patsubst aarch64,arm64,$(ARCH))$(LUCKY_SUFFIX).tar.gz
LUCKY_URL:=https://release.66666.host/v$(LUCKY_VERSION)/$(LUCKY_VERSION)_$(LUCKY_VARIANT)/$(LUCKY_TARBALL)

define Build/Prepare/luci-app-lucky
	mkdir -p $(PKG_BUILD_DIR)/usr/bin
	[ -f $(PKG_BUILD_DIR)/$(LUCKY_TARBALL) ] || wget \
		$(LUCKY_URL) -O $(PKG_BUILD_DIR)/$(LUCKY_TARBALL)
	tar -xzf $(PKG_BUILD_DIR)/$(LUCKY_TARBALL) -C $(PKG_BUILD_DIR)/usr/bin || exit 1
	rm -f $(PKG_BUILD_DIR)/root/etc/config/lucky \
		$(PKG_BUILD_DIR)/root/etc/init.d/lucky \
		$(PKG_BUILD_DIR)/root/etc/uci-defaults/luci-app-lucky
	rmdir $(PKG_BUILD_DIR)/root/etc/config \
		$(PKG_BUILD_DIR)/root/etc/init.d \
		$(PKG_BUILD_DIR)/root/etc/uci-defaults \
		$(PKG_BUILD_DIR)/root/etc 2>/dev/null || :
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
	rm -f /tmp/luci-indexcache.*
	rm -rf /tmp/luci-modulecache/
	/etc/init.d/rpcd reload 2>/dev/null
	[ -f /etc/uci-defaults/luci-app-lucky-sync ] && {
		/etc/uci-defaults/luci-app-lucky-sync
		rm -f /etc/uci-defaults/luci-app-lucky-sync
	}
	exit 0
}
endef

include $(TOPDIR)/feeds/luci/luci.mk

$(eval $(call BuildPackage,lucky))
