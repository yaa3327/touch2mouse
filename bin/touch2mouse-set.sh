#!/bin/sh
# 用法: touch2mouse-set.sh off|abs|pad|box
#       touch2mouse-set.sh sens <倍率>
#       touch2mouse-set.sh area "x1,y1,x2,y2" | area full
CONF=/etc/touch2mouse.conf
PADSVC=touch2mouse-pad
UENV="XDG_RUNTIME_DIR=/run/user/1000 DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus"

pad_stop() {
    runuser -u haha -- env $UENV systemctl --user stop $PADSVC >/dev/null 2>&1
}
pad_start() {
    runuser -u haha -- env $UENV systemctl --user start $PADSVC >/dev/null 2>&1
}

case "$1" in
    off)
        sed -i 's/^MODE=.*/MODE=off/' "$CONF"
        pad_stop
        systemctl stop touch2mouse.service
        MSG="触摸鼠标已关闭"
        ;;
    abs)
        # 不再停小窗进程：它读到 MODE 就自动隐身（不挡触摸、不显示），
        # 托盘图标和小窗都在，切回来是瞬时的；KWin 定位脚本也不会被杀掉
        sed -i 's/^MODE=.*/MODE=abs/' "$CONF"
        systemctl restart touch2mouse.service
        pad_start
        MSG="触摸鼠标：直指模式（手指按哪指针到哪）"
        ;;
    pad)
        sed -i 's/^MODE=.*/MODE=pad/' "$CONF"
        sed -i 's/^PAD_AREA=.*/PAD_AREA=/' "$CONF"
        systemctl restart touch2mouse.service
        pad_start
        MSG="触控板：全屏（整块屏幕滑动）"
        ;;
    box)
        sed -i 's/^MODE=.*/MODE=off/' "$CONF"
        systemctl stop touch2mouse.service
        pad_start
        MSG="触控板：小窗（可拖动、可改大小）"
        ;;
    sens)
        v="$2"
        case "$v" in
            ""|*[!0-9.]*) echo "usage: $0 sens <0.5-5>"; exit 2 ;;
        esac
        sed -i "s/^SENS=.*/SENS=$v/" "$CONF"
        if systemctl is-active --quiet touch2mouse.service; then
            systemctl restart touch2mouse.service
        fi
        MSG="触控板灵敏度已设为 $v"
        ;;
    area)
        v="$2"
        if [ "$v" = "full" ] || [ -z "$v" ]; then
            sed -i 's/^PAD_AREA=.*/PAD_AREA=/' "$CONF"
            MSG="触控板范围：全屏"
        else
            sed -i "s/^PAD_AREA=.*/PAD_AREA=$v/" "$CONF"
            MSG="触控板范围：$v"
        fi
        if systemctl is-active --quiet touch2mouse.service; then
            systemctl restart touch2mouse.service
        fi
        ;;
    *)
        echo "usage: $0 off|abs|pad|box|sens <v>|area <x1,y1,x2,y2|full>"
        exit 2
        ;;
esac

# 切模式不再弹通知（只 echo 给调用方，界面不打扰）
echo "$MSG"
