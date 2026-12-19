# UmeYc Tools

UmeYc Tools 是一款用于 SteamOS 游戏模式的 Decky 插件。它可以在系统性能监控中显示 CPU 和 GPU 温度、功耗，也可以在 Steam 界面卡死时尝试自动恢复。

## 安装与使用

1. 安装 Decky Loader，从发布页下载 `UmeYc-Tools.zip`。[最新版本](https://github.com/xiaochaom/UmeYc-Tools/releases/latest) · [直接下载 ZIP](https://github.com/xiaochaom/UmeYc-Tools/releases/latest/download/UmeYc-Tools.zip)
2. 在 Decky 设置中开启开发者模式，选择从本地文件安装，直接选中下载的 ZIP。
3. 打开 **快捷菜单 → Decky → UmeYc Tools**。点「SteamOS 性能监控」或「Steam 界面卡死保护」展开设置。两项默认收起，标题右侧显示当前状态。收起面板时，已开启的功能会继续运行。

## SteamOS 性能监控

展开 **SteamOS 性能监控**，打开 **温度与功耗**，再到快捷菜单的「性能」页选择性能覆盖等级。点「刷新读数」可在插件面板查看当前 CPU 和 GPU 温度。

用 **性能栏字号** 滑块调整 2、3、4 档的文字、读数和单位大小。范围为 16–32 px，每格 1 px，默认 24 px。停止调整 600 毫秒后自动保存并应用，监控栏会短暂重启。切换紧凑模式或重启掌机后会保留字号。

| 档位 | 显示内容 |
| --- | --- |
| 2 档 | 默认使用标准模式。打开「2 档紧凑模式」可缩短标签和单位，关闭后恢复标准模式。两种布局均保留原生彩色标签 |
| 3 档 | 详细读数和帧时间图 |
| 4 档 | 在详细读数基础上增加各 CPU 核心的负载和频率等信息 |

三个档位都在 VRAM 后显示 TDP 和电池信息。

- **TDP** 显示 AMD PPT 传感器测得的 APU 实际功耗。功耗上限需要在调度工具中查看。
- **BATT** 显示电量和放电功率。2 档标准模式使用系统续航，紧凑模式显示 **BAT**，由插件计算续航并放在电池右侧，避开 FPS。

性能监控适用于配备 `k10temp` 和 `amdgpu` 温度传感器的 AMD 掌机，已在 GPD Win 5 上验证。CPU 温度直接读取 `k10temp`，解决部分 AMD APU 在 MangoApp 中显示 0°C 的问题。GPU 温度使用 MangoApp 原生读数。

Steam 菜单静止时，Gamescope 可能暂停发送帧数据，监控读数也会暂时停在上一帧。可以进入持续出帧的游戏确认读数是否刷新。

## Steam 界面卡死保护

通过监测 Steam 界面渲染线程的 CPU 占用来判断卡死，这一思路来自上游仓库 [knosuhor/steam-freeze-watchdog](https://github.com/knosuhor/steam-freeze-watchdog)。

**默认关闭。** 展开 **Steam 界面卡死保护**，打开 **启用卡死保护**，即可同时开启检测和自动恢复。关闭开关会停止用户服务和界面心跳，并保留高级设置。

当 Steam 界面渲染进程的主线程持续高占用，且插件此前收到的可见界面心跳持续中断时，守护服务会重新核对进程身份和心跳。只有能唯一确认目标时，才会强制结束该 `steamwebhelper` 渲染进程，让 Steam 重新加载界面。恢复期间菜单可能暂时消失。

在 **高级设置** 中可以调整以下参数。

| 设置 | 默认值 | 可调范围 |
| --- | --- | --- |
| 卡死判定时间 | 10 秒 | 5–30 秒 |
| 单核占用阈值 | 90% | 70%–100% |
| 恢复冷却时间 | 5 分钟 | 1–15 分钟 |

判定时间指异常需要持续的时长。采样、复核和 Steam 重新加载界面还需要额外时间。该功能针对渲染线程持续高负载的卡死，整机死机、GPU 驱动挂起和低负载死锁超出检测范围。

服务启动后有 60 秒保护期，检测到唤醒造成的采样中断或渲染进程变化后有 30 秒保护期。30 分钟内最多尝试恢复 3 次。如果尝试恢复后 60 秒内仍无法确认新进程和界面心跳，自动恢复会暂停。可在 **最近异常记录** 查看最近 10 条事件，关闭后重新开启卡死保护可解除暂停。

从旧版双开关配置升级时，只有原先同时开启保护和自动恢复的用户会继续启用保护。原先选择「仅记录」的用户升级后可手动开启。

展开同一面板，在 **长按结束前台游戏** 中选择手柄按键。回到游戏后，按住所选键 3 秒会强制结束前台游戏，未保存的进度可能丢失。快捷键默认关闭，可独立于自动卡死保护使用。需要 SteamOS 游戏模式、可读取的手柄，以及 Gamescope 能识别的 Steam 游戏窗口。

在 GPD Win 5 上，弹出屏幕键盘的实体 Menu 键对应 **GPD Win 5 实体 Menu**。InputPlumber 管理的实体手柄需要额外安装按键读取服务。安装插件后，在 Win 5 的终端运行以下命令。

```sh
plugin=/home/deck/homebrew/plugins/UmeYc-Tools
sudo install -D -m 0644 "$plugin/win5-menu-reader.py" /etc/umeyc-win5-menu/win5-menu-reader.py
sudo install -m 0644 "$plugin/umeyc-win5-menu.service" /etc/systemd/system/umeyc-win5-menu.service
sudo systemctl daemon-reload
sudo systemctl enable --now umeyc-win5-menu.service
```

已加载 Win 5 的 `win5-short-press-swap.yaml` 配置时，选择实体 Menu 会由插件接管这条映射。短按松手后打开屏幕键盘，长按 3 秒结束前台游戏，松手后不会再弹出键盘。关闭快捷键或切换到其他按键后，服务会恢复原有映射。

## 用户服务与配置

插件通过当前用户的 systemd 服务运行。性能监控开关会短暂重启 `gamescope-mangoapp.service`。关闭开关或通过 Decky 卸载插件时，插件会恢复原监控预设。卡死保护使用独立的 `umeyc-steam-guard.service`，自动恢复依赖 Linux 和 Python 的 `pidfd` 支持。

- `~/.config/UmeYc-Tools/presets.conf`
- `~/.config/UmeYc-Tools/level2-layout` 记录紧凑模式偏好。关闭再开启「温度与功耗」会保留选择。
- `~/.config/UmeYc-Tools/font-size` 记录自定义字号。恢复默认值时会移除此文件。
- `~/.config/systemd/user/gamescope-mangoapp.service.d/75-umeyc-temperatures.conf`
- `~/.config/UmeYc-Tools/guard.json` 和 `guard-events.json` 分别保存守护设置与异常记录。
- `~/.config/systemd/user/umeyc-steam-guard.service` 和 `~/.config/UmeYc-Tools/steam_guard.py` 在开启保护时安装，关闭或卸载时移除。

## 开发和打包

```sh
pnpm install --frozen-lockfile
pnpm check
pnpm test
pnpm build
python3 scripts/package.py
```

在 Decky 开发者模式中选择本地构建的 `out/UmeYc-Tools.zip` 安装。
