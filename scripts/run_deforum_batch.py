from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1] / "utils"))

from edream_batch import bootstrap, get_or_create_playlist, poll_until_complete, submit_dream

ALGORITHM = "deforum"
CONFIG_FILE = "deforum-config.json"
DEFAULT_PLAYLIST_NAME = "Deforum Batch"
DEFAULT_MAX_WAIT_SECONDS = 4 * 3600

Settings = dict[str, Any]


@dataclass(frozen=True)
class Variant:
    name: str
    settings: Settings

    @property
    def description(self) -> str:
        if not self.settings:
            return "base settings"
        return ", ".join(f"{key}={value}" for key, value in self.settings.items())

    def prompt(self, base: Settings) -> Settings:
        return {**base, **self.settings, "infinidream_algorithm": ALGORITHM}


def parse_settings(value: object, where: str) -> Settings:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise ValueError(f"{where} must be an object of deforum settings")
    return dict(value)


def parse_variants(value: object) -> list[Variant]:
    if not isinstance(value, list) or not value:
        raise ValueError("'variants' must be a non-empty list")

    variants: list[Variant] = []
    for index, entry in enumerate(value, 1):
        where = f"variants[{index}]"
        if not isinstance(entry, dict):
            raise ValueError(f"{where} must be an object with 'name' and 'settings'")
        name = entry.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"{where} needs a 'name'")
        variants.append(Variant(name.strip(), parse_settings(entry.get("settings", {}), f"{where} 'settings'")))

    names = [variant.name for variant in variants]
    repeated = sorted({name for name in names if names.count(name) > 1})
    if repeated:
        raise ValueError(f"variant names must be unique, repeated: {', '.join(repeated)}")
    return variants


def parse_config(config: dict[str, Any]) -> tuple[Settings, list[Variant]]:
    base = parse_settings(config.get("settings"), "'settings'")
    if not base.get("prompts"):
        raise ValueError("'settings' needs 'prompts'")
    return base, parse_variants(config.get("variants"))


def main() -> None:
    client, config = bootstrap(CONFIG_FILE)

    try:
        base, variants = parse_config(config)
    except ValueError as error:
        print(f"Error in {CONFIG_FILE}: {error}", file=sys.stderr)
        sys.exit(1)

    playlist_uuid = get_or_create_playlist(client, config, DEFAULT_PLAYLIST_NAME)

    names: dict[str, str] = {}
    for index, variant in enumerate(variants, 1):
        uuid = submit_dream(
            client,
            name=variant.name,
            description=variant.description,
            prompt=variant.prompt(base),
            playlist_uuid=playlist_uuid,
            ccby_license=config.get("ccbyLicense", True),
        )
        if uuid:
            print(f"[{index}/{len(variants)}] Submitted {variant.name}: {uuid} ({variant.description})")
            names[uuid] = variant.name

    if not names:
        print("No jobs submitted.", file=sys.stderr)
        sys.exit(1)

    max_wait = int(config.get("max_wait_seconds", DEFAULT_MAX_WAIT_SECONDS))
    result = poll_until_complete(client, list(names), max_wait=max_wait)

    print(f"Done. processed={len(result.processed)} failed={len(result.failed)} timed_out={len(result.timed_out)}")
    for label, uuids in (("failed", result.failed), ("timed out", result.timed_out)):
        for uuid in uuids:
            print(f"  {label}: {names[uuid]} ({uuid})", file=sys.stderr)
    print(f"Playlist: {playlist_uuid}")


if __name__ == "__main__":
    main()
