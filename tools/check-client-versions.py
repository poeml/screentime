#!/usr/bin/env python3
"""Compare release and shared source versions without executing external code."""
import argparse
import ast
from pathlib import Path
import re
import tomllib

ROOT = Path(__file__).resolve().parents[1]
MODULES = "wire client client_runtime usage_journal mqtt".split()


def constant(path, name):
    for node in ast.parse(path.read_bytes()).body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name
                                                for t in node.targets):
            return ast.literal_eval(node.value)
    raise ValueError(f"{path}: {name} missing")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--windows", type=Path, default=ROOT,
                        help="Windows source root containing windows/build.py and src/")
    parser.add_argument("--release", help="Require a common upstream version, e.g. 0.8.0")
    args = parser.parse_args()
    core = ROOT / "src/screentime"
    deb = re.search(r"\(([^)]+)\)", (ROOT / "debian/changelog").read_text().splitlines()[0])[1]
    print("Debian package:", deb)
    versions = {
        "Linux": deb.rsplit("-", 1)[0],
        "Python package": tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"],
        "Python runtime": constant(core / "__init__.py", "__version__"),
        "macOS": constant(ROOT / "macos/client/screentime/mac.py", "VERSION"),
    }
    win = args.windows / "windows/build.py"
    if win.is_file():
        versions["Windows"] = constant(win, "VERSION")
    else:
        print("Windows source missing (use --windows)")
    for name, value in versions.items():
        print(f"{name}: {value}")
    print("MQTT protocol:", constant(core / "wire.py", "PROTOCOL_VERSION"))
    changed = []
    if win.is_file():
        for name in MODULES:
            other = args.windows / "src/screentime" / (name + ".py")
            if not other.is_file() or other.read_bytes() != (core / other.name).read_bytes():
                changed.append(name)
        print("Windows source differences before build:", ", ".join(changed) or "none")
    if args.release is not None and (not win.is_file() or changed or
                                     set(versions.values()) != {args.release}):
        raise SystemExit("Release blocked: versions or shared sources diverge")


if __name__ == "__main__":
    main()
