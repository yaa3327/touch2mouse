#!/usr/bin/env python3
# 给 KWin 脚本读「触控板」小窗想要的几何：从 /tmp/touch2mouse-pad.geom 读
# 只允许一个实例（do_not_queue）；父进程（触控板小窗）退出后自己退出
import os

import dbus
import dbus.mainloop.glib
import dbus.service
from gi.repository import GLib

GEO = "/tmp/touch2mouse-pad.geom"
PIDFILE = "/run/user/1000/touch2mouse-geomd.pid"
STAT = "/tmp/geomd.stat"
HIDE = "/tmp/touch2mouse-pad.hide"


class PadIface(dbus.service.Object):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.n = 0

    @dbus.service.method("org.t2m.Pad", in_signature="", out_signature="s")
    def GetGeom(self):
        self.n += 1
        try:
            with open(GEO) as f:
                g = f.read().strip()
        except Exception:
            return ""
        try:
            with open(HIDE) as f:
                h = f.read().strip()
        except Exception:
            h = "0"
        return g + (",1" if h == "1" else ",0")


def main():
    parent = os.getppid()
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    bus = dbus.SessionBus()
    try:
        name = dbus.service.BusName("org.t2m.Pad3", bus, do_not_queue=True)
    except dbus.exceptions.NameExistsException:
        print("already running", flush=True)
        return 0
    obj = PadIface(name, "/org/t2m/Pad")
    try:
        with open(PIDFILE, "w") as f:
            f.write(str(os.getpid()))
    except Exception:
        pass

    def watch():
        if os.getppid() != parent:
            iface_loop.quit()
            return False
        try:
            with open(STAT, "w") as f:
                f.write("%d %d\n" % (os.getpid(), obj.n))
        except Exception:
            pass
        return True

    iface_loop = GLib.MainLoop()
    GLib.timeout_add(150, watch)
    iface_loop.run()
    try:
        os.unlink(PIDFILE)
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
