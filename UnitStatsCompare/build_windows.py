"""Package Unit Stats Compare as a standalone Windows x64 GUI executable."""

import os
from importlib.util import find_spec
from pathlib import Path
import subprocess
import sys
import sysconfig
import tempfile


ROOT = Path(__file__).resolve().parent


def main():
    if sysconfig.get_platform() != "win-amd64":
        raise SystemExit("Use the Windows x64 build of Python to produce stats_compare.exe.")
    for package in ("PyInstaller", "imgui_bundle", "numpy", "PIL"):
        if find_spec(package) is None:
            raise SystemExit(f"Missing {package}. Install the build dependencies listed in README.md.")

    bundle = Path(find_spec("imgui_bundle").origin).parent
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    target = dist / "stats_compare.exe"
    # Keep the spec, cache and intermediate binaries out of the source tree.
    # Stage on the same drive so a failed build cannot overwrite a working EXE.
    with tempfile.TemporaryDirectory(dir=dist) as temp:
        work = Path(temp)
        args = [
            sys.executable,
            "-m",
            "PyInstaller",
            "--onefile",
            "--windowed",
            "--noupx",
            f"--name={target.stem}",
            f"--icon={ROOT / 'icon.ico'}",
            f"--distpath={work / 'out'}",
            f"--workpath={work / 'build'}",
            f"--specpath={temp}",
            # ImGui loads fonts and GLFW at runtime. Unit icons can be DDS images.
            f"--add-data={bundle / 'assets'}:imgui_bundle/assets",
            f"--add-binary={bundle / 'glfw3.dll'}:imgui_bundle",
            "--hidden-import=PIL.DdsImagePlugin",
            f"--add-data={ROOT.parent / 'LICENSE'}:licenses/BK2FSpy",
            f"--add-data={Path(sys.base_prefix) / 'LICENSE.txt'}:licenses/Python",
            "--copy-metadata=imgui-bundle",
            "--copy-metadata=numpy",
            "--copy-metadata=Pillow",
            "--exclude-module=tkinter",
            "--exclude-module=pytest",
            "--exclude-module=numpy.f2py",
            str(ROOT / "stats_compare.py"),
        ]
        env = dict(os.environ, PYINSTALLER_CONFIG_DIR=str(work / "cache"))
        subprocess.run(args, cwd=ROOT, env=env, check=True)
        try:
            (work / "out" / target.name).replace(target)
        except PermissionError:
            raise SystemExit(f"Cannot replace {target}. Close the running comparer and rebuild.") from None
    print(f"Built {target}")


if __name__ == "__main__":
    main()
