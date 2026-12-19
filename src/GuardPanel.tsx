import { callable } from "@decky/api";
import { ButtonItem, DropdownItem, PanelSectionRow, SliderField, ToggleField } from "@decky/ui";
import { Fragment, useEffect, useRef, useState } from "react";
import { FaChevronDown, FaChevronRight } from "react-icons/fa";
import { FoldHeader } from "./FoldHeader";

type Config = { enabled: boolean; seconds: number; threshold: number; cooldown: number };
type Status = {
  config: Config;
  active: boolean;
  paused: boolean;
  state: string;
  count: number;
  events: { time: number; result: string }[];
  error?: string;
};
const getGuard = callable<[], Status>("get_guard");
const setGuard = callable<[Partial<Config>], Status>("set_guard");
const beat = callable<[boolean], boolean>("guard_heartbeat");

type ShortcutStatus = { button: string; connected: boolean; result: string; error?: string };
const getShortcut = callable<[], ShortcutStatus>("get_game_shortcut");
const setShortcut = callable<[string], ShortcutStatus>("set_game_shortcut");
const shortcutButtons = [
  ["off", "关闭"], ["l3", "L3（左摇杆按下）"], ["r3", "R3（右摇杆按下）"],
  ["view", "View / Back"], ["menu", "Menu / Start"], ["lb", "LB / L1"], ["rb", "RB / R1"],
  ["win5_menu", "GPD Win 5 实体 Menu"],
  ["a", "A"], ["b", "B"], ["x", "X"], ["y", "Y"],
].map(([data, label]) => ({ data, label }));

function GameShortcutSettings() {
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
  }, [saving]);

  async function change(button: string) {
    setSaving(true);
    try {
      const next = await setShortcut(button);
      setStatus(next);
      setError(next.error ?? "");
    } catch {
      setError("无法保存手柄快捷键");
    } finally {
      setSaving(false);
    }
  }

  return <Fragment>
    <PanelSectionRow><DropdownItem
      label="长按结束前台游戏"
      description="长按所选手柄键 3 秒会强制结束前台游戏，未保存的进度可能丢失。"
      rgOptions={shortcutButtons} selectedOption={status?.button ?? "off"}
      disabled={saving || !status} onChange={({ data }) => void change(data)}
    /></PanelSectionRow>
    {(error || !status || status.button !== "off") && <PanelSectionRow>
      <div role="status" style={{ fontSize: "0.9em" }}>
        {error || (!status ? "正在连接快捷键服务…" : !status.connected
          ? status.button === "win5_menu" ? "等待 Win 5 Menu 按键服务" : "等待可读取的手柄"
          : status.result || "手柄快捷键已就绪")}
      </div>
    </PanelSectionRow>}
  </Fragment>;
}

// The QAM unmounts its panels when closed. Keep the UI heartbeat at plugin scope.
export function guardSession() {
  let timer: ReturnType<typeof setInterval> | undefined;
  let disposed = false;
  let generation = 0;
  function sync(enabled: boolean) {
    if (disposed) return;
    if (!enabled) {
      clearInterval(timer);
      timer = undefined;
    } else if (timer === undefined) {
      const pulse = () => void beat(!document.hidden).catch(() => {});
      pulse();
      timer = setInterval(pulse, 2000);
    }
    generation++;
  }
  void getGuard().then(s => { if (!generation) sync(s.config.enabled); }).catch(() => {});
  return {
    sync,
    stop() {
      disposed = true;
      clearInterval(timer);
      if (timer !== undefined) void beat(false).catch(() => {});
    },
  };
}

const limits = [
  ["seconds", "卡死判定时间", 5, 30, " 秒", 10],
  ["threshold", "单核占用阈值", 70, 100, "%", 90],
  ["cooldown", "恢复冷却时间", 1, 15, " 分钟", 5],
] as const;

export function GuardPanel({ session }: { session: ReturnType<typeof guardSession> }) {
  const [open, expand] = useState(false);
  const [advanced, showAdvanced] = useState(false);
  const [history, showHistory] = useState(false);
  const [status, setStatus] = useState<Status>();
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const sequence = useRef(0);
  const queue = useRef(Promise.resolve());
  const cfg = status?.config;

  async function refresh() {
    const id = ++sequence.current;
    try {
      const next = await getGuard();
      if (id === sequence.current) {
        session.sync(next.config.enabled);
        setStatus(next);
        setError("");
      }
    } catch {
      if (id === sequence.current) setError("无法读取守护状态");
    }
  }

  function change(patch: Partial<Config>) {
    const id = ++sequence.current;
    setSaving(true);
    setStatus(prev => prev && { ...prev, config: { ...prev.config, ...patch } });
    queue.current = queue.current.then(async () => {
      try {
        const next = await setGuard(patch);
        session.sync(next.config.enabled);
        if (id === sequence.current) {
          setStatus(next);
          setError(next.error ?? "");
        }
      } catch {
        if (id === sequence.current) {
          setStatus(undefined);
          setError("保存失败，请重新读取设置");
        }
      } finally {
        if (id === sequence.current) setSaving(false);
      }
    });
  }

  useEffect(() => { void refresh(); }, []);
  useEffect(() => {
    if (!open || !cfg?.enabled || saving || error) return;
    const timer = setInterval(() => void refresh(), 4000);
    return () => clearInterval(timer);
  }, [open, cfg?.enabled, saving, error]);

  return <Fragment>
    <FoldHeader title="Steam 界面卡死保护" enabled={cfg?.enabled} paused={status?.paused} open={open}
      onToggle={() => {
        expand(!open);
        showAdvanced(false);
        showHistory(false);
        if (!open && !saving) void refresh();
      }} />
    {open && error && <PanelSectionRow><ButtonItem description={error} onClick={() => void refresh()}>重新读取</ButtonItem></PanelSectionRow>}
    {open && cfg && status && <Fragment>
      <PanelSectionRow><ToggleField label="启用卡死保护" checked={cfg.enabled} disabled={saving}
        description="持续高占用且界面无响应时，自动结束渲染进程，由 Steam 重新加载界面。"
        onChange={enabled => change({ enabled })} /></PanelSectionRow>
      <GameShortcutSettings />
      {cfg.enabled && <Fragment>
        <PanelSectionRow><div role="status" style={{ fontSize: "0.9em", padding: "6px 0" }}>
          {status.paused ? "恢复未确认，已暂停。关闭后重新开启卡死保护可继续。" : status.state}
          {status.active && ` · ${status.count} 个候选进程`}
        </div></PanelSectionRow>
        <PanelSectionRow><ButtonItem layout="below" onClick={() => showAdvanced(!advanced)}>
          {advanced ? <FaChevronDown /> : <FaChevronRight />} 高级设置
        </ButtonItem></PanelSectionRow>
        {advanced && limits.map(([key, label, min, max, suffix, reset]) =>
          <PanelSectionRow key={key}><SliderField label={label} min={min} max={max} step={1}
            value={cfg[key]} valueSuffix={suffix} showValue resetValue={reset}
            onChange={value => change({ [key]: Math.round(value) })} /></PanelSectionRow>)}
      </Fragment>}
      <PanelSectionRow><ButtonItem layout="below" onClick={() => showHistory(!history)}>
        {history ? <FaChevronDown /> : <FaChevronRight />} 最近异常记录（{status.events.length}）
      </ButtonItem></PanelSectionRow>
      {history && <PanelSectionRow><div style={{ fontSize: "0.85em" }}>
        {status.events.length ? status.events.map(e => <p key={e.time}>{new Date(e.time * 1000).toLocaleString()}<br />{e.result}</p>) : "暂无异常记录"}
      </div></PanelSectionRow>}
    </Fragment>}
  </Fragment>;
}
