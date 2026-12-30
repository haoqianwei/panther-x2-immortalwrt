# 使用 ImageBuilder 打包固件

本项目只运行黑豹 X2 专用 ImageBuilder。工具包缺失、校验失败或软件包不兼容时，构建会停止，不会转入源码编译或第三方底包拼接。

## 快速开始

项目已在 `config/versions.env` 中锁定 [Panther X2 ImageBuilder](https://github.com/haoqianwei/panther-x2-imagebuilder/releases) 的标签和 SHA256。在本项目的 Actions 中运行 **Build Panther X2 ImmortalWrt Firmware**，填写管理地址和网关。两者必须是同一 /24 下不同的主机地址。**在 `main` 分支运行会自动公开发布固件。**

升级工具包时，从同一份 ImageBuilder Release 取标签和 `sha256sums.txt` 中 `imagebuilder.tar.zst` 的 SHA256，更新 `config/versions.env` 的 `IB_TAG` 和 `IB_SHA256`。构建会从工具包内的 `versions.env` 读取上游版本、提交和内核版本。

## 日常更新

| 要修改的内容 | 操作 |
|---|---|
| 网络参数、首次启动和运维脚本 | 修改 `files/` 下的对应文件 |
| 添加或移除可用的软件包 | 编辑 `config/panther-x2.config`，每行写一个包名。排除默认包时在名称前加减号，例如 `-dnsmasq` |
| OpenClash | 更新 `OPENCLASH_TAG` 和官方 Release 中 APK 的 `OPENCLASH_SHA256` |
| mihomo | 更新 `MIHOMO_VER` 和官方 Release 中 Linux ARM64 压缩包的 `MIHOMO_SHA256` |
| 内核、设备树、U-Boot 或板级 kmod | 在 ImageBuilder 项目更新并重新发布工具包，再更新本项目的 `IB_TAG` 和 `IB_SHA256` |

不要混用不同内核 ABI 的 kmod。工具包内置匹配内核、驱动、部分运行库与 `autocore`；LuCI、中文语言包、`dnsmasq-full` 和常规用户态软件从对应版本的 ImmortalWrt 官方 `aarch64_generic` 软件源联网安装。在线软件版本可能变化，以构建产物中的 `manifest.txt` 为准。

OpenClash 从作者的 GitHub Release 下载。脚本校验 SHA256 后，用本次构建的临时密钥签名，再通过 `PACKAGES` 传入 APK 文件路径，避免误选 LuCI 源里的同名包。临时私钥随工作目录清理。

构建镜像时，脚本校验 ARM64 mihomo 压缩包的 SHA256，解压至 `/etc/openclash/core/clash_meta`，并校验可执行权限与 64 位小端 AArch64 ELF 头。仅检查软件包时跳过核心下载。

## 本地打包

使用 Ubuntu 24.04 x86_64。仅安装依赖需要 sudo。在仓库根目录运行以下命令：

```bash
bash scripts/dependencies.sh
python3 -m unittest discover -s tests -v
LAN_IP=192.168.1.250 LAN_GW=192.168.1.1 bash scripts/build.sh
```

只想验证选包时，运行 `bash scripts/build.sh --check-packages`。它会联网执行 `make manifest`，在临时目录校验选包、内核 ABI 和 OpenClash 版本，不生成镜像或改动 `out/`。

每次构建都在独立临时目录解压工具包。再次打包前请移走之前的 `out/`。

## 配置和输出

ImmortalWrt 和 Linux 版本由所选 ImageBuilder 决定。安装 kmod 前请核对内核 ABI。

### 软件包与网络

- 保留 `automount`，内置 `dnsmasq-full`、TProxy、TUN、`autocore`、`ethtool` 和磁盘扩容工具（`parted`、`partx-utils`、`resize2fs`、`e2fsprogs`、`lsblk`、`blkid`）。显式拒绝晶晨宝盒、FRP、Samba4、DDNS、ttyd、UPnP 等额外应用。
- 单网口 `eth0` 默认关闭 DHCPv4 和 DHCPv6 服务、RA、流卸载和 `odhcpd` 服务，清理未使用的 ULA 前缀，上游 DNS 为 `223.5.5.5`、`119.29.29.29`。
- `lan6` 通过 `@lan` 获取 IPv6 地址和默认路由，不请求下游前缀，不采用上游 DNS。对于 LAN 侧 IPv6 入站流量，基础防火墙预设仅放行必要的 DHCPv6、ICMPv6 和已建立连接的返回流量。OpenClash 启动后会调整规则，管理请使用 IPv4。
- 单网口旁路由默认关闭 IPv4 ICMP Redirect 和 FullCone，启用 LAN 地址伪装、BBR、`fq_codel` 和 TCP MTU 探测（`tcp_mtu_probing=1`），已建立 TCP 连接跟踪超时设为 3600 秒，Socket 缓冲上限为 7.5 MB，RFS 全局表与单队列流表统一为 4096，保留内核默认 TCP 窗口与慢启动策略。
- `files/etc/uci-defaults/zz-panther-openclash` 默认使用 Redir-Host，关闭路由本机代理（`router_self_proxy=0`）和无 WAN 口内网告警（`intranet_allowed=0`），不覆写 `geodata_loader`（`0`），启用 IPv6 代理、防火墙直转 DNS（`enable_redirect_dns=2`）、绕过服务器地址（`skip_proxy_address=1`）、域名嗅探和错峰的 Geo/CHNRoute 自动更新（周一 2–5 点）。
- `files/etc/openclash/custom/openclash_custom_overwrite.sh` 移除 OpenClash 自动注入的 Mihomo 内置 `ntp` 配置，统一由系统 `sysntpd` 对时。

### 调频与收包

- 黑豹 X2（RK3566）四核共享 `schedutil` 调频策略。
- 网络启动或重载时，`files/usr/libexec/platform/packet-steering.sh` 动态查找 `eth0` 中断号并绑定到 CPU3，RPS 默认使用 CPU1 和 CPU2（掩码 `6`），RFS 流表大小读取 `network.@globals[0].steering_flows`（默认 `4096`）。将 `steering_flows` 设为 `0` 可单独关闭 RFS；关闭数据包分流会同时关闭 RPS 和 RFS，保留中断绑定。

### 版本与产物

同一次 `make image PROFILE=panther_x2` 生成两个文件。构建脚本直接校验并复制原始产物，板级引导和升级逻辑由 ImageBuilder 提供。

- `*-ext4-emmc.img` 用于首装。校验主备 GPT、16 MiB 引导区后的 64 MiB FAT32 启动分区和默认 192 MiB ext4 根分区，并比对扇区 64 和 16384 处的 `idbloader.img` 与 `u-boot.itb`。
- `*-ext4-sysupgrade.tar` 用于升级。校验 `sysupgrade-panther_x2/` 下的 `CONTROL`、`kernel`（FAT32 启动分区）和 `root`（ext4 根分区）及其大小，用 `fwtool` 只读检查 `panther,x2` 设备元数据。
- 两份产物均检查 ext4 的 `resize_inode` / 保留 GDT 块映射（避免在线 `expand-rootfs` 触发内核 `reserve_backup_gdb` 报错），并用 `debugfs` 只读检查最终 ext4，逐一比对构建时注入的文件内容及所需执行权限，并确认 OpenClash 配置存在。
- `out/` 还含两份文件的 `sha256sums.txt`、实际安装清单、工具包配置、软件源、选包清单和版本信息。

## GitHub Actions

每次 Push 和 PR 都运行静态检查和单元测试。改动 `config/panther-x2.config`、`config/versions.env`、`scripts/build.sh`、`scripts/verify.py` 或 `.github/workflows/packages.yml` 时，额外运行 **Check ImageBuilder packages** 联网验证选包。

手动构建会将完整的 `out/` 上传为 `firmware` Artifact。仅 `main` 分支构建通过校验后自动发布 Release，重新校验并上传 `panther-x2-<tag>-ext4-emmc.img`、`panther-x2-<tag>-ext4-sysupgrade.tar` 和 `sha256sums.txt`。

标签包含工作流运行编号和重试次数，例如 `v25.12.3-r42.1`。本地构建默认使用 `v25.12.3-local`。
