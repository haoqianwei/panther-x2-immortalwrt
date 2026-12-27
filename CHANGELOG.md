# 更新记录

## 未发布

- 切换至原生 [Panther X2 专用 ImageBuilder](https://github.com/haoqianwei/panther-x2-imagebuilder) `ib-5.1`，移除第三方底包与 Btrfs 拼接流程。首装使用 `*-ext4-emmc.img`，包含 GPT、ophub 引导文件、64 MiB FAT32 启动分区和 192 MiB ext4 根分区。
- LuCI「备份与升级」使用 `*-ext4-sysupgrade.tar`。升级保留 GPT、引导程序及分区大小，恢复配置时跳过网络和 OpenClash 初始化。保留 `automount`，如启动分区已挂载需手动卸载。
- 新增原生 IPv6 出站（`lan6`）与 LAN 侧 IPv6 入站防护规则，OpenClash 默认启用 IPv6 代理（`ipv6_enable=1`）。
- 首次启动在未设置密码时预设初始密码 `password`（保留已有密码）。
- 新增 `expand-rootfs` 扩容脚本与磁盘布局检查，支持在 TF 卡或 eMMC 上安全扩容 ext4 根分区。
- 预装校验过的 ARM64 版 mihomo `v1.19.36` 与签名校验的 OpenClash `v0.48.002` APK，默认移除 OpenClash 注入的内置 `ntp` 块并将 Geo/CHNRoute 自动更新错峰到周一 2–5 点。
- 手动构建 `main` 分支通过校验后自动发布 GitHub Release。
