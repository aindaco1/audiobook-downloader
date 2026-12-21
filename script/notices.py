"""Include license texts and versions for the packaged Python dependencies."""
from importlib.metadata import distributions
from pathlib import Path
import sys

destination = Path(sys.argv[1])
for dist in distributions():
    name = dist.metadata["Name"]
    if name.casefold() in {"pip", "pyinstaller-hooks-contrib", "macholib", "altgraph"}:
        continue
    out = destination / (name + "-" + dist.version + ".txt")
    texts = []
    for path in dist.files or []:
        if "dist-info/" in str(path) and path.name.upper().startswith(("LICENSE", "COPYING", "NOTICE")):
            texts.append(path.locate().read_text(errors="replace"))
    out.write_text("\n".join(texts) or str(dist.metadata.get("License-Expression") or dist.metadata.get("License") or name))
