import { callable, definePlugin } from "@decky/api";
import { ButtonItem, PanelSection, PanelSectionRow, ToggleField, quickAccessMenuClasses } from "@decky/ui";
import { Fragment, useEffect, useRef, useState } from "react";
import { FaThermometerHalf } from "react-icons/fa";
import { GuardPanel, guardSession } from "./GuardPanel";
import { FoldHeader } from "./FoldHeader";

type OverlayStatus = {
  enabled: boolean | null;
  sensors?: { cpu: number | null; gpu: number | null };
  error?: string;
};

const temperature = (value: number | null) => value === null ? "—" : `${value.toFixed(1)} °C`;

const getOverlay = callable<[], OverlayStatus>("get_temperature_overlay");
const setOverlay = callable<[boolean], OverlayStatus>("set_temperature_overlay");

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
            description="2、3、4 档显示双温度和 APU 功耗（TDP）。纯电池放电时，SYS 显示整机功耗估算值。"
            checked={status.enabled === true}
            disabled={busy || status.enabled === null}
            onChange={(enabled) => void update(() => setOverlay(enabled))}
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
