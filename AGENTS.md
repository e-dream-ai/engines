# AGENTS.md — engines

## Overview

Python batch processing scripts for AI generative models. Orchestrates GPU workloads for image-to-video, upscaling, and image generation via the backend API.

## Stack

- **Language:** Python 3
- **Dependencies:** infinidream (python-api), requests, python-dotenv
- **Configuration:** JSON files

## Project Structure

```
utils/
  edream_batch.py              # Shared batch plumbing (auth, config, polling, download)
scripts/
  run_wan_i2v_batch.py         # Image-to-video batch (Wan algorithm)
  run_qwen_image_batch.py      # Image generation batch (Qwen)
  run_z_image_turbo_batch.py   # Fast image generation (Z-Image Turbo)
  run_flux_schnell_batch.py    # Text-to-image (FLUX.1 [schnell], fal)
  run_flux_kontext_i2i_batch.py # Image-to-image (FLUX.1 Kontext, fal)
  run_krea_2_turbo_batch.py     # Text-to-image (Krea 2 Turbo, fal)
  run_krea_2_turbo_style_batch.py # Style-guided image generation (Krea 2 Turbo, fal)
  run_kling_i2v_batch.py       # Image-to-video (Kling 3.0 / 2.5 Turbo, fal)
  run_deforum_batch.py         # One Deforum dream per settings variant -> comparison playlist
  run_minimax_h3_batch.py      # 2-8 keyframe images -> one looping morph video (MiniMax H3)
  run_style_preset_playlist.py # One dream per style from a styles file -> preset playlist
  split_playlist.py            # Cut a playlist's videos into short pieces joined by keyframes (needs ffmpeg)
  images/                      # Sample image assets
configs/
  job.json                     # Wan I2V config template
  qwen-image-config.json       # Qwen config
  z-image-turbo-config.json    # Z-Image Turbo config
  flux-schnell-config.json     # FLUX schnell config
  flux-kontext-i2i-config.json # FLUX Kontext i2i config
  krea-2-turbo-config.json     # Krea 2 Turbo config
  krea-2-turbo-style-config.json # Krea 2 Turbo style reference config
  style-preset-playlist-config.json # Style presets: subject, seed, styles source
  kling-i2v-config.json        # Kling i2v config
  ltx-i2v-config.json          # LTX i2v config
  deforum-config.json          # Deforum shared settings and variants
  minimax-h3-config.json       # MiniMax H3 keyframes and settings
src/infinidream/               # pip's editable clone of python-api (gitignored)
```

## Commands

```bash
pip install -r requirements.txt
python3 scripts/run_wan_i2v_batch.py         # Image-to-video batch
python3 scripts/run_qwen_image_batch.py      # Qwen image batch
python3 scripts/run_z_image_turbo_batch.py   # Z-Image Turbo batch
python3 scripts/run_flux_schnell_batch.py    # FLUX schnell text-to-image (fal)
python3 scripts/run_flux_kontext_i2i_batch.py # FLUX Kontext image-to-image (fal)
python3 scripts/run_krea_2_turbo_batch.py     # Krea 2 Turbo text-to-image (fal)
python3 scripts/run_krea_2_turbo_style_batch.py # Krea 2 Turbo style-guided images (fal)
python3 scripts/run_kling_i2v_batch.py       # Kling image-to-video (fal)
python3 scripts/run_deforum_batch.py         # Deforum settings variants into one playlist
python3 scripts/run_minimax_h3_batch.py      # MiniMax H3 keyframe morph video
python3 scripts/run_style_preset_playlist.py --env stage --dry-run  # Style preset playlist (see docstring)
python3 scripts/split_playlist.py --env alpha --source UUID --dry-run  # Split into keyframe-linked pieces (see docstring)
```

## Key Patterns

- JSON-driven configuration in `configs/`
- Supports playlist creation and management
- Tracking/deduplication using markers (e.g., "uprez" marker for processed videos)
- Uses the infinidream package (`from infinidream.client import create_client`) for backend API interactions
- Environment variables for API credentials
- Guidance/CFG is per-model: `cfg_scale` 0-1 for kling, `guidance` 1-5 for ltx. Wan has
  no guidance param — its API silently ignores it (verified byte-identical output
  across the full range), so it's absent from `GUIDANCE_RANGES` and never sent.
  Kling also has no `seed` param, so batch scripts don't pass it through for kling.
  `GUIDANCE_RANGES` in `utils/edream_batch.py` is the single source of truth and
  mirrors `backend/src/constants/models.constants.ts`; scripts call `check_guidance()`
  to reject out-of-range values and `guidance_tag()` to stamp the value into dream
  names and resume keys.
