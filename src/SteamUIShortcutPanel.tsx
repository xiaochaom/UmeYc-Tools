import { callable } from "@decky/api";
import { DropdownItem, PanelSectionRow } from "@decky/ui";
import { Fragment, useEffect, useState } from "react";
import { FoldHeader } from "./FoldHeader";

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
  ["a", "A"], ["b", "B"], ["x", "X"], ["y", "Y"],
].map(([data, label]) => ({ data, label }));

export function SteamUIShortcutPanel() {
  const [open, setOpen] = useState(false);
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
    const timer = open ? setInterval(() => void refresh(), 2000) : undefined;
    return () => { disposed = true; clearInterval(timer); };
  }, [open, saving]);

  async function change(button: string) {
    setSaving(true);
    try {
      const next = await setShortcut(button);
      if (button !== "off" && !next.registered) void ensureRegistration();
      setStatus(next);
      setError(next.error ?? "");
    } catch {
      setError("无法保存手柄快捷键");
    } finally {
      setSaving(false);
    }
  }

  return <Fragment>
    <FoldHeader title="重载 Steam 界面" enabled={status && status.button !== "off"}
      open={open} onToggle={() => setOpen(!open)} />
    {open && <Fragment>
      <PanelSectionRow><DropdownItem
        label="手柄快捷键"
        description="长按所选手柄键 3 秒重载 Steam 界面，不会主动结束游戏。"
        rgOptions={shortcutButtons} selectedOption={status?.button ?? "off"}
        disabled={saving || !status} onChange={({ data }) => void change(data)}
      /></PanelSectionRow>
      {(error || !status || status.button !== "off") && <PanelSectionRow>
        <div role="status" style={{ fontSize: "0.9em" }}>
          {error || (!status ? "正在连接快捷键服务…" : !status.registered
            ? "尚未识别 Steam 界面，请重新选择快捷键重试" : !status.connected
            ? status.button === "win5_menu" ? "等待 Win 5 Menu 按键服务" : "等待可读取的手柄"
            : status.result || "手柄快捷键已就绪")}
        </div>
      </PanelSectionRow>}
    </Fragment>}
  </Fragment>;
}
