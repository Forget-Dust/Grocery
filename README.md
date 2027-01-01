# Grocery

## 目录结构

```
Grocery/
├── .gitattributes                  Git 行尾归一化（* text=auto）
├── README.md                       本文件
├── Description.txt                 个人环境命令速查
├── .github/
│   └── bin/Mkmaciso               macOS 安装器 ISO/DMG 构建脚本
│   └── workflows/                  5 个工作流，文件名与 name 一致
├── Openwrt/
│   ├── Openwrt_Install_Packages.sh  设备端安装 ipk/apk
│   ├── luci-app-gately/             LuCI 应用包源码
│   └── luci-app-lucky/
├── Docker/
│   ├── Compose/Diy.yaml
│   ├── Dockerfile/Debian-Systemd
│   └── Files/                      ForgetDust-Ads-Rule.txt、Libretv.json
└── Linux/
    ├── Kernel_Config/Config-Wujie15x
    └── Scripts/                    7 个构建/初始化/巡检脚本
```

## 工作流一览

均为 `workflow_dispatch` 手动触发。

| 工作流 | 作用 | 输入 |
|---|---|---|
| Build Docker Images | 构建镜像，按需推送 `ghcr.io/forget-dust/grocery` | `dockerfile`、`platforms`、`tag`、`push_image`、`registry_token` |
| Run Script | 执行指定脚本，产物上传 artifact 并发布 Release | `script`(必填)、`interpreter`、`sudo`、`allow_overwrite`、`release` |
| Clean Old Workflows&Releases | 清理历史运行记录（保留 1 条）与旧 Release（保留 10 个） | 无 |
| Build Openwrt Packages | 用官方 OpenWrt SDK action 构建 ipk/apk；项目由 `Openwrt/luci-app-*/Makefile` 自动发现 | `project`、`version`、`arch`、`content`、`format`、`publish` |
| Build MacOS Images | 按 `build_type` 构建完整安装器、Recovery 镜像或两者 | `build_type`、`macos_version`、`image_format`、`exact_version` |

## 约定

- **新增 OpenWrt 项目**：在 `Openwrt/` 下放 `luci-app-<name>/Makefile`，含 `<NAME>_VERSION?=latest` 与 `<NAME>_REPO:=owner/repo`，无需改工作流。
- **镜像格式**：`image_format` 同时作用于 installer 与 recovery；`iso` 供虚拟机，`dmg` 供写盘。产物文件名只以所选格式结尾（`.iso` / `.dmg`），不附加其他后缀。
- **Run Script 产物**：`out` 目录里只有 1 个文件时直接以文件名上传（`archive: false`，artifact 名即文件名）；多个文件时打包为 `<脚本名>-<hash>`，具体文件清单与大小写在 job summary。
- 全部 actions 运行于 Node.js 24。
