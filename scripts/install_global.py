"""Link this dev-flow checkout into the current user's Codex skills."""

import os
from pathlib import Path


def install(source: Path, codex_home: Path) -> Path:
    target = codex_home / "skills" / "dev-flow"
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        target.symlink_to(source.resolve(), target_is_directory=True)
    except FileExistsError:
        if not target.is_dir() or not target.samefile(source):
            raise FileExistsError(f"Existing skill left unchanged: {target}") from None
    return target


if __name__ == "__main__":
    source = Path(__file__).resolve().parents[1]
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()
    try:
        print(f"{install(source, home)} -> {source}")
    except OSError as error:
        raise SystemExit(str(error)) from None
