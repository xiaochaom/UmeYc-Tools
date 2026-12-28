from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


root = Path(__file__).resolve().parents[1]
files = (
    "plugin.json", "package.json", "main.py", "steam_ui_shortcut.py",
    "win5-menu-reader.py", "umeyc-win5-menu.service", "dist/index.js",
    "win5_keys.py",
    "presets/win5/89-win5-paddle-shift.rules",
    "presets/win5/gpd_type4.yaml", "presets/win5/win5-short-press-swap.yaml",
    "presets/win5/load-win5-short-press-swap.sh", "presets/win5/win5-short-press-swap.service",
)
for relative in files:
    if not (root / relative).is_file():
        raise SystemExit(f"Missing {relative}; run pnpm build first")

output = root / "out/UmeYc-Tools.zip"
output.parent.mkdir(exist_ok=True)
with ZipFile(output, "w", ZIP_DEFLATED) as archive:
    for relative in files:
        data = (root / relative).read_bytes().replace(b"\r\n", b"\n")
        entry = ZipInfo.from_file(root / relative, f"UmeYc-Tools/{relative}")
        archive.writestr(entry, data, compress_type=ZIP_DEFLATED)
print(output)
