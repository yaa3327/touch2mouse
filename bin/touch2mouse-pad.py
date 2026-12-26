#!/usr/bin/env python3
# 桌面触控板小窗：一个可拖动、可改大小的触控板，带左右键
# 单指滑动=移动指针，轻点=左键，按住拖动=按住左键拖选，双指上下=滚动，双指轻点=右键
import fcntl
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

EV_SYN, EV_KEY, EV_REL = 0, 1, 2
REL_X, REL_Y, REL_HWHEEL, REL_WHEEL = 0, 1, 6, 8
BTN_LEFT, BTN_RIGHT = 0x110, 0x111
UI_DEV_CREATE = 0x5501
UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565
UI_SET_RELBIT = 0x40045566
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
GEO = os.path.expanduser("~/.config/touch2mouse-pad.json")
GEOM_FILE = "/tmp/touch2mouse-pad.geom"
HIDE_FILE = "/tmp/touch2mouse-pad.hide"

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

    def _e(self, etype, code, value):
        os.write(self.fd, INPUT_EVENT.pack(0, 0, etype, code, value))

    def _syn(self):
        self._e(EV_SYN, 0, 0)

    def rel(self, dx, dy):
        dx, dy = int(round(dx)), int(round(dy))
        if dx:
            self._e(EV_REL, REL_X, dx)
        if dy:
            self._e(EV_REL, REL_Y, dy)
        if dx or dy:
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

    ROWS = (("box", "触控板小窗"), ("pad", "全屏触控板"),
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
        self.mode_visible = read_mode() not in ("pad", "abs")        # 软隐藏：透明度 0 + 输入区域清空，窗口不销毁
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
               and (not self.reveal_pending) and self.mode_visible)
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
        mv = read_mode() not in ("pad", "abs")     # 全屏/直指时小窗隐身，切回来不用重启进程
        if mv != self.mode_visible:
            self.mode_visible = mv
            dbg("mode_visible=%s" % mv)
        self.sens = read_sens()
        self._load_alpha()
        self._load_scroll()
        self.push_geom()
        locked = self.locked          # 由后台线程刷新，GUI 线程不再跑子进程
        if locked != self.was_locked:
            dbg("lock=%s" % locked)
            self.was_locked = locked
        self._apply_vis()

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
        self.zone = None
        self.pressed = False
        self.drag_hold = False
        self.dist = 0.0
        self.hi = None
        self.update()

    def _arm_drag(self):
        """手指先原地停住一小会儿，才允许「按住左键拖选」；
        单纯滑动只是移指针，绝不按下左键（以前滑 18px 就按下，手感像一直按着左键）。"""
        if self.zone == "BODY" and not self.pressed and self.dist <= 8.0:
            self.drag_hold = True
            dbg("drag_hold armed")

    def event(self, e):
        t = e.type()
        if t == e.Type.TouchBegin:
            self.on_begin(e.points())
            return True
        if t == e.Type.TouchUpdate:
            self.on_update(e.points())
            return True
        if t == e.Type.TouchEnd:
            self.on_end(e.points())
            return True
        if t == e.Type.TouchCancel:
            if self.pressed:
                self.m.release(BTN_LEFT)
            self._reset()
            return True
        return super().event(e)

    def on_begin(self, pts):
        n = len(pts)
        self.t0 = time.time()
        self.dist = 0.0
        self.pressed = False
        if n >= 2:
            self.zone = "TWO"
            self.two_last = self._centroid(pts)
            self.two_v = self.two_h = 0.0
            self.two_move = 0.0
            self.hi = None
            self.update()
        elif n == 1:
            p = pts[0].position()
            self.anchor = p
            self.last = p
            self.start_local = p
            self.gp0 = pts[0].globalPosition()
            self.anchor_geom = QRect(self.dgeom)
            self.zone = self._zone_at(p)
            dbg("begin zone=%s p=(%.0f,%.0f) gp=(%.0f,%.0f)"
                % (self.zone, p.x(), p.y(), self.gp0.x(), self.gp0.y()))
            if self.zone in ("L", "R"):
                self.hi = self.zone
                self.update()
            elif self.zone == "CFG":
                self.hi = "CFG"
                self.update()
            elif self.zone == "SCROLL":
                self.spring.stop()
                self.sl_last = p.y()
                self.sl_acc = 0.0
                self.update()
            elif self.zone == "HEAD" or self.zone == "GRIP":
                self.drag_ref = None
                self.drag_miss = 0
                self.drag_timer.start()
            elif self.zone == "BODY":
                self.drag_hold = False
                QTimer.singleShot(260, self._arm_drag)
        else:
            dbg("begin n=%d" % n)

    def _centroid(self, pts):
        x = sum(p.position().x() for p in pts) / len(pts)
        y = sum(p.position().y() for p in pts) / len(pts)
        return QPointF(x, y)

    def on_update(self, pts):
        n = len(pts)
        if self.zone == "TWO" or n >= 2:
            if n < 2:
                return
            self.zone = "TWO"
            c = self._centroid(pts)
            dx = c.x() - self.two_last.x()
            dy = c.y() - self.two_last.y()
            self.two_last = c
            self.two_move += abs(dx) + abs(dy)
            self.two_v += dy
            self.two_h += dx
            while abs(self.two_v) >= self.two_unit:
                step = int(self.two_v / self.two_unit)
                self.two_v -= step * self.two_unit
                self.m.wheel(-step)
            while abs(self.two_h) >= self.two_unit:
                step = int(self.two_h / self.two_unit)
                self.two_h -= step * self.two_unit
                self.m.wheel(step, True)
            return
        if n != 1 or self.zone is None:
            return
        p = pts[0].position()
        dx = p.x() - self.last.x()
        dy = p.y() - self.last.y()
        self.last = p
        self.dist += abs(dx) + abs(dy)
        if self.zone == "HEAD":
            if self.drag_timer.isActive():
                return          # 由绝对坐标定时器驱动，避免两套基准打架
            # 兜底：没有绝对坐标源时退回触点全局坐标
            gp = pts[0].globalPosition()
            self.dgeom.moveTo(self.anchor_geom.topLeft() + (gp - self.gp0).toPoint())
            self.setGeometry(self.dgeom)
            self.push_geom()
            dbg("head gp=(%.0f,%.0f) -> %s" % (gp.x(), gp.y(), self.geom_str()))
        elif self.zone == "GRIP":
            if self.drag_timer.isActive():
                return
            gp = pts[0].globalPosition()
            d = (gp - self.gp0).toPoint()
            self.dgeom.setWidth(max(MIN_W, self.anchor_geom.width() + d.x()))
            self.dgeom.setHeight(max(MIN_H, self.anchor_geom.height() + d.y()))
            self.setGeometry(self.dgeom)
            self.push_geom()
        elif self.zone == "BODY":
            if dx or dy:
                self.m.rel(dx * self.sens, dy * self.sens)
            if self.drag_hold and not self.pressed:
                self.m.press(BTN_LEFT)
                self.pressed = True
                dbg("drag press after hold")
        elif self.zone == "SCROLL":
            dy = p.y() - self.sl_last
            self.sl_last = p.y()
            travel = self._lane_travel()
            self.sl_off += dy
            if self.sl_off > travel:
                self.sl_off = travel
            elif self.sl_off < -travel:
                self.sl_off = -travel
            self.sl_acc += dy
            while abs(self.sl_acc) >= self.scroll_unit:
                step = int(self.sl_acc / self.scroll_unit)
                self.sl_acc -= step * self.scroll_unit
                self.m.wheel(-step)
            self.update()
            dbg("scroll dy=%.0f off=%.1f" % (dy, self.sl_off))

    def on_end(self, pts):
        dt = time.time() - self.t0
        z = self.zone
        if z == "TWO":
            if dt < 0.35 and self.two_move < 24:
                self.m.click(BTN_RIGHT)
        elif z in ("L", "R"):
            if self.dist < 40:
                self.m.click(BTN_LEFT if z == "L" else BTN_RIGHT)
        elif z == "CFG":
            if self.dist < 40:
                self._open_menu()
        elif z == "HEAD":
            # 标题栏长按 0.6s（不动）= 弹模式选择面板；轻拖仍是移动窗口
            if self.dist < DRAG_START and dt >= 0.6:
                self._popup_menu()
        elif z == "SCROLL":
            self.spring.start()      # 松手回中
        elif z == "BODY":
            if self.pressed:
                self.m.release(BTN_LEFT)
            elif self.dist < TAP_MAX:
                self.m.click(BTN_LEFT)
        if z in ("HEAD", "GRIP"):
            self._save_geo()
        dbg("end zone=%s dist=%.0f dt=%.2f pressed=%s" % (z, self.dist, dt, self.pressed))
        self._reset()

    def _open_menu(self):
        """点标题栏齿轮：打开触摸鼠标设置面板（和任务栏图标同一个）"""
        self.open_settings()

    # ---------- 任务栏图标 ----------
    def _tray_icon(self):
        pm = QPixmap(64, 64)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(QPen(QColor(236, 240, 250), 5))
        p.setBrush(QColor(236, 240, 250, 34))
        p.drawRoundedRect(QRectF(6, 12, 52, 40), 9, 9)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(236, 240, 250))
        p.drawRoundedRect(QRectF(13, 43, 15, 6), 3, 3)
        p.drawRoundedRect(QRectF(36, 43, 15, 6), 3, 3)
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
        for key, text in (("box", "触控板小窗"), ("pad", "全屏触控板"),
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
        self.tray.setContextMenu(m)
        self.tray.activated.connect(self._tray_clicked)
        self.tray.show()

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
        R = QSystemTrayIcon.ActivationReason
        if reason == R.Context:
            self._popup_menu()
            return
        if reason in (R.Trigger, R.MiddleClick):
            if not self.mode_visible:
                # 全屏/直指模式下小窗是隐身的，单击直接给模式菜单，否则没入口切回来
                self._popup_menu()
            elif self.locked:
                self._popup_menu()
            else:
                self.toggle_visible()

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
                   "滑动移动指针    轻点左键    双指滚动")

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
