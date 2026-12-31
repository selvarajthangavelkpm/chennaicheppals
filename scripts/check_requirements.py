from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

for line in Path("requirements.txt").read_text(encoding="utf-8").splitlines():
    line = line.strip()
    if not line or line.startswith("#"):
        continue
    package, expected = line.split("==")
    try:
        installed = version(package)
    except PackageNotFoundError:
        raise SystemExit(1) from None
    if installed != expected:
        raise SystemExit(1)
