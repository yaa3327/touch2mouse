# 触摸鼠标 (touch2mouse)

给 **KDE Wayland 触屏平板**用的「触摸转鼠标」层。起因：Fedora/KDE 的 Wayland 会话里手指触摸走 `wl_touch`，只吃 X11/SDL 输入的老程序（VERA20K、红警2 类引擎）完全收不到手指，只有鼠标事件能用。这个小工具把触摸翻译成标准鼠标位移/按键/滚轮，并给出三种用法。

针对的硬件：小米平板 6 Pro（liuqin / Snapdragon 8+ Gen1 / aarch64），Fedora 45 + KDE Plasma 6.8 Wayland，2880×1800 屏（缩放 2 后逻辑 1440×900）。其他触屏 + KDE Wayland 设备同样适用，改 `TRANSFORM`/`SENS` 即可。

## 四种状态

| 状态 | 说明 |
| --- | --- |
| **触控板小窗** | 屏幕右下角一块可拖动、可缩放的触控板：单指滑动移指针，按住「左键/右键」按钮才算按下（按住后滑动=拖选/拖窗口），双指上下=滚动，右侧一条松手自动回中的滚动滑块，标题栏齿轮进设置。 |
| **全屏触控板** | 整块屏幕当触控板，手势同上，不占画面。 |
| **直指模式** | 手指点哪里，指针就去哪里（绝对定位），适合菜单、拖拽条。 |
| **禁用** | 完全放手，恢复系统默认触摸。托盘图标保留，点一下就回来。 |

## 交互要点

- **点按不发左键**：滑动只是移动指针。只有「按住窗口里的左键/右键按钮」才算按下，抬手才抬起——不存在轻点误触发左键。
- **按住左键拖动窗口不会乱飘**：拖窗用的基准是触摸设备的原始全局坐标，不是窗口局部坐标。
- **独占触摸**：触控板小窗模式下，摸在小窗里的触摸会被守护进程用 `EVIOCGRAB` 抢走，合成器收不到，所以指针不会被「吸」到手指位置，屏幕别处的触摸也不会误触。小窗外的触摸照常穿透给系统。
- **全屏/直指自身就独占**触摸屏，所以这两个模式退出要靠鼠标点托盘图标。
- **锁屏自动交还触摸屏**：小窗和守护进程各有一道判断（`gdbus` 问 `org.freedesktop.ScreenSaver.GetActive`，失败退回 `loginctl LockedHint`，再退扫 `/proc`），锁屏时立刻放手、解锁后自动抓回——否则密码框点不动，人被锁在门外。
- **托盘图标常驻**：亮蓝=已启用，灰+斜线=已禁用。单击=启用/禁用，右键（或长按）=设置菜单。
- **点托盘不会留下「挂死的提示条」**：点完立刻清掉悬停提示文案（1.5 秒后才恢复），否则 Plasma 的 tooltip 会一直浮在图标上不消失。
- **禁用瞬间指针回屏幕正中**：靠一块常驻的「绝对坐标」uinput 指针（`ABS_X/ABS_Y` 0–32767 + `BTN_LEFT`）直接给坐标，合成器把它当外接绝对鼠标，一步摆到位——虚拟机的鼠标无缝模式就是这套机制。相对设备只能推、算不出落点，所以不能靠它复位。启用时不动指针，原来在哪就在哪。光标本身仍留在屏幕正中：Plasma 不提供隐藏或显示光标的接口（原因见下面踩坑段）。
- **设置面板**：三个模式按钮永远亮一个（记住上次选的模式），右边一个「已启用 / 已禁用」电源键，外加灵敏度 / 透明度 / 滚动三个滑块和一个「独占触摸」开关，一屏点完，没有二级菜单。
- **模式记忆**：上次选的是全屏，下次启用还是全屏；选触控板就回触控板（存在 `~/.config/touch2mouse.lastmode`）。
- **「独占触摸」只对触控板小窗有效**：全屏/直指由引擎自己独占，这两个模式下开关置灰。

## 安装

```sh
tar xf touch2mouse-*.tar.gz && cd touch2mouse
sudo ./install.sh
```

安装脚本会：

1. 把程序装到 `/usr/local/bin`，KWin 脚本装到 `/usr/local/share/touch2mouse/`；
2. 首次安装时生成 `/etc/touch2mouse.conf`，自动挑出触摸屏设备（`/sys/class/input/*/device/name` 里带 Touch 的那个）并读出当前逻辑分辨率填进 `SCREEN`；
3. 装 systemd 单元（3 个系统级 + 2 个用户级）并启用：`touch2mouse`（全屏/直指引擎）、`touch2mouse-abs`（绝对坐标辅助）、`touch2mouse-touchd`（独占转发守护，常驻）、用户级 `touch2mouse-pad`（小窗）、`touch2mouse-geomd`（几何 D-Bus 服务）；
4. 写 `/etc/sudoers.d/touch2mouse`，允许 `wheel` 组免密执行 `touch2mouse-set.sh`；
5. 若已经跑着旧版本，先停服务再覆盖，不留两个进程抢设备。

卸载：

```sh
sudo ./uninstall.sh
```

## 手动操作

```sh
sudo touch2mouse-set.sh box      # 触控板小窗
sudo touch2mouse-set.sh pad      # 全屏触控板
sudo touch2mouse-set.sh abs      # 直指模式
sudo touch2mouse-set.sh off      # 禁用（真停模拟，托盘图标不变灰就不算禁用）
sudo touch2mouse-set.sh exclusive on|off   # 触控板是否独占触摸
touch2mouse-set.sh sens 1.6      # 灵敏度
systemctl --user status touch2mouse-pad    # 小窗进程
systemctl status touch2mouse               # 全屏/直指引擎
systemctl status touch2mouse-touchd        # 独占转发守护
```

配置文件 `/etc/touch2mouse.conf`：

```ini
MODE=off            # off=触控板小窗 / pad=全屏 / abs=直指
SENS=1.6            # 指针灵敏度
DEV=/dev/input/event6
TRANSFORM=rot90cw   # 屏幕是 90° 旋转面板时用，直屏改 none
PAD_AREA=           # 触控板可用区域，留空=整屏
EXCLUSIVE=1         # 触控板小窗是否独占触摸屏
SCREEN=1440x900     # 逻辑分辨率，坐标换算用
```

运行状态存在 `/run/touch2mouse/`：`touch`（FIFO，守护进程往里写屏幕坐标）、`padlive`（小窗报活，1=该独占）、`abs`。小窗位置、大小、透明度、滚动步长存在 `~/.config/touch2mouse-pad.json`。

## 实现说明（踩过的坑）

- **Wayland 不允许客户端自己定位窗口**：小窗和模式面板的位置都靠 KWin 脚本按窗口标题摆（`share/touch2mouse-pad-kwin.js`），几何通过 D-Bus `org.t2m.Pad3` 传给脚本。
- **隐藏小窗不能用 `hide()/show()`**：那等于销毁重建 surface，KWin 会按默认策略摆到屏幕中间，恢复时闪一下。改成让 KWin 脚本把窗口 `minimized`，不卸载、位置一帧不动，触摸直接穿透。
- **拖动/缩放窗口必须用触摸设备的原始绝对坐标**做基准；用局部坐标或 `geometry()` 在 Wayland 下会来回抖。
- **触摸事件只有 ~40Hz、一次动二十多像素**，直接整块 `REL_X` 吐出去就是一卡一卡的。现在手指位移先入目标池，再按 8ms 定时器分 3~4 段吐，输出约 125Hz。
- **独占转发守护不能在热循环里扫 `/proc`**：原先为了判断锁屏，每 0.5 秒遍历一次 `/proc/*/cmdline`（380 个进程），空闲 CPU 5.3%，指针跟着一顿一顿。改成 `gdbus` 问 KDE（2 秒一次，单次 1.9ms），扫 `/proc` 只做兜底且 30 秒一次，空闲降到 0.6%，小窗 0.4%。
- **切换模式的耗时**死在两处：`systemctl enable/disable`（eMMC 上单次 1.4s）和每次重新加载 KWin 脚本（0.9s）。现在 enable 只做一次，几何服务常驻，切换降到 0.2–0.5s。
- **托盘「长按」做不出来**：Plasma 6.8 + 触屏下 Qt 只发 `Trigger`，拿不到长按事件，所以设置入口放在托盘右键菜单和小窗齿轮上。
- **绝对指针设备的坑**：① `UI_SET_PROPBIT`（想标 `INPUT_PROP_POINTER`）在 uinput 上直接 `EINVAL`，不标也能被当指针；② 和上次上报值一样的绝对坐标会被当重复事件丢掉，所以每次复位要先发一个相邻的临时值再发目标值；③ 只有 ABS 没有 `BTN_LEFT` 的设备合成器不认，挪不动指针。
- **光标没法让它「消失」**：KWin 的 DBus `/KWin` 只有 4 个方法，`libkwin` 里的 `hideCursor()` 不对外暴露，`HideCursorSpy` 只管打字场景；合成器只在收到**触摸屏**的触摸事件时才藏光标，指针一动又显示。试过新建虚拟设备注入一次角落轻触来「骗」它藏光标：uinput 上 `UI_SET_PROPBIT` 设 `INPUT_PROP_DIRECT` 被内核拒（属性读出来是 0，libinput 会当触摸板），改成 udev 标 `ID_INPUT_TOUCHSCREEN` 后事件确实按触摸处理了，但那是一次真实点击，会把当前窗口抢成前台。收益不确定、副作用确定，所以这版撤掉了：禁用只把指针收回屏幕正中，光标亮在屏幕中间。同理，`INPUT_PROP_DIRECT` 与 `INPUT_PROP_POINTER` 都在 uinput 上设不了。
- **相对注入挪不动「起点未知」的指针**：两次 `rel` 同一次刷写会被合成器合并成净位移，分帧发也不一定生效（实测托盘点击那条路径上大负位移被忽略），所以别指望「顶角再推半屏」来复位。
- **SSH 直起 plasmashell 会引发 ksycoca 重建风暴**：`XDG_SESSION_TYPE=tty`、缺 `XDG_MENU_PREFIX=plasma-` 时会重建两套缓存、每 3~10 秒重写一次，表现为周期性卡顿。要用图形会话原有环境重启（`/proc/<kded pid>/environ`）。

## 依赖

- Plasma 6 / KWin 6（用 KWin 脚本 API 摆窗口）
- `python3-pyqt6-base`、`glib2`（`gdbus`）、`systemd`
- 读 `/dev/input/event*` 的权限（系统级服务以 root 跑）；小窗进程以用户跑，只写 uinput

## 许可

MIT
