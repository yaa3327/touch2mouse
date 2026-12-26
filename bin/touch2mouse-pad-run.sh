#!/bin/sh
# 启动触控板小窗。自己找 Wayland socket —— 会话名不保证一直是 wayland-1，
# 写死的话重新登录后窗口起不来（历史上就因为 wayland-0/1 不一致挂过整屏）。
: "${XDG_RUNTIME_DIR:=/run/user/$(id -u)}"
export XDG_RUNTIME_DIR

if [ -z "$WAYLAND_DISPLAY" ]; then
    for s in "$XDG_RUNTIME_DIR"/wayland-*; do
        [ -S "$s" ] || continue
        case "$s" in *.lock) continue;; esac
        WAYLAND_DISPLAY=$(basename "$s")
        export WAYLAND_DISPLAY
        break
    done
fi
export QT_QPA_PLATFORM=${QT_QPA_PLATFORM:-wayland}

exec /usr/bin/python3 "$(dirname "$0")/touch2mouse-pad.py" "$@"
