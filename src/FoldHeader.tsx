import { ButtonItem, PanelSectionRow } from "@decky/ui";
import { FaChevronDown, FaChevronRight } from "react-icons/fa";

type Props = {
  title: string;
  enabled?: boolean | null;
  open: boolean;
  paused?: boolean;
  onToggle: () => void;
};

export function FoldHeader({ title, enabled, open, paused, onToggle }: Props) {
  const summary = paused ? "已暂停" : enabled == null ? "—" : enabled ? "已开启" : "已关闭";
  return (
    <PanelSectionRow>
      <ButtonItem layout="below" onClick={onToggle}>
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          {open ? <FaChevronDown /> : <FaChevronRight />}
          <span>{title}</span>
          <span style={{ marginLeft: "auto", fontSize: "0.8em", opacity: 0.8 }}>{summary}</span>
        </div>
      </ButtonItem>
    </PanelSectionRow>
  );
}
