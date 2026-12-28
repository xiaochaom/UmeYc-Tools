# UmeYc Tools

UmeYc Tools 是一款用于 SteamOS 游戏模式的 Decky 插件。它可以在系统性能监控中显示 CPU 和 GPU 温度、功耗，也支持长按手柄键手动重载 Steam 界面。

## 安装与使用

1. 安装 Decky Loader，从发布页下载 `UmeYc-Tools.zip`。[最新版本](https://github.com/xiaochaom/UmeYc-Tools/releases/latest) · [直接下载 ZIP](https://github.com/xiaochaom/UmeYc-Tools/releases/latest/download/UmeYc-Tools.zip)
2. 在 Decky 设置中开启开发者模式，选择从本地文件安装，直接选中下载的 ZIP。
3. 打开 **快捷菜单 → Decky → UmeYc Tools**。点「SteamOS 性能监控」或「键位设置」展开设置。收起面板时，已开启的功能会继续运行。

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

## 键位设置

### 重载 Steam 界面

展开 **键位设置**，在「重载 Steam 界面」下拉框选择手柄按键或关闭。按住所选键 3 秒后，插件只会强制结束唯一确认的 `steamwebhelper` 界面渲染进程，由 Steam 自行重新加载界面，不会主动结束前台游戏。这个恢复动作参考了 [knosuhor/steam-freeze-watchdog](https://github.com/knosuhor/steam-freeze-watchdog)。

**默认关闭。** 快捷键不做自动检测，不依赖界面心跳或前台游戏。它需要 Decky 后端仍在运行、手柄可读取，以及 Linux 和 Python 支持 `pidfd`；整机卡死时无法触发。

插件加载时在 Steam 主界面依次创建两个临时 Worker，核对它们出现和退出的进程后，记住该进程的 PID 和启动时间。长按时直接复核已登记的进程，无需界面响应。若未能唯一识别，插件不会猜测目标；可重新选择快捷键重试登记。

从旧版升级时，插件会清理旧的自动卡死保护服务，长按动作从结束游戏改为重载界面。Decky 更新时可能先卸载旧版，导致快捷键和性能监控开关关闭。更新后请检查这两项设置，按需重新选择按键、开启「温度与功耗」。

### WIN5 键位配置

在 SteamOS 的 GPD G1618-05 上展开「键位设置」，重载快捷键下方有两个配置按钮。安装或更新插件不会自动切换键位。即使没有个人备份，也能离线加载推荐配置。依赖系统 Python、PyYAML 和 InputPlumber。

| 按键 | 恢复默认配置 | 加载推荐配置 |
| --- | --- | --- |
| F13 | 快捷侧栏 | 截图 |
| 实体 Menu | 截图，无额外长按动作 | 短按屏幕键盘，长按 3 秒重载 Steam 界面 |
| 键盘图标 | 短按屏幕键盘，长按快捷侧栏 | 短按快捷侧栏，长按无动作 |
| Home / 左右背键 | Steam 菜单 / 对应背键 | 保留原动作，过滤内置背键接口额外发出的左 Shift |

默认配置以本机 `/usr/share/inputplumber` 为准，表中为 InputPlumber 0.78.0-1 的行为。恢复默认会移除已识别的七个覆盖文件，停用两个自定义服务并关闭重载快捷键，不改系统原件或固件。推荐配置会安装这七个文件、启用两个服务并选择实体 Menu。两个操作均会短暂断开手柄，请先保存游戏。

切换前将当前文件、权限、服务状态和快捷键暂存至 `/home/.umeyc-win5-keys/before-preset.json`，不覆盖个人备份。遇到不属于内置配置或当前个人备份的同名文件会停止。系统文件和服务应用或实时映射检查失败会尝试回退；随后插件同步快捷键并再次复查，若这一步失败，请看面板提示，不要假定已回退。

已加载 Win 5 的 `win5-short-press-swap.yaml` 配置时，选择实体 Menu 会由插件接管这条映射。短按松手后打开屏幕键盘，长按 3 秒重载 Steam 界面，松手后不会再弹出键盘。关闭快捷键或切换到其他按键后，服务会恢复原有映射。

从 0.7.1 起，更新机身按键服务后还可选择 **Home 键** 和 **键盘图标键**。旧版服务用户可先备份再加载推荐配置；恢复包含旧服务的个人备份会恢复旧版能力。服务按 `isa0060/serio0/input0` 和设备名定位内置按键，不使用外接键盘。只有所选键的长按信号（Home 为 Tab，键盘图标为 Delete）持续 3 秒才触发一次，从按下算起建议保持 4～5 秒。短按映射不变，Home 可能先打开 Steam 菜单。

推荐配置通过 /etc/udev/rules.d/89-win5-paddle-shift.rules 过滤 Win5 内置 USB 接口 045e:002d 在 usb-0000:66:00.0-5.3/input0 上的左 Shift 扫描码，保留 F14 和 F15。此接口上的左 Shift 都会被过滤，外接键盘不受影响。恢复系统默认会撤销过滤。恢复未包含此规则的旧个人备份会保留现有过滤状态。

### WIN5 按键备份与恢复

个人备份只保存完整的自定义配置。原厂设备无需新建这类备份，系统更新丢失文件后仍可恢复本机已有的备份。插件只附带推荐键位必要的配置和服务，不附带个人备份、账号或密码。

查看键位、说明及复查无需密码。备份、恢复与切换预设使用 Decky 内置密码弹窗。只在自己发起操作且信任插件时输入本机管理员密码。确认后输入框清空，前端用 Web Crypto 加密后经 Decky 交给本机插件后端。后端使用系统 OpenSSL 解密，仅经标准输入交给本次 `sudo -k -S`，不保存密码、不安装免密规则。密钥限一次操作、30 秒有效。取消不提交。如果 Steam 界面缺少 Web Crypto 或系统没有 OpenSSL，操作会中止，不回退到明文传输。用过 0.6.0 免密安装脚本的用户可在确认文件归属后撤销旧规则 `sudo rm -- /etc/sudoers.d/umeyc-win5-keys`，不要删除存放备份的 `/home/.umeyc-win5-keys/`。

1. 升级系统前，在「个人备份」点「备份当前键位」，展开「查看备份键位」核对。这里显示备份解析结果，不是实时按键测试。`current.json` 保存六个系统自定义文件、已安装的 L4 过滤规则、快捷键选择及系统定义摘要。`previous.json` 保留上一份。与旧版离线 ZIP 分开，不会自动导入 ZIP。
2. 升级后先点「重新检查」。若只有 Steam 界面未登记，先到「重载 Steam 界面」重新选择快捷键。若配置丢失，保存进度后再点「恢复备份」并确认；输入服务会重启，手柄短暂断开。系统原厂定义变化时停止，不覆盖 `/usr/share`。
3. 恢复前涉及的文件暂存为 `before-restore.json`，缺失项为 null。插件重新读取文件、启动状态、实时 Profile、快捷键及 Menu 状态；启用长按时还核对插件连接与 Steam 界面登记。未全部通过时按面板提示处理，再重新检查。通过后仍建议试按 F13、Menu 和两个背键。

### 给后续维护者：改键链路

从 0.6.4 开始，授权所用的三个系统 OpenSSL 子进程与按键助手都使用 `main.py` 的 `SYSTEM_ENV`。不要继承 Decky 的 `LD_LIBRARY_PATH`：其打包的 `libcrypto.so.3` 可能与 SteamOS 的 `/usr/bin/openssl` 不兼容，导致终端测试正常、插件内授权初始化失败。

- `src/Win5KeysPanel.tsx` → `main.py:Plugin.win5_keys` → `win5_keys.py`。状态检查使用普通用户；写入只允许固定路径。备份不包含固件、每个游戏的 Steam Input 布局或插件程序本身。
- `presets/win5/` 的五个文件和根目录的 Menu 脚本、服务构成推荐配置。修改时同步核对 `RESOURCE_HASHES` 和 `scripts/package.py`。`KNOWN_VENDOR` 对应已验证的三份系统定义，升级后先核对映射语义再更新摘要。`status` 可指定检查目标，不要用个人备份代替预设做复查。
- `/usr/share/inputplumber/devices/50-gpd_win5.yaml` 选择源映射。`/etc/inputplumber/capability_maps.d/gpd_type4.yaml` 把 F13、F14、F15、Home 和键盘图标等原始输入转成逻辑键。手柄的 `BTN_MODE` 经系统 `gpd_menu.yaml` 转成 `Screenshot`，不是普通 Start。
- 一般只改 `/etc/inputplumber/profiles/win5-short-press-swap.yaml` 的 `source_event → target_events`。`win5-short-press-swap.service` 运行 `/etc/inputplumber/load-win5-short-press-swap.sh`，按设备名称发现 ID 并加载。源映射改动需重启 InputPlumber；不要硬编码设备 ID。
- `~/.config/UmeYc-Tools/game-shortcut.json` 选择 `win5_menu` 时，`umeyc-win5-menu.service` 运行 `/etc/umeyc-win5-menu/win5-menu-reader.py`，临时将 `Screenshot` 输出置空，短按松手发送 Steam + X，长按由 `steam_ui_shortcut.py` 处理。不要把 `profile dump` 的临时结果永久保存。改变 Menu 规则要同步核对读取脚本的 `MENU_RULE` 文本匹配、`expected_profile()` 和 `details()`。

## 用户服务与配置

性能监控开关会短暂重启 `gamescope-mangoapp.service`。关闭开关或通过 Decky 卸载插件时，插件会恢复原监控预设。

- `~/.config/UmeYc-Tools/presets.conf`
- `~/.config/UmeYc-Tools/level2-layout` 记录紧凑模式偏好。关闭再开启「温度与功耗」会保留选择。
- `~/.config/UmeYc-Tools/font-size` 记录自定义字号。恢复默认值时会移除此文件。
- `~/.config/systemd/user/gamescope-mangoapp.service.d/75-umeyc-temperatures.conf`
- `~/.config/UmeYc-Tools/game-shortcut.json` 保存手柄快捷键，兼容旧版键位配置。

## 开发和打包

```sh
pnpm install --frozen-lockfile
python3 -m pip install 'PyYAML>=6,<7'
pnpm check
pnpm test
pnpm build
python3 scripts/package.py
```

在 Decky 开发者模式中选择本地构建的 `out/UmeYc-Tools.zip` 安装。
