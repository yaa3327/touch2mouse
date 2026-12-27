#!/usr/bin/env python3
# 独占触摸转发：触控板小窗模式下把触摸屏抓在自己手里，
# 触摸点按屏幕逻辑坐标写进 FIFO，小窗从 FIFO 取点做分区处理。
# 这样合成器收不到触摸，指针不会被“吸”到手指位置，屏幕别处的触摸也失效。
# 小窗用 /run/touch2mouse/padlive 报活（1=该独占，0=该放手），停了就立刻交还触摸屏。
# 锁屏时绝不独占（否则用户点不了密码框）；锁屏检测按 0.5 秒缓存，避免每个事件扫一遍 /proc。
import fcntl
import os
import select
import struct
import subprocess
import sys
import time

CONF = "/etc/touch2mouse.conf"
FIFO = "/run/touch2mouse/touch"
GEO = "/tmp/touch2mouse-pad.geom"
LIVE = "/run/touch2mouse/padlive"

EV_SYN, EV_ABS = 0, 3
SYN_REPORT = 0
ABS_MT_SLOT = 0x2F
ABS_MT_POSITION_X = 0x35
ABS_MT_POSITION_Y = 0x36
ABS_MT_TRACKING_ID = 0x39
EVIOCGRAB = 0x40044590
ABS_IOCTL = 0x80184540
IE = struct.Struct("llHHi")

# 以小窗所在会话的身份问 KDE（system 服务里没有会话环境变量）
USER_ENV = {"XDG_RUNTIME_DIR": "/run/user/1000",
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus"}

_locked_at = 0.0
_locked_val = False
_proc_at = 0.0
_proc_val = False


def read_conf():
    d = {"DEV": "/dev/input/event6", "TRANSFORM": "rot90cw", "SCREEN": "1440x900"}
    try:
        with open(CONF) as f:
            for ln in f:
                if "=" in ln:
                    k, v = ln.split("=", 1)
                    d[k.strip()] = v.strip()
    except Exception:
        pass
    return d


def abs_range(fd, code, default):
    try:
        buf = fcntl.ioctl(fd, ABS_IOCTL + code, bytes(24))
        _v, mn, mx, _f, _fl, _r = struct.unpack("6i", buf)
        if mx > mn:
            return mn, mx
    except Exception:
        pass
    return 0, default


def transform(tx, ty, w, h, mode):
    x = tx / max(w - 1, 1)
    y = ty / max(h - 1, 1)
    if mode == "rot90cw":
        return y, 1.0 - x
    if mode == "rot90ccw":
        return 1.0 - y, x
    if mode == "rot180":
        return 1.0 - x, 1.0 - y
    return x, y


def _screensaver_active():
    """问 KDE 的 ScreenSaver 是否锁屏。一次 gdbus 调用，几毫秒。"""
    env = dict(os.environ)
    env.update(USER_ENV)
    for name in ("org.freedesktop.ScreenSaver", "org.kde.screensaver"):
        try:
            r = subprocess.run(
                ["gdbus", "call", "--session", "--dest", name,
                 "--object-path", "/ScreenSaver",
                 "--method", "org.freedesktop.ScreenSaver.GetActive"],
                capture_output=True, text=True, timeout=2, env=env).stdout.strip().lower()
            if r.startswith("("):
                return "true" in r
        except Exception:
            continue
    return None


def _scan_proc():
    """兜底：扫 /proc 找 kscreenlocker。慢，所以只在 gdbus 失效时用，30 秒一次。"""
    try:
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                with open("/proc/%s/cmdline" % pid, "rb") as f:
                    if b"kscreenlocker" in f.read():
                        return True
            except Exception:
                continue
    except Exception:
        pass
    return False


def screen_locked(force=False):
    """锁屏状态：结果缓存 2 秒；/proc 兜底结论单独缓存 30 秒。"""
    global _locked_at, _locked_val, _proc_at, _proc_val
    now = time.time()
    if not force and now - _locked_at < 2.0:
        return _locked_val
    v = _screensaver_active()
    if v is None:
        if now - _proc_at >= 30:
            _proc_at = now
            _proc_val = _scan_proc()
        v = _proc_val
    _locked_at = now
    _locked_val = v
    return v


def pad_live():
    """小窗说“该独占”才独占：还要 geom 在刷（进程活着）。"""
    if screen_locked():
        return False
    try:
        if open(LIVE).read().strip() != "1":
            return False
        return (time.time() - os.path.getmtime(GEO)) <= 6
    except Exception:
        return False


def main():
    c = read_conf()
    dev = c["DEV"]
    tf = c.get("TRANSFORM", "rot90cw")
    try:
        sw, sh = [int(v) for v in c.get("SCREEN", "1440x900").lower().split("x")]
    except Exception:
        sw, sh = 1440, 900

    try:
        fd = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
    except Exception as e:
        print("打不开 %s: %s" % (dev, e))
        return 1

    mn_x, mx_x = abs_range(fd, ABS_MT_POSITION_X, 1799)
    mn_y, mx_y = abs_range(fd, ABS_MT_POSITION_Y, 2879)
    w = mx_x - mn_x
    h = mx_y - mn_y

    try:
        os.makedirs(os.path.dirname(FIFO), exist_ok=True)
        os.chmod(os.path.dirname(FIFO), 0o777)   # 小窗以 haha 身份写 padlive
        if not os.path.exists(FIFO):
            os.mkfifo(FIFO, 0o666)      # /run 是内存盘，重启后要重建
        os.chmod(FIFO, 0o666)
    except Exception:
        pass
    out = os.open(FIFO, os.O_RDWR | os.O_NONBLOCK)

    def emit(kind, pid, gx=None, gy=None):
        s = ("e %d\n" % pid) if kind == "e" else ("%s %d %.1f %.1f\n" % (kind, pid, gx, gy))
        try:
            os.write(out, s.encode())
        except Exception:
            pass

    slots = {}
    cur = {}
    slot = 0
    grabbed = False
    last_live = 0.0
    live = False
    print("等待小窗要求独占 %s" % dev, flush=True)

    try:
        while True:
            now = time.time()
            # 状态检查每 0.3 秒一次足够：手指进来时不能每次都扫 /proc、读文件
            if now - last_live >= 0.3:
                last_live = now
                live = pad_live()
            if not live:
                if grabbed:
                    try:
                        fcntl.ioctl(fd, EVIOCGRAB, 0)
                    except Exception:
                        pass
                    for pid in list(cur.keys()):
                        emit("e", pid)
                    cur = {}
                    slots = {}
                    grabbed = False
                    last_live = 0.0
                    print("已交还触摸屏", flush=True)
                time.sleep(0.35)
                continue

            if not grabbed:
                try:
                    fcntl.ioctl(fd, EVIOCGRAB, 1)
                    grabbed = True
                    print("已独占 %s" % dev, flush=True)
                except Exception as e:
                    print("独占失败: %s" % e, flush=True)
                    time.sleep(1.0)
                    continue

            try:
                ready, _, _ = select.select([fd], [], [], 0.05)
            except Exception:
                ready = [fd]
            if not ready:
                continue
            try:
                data = os.read(fd, IE.size * 128)
            except BlockingIOError:
                continue
            except OSError:
                break
            if not data:
                continue

            got_syn = False
            for off in range(0, len(data) - IE.size + 1, IE.size):
                _s, _u, etype, code, value = IE.unpack_from(data, off)
                if etype == EV_ABS:
                    if code == ABS_MT_SLOT:
                        slot = value
                    elif code == ABS_MT_TRACKING_ID:
                        f = slots.setdefault(slot, {"id": -1, "x": 0, "y": 0})
                        f["id"] = value if value >= 0 else -1
                    elif code == ABS_MT_POSITION_X:
                        slots.setdefault(slot, {"id": -1, "x": 0, "y": 0})["x"] = value
                    elif code == ABS_MT_POSITION_Y:
                        slots.setdefault(slot, {"id": -1, "x": 0, "y": 0})["y"] = value
                elif etype == EV_SYN and code == SYN_REPORT:
                    got_syn = True
            if not got_syn:
                continue

            new = {}
            for f in slots.values():
                if f["id"] < 0:
                    continue
                u, v = transform(f["x"] - mn_x, f["y"] - mn_y, w, h, tf)
                new[f["id"]] = (u * (sw - 1), v * (sh - 1))
            for pid, pos in new.items():
                if pid not in cur:
                    emit("b", pid, pos[0], pos[1])
                elif cur[pid] != pos:
                    emit("m", pid, pos[0], pos[1])
            for pid in list(cur.keys()):
                if pid not in new:
                    emit("e", pid)
            cur = new
    finally:
        if grabbed:
            try:
                fcntl.ioctl(fd, EVIOCGRAB, 0)
            except Exception:
                pass
        for pid in list(cur.keys()):
            emit("e", pid)
        os.close(out)
        os.close(fd)
    return 0


if __name__ == "__main__":
    sys.exit(main())
