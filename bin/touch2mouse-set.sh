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

# 启用/禁用写进用户状态文件：小窗每 300ms 读，禁用即停止模拟、交还触摸屏
state_put() {
    runuser -u haha -- sh -c "printf '%s\n' $1 > /home/haha/.config/touch2mouse.state"
}

# 独占触摸只在触控板小窗模式下需要；全屏/直指由引擎自己独占，别抢
sync_touchd() {
    m=$(sed -n 's/^MODE=//p' "$CONF")
    e=$(sed -n 's/^EXCLUSIVE=//p' "$CONF")
    if [ "$m" = "pad" ] || [ "$m" = "abs" ]; then
        systemctl stop touch2mouse-touchd.service >/dev/null 2>&1
    elif [ "$e" = "1" ]; then
        systemctl start touch2mouse-touchd.service >/dev/null 2>&1
    else
        systemctl stop touch2mouse-touchd.service >/dev/null 2>&1
    fi
}

case "$1" in
    off)
        # 真正禁用：不模拟指针、交还触摸屏；小窗与托盘图标常驻（还得有地方点回来）
        state_put off
        sed -i 's/^MODE=.*/MODE=off/' "$CONF"
        systemctl stop touch2mouse.service
        MSG="触摸鼠标已关闭"
        ;;
    abs)
        state_put on
        # 不再停小窗进程：它读到 MODE 就自动隐身（不挡触摸、不显示），
        # 托盘图标和小窗都在，切回来是瞬时的；KWin 定位脚本也不会被杀掉
        sed -i 's/^MODE=.*/MODE=abs/' "$CONF"
        runuser -u haha -- sh -c 'printf "%s\n" abs > /home/haha/.config/touch2mouse.lastmode'
        systemctl restart touch2mouse.service
        pad_start
        MSG="触摸鼠标：直指模式（手指按哪指针到哪）"
        ;;
    pad)
        state_put on
        sed -i 's/^MODE=.*/MODE=pad/' "$CONF"
        runuser -u haha -- sh -c 'printf "%s\n" pad > /home/haha/.config/touch2mouse.lastmode'
        sed -i 's/^PAD_AREA=.*/PAD_AREA=/' "$CONF"
        systemctl restart touch2mouse.service
        pad_start
        MSG="触控板：全屏（整块屏幕滑动）"
        ;;
    box)
        state_put on
        sed -i 's/^MODE=.*/MODE=off/' "$CONF"
        runuser -u haha -- sh -c 'printf "%s\n" box > /home/haha/.config/touch2mouse.lastmode'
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
    exclusive)
        case "$2" in
            on)  sed -i 's/^EXCLUSIVE=.*/EXCLUSIVE=1/' "$CONF" ;;
            off) sed -i 's/^EXCLUSIVE=.*/EXCLUSIVE=0/' "$CONF" ;;
            *) echo "usage: $0 exclusive on|off"; exit 2 ;;
        esac
        grep -q '^EXCLUSIVE=' "$CONF" || echo 'EXCLUSIVE=1' >> "$CONF"
        sync_touchd
        MSG="独占触摸已$([ "$2" = on ] && echo 打开 || echo 关闭)"
        ;;
    *)
        echo "usage: $0 off|abs|pad|box|exclusive on|off|sens <v>|area <x1,y1,x2,y2|full>"
        exit 2
        ;;
esac

# 切模式不再弹通知（只 echo 给调用方，界面不打扰）
sync_touchd
echo "$MSG"
