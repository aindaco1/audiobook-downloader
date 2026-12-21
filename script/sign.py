"""Sign native code from the inside out. Preserve the PyInstaller layout."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import subprocess
import sys

identity = os.environ.get("IDENTITY", "-")
target = Path(sys.argv[1])


def sign(path):
    command = ["codesign", "--force", "--sign", identity]
    if identity != "-":
        command += ["--options", "runtime", "--timestamp"]
    subprocess.run(command + [str(path)], check=True)


if target.suffix == ".app":
    fw = target / "Contents/Frameworks/Sparkle.framework"
    version = fw / "Versions/B"
    for service in (version / "XPCServices").glob("*.xpc"):
        sign(service)
    sign(version / "Autoupdate")
    sign(version / "Updater.app")
    sign(fw)
    sign(target)
    subprocess.run(["codesign", "--verify", "--deep", "--strict", str(target)], check=True)
else:
    files = []
    for path in target.rglob("*"):
        if path.is_symlink() or not path.is_file() or "Python.framework" in path.parts:
            continue
        with path.open("rb") as stream:
            if stream.read(4).hex() in ("cffaedfe", "cafebabe", "cafebabf", "feedfacf"):
                files.append(path)
    with ThreadPoolExecutor(6) as workers:
        list(workers.map(sign, files))
    for framework in target.rglob("*.framework"):
        sign(framework)
