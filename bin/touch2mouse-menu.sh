#!/bin/sh
# 兼容入口：老齿轮/老快捷方式仍叫这个名字，直接转给新的设置面板
export XDG_RUNTIME_DIR=/run/user/1000
export DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus
export WAYLAND_DISPLAY=wayland-1
export QT_QPA_PLATFORM=wayland
exec /usr/bin/python3 "$(dirname "$0")/touch2mouse-settings.py" "$@"
