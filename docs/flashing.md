# 刷机、升级与排障

仅面向黑豹 Panther X2（Rockchip RK3566）。确认板型、备份配置和个人数据。刷写期间请保持供电稳定。首次使用建议先写入可清空的备用 TF 卡验证，保留原有板载 eMMC 系统作为回退。

[校验下载](#校验下载) · [TF 卡写入](#tf-卡写入) · [在线升级](#在线升级) · [扩容](#扩容) · [写入 eMMC](#写入-emmc) · [恢复与排障](#恢复与排障)

## 校验下载

首装下载 `*-ext4-emmc.img`，在线升级下载 `*-ext4-sysupgrade.tar`，另取同一版本的 `sha256sums.txt`。若下载的是 GitHub Actions 的 Artifact，先解压外层 ZIP，保留升级包原样。

只下载一个文件时，用实际文件名替换下方的 `文件名`，将输出与 `sha256sums.txt` 中同名文件的 SHA256 逐字比对。校验不符立即停止。

```sh
sha256sum 文件名             # Linux
shasum -a 256 文件名         # macOS
Get-FileHash 文件名 -Algorithm SHA256  # Windows PowerShell
```

若两个文件都已下载到同一目录，可用 `sha256sum -c sha256sums.txt`（macOS 用 `shasum -a 256 -c sha256sums.txt`）一次检查两项。

## TF 卡写入

1. 用 balenaEtcher 将校验通过的 `panther-x2-*-ext4-emmc.img` 写入可清空的备用 TF 卡。核对盘符和容量，避免选错磁盘。
2. 断电插卡，网线直连电脑（暂时与家庭网络隔离），通电启动。
3. 将电脑有线网卡设为 `192.168.1.10/24`，网关留空。访问 [http://192.168.1.250](http://192.168.1.250)，以 `root` / `password` 登录后立即修改密码。
4. 通过 SSH 执行下方命令确认系统确实从 TF 卡启动且设备正常：

```sh
tr '\000' '\n' < /proc/device-tree/model
uname -rm
cat /proc/cmdline
lsblk -o NAME,SIZE,TYPE,FSTYPE,MOUNTPOINT
for d in /sys/block/mmcblk[0-9]; do echo "$d"; cat "$d/device/type"; done
ip -br link
ethtool eth0 | grep -E 'Speed|Duplex|Link detected'
grep -Ei 'gmac|eth|stmmac' /proc/interrupts
```

在原生设备树中，`mmcblk0` 通常对应板载 eMMC（`MMC`），`mmcblk1` 通常对应 TF 卡（`SD`）。确认根分区位于 TF 卡、DHCPv4/DHCPv6/RA 和 `odhcpd` 均已关闭后，再接入主路由 LAN 口。

## 在线升级

仅适用于已经支持本项目 `sysupgrade.tar` 格式的 Panther X2 系统。旧版禁用升级的系统、ophub/Btrfs 系统或分区布局不同的设备，请先按[首次安装](#tf-卡写入)操作。**不要上传整盘 `emmc.img` 或强制跳过校验。**

1. 先将配置和重要数据另存到电脑。确认当前根分区是 `mmcblk0p2` 或 `mmcblk1p2`（ext4），且 `/tmp` 留有足够空间。默认升级包和解出的分区镜像合计约 512 MiB，还需为备份和系统运行留出余量。保留配置前用 `sysupgrade -l` 核对备份范围，检查下载的备份大小。OpenClash 核心和数据文件可能一并备份，新根分区还需容纳备份及解出的文件。空间不足时先扩容。
2. 在 LuCI **系统 → 备份与升级** 上传完整的 `panther-x2-*-ext4-sysupgrade.tar`，按需勾选保留配置。系统保留 `automount`，若预检提示启动分区已挂载，请用 `lsblk` 核对设备，手动卸载提示的 p1 后重试。例如，当前根分区为 `mmcblk1p2` 时，执行 `umount /dev/mmcblk1p1`。不要卸载根分区。
3. 升级期间保持供电。系统只更新当前启动介质的 p2 和 p1，保留 GPT、引导程序和分区大小，自动将 ext4 文件系统扩展至现有 p2 容量。已扩容的设备无需重复扩容。单根分区没有自动回滚能力。

也可将校验过的升级包上传为 `/tmp/sysupgrade.tar`，用 SSH 先预检再升级，默认保留配置。

```sh
sysupgrade -T /tmp/sysupgrade.tar && sysupgrade /tmp/sysupgrade.tar
```

保留配置时，升级脚本将备份放在新根分区的 `/sysupgrade.tgz`。重启恢复时会跳过本项目的网络和 OpenClash 预设，并保留已有密码。若恢复后 root 密码为空，系统会设置初始密码 `password`，请立即修改。请核对管理地址、OpenClash 配置和根分区容量。

## 扩容

先备份重要配置，确认当前根分区为本项目的 ext4 第 2 分区。在比镜像更大的介质上，以下命令会通过 `parted -f` 将备份 GPT 移至磁盘末尾，扩展第 2 分区并在线扩展 ext4 文件系统。

```sh
expand-rootfs
```

完成后用 `df -h /` 和 `lsblk` 核对容量。若提示内核未刷新分区大小，先检查分区表，重启后再执行一次 `expand-rootfs`。

## 写入 eMMC

**写入板载 eMMC 会清空原有 eMMC 系统和引导程序。** 仅在已于 TF 卡充分验证启动、网络、OpenClash、重启与断电冷启动后再执行此步骤，并先留存原 eMMC 关键备份。

1. 从 TF 卡启动后，确认 `/dev/mmcblk0` 为板载 eMMC（`cat /sys/block/mmcblk0/device/type` 为 `MMC`）且所有分区均未挂载（`mount | grep mmcblk0` 无输出、`cat /proc/swaps` 无 `mmcblk0`）。
2. 将已校验的 `panther-x2-*-ext4-emmc.img` 传至 `/tmp`，再次[校验 SHA256](#校验下载)，将这份首装镜像命名为 `/tmp/emmc.img`。
3. 写入 eMMC 并同步落盘：

```sh
dd if=/tmp/emmc.img of=/dev/mmcblk0 bs=4M conv=fsync && sync
```

4. 确认写入成功且无报错后，执行 `poweroff`，断电拔出 TF 卡，再通电启动并验证系统从 `mmcblk0p2` 运行。按需执行 `expand-rootfs` 扩展至全部 eMMC 空间。

## 恢复与排障

| 现象 | 处理 |
|---|---|
| 无法访问管理页 | 检查网线及电脑静态 IP，核对 Release 说明或 `out/build-info.json` 中的管理地址，排查同网段 IP 冲突。 |
| TF 卡未启动 | 核对镜像校验值、重新写卡；若仍进入旧 eMMC 系统，先排查串口/引导日志，切勿清空 eMMC。 |
| 扩容失败 | 对照 `lsblk` 和 `df -h /` 区分分区与文件系统容量，确认磁盘仅含 2 个分区。不要在已挂载的根分区上强制修复。 |
| OpenClash 无法启动 | 从插件日志定位错误，核对配置文件、`/etc/openclash/core/clash_meta` 执行权限、系统时间和 DNS。 |
| 需回退旧系统 | 恢复客户端网关和 DNS；若仅使用 TF 卡，关机拔卡即可回到原 eMMC 系统。 |

反馈问题请附固件版本、启动介质、错误步骤及脱敏日志，不要上传密码、订阅链接或密钥。
