#!/usr/bin/env python3
# 触摸绝对坐标读取：把多点触摸设备的当前触点写成归一化分数，供触控板小窗拖动/缩放用
# 输出 /run/touch2mouse/abs，内容：「down fx fy」
#   fx = 屏幕横向比例(0~1)，fy = 屏幕纵向比例(0~1)，已按 rot90cw 换算好
import fcntl
import os
import select
import struct

OUT = "/run/touch2mouse/abs"
EV_SYN, EV_ABS = 0, 3
ABS_MT_SLOT = 0x2F
ABS_MT_POSITION_X = 0x35
ABS_MT_POSITION_Y = 0x36
ABS_MT_TRACKING_ID = 0x39
INPUT_EVENT = struct.Struct("llHHi")
EVIOCGABS = 0x80184540     # _IOR('E', 0x40 + abs, struct input_absinfo) 再 + abs


def absinfo(fd, code):
    buf = bytearray(24)
    try:
        fcntl.ioctl(fd, EVIOCGABS + code, buf, True)
    except OSError:
        return None
    _, lo, hi = struct.unpack("3i", buf[:12])
    if hi <= lo:
        return None
    return lo, hi


def has_abs(dev):
    try:
        words = open("/sys/class/input/%s/device/capabilities/abs" % dev).read().split()
    except OSError:
        return False

    def bit(code):
        idx = code // 64
        if idx >= len(words):
            return False
        return bool((int(words[len(words) - 1 - idx], 16) >> (code % 64)) & 1)

    return bit(ABS_MT_POSITION_X) and bit(ABS_MT_POSITION_Y)


def write_state(state):
    tmp = OUT + ".tmp"
    try:
        with open(tmp, "w") as f:
            f.write(state + "\n")
        os.replace(tmp, OUT)
    except OSError:
        pass


def scan(devs, paths):
    """重新扫描触摸设备（支持热插拔：注射器/外接触屏后出现的 eventN 也能被接管）"""
    try:
        names = sorted(os.listdir("/sys/class/input"))
    except OSError:
        return
    for name in names:
        if not name.startswith("event") or not has_abs(name):
            continue
        path = "/dev/input/" + name
        if path in paths:
            continue
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        except OSError:
            continue
        xr = absinfo(fd, ABS_MT_POSITION_X)
        yr = absinfo(fd, ABS_MT_POSITION_Y)
        if not xr or not yr:
            os.close(fd)
            continue
        devs[fd] = {"slot": 0, "slots": {}, "xr": xr, "yr": yr}
        paths[path] = fd


def main():
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    devs = {}
    paths = {}
    scan(devs, paths)
    write_state("0 0 0")
    if not devs:
        return 1
    last = "0 0 0"
    while True:
        try:
            ready, _, _ = select.select(list(devs), [], [], 1.0)
        except InterruptedError:
            continue
        if not ready:
            scan(devs, paths)
        for fd in ready:
            try:
                data = os.read(fd, INPUT_EVENT.size * 64)
            except OSError:
                for p, f in list(paths.items()):
                    if f == fd:
                        paths.pop(p, None)
                devs.pop(fd, None)
                try:
                    os.close(fd)
                except OSError:
                    pass
                continue
            d = devs[fd]
            slots = d["slots"]
            for off in range(0, len(data) - INPUT_EVENT.size + 1, INPUT_EVENT.size):
                _, _, etype, code, value = INPUT_EVENT.unpack_from(data, off)
                if etype == EV_ABS:
                    if code == ABS_MT_SLOT:
                        d["slot"] = value
                    elif code == ABS_MT_TRACKING_ID:
                        if value < 0:
                            slots.pop(d["slot"], None)
                        else:
                            slots.setdefault(d["slot"], {})
                    elif code in (ABS_MT_POSITION_X, ABS_MT_POSITION_Y):
                        s = slots.setdefault(d["slot"], {})
                        s["x" if code == ABS_MT_POSITION_X else "y"] = value
                elif etype == EV_SYN:
                    cur = None
                    for k in sorted(slots):
                        s = slots[k]
                        if "x" in s and "y" in s:
                            cur = s
                            break
                    if cur is None:
                        state = "0 0 0"
                    else:
                        xr, yr = d["xr"], d["yr"]
                        fx = (cur["y"] - yr[0]) / float(yr[1] - yr[0])
                        fy = 1.0 - (cur["x"] - xr[0]) / float(xr[1] - xr[0])
                        state = "1 %.5f %.5f" % (fx, fy)
                    if state != last:
                        last = state
                        write_state(state)


if __name__ == "__main__":
    raise SystemExit(main())
