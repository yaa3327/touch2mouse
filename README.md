# 触摸鼠标 (touch2mouse)

给 **KDE Wayland 触屏平板**用的「触摸转鼠标」层。起因：在 Fedora/KDE 的 Wayland 会话里，手指触摸走 `wl_touch`，走 X11/SDL 输入的游戏（如 VERA20K、红警2 类引擎）完全收不到手指，只有鼠标事件能用。这个小工具把触摸事件翻译成标准鼠标/滚轮，并额外提供三种操作方式。

## 三种模式

| 模式 | 说明 |
| --- | --- |
| **触控板小窗** | 屏幕右下角一块可拖动、可改大小的触控板：中间滑动移动指针，轻点=左键，按住拖动=按住左键拖选，双指上下滑=滚动，双指轻点=右键，右侧有左右键大按钮和一条松手自动回中的滚动滑块，标题栏齿轮进设置。 |
| **全屏触控板** | 整块屏幕当触控板，手势同上，不占画面。 |
| **直指模式** | 手指点哪里，指针就去哪里（绝对定位），适合菜单、拖拽条。 |
| 关闭 | 完全放手，恢复系统默认触摸行为。 |

## 交互要点

- **移指针不会顺带按下左键**：滑动只是移动指针；只有「先在原地停住约 0.26 秒、然后移动」才判定为按住左键拖选。
- **托盘图标**：单击 = 显示/隐藏小窗（全屏/直指模式下单击 = 弹出模式面板）；长按（或右键）= 模式面板。托盘菜单位置由 KWin 脚本接管，不会跑到屏幕中间。
- **长按小窗标题栏** 也会弹出模式面板，面板里当前模式高亮。
- **锁屏时自动禁用**，避免和锁屏的数字键盘抢触摸。
- **透明度** 30–100% 可调，设置面板里三个滑块（灵敏度 / 透明度 / 滚动步长）直接拖，不用进二级菜单。

## 安装

```sh
tar xf touch2mouse-*.tar.gz && cd touch2mouse
sudo ./install.sh
```

安装脚本会：

1. 把程序装到 `/usr/local/bin`，KWin 脚本装到 `/usr/local/share/touch2mouse/`；
2. 首次安装时生成 `/etc/touch2mouse.conf`，并自动挑出触摸屏设备（`/proc/bus/input/devices` 里名字带 Touch 的那个）；
3. 装 systemd 单元（1 个系统级 + 2 个用户级）并启用；
4. 写 `/etc/sudoers.d/touch2mouse`，允许 `wheel` 组免密执行模式切换脚本；
5. 若已经跑着旧版本，会先停服务再覆盖，不会留下两个进程抢设备。

卸载：

```sh
sudo ./uninstall.sh
```

## 手动操作

```sh
sudo touch2mouse-set.sh box      # 触控板小窗
sudo touch2mouse-set.sh pad      # 全屏触控板
sudo touch2mouse-set.sh abs      # 直指模式
sudo touch2mouse-set.sh off      # 关闭
systemctl --user status touch2mouse-pad     # 小窗进程
systemctl status touch2mouse                # 全屏/直指守护
```

配置文件 `/etc/touch2mouse.conf`：

```ini
MODE=off            # off=小窗 / pad=全屏 / abs=直指
SENS=1.6            # 指针灵敏度
DEV=/dev/input/event6
TRANSFORM=rot90cw    # 屏是 90° 旋转面板时用，直屏改 none
PAD_AREA=
```

小窗位置、大小、透明度存在 `~/.config/touch2mouse-pad.json`。

## 实现说明（踩过的坑）

- **Wayland 不允许客户端自己定位窗口**，小窗和模式面板的位置都用 KWin 脚本按标题摆（`share/touch2mouse-pad-kwin.js`），几何通过 D-Bus `org.t2m.Pad3` 传给脚本。
- **隐藏小窗不能用 `hide()/show()`**：那等于销毁重建 surface，KWin 会按默认策略摆到屏幕中间，恢复时闪一下。改成让 KWin 脚本把它 `minimized`，窗口不卸载、位置一帧不动，同时触摸直接穿透。
- **拖动/缩放窗口必须用触摸设备的原始绝对坐标**做基准，用局部坐标或 `geometry()` 会在 Wayland 下来回抖。
- **切换模式的耗时**主要死在两处：`systemctl enable/disable`（eMMC 上单次 1.4s）和每次重新加载 KWin 脚本（0.9s）。现在 enable 只做一次，几何服务改成常驻，脚本不再反复装卸，切换降到 0.2–0.5s。
- **锁屏检测**优先问 `org.freedesktop.ScreenSaver.GetActive`，失败才退回 `loginctl LockedHint`；只用 loginctl 时多会话会导致读失败，状态卡住，解锁后小窗不再出现。

## 依赖

- Plasma 6 / KWin 6（用 KWin 脚本 API 摆窗口）
- `python3-pyqt6-base`、`glib2`（`gdbus`）、`systemd`
- 能读 `/dev/input/event*` 的权限（systemd 系统服务以 root 跑；小窗进程以用户跑，只写 uinput）

## 许可

MIT
