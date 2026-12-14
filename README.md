# UmeYc 工具集

在 SteamOS 游戏模式的 Decky 快捷菜单中，单独开启或关闭 **GPD Win 5（G1618-05）** 的光学触摸板。

使用手柄打开「UmeYc 工具集 → 光学触摸板」；关闭后，这块触摸板不再发送鼠标移动和点击。用手柄重新开启。插件不关闭手柄、键盘、触屏或外接鼠标，也不切断光学传感器供电。

插件以 Decky 的 `root` 后端操作 Linux USB 鼠标接口，只匹配 `0603:1010` 的 HID 接口 `00`。不会保存开关设置、修改 SteamOS 文件或开机自动关闭。无法恢复时可重启设备让系统重新枚举 USB。

## 开发和打包

```sh
pnpm install --frozen-lockfile
pnpm check
pnpm test
pnpm build
python3 scripts/package.py
```

可从 [GitHub Releases](https://github.com/xiaochaom/UmeYc-Tools/releases/latest) 下载 `UmeYc-Tools.zip`，或使用本地构建的 `out/UmeYc-Tools.zip`，在 Decky 开发者模式从 ZIP 安装。首次真机验证建议先保证手柄或外接鼠标可用，再确认关闭和开启都生效；最后检查触屏、手柄和休眠唤醒。自动化测试使用模拟 sysfs，不接触真实输入设备。
