from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1] / "utils"))

from edream_batch import (
    EdreamClient,
    bootstrap,
    get_or_create_playlist,
    poll_until_complete,
    resolve_source_images,
    submit_dream,
)

ALGORITHM = "minimax-h3-animatediff-lora"
CONFIG_FILE = "minimax-h3-config.json"
DEFAULT_PLAYLIST_NAME = "MiniMax H3 Output"
DEFAULT_DREAM_NAME = "MiniMax H3 morph"
DEFAULT_MAX_WAIT_SECONDS = 2 * 3600
MIN_KEYFRAMES = 2
MAX_KEYFRAMES = 8

Settings = dict[str, Any]


def resolve_keyframes(client: EdreamClient, config: dict[str, Any]) -> list[str]:
    images = config.get("images")
    if images is None:
        count = int(config.get("keyframes", MAX_KEYFRAMES))
        images = [image.ref for image in resolve_source_images(client, config)[:count]]

    if not isinstance(images, list) or not all(isinstance(image, str) and image for image in images):
        raise ValueError("'images' must be a list of dream UUIDs or https URLs")
    if not MIN_KEYFRAMES <= len(images) <= MAX_KEYFRAMES:
        raise ValueError(f"needs {MIN_KEYFRAMES}-{MAX_KEYFRAMES} keyframes, got {len(images)}")
    return images


def parse_settings(value: object) -> Settings:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise ValueError("'settings' must be an object of minimax-h3-animatediff-lora settings")
    return dict(value)


def main() -> None:
    client, config = bootstrap(CONFIG_FILE)

    try:
        settings = parse_settings(config.get("settings", {}))
        images = resolve_keyframes(client, config)
    except ValueError as error:
        print(f"Error in {CONFIG_FILE}: {error}", file=sys.stderr)
        sys.exit(1)

    playlist_uuid = get_or_create_playlist(client, config, DEFAULT_PLAYLIST_NAME)

    uuid = submit_dream(
        client,
        name=config.get("name", DEFAULT_DREAM_NAME),
        description=f"{len(images)} keyframes: {', '.join(images)}",
        prompt={**settings, "images": images, "infinidream_algorithm": ALGORITHM},
        playlist_uuid=playlist_uuid,
        ccby_license=config.get("ccbyLicense", True),
    )
    if not uuid:
        sys.exit(1)
    print(f"Submitted {uuid} with {len(images)} keyframes")

    max_wait = int(config.get("max_wait_seconds", DEFAULT_MAX_WAIT_SECONDS))
    result = poll_until_complete(client, [uuid], max_wait=max_wait)

    print(f"Done. processed={len(result.processed)} failed={len(result.failed)} timed_out={len(result.timed_out)}")
    print(f"Playlist: {playlist_uuid}")
    if not result.processed:
        sys.exit(1)


if __name__ == "__main__":
    main()
