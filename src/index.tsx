import { callable, definePlugin } from "@decky/api";
import { ButtonItem, PanelSection, PanelSectionRow, SliderField, ToggleField, quickAccessMenuClasses } from "@decky/ui";
import { Fragment, useEffect, useRef, useState } from "react";
import { FaThermometerHalf } from "react-icons/fa";
import { SteamUIShortcutPanel, startRegistration } from "./SteamUIShortcutPanel";
import { FoldHeader } from "./FoldHeader";
import { Win5KeysPanel } from "./Win5KeysPanel";

type OverlayStatus = {
  enabled: boolean | null;
  compact?: boolean;
  font_size?: number;
  sensors?: { cpu: number | null; gpu: number | null };
  error?: string;
};

const temperature = (value: number | null) => value === null ? "—" : `${value.toFixed(1)} °C`;

const getOverlay = callable<[], OverlayStatus>("get_temperature_overlay");
const setOverlay = callable<[boolean, (boolean | null)?, number?], OverlayStatus>("set_temperature_overlay");
const defaultFontSize = 24;

function OverlayPanel() {
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState<OverlayStatus>({ enabled: null });
  const [busy, setBusy] = useState(true);
  const pending = useRef(false);
  const [draftSize, setDraftSize] = useState<number>();
  const fontTimer = useRef<{ id: number; save: () => void }>();
  const savedSize = status.font_size ?? defaultFontSize;
  const locked = busy || draftSize !== undefined;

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
    return () => {
      // Closing Quick Access can unmount the panel during the debounce window.
      const timer = fontTimer.current;
      if (timer) {
        window.clearTimeout(timer.id);
        timer.save();
      }
    };
  }, []);

  function changeFontSize(value: number) {
    if (pending.current || status.enabled !== true) return;
    window.clearTimeout(fontTimer.current?.id);
    fontTimer.current = undefined;
    const size = Math.round(value);
    if (size === savedSize) {
      setDraftSize(undefined);
      return;
    }
    setDraftSize(size);
    const save = () => {
      fontTimer.current = undefined;
      void update(() => setOverlay(true, null, size)).finally(() => setDraftSize(undefined));
    };
    fontTimer.current = { id: window.setTimeout(save, 600), save };
  }

  return (
    <Fragment>
      <FoldHeader title="SteamOS 性能监控" enabled={status.enabled} open={open} onToggle={() => {
        setOpen(!open);
        if (!open && !locked) void update(getOverlay);
      }} />
      {open && <Fragment>
        <PanelSectionRow>
          <ToggleField
            label="温度与功耗"
            description="2、3、4 档显示 CPU 和 GPU 温度、APU 功耗及电池信息。"
            checked={status.enabled === true}
            disabled={locked || status.enabled === null}
            onChange={(enabled) => void update(() => setOverlay(enabled))}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <ToggleField
            label="2 档紧凑模式"
            description={status.compact ? "紧凑模式 · BAT · 插件估算续航" : "标准模式 · BATT · 系统续航"}
            checked={status.compact === true}
            disabled={locked || status.enabled !== true}
            onChange={(compact) => void update(() => setOverlay(true, compact))}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <SliderField
            label="性能栏字号"
            description="2、3、4 档共用，默认 24 px。"
            value={draftSize ?? savedSize}
            min={16} max={32} step={1} resetValue={defaultFontSize}
            valueSuffix=" px" showValue
            disabled={busy || status.enabled !== true}
            onChange={changeFontSize}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <div role="status">
            {busy ? (draftSize !== undefined ? "正在应用字号…" : "正在读取监控层设置…") : status.error ?? (status.sensors && (
              <div style={{ display: "flex", justifyContent: "space-between", fontVariantNumeric: "tabular-nums" }}>
                <span>CPU {temperature(status.sensors.cpu)}</span>
                <span>GPU {temperature(status.sensors.gpu)}</span>
              </div>
            ))}
          </div>
        </PanelSectionRow>
        <PanelSectionRow>
          <ButtonItem disabled={locked} onClick={() => void update(getOverlay)}>刷新读数</ButtonItem>
        </PanelSectionRow>
      </Fragment>}
    </Fragment>
  );
}

export default definePlugin(() => {
  const stopRegistration = startRegistration();
  return {
    name: "UmeYc-Tools",
    titleView: <div className={quickAccessMenuClasses.Title}>UmeYc Tools</div>,
    icon: <FaThermometerHalf />,
    onDismount: stopRegistration,
    content: (
      <PanelSection>
        <OverlayPanel />
        <SteamUIShortcutPanel />
        <Win5KeysPanel />
      </PanelSection>
    ),
  };
});
