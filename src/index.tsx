import { callable, definePlugin } from "@decky/api";
import { ButtonItem, PanelSection, PanelSectionRow, ToggleField, quickAccessMenuClasses } from "@decky/ui";
import { Fragment, useEffect, useRef, useState } from "react";
import { FaThermometerHalf } from "react-icons/fa";
import { GuardPanel, guardSession } from "./GuardPanel";
import { FoldHeader } from "./FoldHeader";

type OverlayStatus = {
  enabled: boolean | null;
  compact?: boolean;
  sensors?: { cpu: number | null; gpu: number | null };
  error?: string;
};

const temperature = (value: number | null) => value === null ? "—" : `${value.toFixed(1)} °C`;

const getOverlay = callable<[], OverlayStatus>("get_temperature_overlay");
const setOverlay = callable<[boolean, boolean?], OverlayStatus>("set_temperature_overlay");

function OverlayPanel() {
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState<OverlayStatus>({ enabled: null });
  const [busy, setBusy] = useState(true);
  const pending = useRef(false);

  async function update(action: () => Promise<OverlayStatus>) {
    if (pending.current) return;
    pending.current = true;
    setBusy(true);
    try {
      setStatus(await action());
    } catch {
      setStatus({ enabled: null, error: "无法连接 Decky 后端，请重试" });
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  useEffect(() => {
    void update(getOverlay);
  }, []);

  return (
    <Fragment>
      <FoldHeader title="SteamOS 性能监控" enabled={status.enabled} open={open} onToggle={() => {
        setOpen(!open);
        if (!open) void update(getOverlay);
      }} />
      {open && <Fragment>
        <PanelSectionRow>
          <ToggleField
            label="温度与功耗"
            description="2、3、4 档显示 CPU 和 GPU 温度、APU 功耗及电池信息。"
            checked={status.enabled === true}
            disabled={busy || status.enabled === null}
            onChange={(enabled) => void update(() => setOverlay(enabled))}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <ToggleField
            label="2 档紧凑模式"
            description={status.compact ? "紧凑模式 · BAT · 插件估算续航" : "标准模式 · BATT · 系统续航"}
            checked={status.compact === true}
            disabled={busy || status.enabled !== true}
            onChange={(compact) => void update(() => setOverlay(true, compact))}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <div role="status">
            {busy ? "正在读取监控层设置…" : status.error ?? (status.sensors && (
              <div style={{ display: "flex", justifyContent: "space-between", fontVariantNumeric: "tabular-nums" }}>
                <span>CPU {temperature(status.sensors.cpu)}</span>
                <span>GPU {temperature(status.sensors.gpu)}</span>
              </div>
            ))}
          </div>
        </PanelSectionRow>
        <PanelSectionRow>
          <ButtonItem disabled={busy} onClick={() => void update(getOverlay)}>刷新读数</ButtonItem>
        </PanelSectionRow>
      </Fragment>}
    </Fragment>
  );
}

export default definePlugin(() => {
  const session = guardSession();
  return {
    name: "UmeYc-Tools",
    titleView: <div className={quickAccessMenuClasses.Title}>UmeYc Tools</div>,
    icon: <FaThermometerHalf />,
    content: (
      <PanelSection>
        <OverlayPanel />
        <GuardPanel session={session} />
      </PanelSection>
    ),
    onDismount: session.stop,
  };
});
