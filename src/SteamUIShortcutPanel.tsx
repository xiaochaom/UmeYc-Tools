import { callable } from "@decky/api";
import { DropdownItem, PanelSectionRow } from "@decky/ui";
import { Fragment, useEffect, useState } from "react";

type ShortcutStatus = { button: string; connected: boolean; registered: boolean; result: string; error?: string };
const getShortcut = callable<[], ShortcutStatus>("get_steam_ui_shortcut");
const setShortcut = callable<[string], ShortcutStatus>("set_steam_ui_shortcut");
const register = callable<[number], boolean>("register_steam_ui");
const delay = (ms: number) => new Promise<void>(resolve => setTimeout(resolve, ms));

async function identifyRenderer(signal: AbortSignal) {
  if (signal.aborted || !await register(0)) return false;
  const workers: Worker[] = [];
  const url = URL.createObjectURL(new Blob(["postMessage('ready')"], { type: "text/javascript" }));
  try {
    for (const step of [1, 2]) {
      if (signal.aborted) return false;
      const worker = new Worker(url);
      workers.push(worker);
      const ready = await new Promise<boolean>(resolve => {
        const timeout = setTimeout(() => resolve(false), 2000);
        worker.onmessage = () => { clearTimeout(timeout); resolve(true); };
        worker.onerror = () => { clearTimeout(timeout); resolve(false); };
      });
      if (!ready || signal.aborted || !await register(step)) return false;
    }
  } finally {
    workers.forEach(worker => worker.terminate());
    URL.revokeObjectURL(url);
  }
  await delay(150);
  return !signal.aborted && register(3);
}

let registration: Promise<void> | undefined;
let controller: AbortController;

function ensureRegistration() {
  if (registration) return registration;
  controller = new AbortController();
  const { signal } = controller;
  registration = (async () => {
    for (const wait of [0, 800, 2500]) {
      await delay(wait);
      if (signal.aborted) break;
      if (await identifyRenderer(signal).catch(() => false)) break;
    }
  })().finally(() => { registration = undefined; });
  return registration;
}

export function startRegistration() {
  void ensureRegistration();
  return () => controller.abort();
}
const shortcutButtons = [
  ["off", "关闭"], ["l3", "L3（左摇杆按下）"], ["r3", "R3（右摇杆按下）"],
  ["view", "View / Back"], ["menu", "Menu / Start"], ["lb", "LB / L1"], ["rb", "RB / R1"],
  ["win5_menu", "GPD Win 5 实体 Menu"],
  ["win5_home", "GPD Win 5 Home 键"], ["win5_keyboard", "GPD Win 5 键盘图标键"],
  ["a", "A"], ["b", "B"], ["x", "X"], ["y", "Y"],
].map(([data, label]) => ({ data, label }));

export function SteamUIShortcutField({ win5, bodyKeys, busy, onSaved }: {
  win5: boolean; bodyKeys: boolean; busy: boolean; onSaved: () => void;
}) {
  const [status, setStatus] = useState<ShortcutStatus>();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (saving) return;
    let disposed = false;
    async function refresh() {
      try {
        const next = await getShortcut();
        if (!disposed) setStatus(next);
      } catch {
        if (!disposed) setStatus(undefined);
      }
    }
    void refresh();
    const timer = setInterval(() => void refresh(), 2000);
    return () => { disposed = true; clearInterval(timer); };
  }, [busy, saving]);

  async function change(button: string) {
    setSaving(true);
    try {
      const next = await setShortcut(button);
      if (button !== "off" && !next.registered) void ensureRegistration();
      setStatus(next);
      setError(next.error ?? "");
      if (!next.error) onSaved();
    } catch {
      setError("无法保存手柄快捷键");
    } finally {
      setSaving(false);
    }
  }

  return <Fragment>
      <PanelSectionRow><DropdownItem
        layout="below"
        label="重载 Steam 界面"
        description={status?.button === "win5_home" || status?.button === "win5_keyboard"
          ? `机身键发出长按信号后再保持 3 秒，短按功能不变。${status.button === "win5_home" ? "Home 可能先打开 Steam 菜单。" : ""}`
          : "长按所选键 3 秒触发，不会主动结束游戏。"}
        rgOptions={shortcutButtons.filter(({ data }) => !data.startsWith("win5_") || status?.button === data ||
          (data === "win5_menu" ? win5 : bodyKeys))}
        selectedOption={status?.button ?? "off"}
        disabled={busy || saving || !status} onChange={({ data }) => void change(data)}
      /></PanelSectionRow>
      {(error || !status || status.button !== "off") && <PanelSectionRow>
        <div role="status" style={{ fontSize: "0.9em" }}>
          {error || (!status ? "正在连接快捷键服务…" : !status.registered
            ? "尚未识别 Steam 界面，请重新选择快捷键重试" : !status.connected
            ? status.button.startsWith("win5_") ? "等待 WIN5 机身按键服务" : "等待可读取的手柄"
            : status.result || "手柄快捷键已就绪")}
        </div>
      </PanelSectionRow>}
  </Fragment>;
}
