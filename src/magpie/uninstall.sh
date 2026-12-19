#!/bin/bash
# 默认仅卸载管理插件；保留原生 Magpie 服务、配置、模型、密钥、备份和反向代理。
PATH=/bin:/sbin:/usr/bin:/usr/sbin:/usr/local/bin:/usr/local/sbin:~/bin
export PATH
systemctl disable --now magpie-btpanel-sync.timer 2>/dev/null || true
rm -f /etc/systemd/system/magpie-btpanel-sync.timer /etc/systemd/system/magpie-btpanel-sync.service
systemctl daemon-reload
echo "Magpie 管理插件已卸载；原生 Magpie 服务与数据保留。"
echo "如确需彻底卸载 Magpie，请先手动停止并禁用 magpie.service，再按需清理 /www/server/magpie。"
exit 0
