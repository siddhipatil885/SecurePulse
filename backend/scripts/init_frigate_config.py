"""Seed the writable Frigate configuration once, preserving existing installations."""
import os
from pathlib import Path
import tempfile


def seed_config(directory: Path, template: Path) -> None:
    target = directory / "config.yaml"
    if target.is_file():
        target.chmod(0o600)
        return

    # The old Compose file bind-mounted the host seed over /config/config.yml.
    # A config.yml underneath that bind mount was not the active config.
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(template.read_bytes())
            handle.close()
            # Publish a complete file without overwriting a concurrent seed.
            try:
                os.link(temporary, target)
            except FileExistsError:
                pass
        finally:
            temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    seed_config(Path("/config"), Path("/seed/frigate.yml"))
