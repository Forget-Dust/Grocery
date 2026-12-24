# Grocery

## 目录结构

```
Grocery/
├── .Gitattributes                 Git 行尾归一化配置（须在仓库根才生效）
├── README.md                      本文件：目录与工作流导航
├── Description.txt                个人环境命令速查（fnos / openwrt / pve / armbian / bash / getip）
├── .github/
│   ├── bin/Mkmaciso               macOS 安装器 ISO/DMG 构建脚本
│   └── workflows/                 5 个工作流，文件名与 name 一致
│       ├── Build Docker Images.yaml
│       ├── Run Script.yml
│       ├── Clean Old Workflows&Releases.yml
│       ├── Build Openwrt Lucky Packages.yml
│       └── Build MacOS Images.yml
├── Openwrt/
│   ├── Openwrt_Install_Packages.sh  设备端安装 ipk/apk 包的脚本
│   └── luci-app-lucky/            LuCI 应用包源码（Makefile + htdocs + root）
├── Docker/
│   ├── Compose/Diy.yaml           docker compose 服务清单（watchtower/openlist/lucky/1panel…）
│   ├── Dockerfile/Debian-Systemd  构建镜像用的 Dockerfile
│   └── Files/
│       ├── ForgetDust-Ads-Rule.txt
│       └── Libretv.json
└── Linux/
    ├── Kernel_Config/Config-Wujie15x
    └── Scripts/                   7 个构建/初始化/巡检脚本
```

## 工作流一览

| 工作流 | 来源 | 作用 | 输入 | 关键本地路径 |
|---|---|---|---|---|
| Build Docker Images | Grocery | 构建镜像，按需推送到 `ghcr.io/forget-dust/grocery`（`push_image` 默认关闭） | `dockerfile`、`platforms`、`tag`、`push_image`、`registry_token`(GITHUB_TOKEN/CR_PAT) | `Docker/Dockerfile`（`file` 默认值）；构建上下文固定 `Docker` |
| Run Script | Grocery | 执行指定脚本，产物上传 artifact 并发布 Release | `script`(必填)、`interpreter`、`sudo`、`allow_overwrite`、`release` | 运行时由 `script` 输入指定 |
| Clean Old Workflows&Releases | Grocery | 清理历史运行记录（保留 1 条）与旧 Release（保留 10 个） | 无 | — |
| Build Openwrt Lucky Packages | luci-app-lucky | 用 OpenWrt SDK 构建 `luci-app-lucky` / `lucky` 的 ipk、apk | `variant`、`version`、`arch`、`content`、`format`、`publish` | `Openwrt/luci-app-lucky/Makefile` |
| Build MacOS Images | macos-iso-builder | 一个入口，按 `build_type` 构建完整安装器 ISO/DMG、Recovery ISO 或两者 | `build_type`(Installer/Recovery/Both)、`macos_version`(Big Sur 11 ~ Tahoe)、`image_format`(仅 Installer)、`exact_version`(仅 Installer) | `.github/bin/Mkmaciso`；Recovery 分支仅用远端 `macrecovery.py` |
