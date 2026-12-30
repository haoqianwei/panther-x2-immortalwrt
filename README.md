# 黑豹 Panther X2 (RK3566) · ImmortalWrt + OpenClash

基于 **ImmortalWrt 25.12.3**，内置中文 LuCI、OpenClash 和 ARM64 版 mihomo，预设 **Redir-Host + 规则模式**。

[下载固件](https://github.com/haoqianwei/panther-x2-immortalwrt/releases) · [刷机指南](docs/flashing.md) · [硬件记录](docs/compatibility.md) · [自定义构建](docs/building.md)

- **国内分流**。中国大陆 IP 默认直连，GeoIP、GeoSite 和 CHNRoute 数据自动错峰更新。
- **RK3566 四核调优**。采用 `schedutil` 调频，网卡中断绑定 CPU3，单队列 RPS/RFS 分配至 CPU1 和 CPU2。
- **单网口旁路由**。支持原生 IPv6 出站和 IPv6 代理节点。默认启用 LAN 地址伪装，关闭 DHCP 服务和 IPv6 路由通告，由主路由统一分配地址。

自定义固件统一使用[黑豹 X2 专用 ImageBuilder](https://github.com/haoqianwei/panther-x2-imagebuilder)。更新软件和配置请看[打包指南](docs/building.md)。

## 下载与刷机

在 [Releases](https://github.com/haoqianwei/panther-x2-immortalwrt/releases) 选择下表中的文件，下载同一版本的 `sha256sums.txt` 并[校验下载](docs/flashing.md#校验下载)。

| 用途 | 下载文件 | 操作 |
|---|---|---|
| 首次安装或重装 | `*-ext4-emmc.img` | 用 balenaEtcher [写入备用 TF 卡](docs/flashing.md#tf-卡写入)，验证后可[写入 eMMC](docs/flashing.md#写入-emmc) |
| 已支持本格式的 Panther X2 系统升级 | `*-ext4-sysupgrade.tar` | 在 [LuCI 备份与升级](docs/flashing.md#在线升级) 上传完整升级包 |

**首装会覆盖目标盘的引导、GPT 和数据。** 镜像含 64 MiB FAT32 启动分区和 192 MiB ext4 根分区，可手动[扩容](docs/flashing.md#扩容)。请勿将整盘镜像用于在线升级。

在线升级只更新当前启动盘的两个分区，保留引导程序、GPT 和已扩容的分区大小。旧版 ophub/Btrfs 系统请按首次安装操作。

## 首次登录

用网线直连电脑和黑豹 X2。固件默认关闭 DHCP，请临时将电脑有线网卡设为 `192.168.1.10`，子网掩码填 `255.255.255.0`，网关留空。

| 管理页面 | 用户名 | 初始密码 | 主路由网关 |
|---|---|---|---|
| [192.168.1.250](http://192.168.1.250) | `root` | `password` | `192.168.1.1` |

登录后请立即修改默认密码。自定义地址和网关见 Release 说明或 `out/build-info.json`。**若局域网内已有设备（如玩客云）占用 `192.168.1.250`，构建时请指定其他空闲地址，或在直连时修改 LAN IP。**

<details>
<summary>主路由地址不同，或默认地址已被占用？</summary>

在 LuCI 的 **网络 → 接口 → LAN → 编辑** 中，为黑豹 X2 选择一个与主路由同网段、未占用且在 DHCP 地址池之外的地址，网关填主路由地址。

例如主路由是 `192.168.31.1`，可将黑豹 X2 设为 `192.168.31.250`，网关填 `192.168.31.1`。应用后将电脑改为 `192.168.31.10`，访问新地址并按页面提示确认。

</details>

## 配置 OpenClash 和客户端

将黑豹 X2 接入主路由的 LAN 口，电脑恢复自动获取 IP。固件已预装 ARM64 版 mihomo。首次启动后建议先执行 `expand-rootfs` [扩容](docs/flashing.md#扩容)，以便长期存放订阅和 Geo 数据。

订阅入口在 **服务 → OpenClash → 配置订阅**。

需要分流的设备将 **IPv4 网关和 DNS** 都设为黑豹 X2 的地址（默认 `192.168.1.250`）。使用 IPv6 代理节点时，请保留主路由 LAN 侧 IPv6。OpenClash 默认不向客户端返回 AAAA 记录，但终端仍可从主路由获取 IPv6 地址。若要避免终端经主路由直连 IPv6，可在分流设备上关闭 IPv6。可在 OpenClash 的连接页面核对该设备的流量。

### 更新 mihomo

在 OpenClash 中检查运行中的核心版本并按需更新。若需手动安装，可从 [mihomo 官方发布页](https://github.com/MetaCubeX/mihomo/releases) 下载 Linux ARM64（`mihomo-linux-arm64-*.gz`），核对 SHA256 后，在 **OpenClash → 配置管理** 中选择 Meta 核心并上传 `.gz` 文件，重启 OpenClash 后确认版本。

[贡献指南](CONTRIBUTING.md) · [安全反馈](SECURITY.md) · [许可证](LICENSE) · [上游项目及致谢](NOTICE)
