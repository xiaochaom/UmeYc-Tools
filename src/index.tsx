import { callable, definePlugin } from "@decky/api";
import { ButtonItem, PanelSection, PanelSectionRow, ToggleField, quickAccessMenuClasses } from "@decky/ui";
import { useEffect, useRef, useState } from "react";
import { FaMousePointer } from "react-icons/fa";

type TouchpadStatus = { enabled: boolean | null; error?: string };

const getTouchpad = callable<[], TouchpadStatus>("get_optical_touchpad");
const setTouchpad = callable<[boolean], TouchpadStatus>("set_optical_touchpad");

function TouchpadPanel() {
  const [status, setStatus] = useState<TouchpadStatus>({ enabled: null });
  const [busy, setBusy] = useState(true);
  const pending = useRef(false);

  async function update(action: () => Promise<TouchpadStatus>) {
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
    void update(getTouchpad);
  }, []);

  return (
    <PanelSection title="GPD Win 5">
      <PanelSectionRow>
        <ToggleField
          label="光学触摸板"
          description="关闭后仅停用光学触摸板的鼠标输入。"
          checked={status.enabled === true}
          disabled={busy || status.enabled === null}
          onChange={(enabled) => void update(() => setTouchpad(enabled))}
        />
      </PanelSectionRow>
      <PanelSectionRow>
        <div role="status">{busy ? "正在读取设备状态…" : status.error ?? (status.enabled ? "已开启" : "已关闭")}</div>
      </PanelSectionRow>
      <PanelSectionRow>
        <ButtonItem disabled={busy} onClick={() => void update(getTouchpad)}>刷新状态</ButtonItem>
      </PanelSectionRow>
    </PanelSection>
  );
}

export default definePlugin(() => ({
  name: "UmeYc-Tools",
  titleView: <div className={quickAccessMenuClasses.Title}>UmeYc 工具集</div>,
  icon: <FaMousePointer />,
  content: <TouchpadPanel />,
}));
