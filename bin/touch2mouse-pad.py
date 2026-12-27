#!/usr/bin/env python3
# 桌面触控板小窗：一个可拖动、可改大小的触控板，带左右键
# 单指滑动=移动指针；按住「左键/右键」按钮才是按下，抬手才抬起，按住时滑动=拖选/拖动；双指上下=滚动
import fcntl
import gc
import json
import os
import struct
import subprocess
import sys
import threading
import time

from PyQt6.QtCore import (QEvent, QPoint, QPointF, QRect, QRectF, Qt, QTimer,
                          pyqtSignal)
from PyQt6.QtGui import (QAction, QActionGroup, QColor, QCursor, QFont,
                         QGuiApplication, QIcon,
                         QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
                         QPolygonF, QRegion)
from PyQt6.QtWidgets import (QApplication, QMenu, QSystemTrayIcon, QWidget)
from PyQt6.QtGui import QEventPoint

gc.disable()      # 关掉周期性 GC 停顿
gc.freeze()

EV_SYN, EV_KEY, EV_REL = 0, 1, 2
EV_ABS = 3
ABS_X, ABS_Y = 0x00, 0x01
ABS_MT_SLOT, ABS_MT_TRACKING_ID = 0x2f, 0x39
ABS_MT_POSITION_X, ABS_MT_POSITION_Y = 0x35, 0x36
BTN_TOUCH = 0x14a
REL_X, REL_Y, REL_HWHEEL, REL_WHEEL = 0, 1, 6, 8
BTN_LEFT, BTN_RIGHT = 0x110, 0x111
UI_DEV_CREATE = 0x5501
UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565
UI_SET_RELBIT = 0x40045566
UI_SET_ABSBIT = 0x40045567
UI_ABS_SETUP = 0x401C5504
UI_DEV_SETUP = 0x405C5503
INPUT_EVENT = struct.Struct("llHHi")

HEADER_H = 38
BTN_H = 58
GRIP_W = 46
MARGIN = 10
GAP = 10
MIN_W, MIN_H = 300, 240
SCROLL_UNIT = 26.0
LANE_W = 34
LANE_INSET = 8
LANE_UNIT = 18.0
DRAG_START = 18.0
TAP_MAX = 18.0

CONF = "/etc/touch2mouse.conf"
LAST_MODE_FILE = os.path.expanduser("~/.config/touch2mouse.lastmode")
GEO = os.path.expanduser("~/.config/touch2mouse-pad.json")
GEOM_FILE = "/tmp/touch2mouse-pad.geom"
HIDE_FILE = "/tmp/touch2mouse-pad.hide"
TOUCH_FIFO = "/run/touch2mouse/touch"   # 独占触摸时，触摸点从这里进来
TOUCH_LIVE = "/run/touch2mouse/padlive"  # 1=要求独占触摸屏，0=交还系统

HERE = os.path.dirname(os.path.realpath(__file__))


def _find(name, sub=None):
    """程序可能装在 /usr/local/bin 或 /usr/bin，按脚本自己所在目录找兄弟文件。"""
    cands = [os.path.join(HERE, name)]
    if sub:
        cands += [os.path.join(os.path.dirname(HERE), sub, name)]
    cands += ['/usr/local/' + (sub or 'bin') + '/' + name,
              '/usr/' + (sub or 'bin') + '/' + name]
    for c in cands:
        if os.path.exists(c):
            return c
    return cands[0]

GEOMD = _find("touch2mouse-pad-geomd.py")
MENU = _find("touch2mouse-menu.sh")
SETTINGS = _find("touch2mouse-settings.py")
SETSH = _find("touch2mouse-set.sh")
GEOMD = _find("touch2mouse-pad-geomd.py")
GEOMD_PID = "/run/user/1000/touch2mouse-geomd.pid"
MENU = _find("touch2mouse-menu.sh")
SETTINGS = _find("touch2mouse-settings.py")
SETSH = _find("touch2mouse-set.sh")
ABS_FILE = "/run/touch2mouse/abs"
DEBUG = bool(os.environ.get("T2M_DEBUG"))


def read_abs():
    """读触摸屏绝对坐标（归一化分数）。窗口自己移动不会影响它，是拖动/缩放的唯一稳定基准。"""
    try:
        with open(ABS_FILE) as f:
            p = f.read().split()
        if len(p) == 3 and p[0] == "1":
            return float(p[1]), float(p[2])
    except Exception:
        pass
    return None


def dbg(msg):
    if not DEBUG:
        return
    try:
        with open("/tmp/t2m-pad.log", "a") as f:
            f.write("%.3f %s\n" % (time.time(), msg))
    except Exception:
        pass


class TouchHider:
    """往系统里点一下屏幕角落的触摸，好让合成器把光标藏起来。

    KWin 没有对外暴露「隐藏光标」的接口，它只在收到触摸事件时隐藏光标
    （指针一动又显示）。所以禁用时补一次极短的角落轻触：光靠手指碰屏幕
    才能藏起来的话，用户得自己去点一下，体验就是「光标一直亮着」。
    """

    def __init__(self):
        fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        for ev in (EV_SYN, EV_KEY, EV_ABS):
            fcntl.ioctl(fd, UI_SET_EVBIT, ev)
        fcntl.ioctl(fd, UI_SET_KEYBIT, BTN_TOUCH)
        for code in (ABS_MT_SLOT, ABS_MT_TRACKING_ID,
                     ABS_MT_POSITION_X, ABS_MT_POSITION_Y):
            fcntl.ioctl(fd, UI_SET_ABSBIT, code)
            lo, hi = (0, 9) if code == ABS_MT_SLOT else (0, 32767)
            info = struct.pack("iiiiii", 0, lo, hi, 0, 0, 0)
            fcntl.ioctl(fd, UI_ABS_SETUP, struct.pack("H2x", code) + info)
        name = b"touch2mouse hide"
        setup = (struct.pack("HHHH", 3, 0x1234, 0x567C, 1)
                 + name[:79].ljust(80, b"\0") + struct.pack("I", 0))
        fcntl.ioctl(fd, UI_DEV_SETUP, setup)
        fcntl.ioctl(fd, UI_DEV_CREATE)
        time.sleep(0.3)
        self.fd = fd
        self._tid = 100

    def _e(self, etype, code, value):
        os.write(self.fd, INPUT_EVENT.pack(0, 0, etype, code, value))

    def tap_corner(self, sw, sh):
        """左上角 (2,2) 轻触一下：那片是空桌面，不会点到图标或窗口。"""
        x = int(round(2.0 / float(sw) * 32767))
        y = int(round(2.0 / float(sh) * 32767))
        self._tid += 1
        tid = self._tid
        self._e(EV_ABS, ABS_MT_SLOT, 0)
        self._e(EV_ABS, ABS_MT_TRACKING_ID, tid)
        self._e(EV_ABS, ABS_MT_POSITION_X, x)
        self._e(EV_ABS, ABS_MT_POSITION_Y, y)
        self._e(EV_KEY, BTN_TOUCH, 1)
        self._e(EV_SYN, 0, 0)
        time.sleep(0.03)
        self._e(EV_ABS, ABS_MT_TRACKING_ID, -1)
        self._e(EV_KEY, BTN_TOUCH, 0)
        self._e(EV_SYN, 0, 0)


class WarpPointer:
    """常驻的绝对坐标 uinput 指针，只用来把光标摆到指定坐标。

    ABS_X/ABS_Y（0..32767）+ BTN_LEFT 的设备，libinput/合成器会当成外接绝对鼠标，
    事件里的坐标就是屏幕坐标，指针直接被摆过去——虚拟机的「鼠标无缝模式」用的
    就是这套。相对设备只能推、算不出落点，所以回中要靠它。
    """

    def __init__(self):
        fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        for ev in (EV_SYN, EV_KEY, EV_ABS):
            fcntl.ioctl(fd, UI_SET_EVBIT, ev)
        fcntl.ioctl(fd, UI_SET_KEYBIT, BTN_LEFT)
        for code in (ABS_X, ABS_Y):
            fcntl.ioctl(fd, UI_SET_ABSBIT, code)
            info = struct.pack("iiiiii", 0, 0, 32767, 0, 0, 0)
            fcntl.ioctl(fd, UI_ABS_SETUP, struct.pack("H2x", code) + info)
        name = b"touch2mouse warp"
        setup = (struct.pack("HHHH", 3, 0x1234, 0x567A, 1)
                 + name[:79].ljust(80, b"\0") + struct.pack("I", 0))
        fcntl.ioctl(fd, UI_DEV_SETUP, setup)
        fcntl.ioctl(fd, UI_DEV_CREATE)
        time.sleep(0.3)
        self.fd = fd

    def warp(self, lx, ly, sw, sh):
        ax = int(round(float(lx) / float(sw) * 32767))
        ay = int(round(float(ly) / float(sh) * 32767))
        # 内核/合成器会把「和上次上报值一样」的绝对坐标当重复事件丢掉，
        # 所以先发一个相邻的临时值，再发目标值——第二次一定要变化。
        if getattr(self, "_last", None) == (ax, ay):
            px = ax - 1 if ax > 0 else ax + 1
            os.write(self.fd, INPUT_EVENT.pack(0, 0, EV_ABS, ABS_X, px))
            os.write(self.fd, INPUT_EVENT.pack(0, 0, EV_ABS, ABS_Y, ay))
            os.write(self.fd, INPUT_EVENT.pack(0, 0, EV_SYN, 0, 0))
        os.write(self.fd, INPUT_EVENT.pack(0, 0, EV_ABS, ABS_X, ax))
        os.write(self.fd, INPUT_EVENT.pack(0, 0, EV_ABS, ABS_Y, ay))
        os.write(self.fd, INPUT_EVENT.pack(0, 0, EV_SYN, 0, 0))
        self._last = (ax, ay)


class Mouse:
    def __init__(self):
        fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        for ev in (EV_SYN, EV_KEY, EV_REL):
            fcntl.ioctl(fd, UI_SET_EVBIT, ev)
        for rel in (REL_X, REL_Y, REL_WHEEL, REL_HWHEEL):
            fcntl.ioctl(fd, UI_SET_RELBIT, rel)
        for key in (BTN_LEFT, BTN_RIGHT):
            fcntl.ioctl(fd, UI_SET_KEYBIT, key)
        name = b"touch2mouse pad widget"
        setup = (struct.pack("HHHH", 3, 0x1234, 0x5679, 1)
                 + name[:79].ljust(80, b"\0") + struct.pack("I", 0))
        fcntl.ioctl(fd, UI_DEV_SETUP, setup)
        fcntl.ioctl(fd, UI_DEV_CREATE)
        time.sleep(0.4)
        self.fd = fd
        self.accx = 0.0        # 亚像素余量
        self.accy = 0.0

    def _e(self, etype, code, value):
        os.write(self.fd, INPUT_EVENT.pack(0, 0, etype, code, value))

    def _syn(self):
        self._e(EV_SYN, 0, 0)

    def rel(self, dx, dy):
        self.accx += dx
        self.accy += dy
        ix = int(round(self.accx))
        iy = int(round(self.accy))
        if not ix and not iy:
            return
        self.accx -= ix
        self.accy -= iy
        if ix:
            self._e(EV_REL, REL_X, ix)
        if iy:
            self._e(EV_REL, REL_Y, iy)
        self._syn()

    def wheel(self, steps, horiz=False):
        code = REL_HWHEEL if horiz else REL_WHEEL
        for _ in range(abs(int(steps))):
            self._e(EV_REL, code, 1 if steps > 0 else -1)
            self._syn()

    def press(self, code=BTN_LEFT):
        self._e(EV_KEY, code, 1)
        self._syn()

    def release(self, code=BTN_LEFT):
        self._e(EV_KEY, code, 0)
        self._syn()

    def click(self, code=BTN_LEFT):
        self.press(code)
        self.release(code)


class _TP:
    """把 FIFO 里的触摸点包成 QEventPoint 的样子，直接喂给原有的分区逻辑。"""
    __slots__ = ("_id", "_p", "_g")

    def __init__(self, pid, local, glob):
        self._id = pid
        self._p = local
        self._g = glob

    def id(self):
        return self._id

    def position(self):
        return self._p

    def globalPosition(self):
        return self._g


def read_conf(key, default=""):
    try:
        with open(CONF) as f:
            for line in f:
                if line.startswith(key + "="):
                    return line.split("=", 1)[1].strip()
    except Exception:
        pass
    return default


def read_mode():
    """当前模式：off=小窗 / pad=全屏触控板 / abs=直指。全屏、直指时小窗自动隐身。"""
    try:
        with open(CONF) as f:
            for line in f:
                if line.startswith("MODE="):
                    return line.split("=", 1)[1].strip()
    except Exception:
        pass
    return "off"


STATE_FILE = os.path.expanduser("~/.config/touch2mouse.state")


def read_state():
    """on=小窗模拟启用 / off=禁用（纯触摸，不做任何模拟）"""
    try:
        v = open(STATE_FILE).read().strip()
        if v in ("on", "off"):
            return v
    except Exception:
        pass
    return "on"


def read_sens(default=1.6):
    try:
        for line in open(CONF):
            if line.startswith("SENS="):
                return float(line.split("=", 1)[1].strip())
    except Exception:
        pass
    return default


class ModeSheet(QWidget):
    """模式选择小面板：触屏友好，放在屏幕右下、托盘上方。

    不用 QMenu / 托盘右键菜单——Plasma 那边的弹出菜单对触摸时好时坏
    （长按有时被当成单击），这里自己画、自己收触摸，跟小窗一样稳。
    """

    ROWS = (("box", "触控板"), ("pad", "全屏触控板"),
            ("abs", "直指模式"), ("off", "关闭（普通触摸）"))
    PAD = 12
    ROW_H = 58
    GAP = 8
    CANCEL_H = 46

    def __init__(self, pad):
        super().__init__(None)
        self.pad = pad
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents, True)
        self.setWindowTitle("触摸鼠标模式")
        h = self.PAD * 2 + len(self.ROWS) * self.ROW_H + (len(self.ROWS) - 1) * self.GAP
        h += self.GAP + 2 + self.CANCEL_H
        self.setFixedSize(320, h)
        self.down = None
        self.hi = None

    def _rects(self):
        out = []
        x, w = self.PAD, self.width() - 2 * self.PAD
        y = self.PAD
        for k, t in self.ROWS:
            out.append((k, t, QRectF(x, y, w, self.ROW_H)))
            y += self.ROW_H + self.GAP
        y += 2
        out.append(("cancel", "取消", QRectF(x, y, w, self.CANCEL_H)))
        return out

    def _cur(self):
        cur = read_mode()
        return "box" if cur == "off" else cur

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(14, 17, 24, 238))
        p.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 16, 16)
        cur = self._cur()
        f = QFont()
        f.setPixelSize(20)
        f.setBold(True)
        p.setFont(f)
        for k, t, r in self._rects():
            if k == "cancel":
                p.setBrush(QColor(38, 43, 54, 235))
                p.setPen(QPen(QColor(255, 255, 255, 26), 1))
            elif k == cur or k == self.hi:
                p.setBrush(QColor(53, 132, 228, 240))
                p.setPen(QPen(QColor(140, 200, 255, 210), 2))
            else:
                p.setBrush(QColor(30, 34, 44, 230))
                p.setPen(QPen(QColor(255, 255, 255, 20), 1))
            p.drawRoundedRect(r, 11, 11)
            p.setPen(QColor(255, 255, 255) if (k == cur or k == self.hi) else QColor(225, 231, 243))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, t)
        p.end()

    def _hit(self, pt):
        for k, t, r in self._rects():
            if r.contains(pt):
                return k
        return None

    def touchEvent(self, ev):
        if self._tip_muted:
            self._tip_muted = False
            self._update_tray_tip()
        et = ev.type()
        if et == QEvent.Type.TouchBegin:
            pts = ev.points()
            if pts:
                self.down = self._hit(pts[0].position())
                self.hi = self.down
                self.update()
            ev.accept()
            return
        if et in (QEvent.Type.TouchUpdate, QEvent.Type.TouchEnd):
            pts = ev.points()
            if pts and et == QEvent.Type.TouchEnd:
                up = self._hit(pts[0].position())
                if up is not None and up == self.down:
                    self._pick(up)
                self.down = None
                self.hi = None
                self.update()
            ev.accept()
            return
        super().touchEvent(ev)

    def mousePressEvent(self, ev):
        self.down = self._hit(QPointF(ev.position()))
        self.hi = self.down
        self.update()

    def mouseReleaseEvent(self, ev):
        up = self._hit(QPointF(ev.position()))
        if up is not None and up == self.down:
            self._pick(up)
        self.down = None
        self.hi = None
        self.update()

    def _pick(self, key):
        if key == "cancel":
            self.hide()
            return
        self.hide()
        self.pad.set_mode(key)

    def popup(self):
        scr = QGuiApplication.primaryScreen().availableGeometry()
        self.move(scr.right() - self.width() - 18,
                  scr.bottom() - self.height() - 10)
        self.show()
        self.raise_()
        self.update()
        dbg("sheet popup cur=%s" % self._cur())


class Pad(QWidget):
    sig_kwin_ready = pyqtSignal(bool)

    def __init__(self, mouse):
        super().__init__()
        self.pad_on = read_state() == "on"      # 禁用时小窗隐藏且不注入指针
        self.setWindowTitle("触控板")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool
                            | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setMinimumSize(MIN_W, MIN_H)
        self.m = mouse
        self._tip_muted = False
        try:
            self.wp = WarpPointer()
        except Exception as e:
            self.wp = None
            dbg("warp dev init err %s" % e)
        try:
            self.tp = TouchHider()
        except Exception as e:
            self.tp = None
            dbg("hide dev init err %s" % e)
        self._ticked = False
        self.mvx = 0.0
        self.mvy = 0.0
        self.sens = read_sens()
        self.hi = None
        self.zone = None
        self.pressed = False
        self.dist = 0.0
        self.t0 = 0.0
        self.anchor = QPointF(0, 0)
        self.start_local = QPointF(0, 0)
        self.anchor_geom = QRect(0, 0, 520, 420)
        self.last = QPointF(0, 0)
        self.two_last = QPointF(0, 0)
        self.two_v = 0.0
        self.two_h = 0.0
        self.two_move = 0.0
        self.sid = ""
        self.was_locked = None
        self.locked = False
        self.drag_ref = None
        self.drag_miss = 0
        self.drag_hold = False
        self.user_hidden = False
        self.soft_hidden = False
        self.mode_visible = read_mode() not in ("pad", "abs")
        # 软隐藏：透明度 0 + 输入区域清空，窗口不销毁
        self.reveal_pending = True      # 启动后等 KWin 摆好位置再露面，避免先闪在屏幕中间
        self.alpha = 90
        self.scroll_unit = 18.0
        self.two_unit = 26.0
        self._load_scroll()
        self._load_geo()
        dbg("start geo=%d,%d %dx%d sens=%.2f screen=%s"
            % (self.x(), self.y(), self.width(), self.height(), self.sens,
               QGuiApplication.primaryScreen().geometry()))

        self.tick = QTimer(self)
        self.tick.timeout.connect(self.on_tick)
        self.tick.start(300)

        # 拖动/缩放：按触摸屏绝对坐标以 60Hz 跟手，不依赖窗口自身坐标系
        self.drag_timer = QTimer(self)
        self.drag_timer.setInterval(16)
        self.drag_timer.timeout.connect(self.on_drag_tick)
        # 指针输出节流：触摸事件常常一阵一阵来，按 8ms 均匀吐，避免一顿一顿
        self.mv_timer = QTimer(self)
        self.mv_timer.setInterval(8)
        self.mv_timer.timeout.connect(self._flush_move)

        # 右侧滚动滑块：松手回中
        self.sl_off = 0.0
        self.sl_last = 0.0
        self.sl_acc = 0.0
        self.spring = QTimer(self)
        self.spring.setInterval(16)
        self.spring.timeout.connect(self.on_spring)

        threading.Thread(target=self._lock_loop, daemon=True).start()
        self._make_tray()
        self.sig_kwin_ready.connect(self._on_kwin_ready)

    # ---------- 软隐藏 / 出现 ----------
    def _set_soft_hidden(self, hide):
        """不真 hide()：Wayland 下把窗口收回再显示等于重开一个窗口，
        KWin 会先按默认策略摆到屏幕中间，再由脚本挪回来 —— 就是那一下“闪回”。
        改成一直挂载，隐藏时透明度 0 + 输入区域清空（触摸直接穿透）。"""
        if hide == self.soft_hidden:
            return
        self.soft_hidden = hide
        # Qt 在 Wayland 上 setMask 挡不住触摸（实测事件照样进来），所以交给 KWin：
        # 写一个 hide 标志，KWin 脚本每 150ms 读一次，隐身时把窗口最小化
        # （最小化=不绘制、不吃触摸，几何保留 → 恢复时不会先闪到屏幕中间）
        try:
            with open(HIDE_FILE, "w") as f:
                f.write("1" if hide else "0")
        except Exception as e:
            dbg("hide file err %s" % e)
        try:
            self.setWindowOpacity(0.0 if hide else 1.0)     # 真实透明度在 _paint 里按 alpha 画
            if not hide:
                self.update()
        except Exception as e:
            dbg("soft hidden err %s" % e)
        dbg("soft hidden=%s" % hide)

    def _apply_vis(self):
        vis = ((not self.locked) and (not self.user_hidden)
               and (not self.reveal_pending) and self.mode_visible
               and self.pad_on)
        self._set_soft_hidden(not vis)

    def _on_kwin_ready(self, ok):
        dbg("kwin ready=%s" % ok)
        QTimer.singleShot(80, self._reveal)     # 留一帧让脚本把几何应用上

    def _reveal(self):
        if not self.reveal_pending:
            return
        self.reveal_pending = False
        self._apply_vis()
        dbg("reveal")

    def _lane_rect(self):
        w, h = self.width(), self.height()
        top = HEADER_H + 8
        bh = max(40, h - HEADER_H - BTN_H - 14)
        return QRectF(w - MARGIN - LANE_W, top + 8,
                      LANE_W, max(24, bh - 16))

    def _thumb_rect(self):
        lane = self._lane_rect()
        th = min(62.0, max(30.0, lane.height() * 0.30))
        cy = lane.center().y() + self.sl_off
        return QRectF(lane.center().x() - (LANE_W - 8) / 2.0, cy - th / 2.0,
                      LANE_W - 8, th)

    def _lane_travel(self):
        lane = self._lane_rect()
        return max(1.0, (lane.height() - self._thumb_rect().height()) / 2.0)

    def on_spring(self):
        self.sl_off *= 0.72
        if abs(self.sl_off) < 0.6:
            self.sl_off = 0.0
            self.spring.stop()
            dbg("spring back to center")
        self.update()

    def on_drag_tick(self):
        if self.zone not in ("HEAD", "GRIP"):
            self.drag_timer.stop()
            return
        a = read_abs()
        if a is None:
            self.drag_miss += 1
            if self.drag_miss > 20:
                self.drag_timer.stop()
            return
        self.drag_miss = 0
        scr = QGuiApplication.primaryScreen().geometry()
        lx = a[0] * scr.width()
        ly = a[1] * scr.height()
        if self.drag_ref is None:
            self.drag_ref = (lx, ly)
            return
        dx = int(round(lx - self.drag_ref[0]))
        dy = int(round(ly - self.drag_ref[1]))
        if dx == 0 and dy == 0:
            return
        if self.zone == "HEAD":
            self.dgeom.moveTo(self.anchor_geom.topLeft() + QPoint(dx, dy))
        else:
            self.dgeom.setWidth(max(MIN_W, self.anchor_geom.width() + dx))
            self.dgeom.setHeight(max(MIN_H, self.anchor_geom.height() + dy))
        self.setGeometry(self.dgeom)
        self.push_geom()
        dbg("drag d=(%d,%d) -> %s" % (dx, dy, self.geom_str()))

    # ---------- 配置 ----------
    def _load_geo(self):
        scr = QGuiApplication.primaryScreen().availableGeometry()
        a = 90
        try:
            g = json.load(open(GEO))
            w = max(MIN_W, int(g.get("w", 520)))
            h = max(MIN_H, int(g.get("h", 420)))
            x = int(g.get("x", scr.right() - w - 40))
            y = int(g.get("y", scr.bottom() - h - 120))
            a = int(g.get("alpha", 90))
        except Exception:
            w, h = 520, 420
            x = scr.right() - w - 40
            y = scr.bottom() - h - 120
        self.alpha = min(100, max(30, a))
        x = min(max(scr.left(), x), scr.right() - w)
        y = min(max(scr.top(), y), scr.bottom() - h)
        self.dgeom = QRect(x, y, w, h)
        self.setGeometry(self.dgeom)

    def _save_geo(self):
        try:
            g = self.dgeom
            os.makedirs(os.path.dirname(GEO), exist_ok=True)
            json.dump({"x": g.x(), "y": g.y(), "w": g.width(), "h": g.height(),
                       "alpha": self.alpha}, open(GEO, "w"))
        except Exception:
            pass

    def _load_alpha(self):
        """只读 alpha，供定时轮询（设置面板改完立刻生效，不用重启）"""
        try:
            a = int(json.load(open(GEO)).get("alpha", self.alpha))
        except Exception:
            return
        a = min(100, max(30, a))
        if a != self.alpha:
            self.alpha = a
            self.update()

    def _load_scroll(self):
        """滚动格距：设置面板里的「滚动」滑块写进 json，这里热读取"""
        try:
            v = float(json.load(open(GEO)).get("scroll", 18))
        except Exception:
            v = 18.0
        v = min(60.0, max(6.0, v))
        if abs(v - self.scroll_unit) > 0.01:
            self.scroll_unit = v
            self.two_unit = v * 26.0 / 18.0

    def geom_str(self):
        g = self.dgeom
        return "%d,%d,%d,%d" % (g.x(), g.y(), g.width(), g.height())

    def push_geom(self):
        try:
            with open(GEOM_FILE, "w") as f:
                f.write(self.geom_str())
        except Exception:
            pass

    def on_tick(self):
        mv = read_mode() not in ("pad", "abs")
        self._ext_update(mv)     # 全屏/直指时小窗隐身，切回来不用重启进程
        try:
            with open(TOUCH_LIVE, "w") as f:
                f.write("1" if getattr(self, "ext_on", False) else "0")
        except Exception:
            pass
        on = read_state() == "on" or read_mode() in ("pad", "abs")
        if on != self.pad_on:
            was_on = self.pad_on
            self.pad_on = on
            dbg("pad_on=%s" % on)
            if (not on) and was_on and self._ticked:
                # 刚被禁用（设置面板/脚本路径）：指针压在托盘图标上的话，收回正中
                self._recenter_pointer()
                self._hide_cursor()
            self.update()
            self._update_tray_tip()
        if mv != self.mode_visible:
            self.mode_visible = mv
            dbg("mode_visible=%s" % mv)
            self._update_tray_tip()
        self.sens = read_sens()
        self._load_alpha()
        self._load_scroll()
        self.push_geom()
        locked = self.locked          # 由后台线程刷新，GUI 线程不再跑子进程
        if locked != self.was_locked:
            dbg("lock=%s" % locked)
            self.was_locked = locked
        self._apply_vis()
        self._ticked = True

    def _query_locked(self):
        """锁屏状态。返回 True/False/None（None=这次没读到，保持原值）。

        以前只用 loginctl：多会话时 show-user Display 可能返回多行，拼出来的
        session id 非法，show-session 一直失败，locked 就永久停在旧值——表现为
        锁屏一次之后解锁，小窗再也不回来。现在优先问 KDE 的 ScreenSaver（快且
        跟着合成器走），两条路都失败才放弃这一轮。
        """
        for name, path in (("org.freedesktop.ScreenSaver", "/ScreenSaver"),
                           ("org.kde.screensaver", "/ScreenSaver")):
            try:
                out = subprocess.run(
                    ["gdbus", "call", "--session", "--dest", name,
                     "--object-path", path,
                     "--method", "org.freedesktop.ScreenSaver.GetActive"],
                    capture_output=True, text=True, timeout=3).stdout.strip().lower()
                if out.startswith("("):
                    return "true" in out
            except Exception:
                pass
        try:
            ids = subprocess.run(
                ["loginctl", "show-user", os.environ.get("USER", "haha"),
                 "-p", "Display", "--value"],
                capture_output=True, text=True, timeout=5).stdout.split()
            for sid in ids:
                if not sid.isdigit():
                    continue
                v = subprocess.run(
                    ["loginctl", "show-session", sid,
                     "-p", "LockedHint", "--value"],
                    capture_output=True, text=True, timeout=5).stdout.strip()
                if v in ("yes", "no"):
                    self.sid = sid
                    return v == "yes"
        except Exception:
            pass
        return None

    def _lock_loop(self):
        """锁屏检测放在后台线程：以前在 GUI 线程每 2 秒跑两次 loginctl（各 5~20ms，
        忙时会抖到 100ms+），表现为指针每隔两秒卡一下。"""
        while True:
            v = self._query_locked()
            if v is not None:
                self.locked = v
            time.sleep(2)

    def _locked(self):
        return self.locked

    # ---------- 触摸 ----------
    def _cfg_rect(self):
        return QRectF(self.width() - GRIP_W - 34, 0, 34, HEADER_H)

    def _zone_at(self, p):
        x, y = p.x(), p.y()
        w, h = self.width(), self.height()
        if y < HEADER_H:
            if x >= w - GRIP_W:
                return "GRIP"
            if x >= w - GRIP_W - 34:
                return "CFG"
            return "HEAD"
        if y > h - BTN_H + 2:
            return "L" if x < w / 2 else "R"
        if self._lane_rect().adjusted(-4, -4, 4, 4).contains(QPointF(x, y)):
            return "SCROLL"
        return "BODY"

    def _reset(self):
        self.drag_timer.stop()
        for code, v in list(getattr(self, "held", {}).items()):
            if v:
                try:
                    self.m.release(code)
                except Exception:
                    pass
        self.held = {}
        self.tp = {}
        self.zone = None
        self.dist = 0.0
        self.hi = None
        self.update()

    def _pt_new(self, pt):
        pos = pt.position()
        z = self._zone_at(pos)
        st = {"zone": z, "last": QPointF(pos), "dist": 0.0,
              "t0": time.time(), "dx": 0.0, "dy": 0.0}
        self.tp[pt.id()] = st
        if z in ("L", "R"):
            code = BTN_LEFT if z == "L" else BTN_RIGHT
            st["code"] = code
            if not self.held.get(code):
                self.held[code] = True
                self.m.press(code)          # 按住即按下，抬手才抬起 -> 能拖选/框选
            self.hi = z
            self.update()
        elif z == "CFG":
            self.hi = "CFG"
            self.update()
        elif z == "SCROLL":
            self.spring.stop()
            st["sl_last"] = pos.y()
            self.sl_acc = 0.0
        elif z in ("HEAD", "GRIP"):
            self.zone = z
            st["anchor_geom"] = QRect(self.dgeom)
            st["gp0"] = pt.globalPosition()
            self.anchor_geom = QRect(self.dgeom)
            self.drag_ref = None
            self.drag_miss = 0
            self.drag_timer.start()
        dbg("t%d begin zone=%s p=(%.0f,%.0f)" % (pt.id(), z, pos.x(), pos.y()))

    def _pt_move(self, pt):
        st = self.tp.get(pt.id())
        if not st:
            return
        pos = pt.position()
        z = st["zone"]
        dx = pos.x() - st["last"].x()
        dy = pos.y() - st["last"].y()
        st["dist"] += abs(dx) + abs(dy)
        st["last"] = QPointF(pos)
        if z == "BODY":
            st["dx"] += dx
            st["dy"] += dy
        elif z in ("HEAD", "GRIP"):
            if self.drag_timer.isActive():
                return                  # 由绝对坐标定时器驱动，避免两套基准打架
            gp = pt.globalPosition()
            d = (gp - st["gp0"]).toPoint()
            if z == "HEAD":
                self.dgeom.moveTo(st["anchor_geom"].topLeft() + d)
            else:
                self.dgeom.setWidth(max(MIN_W, st["anchor_geom"].width() + d.x()))
                self.dgeom.setHeight(max(MIN_H, st["anchor_geom"].height() + d.y()))
            self.setGeometry(self.dgeom)
            self.push_geom()
        elif z == "SCROLL":
            st["sl_last"] = pos.y()
            travel = self._lane_travel()
            self.sl_off = max(-travel, min(travel, self.sl_off + dy))
            self.sl_acc += dy
            while abs(self.sl_acc) >= self.scroll_unit:
                step = int(self.sl_acc / self.scroll_unit)
                self.sl_acc -= step * self.scroll_unit
                self.m.wheel(-step)
            self.update()

    def _pt_end(self, pid):
        st = self.tp.pop(pid, None)
        if not st:
            return
        z = st["zone"]
        dt = time.time() - st["t0"]
        if z in ("L", "R"):
            code = st.get("code", BTN_LEFT)
            still = any(x.get("code") == code for x in self.tp.values())
            if not still and self.held.get(code):
                self.held[code] = False
                if code == BTN_LEFT:
                    self.m.release(code)
                else:
                    self.m.release(code)
            self.hi = None
            self.update()
        elif z == "CFG":
            self.hi = None
            self.update()
            if st["dist"] < 40:
                self.open_settings()      # 齿轮 = 打开设置面板
        elif z == "HEAD":
            self.zone = None
            self.drag_timer.stop()
            self._save_geo()
            if st["dist"] < DRAG_START and dt >= 0.6:
                self._popup_menu()      # 标题栏长按 = 模式面板
        elif z == "GRIP":
            self.zone = None
            self.drag_timer.stop()
            self._save_geo()
        elif z == "SCROLL":
            self.spring.start()
        dbg("t%d end zone=%s dist=%.0f dt=%.2f" % (pid, z, st["dist"], dt))

    # ---------- 独占触摸输入源 ----------
    def _ext_ensure(self):
        if getattr(self, "ext_q", None) is None:
            from collections import deque
            self.ext_q = deque()
        if getattr(self, "ext_thr", None) is None:
            self.ext_thr = threading.Thread(target=self._ext_reader, daemon=True)
            self.ext_thr.start()
        if getattr(self, "ext_timer", None) is None:
            self.ext_timer = QTimer(self)
            self.ext_timer.setInterval(8)
            self.ext_timer.timeout.connect(self._ext_tick)
        if not self.ext_timer.isActive():
            self.ext_timer.start()

    def _ext_reader(self):
        while True:
            try:
                fd = os.open(TOUCH_FIFO, os.O_RDONLY)
            except Exception:
                time.sleep(0.4)
                continue
            buf = b""
            while True:
                try:
                    chunk = os.read(fd, 8192)
                except OSError:
                    break
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    q = getattr(self, "ext_q", None)
                    if q is not None:
                        try:
                            q.append(line.decode("utf-8", "ignore"))
                        except Exception:
                            pass
            try:
                os.close(fd)
            except Exception:
                pass
            time.sleep(0.2)

    def _ext_update(self, mv):
        """根据配置决定是否改用独占触摸作为输入源。"""
        want = mv and read_conf("EXCLUSIVE", "1") == "1" \
            and (self.pad_on or not hasattr(self, "pad_on")) \
            and not getattr(self, "locked", False)      # 锁屏一律交还触摸屏
        if want == getattr(self, "ext_on", None):
            return
        self.ext_on = want
        self._reset()                 # 换输入源时先放掉按着的键
        q = getattr(self, "ext_q", None)
        if q is not None:
            q.clear()
        if getattr(self, "ext_acc", None) is not None:
            self.ext_acc.clear()
        if want:
            self._ext_ensure()
        else:
            t = getattr(self, "ext_timer", None)
            if t is not None:
                t.stop()
        dbg("ext_on=%s" % want)

    def _ext_tick(self):
        if not getattr(self, "ext_on", False):
            q = getattr(self, "ext_q", None)
            if q:
                q.clear()
            return
        q = getattr(self, "ext_q", None)
        if not q:
            return
        ox = float(self.x())
        oy = float(self.y())
        batch = []
        while q and len(batch) < 400:
            try:
                batch.append(q.popleft())
            except IndexError:
                break
        for s in batch:
            p = s.split()
            if len(p) < 2:
                continue
            try:
                kind = p[0]
                pid = int(float(p[1]))
            except ValueError:
                continue
            if kind == "e":
                acc = getattr(self, "ext_acc", None)
                if acc is not None:
                    acc.discard(pid)
                self._pt_end(pid)
                continue
            if len(p) < 4:
                continue
            try:
                gx = float(p[2])
                gy = float(p[3])
            except ValueError:
                continue
            loc = QPointF(gx - ox, gy - oy)
            acc = getattr(self, "ext_acc", None)
            if acc is None:
                self.ext_acc = set()
                acc = self.ext_acc
            if kind == "b":
                if not (0 <= loc.x() <= self.width() and 0 <= loc.y() <= self.height()):
                    continue                 # 窗口外的触摸不参与
                acc.add(pid)
                self._pt_new(_TP(pid, loc, QPointF(gx, gy)))
            elif pid in acc:
                self._pt_move(_TP(pid, loc, QPointF(gx, gy)))
        self._flush_body()

    def _flush_body(self):
        body = [(k, st) for k, st in self.tp.items() if st["zone"] == "BODY"]
        if not body:
            self.two_last = None
            self.two_n = 0
            return
        if len(body) == 1:
            st = body[0][1]
            bdx, bdy = st["dx"], st["dy"]
            st["dx"] = st["dy"] = 0.0
            if bdx or bdy:
                self._push_move(bdx, bdy)
            self.two_last = None
            self.two_n = 1
            return
        cx = sum(st["last"].x() for _, st in body) / len(body)
        cy = sum(st["last"].y() for _, st in body) / len(body)
        if self.two_n != len(body) or self.two_last is None:
            self.two_n = len(body)
            self.two_last = QPointF(cx, cy)
            for _, st in body:
                st["dx"] = st["dy"] = 0.0
            return
        ddx = cx - self.two_last.x()
        ddy = cy - self.two_last.y()
        self.two_last = QPointF(cx, cy)
        for _, st in body:
            st["dx"] = st["dy"] = 0.0
        self.two_v += ddy
        self.two_h += ddx
        while abs(self.two_v) >= self.two_unit:
            step = int(self.two_v / self.two_unit)
            self.two_v -= step * self.two_unit
            self.m.wheel(-step)
        while abs(self.two_h) >= self.two_unit:
            step = int(self.two_h / self.two_unit)
            self.two_h -= step * self.two_unit
            self.m.wheel(step, True)

    def _push_move(self, dx, dy):
        # 手指位移先进目标池；真正吐给系统由 8ms 定时器分段完成。
        # 触摸事件本身只有 ~40Hz（一次动 20 多像素），直接整块吐就是一顿一顿。
        self.mvx += dx * self.sens
        self.mvy += dy * self.sens
        if not self.mv_timer.isActive():
            self.mv_timer.start()

    def _flush_move(self):
        tx, ty = self.mvx, self.mvy
        if abs(tx) < 1.0 and abs(ty) < 1.0:
            self.mvx = self.mvy = 0.0
            self.mv_timer.stop()
            if tx or ty:
                self.m.rel(tx, ty)
            return
        sx, sy = tx * 0.45, ty * 0.45       # 分 3~4 段吐完，输出约 125Hz
        self.mvx -= sx
        self.mvy -= sy
        self.m.rel(sx, sy)

    def event(self, e):
        t = e.type()
        T = e.Type
        if not hasattr(self, "tp"):
            self.held = {}
            self.tp = {}
            self.two_last = None
            self.two_n = 0
        if not getattr(self, "pad_on", True) and t in (T.TouchBegin, T.TouchUpdate,
                                     T.TouchEnd, T.TouchCancel):
            return True                      # 已禁用：不模拟，手指当普通触摸
        if t == T.TouchCancel:
            self._reset()
            return True
        if t not in (T.TouchBegin, T.TouchUpdate, T.TouchEnd):
            return super().event(e)
        pts = list(e.points())
        for pt in pts:
            if pt.id() not in self.tp and pt.state() != QEventPoint.State.Released:
                self._pt_new(pt)
        for pt in pts:
            if pt.id() in self.tp and pt.state() == QEventPoint.State.Released:
                self._pt_end(pt.id())
        for pt in pts:
            if pt.id() in self.tp and pt.state() in (QEventPoint.State.Pressed,
                                                     QEventPoint.State.Updated,
                                                     QEventPoint.State.Stationary):
                self._pt_move(pt)
        ids = [pt.id() for pt in pts]
        for pid in [k for k in list(self.tp.keys()) if k not in ids]:
            self._pt_end(pid)
        self._flush_body()
        return True

    # ---------- 任务栏图标 ----------
    def _tray_icon(self):
        on = getattr(self, "pad_on", True)
        pm = QPixmap(64, 64)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        col = QColor(76, 194, 255) if on else QColor(140, 145, 155)
        p.setPen(QPen(col, 5))
        p.setBrush(QColor(col.red(), col.green(), col.blue(), 44 if on else 18))
        p.drawRoundedRect(QRectF(6, 12, 52, 40), 9, 9)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(col.red(), col.green(), col.blue(), 255 if on else 140))
        p.drawRoundedRect(QRectF(13, 43, 15, 6), 3, 3)
        p.drawRoundedRect(QRectF(36, 43, 15, 6), 3, 3)
        if not on:
            p.setPen(QPen(QColor(236, 240, 250, 235), 6))
            p.drawLine(QPointF(15, 49), QPointF(49, 15))
        p.end()
        return QIcon(pm)

    def _make_tray(self):
        self.tray = QSystemTrayIcon(self._tray_icon(), self)
        self.tray.setToolTip("触摸鼠标")
        m = QMenu()

        self.act_show = QAction("隐藏触控板", m)
        self.act_show.triggered.connect(self.toggle_visible)
        m.addAction(self.act_show)
        m.addSeparator()

        self.mode_acts = {}
        self.mode_group = QActionGroup(m)
        self.mode_group.setExclusive(True)
        for key, text in (("box", "触控板"), ("pad", "全屏触控板"),
                          ("abs", "直指模式"), ("off", "关闭（普通触摸）")):
            a = QAction(text, m)
            a.setCheckable(True)
            a.triggered.connect(lambda _=False, k=key: self.set_mode(k))
            self.mode_group.addAction(a)
            m.addAction(a)
            self.mode_acts[key] = a

        m.addSeparator()
        a = QAction("设置…", m)
        a.triggered.connect(self.open_settings)
        m.addAction(a)
        a = QAction("退出", m)
        a.triggered.connect(QApplication.instance().quit)
        m.addAction(a)

        m.aboutToShow.connect(self._sync_mode_checks)
        self._sync_mode_checks()
        # 托盘菜单只留「设置…」：长按/右键点它即进设置面板
        tray_menu = QMenu()
        a_set = QAction("设置…", tray_menu)
        def _settings_from_menu():
            self._dismiss_tray_popup()
            self.open_settings()
        a_set.triggered.connect(_settings_from_menu)
        tray_menu.addAction(a_set)

        self.tray.setContextMenu(tray_menu)
        self.tray.activated.connect(self._tray_clicked)
        self.tray.show()
        self._update_tray_tip()

    def _sync_mode_checks(self):
        """按 /etc/touch2mouse.conf 的 MODE 打勾：off 就是小窗（关掉时小窗进程已不在，
        菜单也就没了），pad=全屏，abs=直指。"""
        cur = read_mode()
        if cur == "off":
            cur = "box"
        for k, a in getattr(self, "mode_acts", {}).items():
            a.setChecked(k == cur)

    def _popup_menu(self):
        """弹出模式选择小面板（触屏可靠；托盘长按/右键菜单时好时坏，只当备用）。"""
        try:
            if getattr(self, "sheet", None) is None:
                self.sheet = ModeSheet(self)
            self.sheet.popup()
        except Exception as e:
            dbg("sheet err %s" % e)

    def _tray_clicked(self, reason):
        """单击 = 启用/禁用触摸鼠标；长按（右键/Context）= 打开设置"""
        # Qt6 经 DBus 送来的 reason 是 int，不能直接和枚举比较
        r = int(getattr(reason, "value", reason))
        if r in (1, 2, 4):          # Context / DoubleClick / MiddleClick -> 设置
            self._dismiss_tray_popup()
            self.open_settings()
            return
        if r == 3:                  # Trigger -> 启用/禁用
            self.toggle_enabled()
            self._dismiss_tray_popup()

    def _dismiss_tray_popup(self):
        """点完托盘图标抬手后指针还压在图标上，Plasma 的悬停提示就一直挂着不消失
        （画面右下角留一条「触摸鼠标：已禁用｜单击切换」）。这里先清空提示文字，
        再把指针挪开 72/48 像素让 Plasma 重新判定悬停，1.5 秒后把提示改回来。"""
        try:
            self.tray.setToolTip("")
        except Exception:
            pass
        # 提示文案先清掉，等下次碰到触控板再恢复，免得 Plasma 的悬停条挂死在图标上
        self._tip_muted = True
        if not self.pad_on:
            # 禁用瞬间把指针收回屏幕正中：指针离开托盘图标，悬停条自然就没了
            self._recenter_pointer()
            self._hide_cursor()
        QTimer.singleShot(1500, self._update_tray_tip)

    def _hide_cursor(self):
        """补一次角落轻触，让合成器立刻把光标藏起来（它只在触摸时隐藏光标）。"""
        if self.tp is None:
            return
        try:
            sw, sh = [int(v) for v in read_conf("SCREEN", "1440x900").lower().split("x")]
        except Exception:
            sw, sh = 1440, 900
        try:
            self.tp.tap_corner(sw, sh)
        except Exception:
            pass

    def _recenter_pointer(self):
        """把指针收回屏幕正中：用常驻绝对设备直接给坐标，一步到位。

        相对设备只能「推」、算不出落点；绝对设备要是没建成，才退回
        「顶角 + 推半屏」的相对注入老办法（两次 rel 必须隔一帧发）。
        """
        try:
            sw, sh = [int(v) for v in read_conf("SCREEN", "1440x900").lower().split("x")]
        except Exception:
            sw, sh = 1440, 900
        if self.wp is not None:
            try:
                self.wp.warp(sw / 2.0, sh / 2.0, sw, sh)
                return
            except Exception:
                pass
        try:
            self.m.rel(-5000.0, -5000.0)      # 顶到左上角（越界被钳住）
        except Exception:
            return
        QTimer.singleShot(60, lambda: self.m.rel(sw / 2.0, sh / 2.0))

    def _last_mode(self):
        try:
            v = open(LAST_MODE_FILE).read().strip()
            if v in ("abs", "pad", "box"):
                return v
        except Exception:
            pass
        return "box"

    def _write_state(self, v):
        try:
            with open(STATE_FILE, "w") as f:
                f.write(v + "\n")
        except Exception as e:
            dbg("state write err %s" % e)

    def toggle_enabled(self):
        """单击：启用=回到小窗并模拟；禁用=不模拟（纯触摸）。图标全程常驻。"""
        if self.pad_on:
            self._write_state("off")
            self.set_mode("off")            # 停引擎，MODE 归小窗
        else:
            self._write_state("on")
            self.set_mode(self._last_mode())   # 恢复到上次选的模式（默认触控板）
        self.pad_on = read_state() == "on"
        self.mode_visible = read_mode() not in ("pad", "abs")
        self._apply_vis()
        self._update_tray_tip()

    def _update_tray_tip(self):
        m = read_mode()
        if not self.pad_on:
            t = "触摸鼠标：已禁用"
        elif m == "abs":
            t = "触摸鼠标：已启用·直指"
        elif m == "pad":
            t = "触摸鼠标：已启用·全屏触控板"
        else:
            t = "触摸鼠标：已启用·触控板"
        try:
            if self._tip_muted:
                self.tray.setToolTip("")      # 刚点过托盘：别再让悬停条挂回图标上
            else:
                self.tray.setToolTip(t + "｜单击切换")
            self.tray.setIcon(self._tray_icon())
        except Exception:
            pass

    def toggle_visible(self):
        self.user_hidden = not self.user_hidden
        self.reveal_pending = False
        self._apply_vis()
        self.act_show.setText("显示触控板" if self.user_hidden else "隐藏触控板")
        dbg("tray toggle hidden=%s" % self.user_hidden)

    def set_mode(self, mode):
        try:
            subprocess.run(["sudo", "-n", SETSH, mode], timeout=15)
            dbg("set mode %s" % mode)
            self._sync_mode_checks()
            self.pad_on = read_state() == "on" or read_mode() in ("pad", "abs")
            self.mode_visible = read_mode() not in ("pad", "abs")
            self._apply_vis()
            self._update_tray_tip()
        except Exception as e:
            dbg("set mode err %s" % e)

    def open_settings(self):
        try:
            env = dict(os.environ)
            env.setdefault("XDG_RUNTIME_DIR", "/run/user/1000")
            env.setdefault("DBUS_SESSION_BUS_ADDRESS", "unix:path=/run/user/1000/bus")
            env.setdefault("WAYLAND_DISPLAY", "wayland-1")
            env.setdefault("QT_QPA_PLATFORM", "wayland")
            subprocess.Popen(["/usr/bin/python3", SETTINGS], env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            dbg("settings opened")
        except Exception as e:
            dbg("settings err %s" % e)

    # ---------- 绘制 ----------
    def _btn_rects(self):
        w, h = self.width(), self.height()
        top = h - BTN_H + 2
        bh = BTN_H - 10
        bw = (w - 2 * MARGIN - GAP) / 2.0
        return (QRectF(MARGIN, top, bw, bh),
                QRectF(MARGIN + bw + GAP, top, bw, bh))

    def paintEvent(self, ev):
        try:
            self._paint()
        except Exception:
            import traceback
            traceback.print_exc()

    def _draw_gear(self, p, c, col):
        p.save()
        p.translate(c)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        for i in range(8):
            p.save()
            p.rotate(i * 45)
            p.drawRoundedRect(QRectF(-1.5, -8.8, 3.0, 3.4), 1.2, 1.2)
            p.restore()
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(col, 2.4))
        p.drawEllipse(QPointF(0, 0), 4.0, 4.0)
        p.restore()

    def _paint(self):
        w, h = self.width(), self.height()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        op = self.alpha / 100.0
        p.setOpacity(op)

        # 底板：上浅下深的玻璃质感
        base = QRectF(0.5, 0.5, w - 1, h - 1)
        g = QLinearGradient(0, 0, 0, h)
        g.setColorAt(0.0, QColor(48, 49, 62, 246))
        g.setColorAt(0.55, QColor(33, 34, 43, 246))
        g.setColorAt(1.0, QColor(22, 22, 29, 248))
        path = QPainterPath()
        path.addRoundedRect(base, 18, 18)
        p.setPen(QPen(QColor(255, 255, 255, 50), 1))
        p.setBrush(g)
        p.drawPath(path)

        # 标题栏：稍亮一层，只圆上面两个角
        head = QPainterPath()
        head.addRoundedRect(QRectF(0.5, 0.5, w - 1, HEADER_H + 14), 18, 18)
        p.save()
        p.setClipPath(head)
        p.fillRect(QRectF(0, 0, w, HEADER_H + 14), QColor(255, 255, 255, 11))
        p.restore()
        p.setPen(QPen(QColor(255, 255, 255, 24), 1))
        p.drawLine(12, HEADER_H, w - 12, HEADER_H)

        # 标题 + 状态点（文字和按钮比底板更实一点，透到很淡时也看得清）
        p.setOpacity(max(0.82, op))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(124, 178, 255, 240))
        p.drawEllipse(QPointF(19, HEADER_H / 2 + 1), 3.6, 3.6)
        f = QFont(self.font())
        f.setPixelSize(13)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor(238, 240, 248, 235))
        p.drawText(QRectF(29, 0, w - 29 - GRIP_W, HEADER_H),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "触控板")

        # 右上角：齿轮（设置） + 改大小把手
        cr = self._cfg_rect()
        if self.hi == "CFG":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 30))
            p.drawRoundedRect(cr.adjusted(1, 3, -1, -3), 8, 8)
        self._draw_gear(p, cr.center(),
                        QColor(226, 232, 246, 210 if self.hi == "CFG" else 132))

        p.setPen(QPen(QColor(214, 220, 236, 145), 2,
                      Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for i in range(3):
            o = 10 + i * 6
            p.drawLine(QPointF(w - 13 - o, HEADER_H - 8),
                       QPointF(w - 13, HEADER_H - 8 - o))

        # 触控面：内嵌的一块深色面板
        p.setOpacity(op)
        body = QRectF(MARGIN, HEADER_H + 8, w - 2 * MARGIN,
                      h - HEADER_H - BTN_H - 14)
        if body.height() < 18:
            body.setHeight(18)
        bpath = QPainterPath()
        bpath.addRoundedRect(body, 12, 12)
        bg = QLinearGradient(0, body.top(), 0, body.bottom())
        bg.setColorAt(0.0, QColor(9, 10, 14, 226))
        bg.setColorAt(1.0, QColor(19, 20, 27, 210))
        p.setPen(QPen(QColor(255, 255, 255, 22), 1))
        p.setBrush(bg)
        p.drawPath(bpath)

        # 触控面顶部内阴影
        p.save()
        p.setClipPath(bpath)
        sh = QLinearGradient(0, body.top(), 0, body.top() + 18)
        sh.setColorAt(0.0, QColor(0, 0, 0, 115))
        sh.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(QRectF(body.left(), body.top(), body.width(), 18), sh)
        p.restore()

        # 居中提示 + 左右键
        p.setOpacity(max(0.82, op))
        f2 = QFont(self.font())
        f2.setPixelSize(12)
        p.setFont(f2)
        p.setPen(QColor(208, 214, 230, 112))
        p.drawText(body.adjusted(0, 0, -(LANE_W + LANE_INSET), 0),
                   Qt.AlignmentFlag.AlignCenter,
                   "滑动移动指针    按住左右键拖选    双指滚动")

        # 右侧滚动滑块：拖动滚动，松手自动回中
        lane = self._lane_rect()
        p.setPen(QPen(QColor(255, 255, 255, 20), 1))
        p.setBrush(QColor(0, 0, 0, 120))
        p.drawRoundedRect(lane, LANE_W / 2.0, LANE_W / 2.0)

        th = self._thumb_rect()
        act = (self.zone == "SCROLL")
        if act:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(90, 145, 255, 48))
            p.drawRoundedRect(th.adjusted(-3, -3, 3, 3), 14, 14)
        tg = QLinearGradient(0, th.top(), 0, th.bottom())
        if act:
            tg.setColorAt(0.0, QColor(150, 192, 255, 244))
            tg.setColorAt(1.0, QColor(70, 124, 238, 244))
            p.setPen(QPen(QColor(192, 218, 255, 214), 1))
        else:
            tg.setColorAt(0.0, QColor(234, 239, 250, 196))
            tg.setColorAt(1.0, QColor(186, 194, 212, 180))
            p.setPen(QPen(QColor(255, 255, 255, 44), 1))
        p.setBrush(tg)
        p.drawRoundedRect(th, 11, 11)

        p.setPen(QPen(QColor(64, 72, 90, 175), 1.6,
                      Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        cx, cyy = th.center().x(), th.center().y()
        for s in (-1.0, 1.0):
            p.drawLine(QPointF(cx - 4.5, cyy + s * 2.5),
                       QPointF(cx, cyy + s * 8.5))
            p.drawLine(QPointF(cx + 4.5, cyy + s * 2.5),
                       QPointF(cx, cyy + s * 8.5))

        # 左右键
        for key, rect, label, arrow in (("L", self._btn_rects()[0], "左键", -1),
                                        ("R", self._btn_rects()[1], "右键", 1)):
            on = (self.hi == key)
            if on:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(90, 145, 255, 55))
                p.drawRoundedRect(rect.adjusted(-2, -2, 2, 2), 16, 16)
            gg = QLinearGradient(0, rect.top(), 0, rect.bottom())
            if on:
                gg.setColorAt(0.0, QColor(96, 150, 255, 246))
                gg.setColorAt(1.0, QColor(52, 100, 222, 246))
                p.setPen(QPen(QColor(172, 206, 255, 220), 1))
            else:
                gg.setColorAt(0.0, QColor(64, 66, 80, 238))
                gg.setColorAt(1.0, QColor(39, 40, 50, 238))
                p.setPen(QPen(QColor(255, 255, 255, 32), 1))
            p.setBrush(gg)
            p.drawRoundedRect(rect, 14, 14)

            f3 = QFont(self.font())
            f3.setPixelSize(15)
            f3.setBold(True)
            p.setFont(f3)
            tw = p.fontMetrics().horizontalAdvance(label)
            aw = 11.0
            total = tw + aw + 9
            x0 = rect.center().x() - total / 2.0
            cy = rect.center().y()
            if arrow < 0:
                tri = QPolygonF([QPointF(x0 + aw, cy - 6.0),
                                 QPointF(x0 + aw, cy + 6.0),
                                 QPointF(x0, cy)])
            else:
                tri = QPolygonF([QPointF(x0, cy - 6.0),
                                 QPointF(x0, cy + 6.0),
                                 QPointF(x0 + aw, cy)])
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(244, 246, 252, 242))
            p.drawPolygon(tri)
            p.setPen(QColor(244, 246, 252, 242))
            p.drawText(QRectF(x0 + aw + 9, rect.top(), tw + 6, rect.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)


def start_geomd():
    """几何 D-Bus 小服务（KWin 脚本通过它读我们要的位置）。

    现在优先复用常驻的 touch2mouse-geomd.service：它不会跟着小窗一起退出，
    KWin 脚本就能一直活着，小窗再启动时只要探测一下就行，不用重新 loadScript
    ——那是启动慢的大头。"""
    if not os.path.exists(GEOMD):
        dbg("geomd missing")
        return None
    try:
        pid = int(open(GEOMD_PID).read().strip())
        os.kill(pid, 0)              # 还活着就直接用，别杀
        dbg("geomd reuse pid=%d" % pid)
        return None
    except Exception:
        pass
    try:
        p = subprocess.Popen(["/usr/bin/python3", GEOMD],
                             stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        dbg("geomd pid=%d" % p.pid)
        return p
    except Exception as e:
        dbg("geomd err %s" % e)
        return None


def _kwin_calls():
    """读 geomd 的调用计数（KWin 脚本每轮都会问它要几何）"""
    try:
        return int(open("/tmp/geomd.stat").read().split()[1])
    except Exception:
        return -1


KWIN_NAME = "touch2mouse-pad-kwin"


def start_kwin_helper():
    """让 KWin 脚本把小窗摆在我们要的位置（Wayland 下客户端不能自己定位）。

    坑：KWin 的 Scripting 对同一个 pluginName 反复 unload/load 之后，
    loadScript 会返回旧的 id，但那个脚本对象已经死了——run() 返回成功却什么也不做，
    窗口就永远停在 KWin 默认位置（看起来像"点了没反应"）。
    所以这里：已加载就只 run()；不行就换一个唯一名字重新加载。"""
    js = _find("touch2mouse-pad-kwin.js", "share/touch2mouse")
    if not os.path.exists(js):
        dbg("kwin helper missing")
        return

    def call(obj, method, *args):
        try:
            r = subprocess.run(
                ["gdbus", "call", "--session", "--dest", "org.kde.KWin",
                 "--object-path", obj, "--method", method] + list(args),
                capture_output=True, text=True, timeout=5)
            return r.returncode, r.stdout, r.stderr
        except Exception as e:
            return 1, "", str(e)

    def try_run(name, tag):
        base = _kwin_calls()
        rc, out, err = call("/Scripting", "org.kde.kwin.Scripting.loadScript", js, name)
        sid = "".join(c for c in out if c.isdigit())
        if not sid:
            dbg("kwin load fail %s %s" % (tag, err.strip()[:50]))
            return False
        rc, out, err = call("/Scripting/Script" + sid, "org.kde.kwin.Script.run")
        if rc != 0:
            time.sleep(0.4)
            rc, out, err = call("/Scripting/Script" + sid, "org.kde.kwin.Script.run")
        for _ in range(24):          # geomd 每 150ms 刷新计数，50ms 一问就够，不再白等半秒
            time.sleep(0.05)
            if _kwin_calls() > base:
                dbg("kwin %s sid=%s ok calls %s->%s" % (tag, sid, base, _kwin_calls()))
                return True
        dbg("kwin %s sid=%s rc=%s calls %s->%s (no growth)" % (tag, sid, rc, base, _kwin_calls()))
        return False

    # 已经有一个脚本在跑（geomd 的调用计数在涨）就不要重复加载：
    # 每多一个副本，就多 6~50 次/秒的 D-Bus 往返，副本攒多了整机都会卡
    # geomd 每 150ms 刷新一次调用计数，0.4s 足够判断脚本是否已经在跑（以前睡 1.3s，白等 1 秒）
    c0 = _kwin_calls()
    t0 = time.monotonic()
    while time.monotonic() - t0 < 0.25:
        time.sleep(0.05)
        if _kwin_calls() > c0:
            dbg("kwin helper already alive calls %s->%s" % (c0, _kwin_calls()))
            return True
    if try_run(KWIN_NAME, "base"):
        return True
    # 换成唯一名字再来一次（绕开 KWin 里那个死掉的同名脚本对象）
    if try_run("%s-%d" % (KWIN_NAME, int(time.time())), "unique"):
        return True
    # 最后手段：start() 会把已加载的脚本全部跑起来（走这条会连带复活历史残留副本，
    # 只在个别时候 KWin 的 run() 不生效时用）
    base = _kwin_calls()
    call("/Scripting", "org.kde.kwin.Scripting.start")
    for _ in range(6):
        time.sleep(0.5)
        if _kwin_calls() > base:
            dbg("kwin helper ok via start() calls %s->%s" % (base, _kwin_calls()))
            return True
    dbg("kwin helper FAILED")
    return False


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("touch2mouse-pad")
    app.setDesktopFileName("touch2mouse-pad")
    app.setQuitOnLastWindowClosed(False)
    mouse = Mouse()
    pad = Pad(mouse)
    pad.push_geom()
    pad._apply_vis()          # 还没定位好，先透明挂着（窗口必须在，KWin 脚本才能找到它）
    pad.show()
    geomd = start_geomd()

    # KWin 定位挪到后台线程：以前是在 app.exec() 之前同步跑的，
    # 那 1~3 秒里窗口一帧都不画，表现就是“点了要等好几秒才出来”
    def helper():
        try:
            ok = start_kwin_helper()
        except Exception as e:
            dbg("kwin helper err %s" % e)
            ok = False
        pad.sig_kwin_ready.emit(ok)

    threading.Thread(target=helper, daemon=True).start()
    QTimer.singleShot(4000, pad._reveal)      # 兜底：万一没等到，4 秒也该露面
    code = app.exec()
    if geomd is not None:
        geomd.terminate()
    return code


if __name__ == "__main__":
    sys.exit(main())
