"""Make dist/lambda.zip from src/. The same source gives the same bytes: Terraform sees only real changes."""

import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
target = ROOT / "dist/lambda.zip"
target.parent.mkdir(exist_ok=True)
with zipfile.ZipFile(target, "w") as z:
    for path in sorted((ROOT / "src").rglob("*.py")):
        info = zipfile.ZipInfo(path.relative_to(ROOT / "src").as_posix(), (1980, 1, 1, 0, 0, 0))
        info.compress_type, info.external_attr = zipfile.ZIP_DEFLATED, 0o644 << 16
        z.writestr(info, path.read_bytes())
print(f"{target.relative_to(ROOT)}: {target.stat().st_size} bytes")
