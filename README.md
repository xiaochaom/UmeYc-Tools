# UmeYc 工具集

在 SteamOS 游戏模式中打开 **Decky → UmeYc 工具集 → 温度与功耗**，再从快捷菜单的「性能」页选择性能覆盖等级。2 档使用横栏，3 档展示详细数据，4 档还显示各个 CPU 核心的负载和频率。点「刷新读数」可查看当前传感器温度。

三个档位都在 VRAM 和 BATT 之间显示功耗。TDP 读取 AMD PPT 传感器的 APU 实际功耗。SYS 在纯电池供电时用放电功率估算整机功耗。插电或缺少有效读数时，SYS 显示 `--`。

插件适用于配备 `k10temp` 和 `amdgpu` 温度传感器的 AMD 掌机，已在 GPD Win 5 上验证。CPU 温度直接读取 `k10temp`，解决部分 AMD APU 在 MangoApp 中显示 0°C 的问题。2 档从 `amdgpu` 读取 GPU 温度，CPU 和 GPU 各自的占用率、温度和功耗用空格隔开，类别之间用竖线分隔。3、4 档使用 MangoApp 原生 GPU 温度读数。

开关通过当前用户的 `gamescope-mangoapp.service` 加载专用预设。切换时监控层会短暂重启。设置跨重启生效，关闭开关或通过 Decky 卸载插件时恢复原预设。插件管理以下两个文件。

- `~/.config/UmeYc-Tools/presets.conf`
- `~/.config/systemd/user/gamescope-mangoapp.service.d/75-umeyc-temperatures.conf`

## 开发和打包

```sh
pnpm install --frozen-lockfile
pnpm check
pnpm test
pnpm build
python3 scripts/package.py
```

在 Decky 开发者模式中选择本地构建的 `out/UmeYc-Tools.zip` 安装。
