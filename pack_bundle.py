# D:\Games\prospi_analytics\pack_bundle.py
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "project_bundle.txt"
IGNORE_DIRS = {"logs", "__pycache__", ".git", ".venv", "venv", "build", "dist"}
INCLUDE_EXTS = {".py", ".txt", ".json", ".toml", ".md"}
IGNORE_FILES = {"project_bundle.txt", "pack_bundle.py"}

lines: list[str] = []
for path in sorted(ROOT.rglob("*")):
    if any(part in IGNORE_DIRS for part in path.parts):
        continue
    if path.is_file() and path.suffix in INCLUDE_EXTS and path.name not in IGNORE_FILES:
        lines.append(f"==================== FILE: {path} ====================")
        lines.append(path.read_text(encoding="utf-8"))
        lines.append("")

OUTPUT.write_text("\n".join(lines), encoding="utf-8")
print(f"已產出 {OUTPUT}（共 {len(lines) // 3} 個檔案）")