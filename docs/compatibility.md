# 硬件兼容性与实机记录

仅记录在实机上观察到的事实，与构建检查结果分开维护。

## 设备硬件基线（2026-12-21）

在原机 eMMC 系统（OpenWrt SNAPSHOT R2026.11.30，ophub 内核 `6.18.66-ophub`，管理地址 `192.168.1.3/24`）上采集：

- 设备树报告 `Panther X2`、`rockchip,rk3566`，对应设备树 `rk3566-panther-x2.dtb`。
- 可见内存约 3.82 GiB；四核共用 `schedutil` 调频策略，408 MHz 至 1.8 GHz。
- 单千兆有线网口 `eth0` 使用 `st_gmac`，实测协商千兆全双工，收发各一个队列；采样时 IRQ 绑定 CPU 3，RPS 掩码 `6` 对应 CPU 1、2。
- 板载 eMMC 为 29.1 GiB（`mmcblk0`）。

## 实机验证进展

- **2026-12-27**：TF 卡外置启动验证通过（保留原有 eMMC 系统）。
- **待实机验证**：
  - 基于 `ib-5.1`（Linux `6.12.103` 和 ophub Panther X2 引导文件）的 TF 卡完整启动、冷重启、`eth0` 千兆协商与固定 MAC 地址。
  - `expand-rootfs` 在线扩容，以及 LuCI 上传 `sysupgrade.tar` 后的配置恢复、引导程序和已扩容分区大小保留。
  - OpenClash 启动前后的 IPv6 防火墙规则和管理端口可达性。
  - OpenClash Redir-Host、国内直连、IPv6 代理、吞吐表现及 `ethtool -k eth0` 中 `rx-gro-list` 对实测吞吐的影响。
  - 写入板载 eMMC 后的独立启动。
- **范围限制**：当前版本仅面向单网口有线旁路由，不包含板载 Wi-Fi/蓝牙驱动与固件包。
