#!/bin/sh
# 触摸鼠标（touch2mouse）安装脚本
# 用法：sudo ./install.sh [--prefix /usr/local]
set -e

PREFIX=/usr/local
[ "$1" = "--prefix" ] && PREFIX="$2"

SRC=$(cd "$(dirname "$0")" && pwd)
[ "$(id -u)" = "0" ] || { echo "请用 root 运行：sudo $0"; exit 1; }

TARGET_USER=${SUDO_USER:-$(logname 2>/dev/null || echo "")}
[ -n "$TARGET_USER" ] || { echo "无法确定目标用户，请用 sudo 运行"; exit 1; }
TARGET_UID=$(id -u "$TARGET_USER")

echo "==> 安装到 $PREFIX，目标用户 $TARGET_USER"

# 1) 文件
install -d "$PREFIX/bin" "$PREFIX/share/touch2mouse"
for f in touch2mouse.py touch2mouse-pad.py touch2mouse-pad-run.sh \
         touch2mouse-pad-geomd.py touch2mouse-abs.py touch2mouse-set.sh \
         touch2mouse-run.sh touch2mouse-settings.py touch2mouse-menu.sh \
         touch2mouse-touchd.py; do
    install -m 755 "$SRC/bin/$f" "$PREFIX/bin/$f"
done
install -m 644 "$SRC/share/touch2mouse-pad-kwin.js" "$PREFIX/share/touch2mouse/"

# 2) 配置：首次安装时生成，自动挑触摸屏
NEWCONF=0
if [ ! -f /etc/touch2mouse.conf ]; then
    DEV=""
    for d in /sys/class/input/event*; do
        n=$(cat "$d/device/name" 2>/dev/null || true)
        case "$n" in
            *Touch*|*touch*) DEV="/dev/input/$(basename "$d")"; break;;
        esac
    done
    [ -n "$DEV" ] || DEV=/dev/input/event0
    SCREEN=$(runuser -u "$TARGET_USER" -- env XDG_RUNTIME_DIR=/run/user/$TARGET_UID \
             XDG_SESSION_TYPE=wayland kscreen-doctor -o 2>/dev/null \
             | sed -n 's/.*current mode size: \([0-9]*x[0-9]*\).*/\1/p' | head -1)
    [ -n "$SCREEN" ] || SCREEN=1920x1080
    sed -e "s|^DEV=.*|DEV=$DEV|" -e "s|^SCREEN=.*|SCREEN=$SCREEN|" \
        "$SRC/etc/touch2mouse.conf" > /etc/touch2mouse.conf
    chmod 644 /etc/touch2mouse.conf
    NEWCONF=1
    echo "    触摸设备: $DEV，屏幕: $SCREEN"
fi

# 3) systemd 单元
install -m 644 "$SRC/systemd/touch2mouse.service" /etc/systemd/system/touch2mouse.service
install -m 644 "$SRC/systemd/touch2mouse-abs.service" /etc/systemd/system/touch2mouse-abs.service
install -m 644 "$SRC/systemd/touch2mouse-touchd.service" /etc/systemd/system/touch2mouse-touchd.service
install -d /etc/systemd/user
install -m 644 "$SRC/systemd/touch2mouse-pad.service" /etc/systemd/user/touch2mouse-pad.service
install -m 644 "$SRC/systemd/touch2mouse-geomd.service" /etc/systemd/user/touch2mouse-geomd.service

# 单元里写死的是装到 /usr/local 的路径，换 PREFIX 时同步改
if [ "$PREFIX" != "/usr/local" ]; then
    sed -i "s|/usr/local/bin|$PREFIX/bin|g" /etc/systemd/system/touch2mouse.service \
        /etc/systemd/system/touch2mouse-abs.service \
        /etc/systemd/system/touch2mouse-touchd.service \
        /etc/systemd/user/touch2mouse-pad.service
fi

# 4) 免密切换模式
cat > /etc/sudoers.d/touch2mouse <<EOF
%wheel ALL=(root) NOPASSWD: $PREFIX/bin/touch2mouse-set.sh
$TARGET_USER ALL=(root) NOPASSWD: $PREFIX/bin/touch2mouse-set.sh
EOF
chmod 440 /etc/sudoers.d/touch2mouse
visudo -cf /etc/sudoers.d/touch2mouse >/dev/null || { echo "sudoers 校验失败"; rm -f /etc/sudoers.d/touch2mouse; exit 1; }

# 5) 起服务（先停旧的，避免两个进程抢设备）
systemctl daemon-reload
systemctl stop touch2mouse.service 2>/dev/null || true
systemctl enable touch2mouse.service >/dev/null 2>&1 || true
# 独占转发守护与绝对坐标辅助常驻：是否真抓触摸由小窗的 padlive 决定
systemctl enable --now touch2mouse-touchd.service >/dev/null 2>&1 || true
systemctl enable --now touch2mouse-abs.service >/dev/null 2>&1 || true

XDG_RUNTIME_DIR=/run/user/$TARGET_UID
if [ -S "$XDG_RUNTIME_DIR/bus" ]; then
    as_user() { runuser -u "$TARGET_USER" -- env XDG_RUNTIME_DIR="$XDG_RUNTIME_DIR" DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus" "$@"; }
    as_user systemctl --user daemon-reload
    as_user systemctl --user stop touch2mouse-pad 2>/dev/null || true
    as_user systemctl --user enable touch2mouse-geomd touch2mouse-pad >/dev/null 2>&1 || true
    as_user systemctl --user restart touch2mouse-geomd
    as_user systemctl --user restart touch2mouse-pad
    echo "==> 用户级服务已启动（触控板小窗应在屏幕右下角出现）"
else
    echo "==> 当前没有图形会话，下次登录后用户级服务会自动启动"
fi

[ "$NEWCONF" = "1" ] && echo "==> 已生成 /etc/touch2mouse.conf（DEV/SCREEN 已自动填），按屏需要可再调 TRANSFORM/SENS"
echo "==> 完成。托盘图标常驻：单击启用/禁用，右键（或长按）进设置。"
