#!/usr/bin/env python3
# 触摸鼠标设置：一行开关 + 三条滑块，点一下/拖一下即时生效，不再二级菜单、不再写说明
import json
import os
import subprocess
import sys

from PyQt6.QtCore import QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QPushButton,
                             QSlider, QVBoxLayout, QWidget)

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

CONF = "/etc/touch2mouse.conf"
SETSH = _find("touch2mouse-set.sh")
GEO = os.path.expanduser("~/.config/touch2mouse-pad.json")
STATE = os.path.expanduser("~/.config/touch2mouse.state")

BG = "#23242c"
FG = "#e6eaf5"
DIM = "#9098ad"
ACC = "#4d7ff0"


def read_state():
    """on=启用模拟 / off=已关闭（纯触摸）"""
    try:
        v = open(STATE).read().strip()
        if v in ("on", "off"):
            return v
    except Exception:
        pass
    return "on"


def read_conf(key, default=""):
    try:
        with open(CONF) as f:
            for line in f:
                if line.startswith(key + "="):
                    return line.split("=", 1)[1].strip()
    except Exception:
        pass
    return default


def read_json():
    try:
        with open(GEO) as f:
            return json.load(f)
    except Exception:
        return {}


def write_json(**kw):
    d = read_json()
    d.update(kw)
    try:
        os.makedirs(os.path.dirname(GEO), exist_ok=True)
        with open(GEO, "w") as f:
            json.dump(d, f)
    except Exception:
        pass


def pad_active():
    try:
        r = subprocess.run(["systemctl", "--user", "is-active", "touch2mouse-pad"],
                           capture_output=True, text=True, timeout=4)
        return r.stdout.strip() == "active"
    except Exception:
        return False


def icon():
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


class Win(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("触摸鼠标")
        self.setWindowIcon(icon())
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        self.setStyleSheet(
            "QWidget{background:%s;color:%s;}"
            "QLabel{font-size:13px;color:%s;}"
            "QPushButton{background:#2f3140;border:1px solid #3c3f52;border-radius:9px;"
            "padding:9px 6px;font-size:14px;color:%s;}"
            "QPushButton:hover{background:#393c50;}"
            "QPushButton:checked{background:%s;border:1px solid #7ba3ff;color:#fff;font-weight:600;}"
            "QPushButton:disabled{background:#262832;border:1px solid #32353f;color:#6a717f;}"
            "QPushButton:checked:disabled{background:#2c3140;border:1px solid #3a4050;color:#737e93;font-weight:600;}"
            "QSlider::groove:horizontal{height:6px;background:#3a3d4e;border-radius:3px;}"
            "QSlider::sub-page:horizontal{background:%s;border-radius:3px;}"
            "QSlider::handle:horizontal{width:20px;margin:-7px 0;border-radius:10px;}"
            "QSlider::handle:horizontal{background:#e6eaf5;}"
            % (BG, FG, DIM, FG, ACC, ACC))
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 14, 16, 14)
        v.setSpacing(12)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.btns = {}
        for key, text in (("box", "触控板"), ("pad", "全屏"), ("abs", "直指"), ("off", "关")):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setMinimumWidth(78)
            b.clicked.connect(lambda _=False, k=key: self.set_mode(k))
            row.addWidget(b)
            self.btns[key] = b
        v.addLayout(row)

        self.s_sens, w1 = self.slider_row(v, "灵敏度", 6, 40, 1)
        self.s_alpha, w2 = self.slider_row(v, "透明度", 30, 100, 1)
        self.s_scroll, w3 = self.slider_row(v, "滚动", 6, 60, 1)
        self.s_sens.valueChanged.connect(self.apply_sens)
        self.s_alpha.valueChanged.connect(self.apply_alpha)
        self.s_scroll.valueChanged.connect(self.apply_scroll)

        bottom = QHBoxLayout()
        bottom.setSpacing(10)
        self.b_ex = QPushButton("独占触摸")
        self.b_ex.setCheckable(True)
        self.b_ex.clicked.connect(self.toggle_exclusive)
        bottom.addWidget(self.b_ex)
        close = QPushButton("关闭面板")
        close.clicked.connect(self.close)
        bottom.addWidget(close)
        v.addLayout(bottom)

        self.sync()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.sync)
        self.timer.start(2000)

    def slider_row(self, vbox, name, lo, hi, step):
        row = QHBoxLayout()
        row.setSpacing(10)
        lab = QLabel(name)
        lab.setFixedWidth(52)
        s = QSlider(Qt.Orientation.Horizontal)
        s.setRange(lo, hi)
        s.setSingleStep(step)
        s.setPageStep(step * 4)
        row.addWidget(lab)
        row.addWidget(s)
        vbox.addLayout(row)
        return s, row

    # ---- 状态同步 ----
    def last_mode(self):
        try:
            v = open(os.path.expanduser("~/.config/touch2mouse.lastmode")).read().strip()
            if v in ("abs", "pad", "box"):
                return v
        except Exception:
            pass
        return "box"

    def current_mode(self):
        m = read_conf("MODE", "off")
        if m == "off":
            return self.last_mode()      # MODE=off 即触控板小窗；关着时也回显上次模式
        return m

    def sync(self):
        m = self.current_mode()
        for k, b in self.btns.items():
            if k == "off":               # 「关」是电源开关，由 state 单独决定
                continue
            b.setChecked(k == m)
        off = read_state() == "off"
        self.btns["off"].setChecked(off)
        self.btns["off"].setText("已禁用" if off else "已启用")
        # 全屏/直指由引擎自己独占触摸，这个开关只对触控板小窗有意义
        self.b_ex.setEnabled(m == "box")
        if not self.s_sens.isSliderDown():
            self.s_sens.blockSignals(True)
            self.s_sens.setValue(int(round(float(read_conf("SENS", "1.6")) * 10)))
            self.s_sens.blockSignals(False)
        d = read_json()
        if not self.s_alpha.isSliderDown():
            self.s_alpha.blockSignals(True)
            self.s_alpha.setValue(int(d.get("alpha", 90)))
            self.s_alpha.blockSignals(False)
        if not self.s_scroll.isSliderDown():
            self.s_scroll.blockSignals(True)
            self.s_scroll.setValue(int(d.get("scroll", 18)))
            self.s_scroll.blockSignals(False)
        self.b_ex.blockSignals(True)
        self.b_ex.setChecked(read_conf("EXCLUSIVE", "1") == "1")
        self.b_ex.blockSignals(False)

    # ---- 即时生效 ----
    def toggle_exclusive(self):
        v = "on" if self.b_ex.isChecked() else "off"
        try:
            subprocess.run(["sudo", "-n", SETSH, "exclusive", v], timeout=15)
        except Exception:
            pass
        QTimer.singleShot(600, self.sync)

    def set_mode(self, mode):
        if mode == "off" and read_state() == "off":
            mode = self.last_mode()      # 已经是关，再点一下就是开（回到上次模式）
        try:
            subprocess.run(["sudo", "-n", SETSH, mode], timeout=15)
        except Exception:
            pass
        QTimer.singleShot(600, self.sync)

    def apply_sens(self, val):
        try:
            subprocess.run(["sudo", "-n", SETSH, "sens", "%.1f" % (val / 10.0)], timeout=8)
        except Exception:
            pass

    def apply_alpha(self, val):
        write_json(alpha=int(val))

    def apply_scroll(self, val):
        write_json(scroll=int(val))


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("touch2mouse-settings")
    app.setDesktopFileName("touch2mouse-settings")
    w = Win()
    w.resize(430, 250)
    w.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
