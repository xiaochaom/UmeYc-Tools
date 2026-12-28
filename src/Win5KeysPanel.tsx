import { callable } from "@decky/api";
import { ButtonItem, DialogButton, Focusable, ModalRoot, type ModalRootProps, PanelSectionRow, showModal, TextField } from "@decky/ui";
import { Fragment, useRef, useState } from "react";
import { FoldHeader } from "./FoldHeader";
import { SteamUIShortcutField } from "./SteamUIShortcutPanel";

const titles = { backup: "备份当前键位", restore: "恢复备份", default: "恢复默认配置", recommended: "加载推荐配置" };
const prompts = {
  backup: "将保存当前键位，并保留上一份备份。",
  restore: "将恢复个人备份中的配置文件和重载快捷键。旧备份未包含 L4 过滤规则时，保留当前过滤设置。",
  default: "撤销自定义映射和 L4 的左 Shift 过滤，关闭重载快捷键。F13 打开侧栏，实体 Menu 截图，键盘图标短按打开键盘、长按打开侧栏。个人备份不变。",
  recommended: "保留独立 L4，过滤内置背键额外发出的左 Shift。F13 截图，实体 Menu 短按打开键盘、长按 3 秒重载 Steam，键盘图标短按打开侧栏、长按无动作。将安装并启用两个按键服务，个人备份不变。",
};
const profiles = { default: "系统默认", recommended: "推荐配置", custom: "自定义", incomplete: "配置不完整" };
type Action = "status" | keyof typeof titles;
type State = {
  supported?: boolean; body_keys?: boolean;
  current?: keyof typeof profiles; target?: "default" | "recommended" | "backup"; custom_shortcut?: boolean;
  available?: boolean; can_backup?: boolean; verified?: boolean; id?: string; created?: string; version?: string;
  rows?: [string, string][]; checks?: [string, string][]; error?: string;
};
type WriteAction = Exclude<Action, "status">;
const prepare = callable<[WriteAction, string], { publicKey?: string; error?: string }>("prepare_win5_keys");
const request = callable<[Action, string, string], State>("win5_keys");
const text = { fontSize: "0.88em", lineHeight: 1.5, overflowWrap: "anywhere" as const };
const singleLine = { whiteSpace: "nowrap" as const };

function AuthorizationDialog({ closeModal, action, identifier, execute }: ModalRootProps & {
  action: WriteAction; identifier: string;
  execute: (action: WriteAction, sealed: string) => Promise<string>;
}) {
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [finished, setFinished] = useState(false);
  const pending = useRef(false);
  const restoring = action !== "backup";
  function close() {
    if (pending.current) return;
    setPassword("");
    closeModal?.();
  }
  async function submit() {
    if (pending.current || !password || finished) return;
    const bytes = new TextEncoder().encode(password);
    setPassword("");
    pending.current = true;
    setBusy(true);
    setMessage("正在准备本机授权…");
    try {
      if (!globalThis.crypto?.subtle) return setMessage("当前 Steam 界面不支持加密授权，未提交密码。");
      if (bytes.length > 190 || bytes.some(value => [0, 10, 13].includes(value))) {
        return setMessage("密码不能包含换行或空字符，且不能超过 190 字节。");
      }
      const reply = await prepare(action, identifier);
      if (!reply.publicKey) return setMessage(reply.error ?? "无法准备本机授权");
      const publicKey = await crypto.subtle.importKey("spki", Uint8Array.from(atob(reply.publicKey), char => char.charCodeAt(0)),
        { name: "RSA-OAEP", hash: "SHA-256" }, false, ["encrypt"]);
      const encrypted = await crypto.subtle.encrypt({ name: "RSA-OAEP" }, publicKey, bytes);
      bytes.fill(0);
      setMessage(restoring ? "正在恢复并复查…" : "正在备份并校验…");
      const result = await execute(action, btoa(String.fromCharCode(...new Uint8Array(encrypted))));
      setMessage(result);
      setFinished(!result.includes("系统未授权"));
    } catch {
      setMessage("无法建立本机授权，请关闭弹窗后重新检查。");
    } finally {
      bytes.fill(0);
      pending.current = false;
      setBusy(false);
    }
  }
  return <ModalRoot bDisableBackgroundDismiss bHideCloseIcon={busy} onCancel={close} onEscKeypress={close}>
    <Focusable flow-children="column" style={{ width: "min(470px, 78vw)", padding: 16 }}>
      <h2 style={{ margin: "0 0 12px" }}>{titles[action]}</h2>
      {!finished && !busy && <Fragment>
        <p style={text}>{prompts[action]}{restoring && "手柄会短暂断开，请先保存游戏。"}</p>
        <TextField label="本机管理员密码" description="仅用于本次操作，由本机插件交给 sudo 验证，不保存。"
          bIsPassword bShowCopyAction={false} focusOnMount value={password}
          onChange={event => setPassword(event.currentTarget.value)} />
      </Fragment>}
      {message && <p role="status" style={text}>{message}</p>}
      <Focusable flow-children="row" style={{ display: "flex", gap: 10, marginTop: 12 }}>
        <DialogButton disabled={busy} onClick={close}>{finished ? "关闭" : "取消"}</DialogButton>
        {!finished && <DialogButton disabled={busy || !password} onClick={() => void submit()}>{action === "recommended" ? "确认加载" : restoring ? "确认恢复" : "确认备份"}</DialogButton>}
      </Focusable>
    </Focusable>
  </ModalRoot>;
}

function KeysDialog({ closeModal, backup }: ModalRootProps & { backup?: State }) {
  const close = () => closeModal?.();
  return <ModalRoot onCancel={close} onEscKeypress={close}>
    <Focusable flow-children="column" style={{ width: "min(550px, 78vw)", padding: 16 }}>
      <h2 style={{ margin: "0 0 12px" }}>{backup ? "备份键位" : "改键说明"}</h2>
      <Focusable style={{ ...text, maxHeight: "58vh", overflowY: "auto" }}>
        {backup ? <Fragment>
          <div style={{ opacity: 0.8, marginBottom: 10 }}>{backup.created?.slice(0, 19).replace("T", " ")} · {backup.version}</div>
          {backup.rows?.map(([key, value], index) => <div key={index} style={{ display: "grid", gridTemplateColumns: "42% 1fr", gap: 10, padding: "6px 8px", background: index % 2 ? "transparent" : "#ffffff0d" }}>
            <span>{key}</span><strong>{value}</strong>
          </div>)}
        </Fragment> : <Fragment>
          <strong>1 · 实体键 → 逻辑键</strong>
          <p>InputPlumber 读取 /etc/inputplumber/capability_maps.d/gpd_type4.yaml，不修改固件。实体 Menu 是 BTN_MODE，由系统 gpd_menu.yaml 映射到 Screenshot，不是 Start。</p>
          <strong>2 · 逻辑键 → 快捷动作</strong>
          <p>要换功能，优先改 /etc/inputplumber/profiles/win5-short-press-swap.yaml 的 source_event 和 target_events。开机由 win5-short-press-swap.service 加载。</p>
          <strong>3 · Menu 短按和长按</strong>
          <p>选择实体 Menu 后，umeyc-win5-menu.service 临时禁用原输出。短按松开发送 Steam + X，长按 3 秒由插件重载 Steam 界面。不要用临时 Profile 覆盖永久文件。</p>
          <p>选择 Home 或键盘图标键时，同一服务只检测内置设备的 Tab 或 Delete 长按信号。信号持续 3 秒才重载，不改变短按映射。Home 原有的 Steam 菜单仍可能先打开。</p>
          <strong>4 · 备份和恢复</strong>
          <p>/home/.umeyc-win5-keys/current.json 保存按键配置。恢复不会替换系统定义或插件，复查后仍建议实际试按。</p>
          <strong>5 · 默认与推荐配置</strong>
          <p>默认：{prompts.default}</p><p>推荐：{prompts.recommended}</p>
          <p>两者都保留 Home 短按和长按打开 Steam 菜单、左右背键对应各自的 Paddle。推荐文件在插件 presets/win5 中，默认配置从 /usr/share/inputplumber 读取。切换前的系统配置暂存为 before-preset.json。</p>
        </Fragment>}
      </Focusable>
      <DialogButton style={{ marginTop: 12 }} onClick={close}>关闭</DialogButton>
    </Focusable>
  </ModalRoot>;
}

export function KeySettingsPanel() {
  const [open, setOpen] = useState(false);
  const [state, setState] = useState<State>();
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);
  const issues = state?.checks?.filter(([, problem]) => problem).length;

  async function execute(action: Action, sealed = ""): Promise<string> {
    if (pending.current) return "已有操作正在执行，请稍后重新检查。";
    pending.current = true;
    setBusy(true);
    setMessage(action === "status" ? "正在检查…" : "正在操作并复查…");
    try {
      const next = await request(action, state?.id ?? "", sealed);
      if (next.error && next.available === undefined && action !== "status") {
        setMessage(next.error);
        return next.error;
      }
      setState(next);
      const passed = next.verified && (action === "restore" ? next.id === state?.id : next.target === action);
      const result = next.error ?? (action === "status" ? "" : action === "backup"
        ? (next.verified ? "备份已保存，回读校验通过" : "备份已保存，部分检查未通过，请查看面板")
        : passed ? `${titles[action]}成功，复查全部通过` : "未确认生效，请重新检查");
      setMessage(result);
      return result;
    } catch {
      setState(undefined);
      const warning = "未收到复查结果，请重新检查，不要重复恢复。";
      setMessage(warning);
      return warning;
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  function authorize(action: WriteAction) {
    showModal(<AuthorizationDialog action={action} identifier={state?.id ?? ""} execute={execute} />);
  }

  return <Fragment>
    <FoldHeader title="键位设置" open={open}
      summary={busy ? "处理中" : state?.error ? "请检查" : issues ? `${issues} 项异常` : state?.current ? profiles[state.current] : "查看"}
      onToggle={() => { setOpen(!open); if (!open) void execute("status"); }} />
    {open && <Fragment>
      <SteamUIShortcutField win5={state?.can_backup === true} bodyKeys={state?.body_keys === true} busy={busy}
        onSaved={() => { if (state?.current) void execute("status"); }} />
      {state?.supported !== false && <Fragment>
      <PanelSectionRow><strong>WIN5 键位配置</strong></PanelSectionRow>
      {message && <PanelSectionRow><div role="status" style={text}>{message}</div></PanelSectionRow>}
      {state?.current && <PanelSectionRow><div style={text}>当前：{profiles[state.current]}{state.custom_shortcut && " · 自选快捷键"}</div></PanelSectionRow>}
      {state?.can_backup && !state.body_keys && <PanelSectionRow><div style={text}>当前按键服务不支持 Home 和键盘图标键。请先备份，再加载推荐配置以更新服务。</div></PanelSectionRow>}
      {(["default", "recommended"] as const).map(action => <PanelSectionRow key={action}>
        <ButtonItem layout="below" disabled={busy || !state?.current} onClick={() => authorize(action)}>{titles[action]}</ButtonItem>
      </PanelSectionRow>)}
      {!busy && state?.checks && <PanelSectionRow><div style={text}>{state.target === "backup" ? "与个人备份核对" : "当前配置检查"}{state.checks.map(([name, issue]) =>
        <div key={name} style={{ color: issue ? "#ffbf85" : "inherit" }}>{issue ? "未通过" : "通过"} · {name}{issue && `：${issue}`}</div>)}</div></PanelSectionRow>}
      <PanelSectionRow><strong>个人备份</strong></PanelSectionRow>
      {state?.can_backup === false && <PanelSectionRow><div style={text}>未找到完整的 WIN5 自定义键位，无法新建备份。{state.available ? "已有备份仍可恢复。" : "原厂设置无需备份，插件不会自动改键。"}</div></PanelSectionRow>}
      {state?.available && <Fragment>
        <PanelSectionRow><div style={text}>备份于 {state.created?.slice(0, 19).replace("T", " ")}<br/>{state.version}</div></PanelSectionRow>
        <PanelSectionRow><ButtonItem layout="below" disabled={busy} onClick={() => showModal(<KeysDialog backup={state} />)}><span style={singleLine}>查看备份键位</span></ButtonItem></PanelSectionRow>
      </Fragment>}
      <PanelSectionRow><ButtonItem layout="below" disabled={busy} onClick={() => void execute("status")}>重新检查</ButtonItem></PanelSectionRow>
      <PanelSectionRow><ButtonItem layout="below" disabled={busy || !state?.can_backup} onClick={() => authorize("backup")}>备份当前键位</ButtonItem></PanelSectionRow>
      <PanelSectionRow><ButtonItem layout="below" disabled={busy || !state?.available || !state.id} onClick={() => authorize("restore")}>恢复备份</ButtonItem></PanelSectionRow>
      <PanelSectionRow><ButtonItem layout="below" onClick={() => showModal(<KeysDialog />)}><span style={singleLine}>改键说明</span></ButtonItem></PanelSectionRow>
      </Fragment>}
    </Fragment>}
  </Fragment>;
}
