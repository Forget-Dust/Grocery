## 目录结构

```
Grocery/
├── .gitattributes                  Git 行尾归一化（* text=auto）
├── README.md                       本文件
├── Description.txt                 个人环境命令速查
├── .github/
│   └── bin/Mkmaciso               macOS 安装器 ISO/DMG 构建脚本
│   └── workflows/                  7 个工作流，文件名与 name 一致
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
    └── Scripts/                    6 个构建/初始化/巡检脚本
```

## 工作流一览

均支持 `workflow_dispatch` 手动触发；`Fetch Openwrt SDK`（每日 00:00）与 `Clean Old Workflows`（每日 01:00）另带北京时间定时，`Build Openwrt Images` 在 `Fetch Openwrt SDK` 成功后自动构建。

| 工作流 | 作用 | 输入 |
|---|---|---|
| Build Docker Images | 构建镜像，按需推送 `ghcr.io/forget-dust/grocery` | `dockerfile`、`platforms`、`tag`、`push_image` |
| Run Script | 执行指定脚本，产物上传 artifact 并发布 Release | `script`(必填)、`interpreter`、`sudo`、`publish`、`allow_overwrite` |
| Clean Old Workflows | 清理已结束的历史运行记录，仅保留最新成功 1 条；运行中与排队中的不触碰 | 无 |
| Fetch Openwrt SDK | 按 `SDK_MATRIX` 拉取各组 SDK 与 ImageBuilder 归档、校验文件，版本取各分支最新正式版，官方+镜像站按行轮转均衡请求，发布到 `Fetch_Openwrt_SDK` | `publish`(默认 true)、`allow_overwrite`(默认 false) |
| Build Openwrt Images | 按 SDK 资产清单逐行并行用 ImageBuilder 构建固件，归档优先本仓库发行版、失败按行轮转请求官方+镜像站，发布到 `Build_Openwrt` | `publish`(默认 true)、`allow_overwrite`(默认 false) |
