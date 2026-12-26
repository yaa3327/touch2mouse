// 让「触控板」小窗固定在桌面上层、不进任务栏，并按它自己要求的位置/大小摆放
// （Wayland 不允许客户端自己定位，只能借 KWin 脚本；几何由 org.t2m.Pad.GetGeom 提供）
// 空闲时慢轮询（150ms），一旦发现几何在变（拖动/改大小）就切成 20ms 跟手，省 CPU
var FAST = 20;
var SLOW = 150;

var timer = new QTimer();
timer.interval = SLOW;

var lastGeom = "";
var hot = 0;

function setInterval_(iv) {
    if (timer.interval === iv) {
        return;
    }
    timer.stop();
    timer.interval = iv;
    timer.start();
}

function screenArea() {
    try {
        return workspace.clientArea(workspace.MaximizeArea, workspace.activeScreen,
                                    workspace.currentDesktop);
    } catch (e) {
    }
    try {
        return workspace.activeScreen.geometry;
    } catch (e) {
    }
    return { x: 0, y: 0, width: 1440, height: 900 };
}

function placeSheet() {
    // 模式选择面板：「触摸鼠标模式」自己指定不了位置（Wayland），由这里贴到右下角
    var a = screenArea();
    var ws = workspace.windowList();
    for (var i = 0; i < ws.length; i++) {
        var w = ws[i];
        if (w.caption !== "触摸鼠标模式") {
            continue;
        }
        if (!w.skipTaskbar) {
            w.skipTaskbar = true;
        }
        if (!w.keepAbove) {
            w.keepAbove = true;
        }
        var f = w.frameGeometry;
        var tx = a.x + a.width - f.width - 18;
        var ty = a.y + a.height - f.height - 10;
        if (Math.abs(f.x - tx) > 1 || Math.abs(f.y - ty) > 1) {
            w.frameGeometry = { x: tx, y: ty, width: f.width, height: f.height };
        }
    }
}

function applyGeom(s) {
    var p = s.split(",");
    if (p.length < 4) {
        return;
    }
    var gx = parseInt(p[0]);
    var gy = parseInt(p[1]);
    var gw = parseInt(p[2]);
    var gh = parseInt(p[3]);
    var hide = (p.length >= 5 && p[4] === "1");
    if (!(gw > 0 && gh > 0)) {
        return;
    }
    var ws = workspace.windowList();
    for (var i = 0; i < ws.length; i++) {
        var w = ws[i];
        if (w.caption !== "触控板") {
            continue;
        }
        if (!w.skipTaskbar) {
            w.skipTaskbar = true;
        }
        if (!w.keepAbove) {
            w.keepAbove = true;
        }
        if (hide) {
            // 隐身：直接最小化 —— 不绘制、不吃触摸，几何保留，恢复时位置不跳
            try {
                if (!w.minimized) {
                    w.minimized = true;
                }
            } catch (e) {
            }
            continue;
        }
        var f = w.frameGeometry;
        if (f.x !== gx || f.y !== gy
                || Math.round(f.width) !== gw || Math.round(f.height) !== gh) {
            w.frameGeometry = { x: gx, y: gy, width: gw, height: gh };
        }
        try {
            if (w.minimized) {
                w.minimized = false;
            }
        } catch (e) {
        }
    }
}

timer.timeout.connect(function () {
    callDBus("org.t2m.Pad3", "/org/t2m/Pad", "org.t2m.Pad", "GetGeom", function (s) {
        if (!s) {
            return;
        }
        // 每轮都摆一次：小窗刚启动时窗口可能还没被 KWin 登记，
        // 那时只摆一次会白摆一次，之后就再也不会重试（窗口停在默认位置、还会被别的窗口压住）
        applyGeom(s);
        placeSheet();
        if (s === lastGeom) {
            if (hot > 0) {
                hot = hot - 1;
                if (hot === 0) {
                    setInterval_(SLOW);
                }
            }
            return;
        }
        lastGeom = s;
        hot = 12;
        setInterval_(FAST);
    });
});

timer.start();
