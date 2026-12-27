#!/usr/bin/env python3
# touch2mouse: 把触摸屏当鼠标用，给 Wayland 下不接收触摸的桌面游戏用
# 模式：
#   abs —— 直指：手指按哪儿指针就到哪儿（平板直觉）
#   pad —— 触控板：手指相对移动指针，轻点=左键，按住=拖选，双指=滚动/右键
import argparse
import fcntl
import gc
import os
import select
import subprocess
import struct
import time

EV_SYN, EV_KEY, EV_REL, EV_ABS = 0, 1, 2, 3
SYN_REPORT = 0
REL_X, REL_Y, REL_WHEEL = 0x00, 0x01, 0x08
ABS_X, ABS_Y = 0x00, 0x01
BTN_LEFT, BTN_RIGHT = 0x110, 0x111
ABS_MT_SLOT = 0x2F
ABS_MT_POSITION_X = 0x35
ABS_MT_POSITION_Y = 0x36
ABS_MT_TRACKING_ID = 0x39

UI_DEV_CREATE = 0x5501
UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565
UI_SET_ABSBIT = 0x40045567
UI_SET_RELBIT = 0x40045566
UI_DEV_SETUP = 0x405C5503
UI_ABS_SETUP = 0x401C5504
INPUT_EVENT = struct.Struct("llHHi")
ABS_MAX = 32767
gc.disable()      # 关掉周期性 GC 停顿，只靠引用计数
EVIOCGRAB = 0x40044590     # 独占设备：触摸不再传给系统

# 停住这么久之后才允许“按住左键拖”：到点只进入待命，真移动了才按下
CLICK_DELAY = 0.26
MOVE_TOLERANCE = 24
TWO_TAP_TIME = 0.35
SCROLL_STEP = 40
PAD_SCALE = 0.5


def make_mouse(mode, name="touch2mouse virtual mouse"):
    fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
    if mode == "pad":
        for ev in (EV_SYN, EV_KEY, EV_REL):
            fcntl.ioctl(fd, UI_SET_EVBIT, ev)
        for rel in (REL_X, REL_Y, REL_WHEEL):
            fcntl.ioctl(fd, UI_SET_RELBIT, rel)
    else:
        for ev in (EV_SYN, EV_KEY, EV_ABS):
            fcntl.ioctl(fd, UI_SET_EVBIT, ev)
        for ab in (ABS_X, ABS_Y):
            fcntl.ioctl(fd, UI_SET_ABSBIT, ab)
    for key in (BTN_LEFT, BTN_RIGHT):
        fcntl.ioctl(fd, UI_SET_KEYBIT, key)
    setup = (struct.pack("HHHH", 3, 0x1234, 0x5678, 1)
             + name.encode()[:79].ljust(80, b"\0")
             + struct.pack("I", 0))
    fcntl.ioctl(fd, UI_DEV_SETUP, setup)
    if mode != "pad":
        for ab in (ABS_X, ABS_Y):
            fcntl.ioctl(fd, UI_ABS_SETUP,
                        struct.pack("HH", ab, 0) + struct.pack("6i", 0, 0, ABS_MAX, 0, 0, 0))
    fcntl.ioctl(fd, UI_DEV_CREATE)
    time.sleep(0.5)
    return fd


def emit(fd, etype, code, value):
    os.write(fd, INPUT_EVENT.pack(0, 0, etype, code, value))


def syn(fd):
    emit(fd, EV_SYN, SYN_REPORT, 0)


def move_to(fd, u, v):
    u = min(max(u, 0.0), 1.0)
    v = min(max(v, 0.0), 1.0)
    emit(fd, EV_ABS, ABS_X, int(round(u * ABS_MAX)))
    emit(fd, EV_ABS, ABS_Y, int(round(v * ABS_MAX)))
    syn(fd)


REL_ACC = [0.0, 0.0]      # 亚像素余量：慢速移动不会被取整吞掉


def move_rel(fd, dx, dy):
    REL_ACC[0] += dx
    REL_ACC[1] += dy
    ix = int(round(REL_ACC[0]))
    iy = int(round(REL_ACC[1]))
    if not ix and not iy:
        return
    REL_ACC[0] -= ix
    REL_ACC[1] -= iy
    if ix:
        emit(fd, EV_REL, REL_X, ix)
    if iy:
        emit(fd, EV_REL, REL_Y, iy)
    syn(fd)


def wheel(fd, steps):
    for _ in range(abs(steps)):
        emit(fd, EV_REL, REL_WHEEL, 1 if steps > 0 else -1)
        syn(fd)


def click(fd, code=BTN_LEFT):
    emit(fd, EV_KEY, code, 1)
    syn(fd)
    emit(fd, EV_KEY, code, 0)
    syn(fd)


def transform(tx, ty, w, h, mode):
    x = tx / max(w - 1, 1)
    y = ty / max(h - 1, 1)
    if mode == "rot90cw":
        return (y, 1.0 - x)
    if mode == "rot90ccw":
        return (1.0 - y, x)
    if mode == "rot180":
        return (1.0 - x, 1.0 - y)
    return (x, y)


def in_area(area, u, v):
    x1, y1, x2, y2 = area
    return x1 <= u <= x2 and y1 <= v <= y2


def abs_range(fd, code, default):
    try:
        buf = fcntl.ioctl(fd, 0x80184540 + code, bytes(24))
        _v, mn, mx, _f, _fl, _r = struct.unpack("6i", buf)
        return mn, mx
    except OSError:
        return 0, default


class Daemon:
    def __init__(self, dev, mode, sens, tmode, w, h, pad_area=None):
        self.ifd = os.open(dev, os.O_RDONLY)
        self.grabbed = False
        if mode in ("pad", "abs"):
            try:
                fcntl.ioctl(self.ifd, EVIOCGRAB, 1)
                self.grabbed = True
                print("touch2mouse: 已独占触摸屏，触摸不再传给系统", flush=True)
            except Exception as e:
                print("touch2mouse: 独占触摸屏失败 %s" % e, flush=True)
        self.mode = mode
        self.sens = sens
        self.tmode = tmode
        self.w = w
        self.h = h
        self.pad_area = pad_area
        self.skip = False
        self.mfd = make_mouse(mode)
        self.slots = {}
        self.order = []
        self.slot = 0
        self.prev_n = 0
        self.left_down = False
        self.mvx = 0.0
        self.mvy = 0.0
        self.pending = False
        self.pending_pos = (0.5, 0.5)
        self.pending_deadline = 0.0
        self.suppress = False
        self.armed = False
        self.two_tap = False
        self.two_tap_t = 0.0
        self.scroll_acc = 0.0
        self.last_x = self.last_y = 0
        self.start_x = self.start_y = 0

    def _slot(self, s):
        return self.slots.setdefault(
            s, {"id": -1, "x": 0, "y": 0, "px": 0, "py": 0})

    def read_events(self):
        try:
            data = os.read(self.ifd, 24 * 128)
        except OSError:
            return
        got_syn = False
        for off in range(0, len(data) - 23, 24):
            _s, _u, etype, code, value = INPUT_EVENT.unpack_from(data, off)
            if etype == EV_ABS:
                if code == ABS_MT_SLOT:
                    self.slot = value
                elif code == ABS_MT_TRACKING_ID:
                    f = self._slot(self.slot)
                    if value >= 0:
                        f["id"] = value
                        f["x"], f["y"] = f["px"], f["py"]
                        if self.slot not in self.order:
                            self.order.append(self.slot)
                    else:
                        f["id"] = -1
                elif code == ABS_MT_POSITION_X:
                    f = self._slot(self.slot)
                    f["x"] = f["px"] = value
                elif code == ABS_MT_POSITION_Y:
                    f = self._slot(self.slot)
                    f["y"] = f["py"] = value
            elif etype == EV_SYN and code == SYN_REPORT:
                got_syn = True
        if got_syn:
            self.on_syn()

    def moved(self, f):
        return abs(f["x"] - self.start_x) + abs(f["y"] - self.start_y)

    def press_left(self):
        emit(self.mfd, EV_KEY, BTN_LEFT, 1)
        syn(self.mfd)
        self.left_down = True
        self.pending = False
        self.armed = False

    def on_syn(self):
        now = time.monotonic()
        self.order = [s for s in self.order if self.slots[s]["id"] >= 0]
        down = [self.slots[s] for s in self.order]
        n = len(down)

        if n == 0:
            self.skip = False
            if self.left_down:
                emit(self.mfd, EV_KEY, BTN_LEFT, 0)
                syn(self.mfd)
                self.left_down = False
            elif self.pending:
                if self.mode == "abs":
                    move_to(self.mfd, *self.pending_pos)
                click(self.mfd)
            elif self.two_tap and now - self.two_tap_t < TWO_TAP_TIME:
                click(self.mfd, BTN_RIGHT)
            self.pending = False
            self.suppress = False
            self.armed = False
            self.two_tap = False
            self.scroll_acc = 0.0
            self.order = []
            self.prev_n = 0
            return

        first = down[0]

        if self.prev_n == 0:
            self.last_x, self.last_y = first["x"], first["y"]
            self.start_x, self.start_y = first["x"], first["y"]
            self.pending = True
            self.pending_deadline = now + CLICK_DELAY
            self.armed = False
            self.two_tap = False
            self.scroll_acc = 0.0
            u0, v0 = transform(first["x"], first["y"], self.w, self.h, self.tmode)
            if self.mode == "abs":
                self.pending_pos = (u0, v0)
            if self.mode == "pad" and self.pad_area and not in_area(self.pad_area, u0, v0):
                self.pending = False
                self.skip = True
        self.prev_n = n

        if self.skip:
            return

        if n >= 2:
            if self.mode == "abs":
                if self.pending and not self.left_down:
                    self.pending = False
                    self.suppress = True
                    move_to(self.mfd, *self.pending_pos)
                    click(self.mfd, BTN_RIGHT)
                elif self.left_down:
                    self.pending_pos = transform(first["x"], first["y"], self.w, self.h, self.tmode)
                    move_to(self.mfd, *self.pending_pos)
                return
            if self.pending:
                self.pending = False
                self.two_tap = True
                self.two_tap_t = now
            if not self.left_down and not self.two_tap:
                self.scroll_acc += first["y"] - self.last_y
                self.last_y = first["y"]
                steps = 0
                while self.scroll_acc <= -SCROLL_STEP:
                    steps += 1
                    self.scroll_acc += SCROLL_STEP
                while self.scroll_acc >= SCROLL_STEP:
                    steps -= 1
                    self.scroll_acc -= SCROLL_STEP
                if steps:
                    wheel(self.mfd, steps)
            return

        if self.suppress:
            return

        if self.mode == "abs":
            u, v = transform(first["x"], first["y"], self.w, self.h, self.tmode)
            if self.left_down:
                move_to(self.mfd, u, v)
            elif self.pending:
                if self.armed and self.moved(first) > MOVE_TOLERANCE:
                    # 停住之后才移动：在按下处按左键，再跟着手指拖选
                    move_to(self.mfd, *self.pending_pos)
                    self.press_left()
                    move_to(self.mfd, u, v)
                elif not self.armed and self.moved(first) > MOVE_TOLERANCE:
                    # 没停住就滑：只跟随指针，不按键
                    move_to(self.mfd, u, v)
                    self.pending = False
        else:
            # 停住之后再移动 = 按住左键拖选；一直滑 = 只移指针（这块以前 90ms 就按左键，全屏模式一停就变成拖）
            if (self.armed and self.order
                    and self.moved(self.slots[self.order[0]]) > MOVE_TOLERANCE):
                self.press_left()
            dx = first["x"] - self.last_x
            dy = first["y"] - self.last_y
            self.last_x, self.last_y = first["x"], first["y"]
            rx = dy * PAD_SCALE * self.sens
            ry = -dx * PAD_SCALE * self.sens
            self.mvx += rx
            self.mvy += ry
            if self.pending and self.moved(first) > MOVE_TOLERANCE:
                self.pending = False

    def flush_move(self):
        """每 8ms 吐剩余位移的 45%，触摸只有 ~40Hz 也不会一蹿一蹿。"""
        tx, ty = self.mvx, self.mvy
        if abs(tx) < 0.8 and abs(ty) < 0.8:
            self.mvx = self.mvy = 0.0
            if tx or ty:
                move_rel(self.mfd, tx, ty)
            return False
        move_rel(self.mfd, tx * 0.5, ty * 0.5)
        self.mvx -= tx * 0.5
        self.mvy -= ty * 0.5
        return True

    def tick(self):
        if self.armed or not self.pending or time.monotonic() < self.pending_deadline:
            return
        # 到点还没抬手：只进入「拖选待命」，绝不在这里按左键。
        # 之后再移动才算按住左键拖；一直不动就抬手 —— 当单击处理
        self.armed = True

    def run(self):
        print("touch2mouse: ready mode=%s sens=%.2f transform=%s pad_area=%s"
              % (self.mode, self.sens, self.tmode, self.pad_area or "全屏"),
              flush=True)
        next_flush = 0.0
        while True:
            now = time.monotonic()
            timeout = None
            if self.pending and not self.armed:    # 待命之后不再等这个超时，否则 select 会空转烧 CPU
                timeout = max(0.0, self.pending_deadline - now)
            if self.mvx or self.mvy:
                mt = max(0.0, next_flush - now)
                timeout = mt if timeout is None else min(timeout, mt)
            r, _, _ = select.select([self.ifd], [], [], timeout)
            if r:
                self.read_events()
            else:
                self.tick()
            now = time.monotonic()
            if self.mvx or self.mvy:
                if now >= next_flush:
                    self.flush_move()
                    next_flush = now + 0.006
            else:
                next_flush = now


def parse_area(text):
    text = (text or "").strip()
    if not text:
        return None
    try:
        vals = [float(x) for x in text.replace(" ", "").split(",")]
    except ValueError:
        return None
    if len(vals) != 4:
        return None
    x1, y1, x2, y2 = vals
    return (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="/dev/input/event6")
    ap.add_argument("--mode", default="abs", choices=["abs", "pad"])
    ap.add_argument("--sens", type=float, default=1.6)
    ap.add_argument("--transform", default="rot90cw",
                    choices=["rot90cw", "rot90ccw", "rot180", "none"])
    ap.add_argument("--click", nargs=2, type=float, metavar=("U", "V"))
    ap.add_argument("--touch", nargs=2, type=float, metavar=("X", "Y"))
    ap.add_argument("--pad-area", default="",
                    help="x1,y1,x2,y2 归一化逻辑坐标(0-1)，只有落在此区域内的触摸才当触控板；留空=全屏")
    args = ap.parse_args()

    probe = os.open(args.input, os.O_RDONLY)
    _x0, x1 = abs_range(probe, ABS_MT_POSITION_X, 1799)
    _y0, y1 = abs_range(probe, ABS_MT_POSITION_Y, 2879)
    os.close(probe)
    w = x1 + 1
    h = y1 + 1
    print("touch panel: %dx%d" % (w, h), flush=True)

    if args.click:
        fd = make_mouse("abs")
        move_to(fd, *args.click)
        time.sleep(0.05)
        click(fd)
        time.sleep(0.2)
        print("clicked at %.3f,%.3f" % tuple(args.click), flush=True)
        return

    if args.touch:
        u, v = transform(args.touch[0], args.touch[1], w, h, args.transform)
        fd = make_mouse("abs")
        move_to(fd, u, v)
        time.sleep(0.05)
        click(fd)
        time.sleep(0.2)
        print("touch(%d,%d) -> %.3f,%.3f" % (args.touch[0], args.touch[1], u, v), flush=True)
        return

    Daemon(args.input, args.mode, args.sens, args.transform, w, h,
           parse_area(args.pad_area)).run()


if __name__ == "__main__":
    main()
