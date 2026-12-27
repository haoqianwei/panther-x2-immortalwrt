# 参与贡献

欢迎提交实测记录、错误修复和文档改进。请围绕黑豹 Panther X2 单网口 OpenClash 旁路由，每个 PR 聚焦一个问题。引入上游文件时保留版权信息，注明来源、commit 和修改理由。

提交前在仓库根目录执行：

```bash
python3 -m unittest discover -s tests -v
shellcheck -e SC1091 scripts/*.sh files/usr/sbin/*
shellcheck -s dash -e SC1091 files/etc/uci-defaults/* files/etc/openclash/custom/*.sh files/usr/libexec/platform/*.sh
actionlint
```

单元测试使用模拟设备和临时 ext4 文件，需要 `e2fsprogs` 的 `mke2fs` 和 `debugfs`，不需要 sudo。磁盘逻辑改动请覆盖失败路径。实机验证使用可清空的备用 TF 卡并保留恢复手段，注明未验证的项目。构建步骤见[构建指南](docs/building.md)。

板级设备树、U-Boot、内核及基础镜像布局由 [Panther X2 ImageBuilder 项目](https://github.com/haoqianwei/panther-x2-imagebuilder) 维护。
