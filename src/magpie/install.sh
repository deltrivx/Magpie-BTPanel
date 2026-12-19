#!/bin/bash
# Magpie AI 网关本地插件 - 安装 / 接管 / 修复
PATH=/bin:/sbin:/usr/bin:/usr/sbin:/usr/local/bin:/usr/local/sbin:~/bin
export PATH
PLUGIN_DIR=/www/server/panel/plugin/magpie
PY=/www/server/panel/pyenv/bin/python3
MODE="${1:-install}"

# 修复插件目录权限（面板导入后会统一设为 600）
chmod 755 "$PLUGIN_DIR" 2>/dev/null || true
find "$PLUGIN_DIR" -type d -exec chmod 755 {} \; 2>/dev/null || true
find "$PLUGIN_DIR" -type f -exec chmod 644 {} \; 2>/dev/null || true
chmod 755 "$PLUGIN_DIR"/install.sh "$PLUGIN_DIR"/uninstall.sh "$PLUGIN_DIR"/upgrade.sh "$PLUGIN_DIR"/repair.sh 2>/dev/null || true
mkdir -p "$PLUGIN_DIR/data" "$PLUGIN_DIR/data/logs"
chmod 700 "$PLUGIN_DIR/data" "$PLUGIN_DIR/data/logs"
[ -f "$PLUGIN_DIR/icon.png" ] && chmod 644 "$PLUGIN_DIR/icon.png" || true
[ -f "$PLUGIN_DIR/icon.svg" ] && chmod 644 "$PLUGIN_DIR/icon.svg" || true

if [ "$MODE" = "uninstall" ]; then
systemctl disable --now magpie-btpanel-sync.timer 2>/dev/null || true
rm -f /etc/systemd/system/magpie-btpanel-sync.timer /etc/systemd/system/magpie-btpanel-sync.service
systemctl daemon-reload
    echo "仅移除 Magpie 宝塔管理插件；原生 Magpie 服务、配置、模型、密钥及备份均保留。"
    exit 0
fi

if [ ! -f "$PY" ]; then
    echo "[x] 未找到宝塔 Python 环境: $PY"
    exit 1
fi

"$PY" "$PLUGIN_DIR/install_helper.py" || exit 1
echo "Magpie 宝塔本地插件安装/接管完成"
exit 0
