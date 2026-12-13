"""Command entry point with installation diagnostics before feature imports."""

import platform
import sys

_REQUIRED_IMPORTS = {
    "yaml": "PyYAML",
    "jsonschema": "jsonschema",
    "cedarpy": "cedarpy",
    "referencing": "referencing",
    "rpds": "rpds-py",
    "attrs": "attrs",
    "attr": "attrs",
    "jsonschema_specifications": "jsonschema-specifications",
}


def main() -> int:
    detailed = sys.argv[1:2] == ["plan"] and "--detailed-exitcode" in sys.argv
    if sys.version_info < (3, 11):  # noqa: UP036 - runs before importing supported-version code
        print(
            "kedgespec needs Python 3.11 or newer. Create a virtual environment with a supported interpreter.",
            file=sys.stderr,
        )
        return 1 if detailed else 2
    try:
        from .cli import main as run
    except ImportError as error:
        package = _REQUIRED_IMPORTS.get((error.name or "").split(".")[0])
        if package is None:
            raise
        print(
            f"kedgespec cannot load required dependency {package} on "
            f"{platform.system()} {platform.machine()} with Python {platform.python_version()}. "
            "Run 'python -m pip check' in this environment and reinstall KedgeSpec with dependencies. "
            "If the installer cannot find a native Cedar wheel, use a supported Python/platform combination.",
            file=sys.stderr,
        )
        return 1 if detailed else 2
    return run()


if __name__ == "__main__":
    raise SystemExit(main())
