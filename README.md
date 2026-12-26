# Panther X2 · ImmortalWrt + OpenClash

为 RK3566 黑豹 X2 构建单网口 IPv4 旁路由 TF 测试镜像。尚未在实机验证 TF 启动。保留现有 eMMC 系统，使用可清空的备用 TF 卡。

## 构建

在 GitHub Actions 中运行 **Build Panther X2 TF image**。默认管理地址为 `192.168.1.250`，网关为 `192.168.1.1`。两者须在同一 /24 网段。**若玩客云已占用该地址，请为黑豹另选 DHCP 地址池外的空闲地址。**

下载 `panther-x2-tf`。中间产物 `rootfs-intermediate` 仅用于重试打包，保留 7 天，不能直接写卡。每次 Push 和 PR 会自动运行静态检查与单元测试；改动软件包清单、版本或构建脚本时还会自动运行 `scripts/build.sh --check-packages` 联网验包。

也可在 Ubuntu 24.04 x86_64 的独立工作目录内以普通用户执行以下命令。依赖安装步骤会调用 sudo。

```sh
bash scripts/dependencies.sh
python3 -m unittest discover -s tests -v
bash scripts/build.sh --check-packages
LAN_IP=192.168.1.250 LAN_GW=192.168.1.1 bash scripts/build.sh
```

重新构建前请移走已有的 `out/`。若仅打包失败，保留同一次构建的 `work/` 和 `out/`，运行 `bash scripts/build.sh pack`。该步骤会校验 rootfs、元数据与 `build-info.json`。修改软件包、版本、网络或 `files/` 后需重新构建 rootfs。

在 `out/` 或解压后的 Artifact 中运行 `shasum -a 256 -c sha256sums.txt`（Linux 可用 `sha256sum -c sha256sums.txt`）。只写入校验通过的 `panther-x2-*-tf.img.gz`。构建标签和组件版本见 `out/build-info.json`。`work/donor.img.gz` 是含额外应用的上游原始镜像。

## 首次启动

1. 用 balenaEtcher 将校验通过的定制镜像写入备用卡。核对容量，避免选错磁盘。关机插卡，网线直连 Mac，暂时与家庭网络隔离。
2. 按默认配置将 Mac 有线网口设为 192.168.1.11/24，网关留空。访问 [LuCI](http://192.168.1.250)。核实主机名 Panther-X2 和 OpenClash 菜单，按产物中的 `build-info.json` 和 `versions.env` 核对 ImmortalWrt、OpenClash、mihomo 与内核版本。现有 eMMC 系统的管理地址仍为 192.168.1.3。
3. 新镜像未预设 root 密码，首次直连时请立即设置强密码。按下方命令确认根分区在 SD 卡上，检查 DHCPv4、DHCPv6、RA 和 `odhcpd` 已关闭，再接入主路由。
4. 先将一台客户端的 **IPv4 网关和 DNS** 都设为黑豹的管理地址，验证直连、分流、DNS、UDP 和重启恢复。主路由的 IPv6 通告仍可能让客户端绕过 IPv4 旁路由。
5. 回退时恢复客户端网关和 DNS，关机拔卡再启动。若插卡仍进旧系统，先检查引导日志，切勿擦除 eMMC。

## 构建内容与限制

- 官方 ImmortalWrt ImageBuilder（armsr/armv8）按[软件包清单](config/packages.txt)组装根文件系统，包含中文 LuCI、Bootstrap、dnsmasq-full、从官方 Release 校验并临时签名安装的 OpenClash APK 以及 ARM64 mihomo（打包时校验 AArch64 ELF）。固定版本和校验值见 [versions.env](config/versions.env)。构建时检查清单，拒绝晶晨宝盒、FRP、Samba4、DDNS、ttyd、UPnP 等额外应用。
- [打包脚本](scripts/pack.sh)从校验过的 ophub 镜像取引导区、完整启动分区与匹配的内核模块（Python 依赖在 [requirements.txt](config/requirements.txt) 中锁定 SHA256）。原根分区被全新 Btrfs 替换，并同步启动配置中的根分区 UUID。保留约 1.5 GiB 根分区，剩余卡容量不会自动扩容；`/etc/fstab` 默认仅挂载 `/`，不自动挂载 `/boot` 以避免测试期间误改引导文件。第一版仅支持有线网络场景。
- 实际安装的软件包版本见 `out/manifest.txt`。运行内核来自 ophub，APK 中的通用内核包记录与实际模块不同。不要安装通用源的 kmod 或执行整机包升级。限制通用 sysupgrade 刷写，保留备份和还原入口。升级请另写测试卡。
- 默认使用 Redir-Host、国内 IP 直连、关闭路由本机代理（`router_self_proxy=0`）和无 WAN 口内网告警（`intranet_allowed=0`），不覆写 `geodata_loader`（`0`），Geo/CHNRoute 自动更新错峰至周一 2–5 点，并由 [自定义覆写脚本](files/etc/openclash/custom/openclash_custom_overwrite.sh) 移除 OpenClash 注入的内置 `ntp` 块，统一由 `sysntpd` 对时。
- 启用 LAN 伪装、BBR、`fq_codel`、`tcp_mtu_probing=1` 与 3600 秒已建立 TCP 连接跟踪超时，关闭流量分载、FullCone、`odhcpd` 与 ULA 前缀。按现机基线给 CPU 1、2 分配 RPS、RFS 流表统一 4096，动态查找 eth0 IRQ 后绑定 CPU 3。尚无实机吞吐对比数据（实机测试时建议顺带用 `ethtool -k eth0` 检查 `rx-gro-list` 影响）。

## 确认启动介质和网卡

```sh
tr '\000' '\n' < /proc/device-tree/model
tr '\000' '\n' < /proc/device-tree/compatible
uname -rm
cat /proc/cmdline
mount | grep -E ' on /(|rom|overlay|boot) '
for d in /sys/block/mmcblk[0-9]; do echo "$d"; cat "$d/device/type"; done
command -v lsblk >/dev/null && lsblk -o NAME,SIZE,TYPE,FSTYPE,MOUNTPOINT,PARTUUID
ip -br link || ip link
ethtool -k eth0 | grep -E 'generic-receive-offload|rx-gro-list'
grep -Ei 'gmac|eth|stmmac' /proc/interrupts
```

结合 root=、分区标识和挂载点查根分区所在盘。SD 对应卡，MMC 通常对应板载 eMMC。根分区位置不能证明引导程序也来自同一盘。用 ethtool 加实际物理接口名检查千兆全双工。确认重启、断电冷启动、配置持久化和网口恢复。

## 实机记录（2026-12-21）

现有 eMMC 系统的管理地址为 `192.168.1.3/24`，网关为 `192.168.1.1`，LAN DHCPv4 已关闭。

- 设备树报告 Panther X2、rockchip,rk3566。ophub 记录的设备树文件为 rk3566-panther-x2.dtb。
- 当前系统为 OpenWrt SNAPSHOT R2026.11.30，源分支 openwrt/openwrt main，ophub 打包日期 2026-12-01。内核 6.18.66-ophub，aarch64。
- 可见内存约 3.82 GiB。四核共用 schedutil 调频策略，408 MHz 至 1.8 GHz。
- eth0 使用 st_gmac，实测协商千兆全双工，收发各一个队列。采样时 IRQ 68 绑定 CPU 3，RPS 掩码 6 对应 CPU 1、2。新内核应重新识别 IRQ，尚未做吞吐测试。
- 仅检测到 eMMC（mmcblk0，29.1 GiB）。p1 为 383 MiB ext4，p2 为 1.5 GiB Btrfs 根分区，p3 和 p4 分别约 1 GiB、26.2 GiB，均已挂载。尚未验证 TF 启动。
- [已安装包名清单](installed-packages.txt)共 751 项，含依赖和固件。可见 FRP、DDNS、Samba4、ttyd、UPnP 和晶晨宝盒，未见 OpenClash 或 mihomo 包。清单不能反映手工复制的文件。
