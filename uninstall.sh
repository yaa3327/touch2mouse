#!/bin/sh
# 触摸鼠标 卸载脚本
set -e
[ "$(id -u)" = "0" ] || { echo "请用 root 运行：sudo $0"; exit 1; }
TARGET_USER=${SUDO_USER:-$(logname 2>/dev/null || echo "")}
PREFIX=/usr/local

echo "==> 停服务"
for u in touch2mouse touch2mouse-touchd touch2mouse-abs; do
    systemctl stop "$u.service" 2>/dev/null || true
    systemctl disable "$u.service" 2>/dev/null || true
    rm -f "/etc/systemd/system/$u.service"
done
systemctl daemon-reload

if [ -n "$TARGET_USER" ]; then
    XDG_RUNTIME_DIR=/run/user/$(id -u "$TARGET_USER")
    if [ -S "$XDG_RUNTIME_DIR/bus" ]; then
        runuser -u "$TARGET_USER" -- env XDG_RUNTIME_DIR="$XDG_RUNTIME_DIR" \
            DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus" \
            systemctl --user disable --now touch2mouse-pad touch2mouse-geomd 2>/dev/null || true
    fi
fi
rm -f /etc/systemd/user/touch2mouse-pad.service /etc/systemd/user/touch2mouse-geomd.service
rm -f /etc/sudoers.d/touch2mouse

echo "==> 删文件"
for f in touch2mouse.py touch2mouse-pad.py touch2mouse-pad-run.sh \
         touch2mouse-pad-geomd.py touch2mouse-abs.py touch2mouse-set.sh \
         touch2mouse-run.sh touch2mouse-settings.py touch2mouse-menu.sh \
         touch2mouse-touchd.py; do
    rm -f "$PREFIX/bin/$f"
done
rm -rf "$PREFIX/share/touch2mouse"

if [ -f /etc/touch2mouse.conf ]; then
    mv /etc/touch2mouse.conf /etc/touch2mouse.conf.removed
    echo "==> 配置已改名为 /etc/touch2mouse.conf.removed"
fi
echo "==> 完成"
