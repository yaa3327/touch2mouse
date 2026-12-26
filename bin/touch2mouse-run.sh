#!/bin/sh
# 按 /etc/touch2mouse.conf 启动触摸转鼠标守护进程
[ -r /etc/touch2mouse.conf ] && . /etc/touch2mouse.conf
if [ "${MODE:-abs}" = "off" ]; then
    exit 0
fi
exec /usr/bin/python3 "$(dirname "$0")/touch2mouse.py" \
    --input "${DEV:-/dev/input/event6}" \
    --transform "${TRANSFORM:-rot90cw}" \
    --mode "${MODE:-abs}" \
    --sens "${SENS:-1.6}" \
    --pad-area "${PAD_AREA:-}"
