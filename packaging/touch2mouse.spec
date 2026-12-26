Name:           touch2mouse
Version:        1.0.0
Release:        1%{?dist}
Summary:        Touch to mouse bridge for KDE Wayland touchscreens
License:        MIT
URL:            https://github.com/OWNER/touch2mouse
Source0:        %{name}-%{version}.tar.gz
BuildArch:      noarch

Requires:       python3
Requires:       python3-pyqt6-base
Requires:       glib2
Requires:       systemd

%description
在 KDE Wayland 触屏设备上把手指触摸翻译成鼠标，供只认鼠标的 X11/SDL 程序使用。
提供三种模式：可拖动可改大小的触控板小窗、全屏触控板、直指定位；带系统托盘图标、
锁屏禁用、透明度与灵敏度调节。

%prep
%autosetup

%build

%install
mkdir -p %{buildroot}%{_bindir} %{buildroot}%{_datadir}/%{name} \
         %{buildroot}%{_unitdir} %{buildroot}%{_userunitdir} %{buildroot}%{_sysconfdir}
install -m 755 bin/*.py bin/*.sh %{buildroot}%{_bindir}/
install -m 644 share/touch2mouse-pad-kwin.js %{buildroot}%{_datadir}/%{name}/
install -m 644 etc/touch2mouse.conf %{buildroot}%{_sysconfdir}/touch2mouse.conf
# 单元里的路径换成 /usr/bin
sed 's|/usr/local/bin|%{_bindir}|g' systemd/touch2mouse.service \
    > %{buildroot}%{_unitdir}/touch2mouse.service
sed 's|/usr/local/bin|%{_bindir}|g' systemd/touch2mouse-pad.service \
    > %{buildroot}%{_userunitdir}/touch2mouse-pad.service
sed 's|/usr/local/bin|%{_bindir}|g' systemd/touch2mouse-geomd.service \
    > %{buildroot}%{_userunitdir}/touch2mouse-geomd.service
mkdir -p %{buildroot}%{_sysconfdir}/sudoers.d
printf '%%wheel ALL=(root) NOPASSWD: %s/touch2mouse-set.sh\n' %{_bindir} \
    > %{buildroot}%{_sysconfdir}/sudoers.d/touch2mouse
chmod 440 %{buildroot}%{_sysconfdir}/sudoers.d/touch2mouse

%post
systemctl daemon-reload >/dev/null 2>&1 || :
systemctl enable touch2mouse.service >/dev/null 2>&1 || :

%preun
if [ $1 -eq 0 ]; then
    systemctl disable --now touch2mouse.service >/dev/null 2>&1 || :
fi

%postun
systemctl daemon-reload >/dev/null 2>&1 || :

%files
%{_bindir}/touch2mouse.py
%{_bindir}/touch2mouse-pad.py
%{_bindir}/touch2mouse-pad-run.sh
%{_bindir}/touch2mouse-pad-geomd.py
%{_bindir}/touch2mouse-abs.py
%{_bindir}/touch2mouse-set.sh
%{_bindir}/touch2mouse-run.sh
%{_bindir}/touch2mouse-settings.py
%{_bindir}/touch2mouse-menu.sh
%{_datadir}/%{name}/touch2mouse-pad-kwin.js
%{_unitdir}/touch2mouse.service
%{_userunitdir}/touch2mouse-pad.service
%{_userunitdir}/touch2mouse-geomd.service
%config(noreplace) %{_sysconfdir}/touch2mouse.conf
%config(noreplace) %attr(0440,root,root) %{_sysconfdir}/sudoers.d/touch2mouse

%changelog
* Sat Dec 26 2026 touch2mouse contributors - 1.0.0-1
- 首个版本：小窗/全屏/直指三种模式、托盘图标、模式面板、锁屏禁用
