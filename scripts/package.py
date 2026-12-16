from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


root = Path(__file__).resolve().parents[1]
files = ("plugin.json", "package.json", "main.py", "dist/index.js", "assets/Lyrics26.otf", "assets/OFL.txt")
for relative in files:
    if not (root / relative).is_file():
        raise SystemExit(f"Missing {relative}; run pnpm build first")

output = root / "out/UmeYc-Tools.zip"
output.parent.mkdir(exist_ok=True)
with ZipFile(output, "w", ZIP_DEFLATED) as archive:
    for relative in files:
        archive.write(root / relative, f"UmeYc-Tools/{relative}")
print(output)
