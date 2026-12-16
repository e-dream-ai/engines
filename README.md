# Engines

This directory contains Python-based engines and batch processing scripts for the E-Dream GPU system.

## Setup

1.  **Install Dependencies**:
    Ensure you have the required packages installed, including the infinidream Python API (`infinidream` package from [python-api](https://github.com/e-dream-ai/python-api)).

    ```bash
    cd engines
    pip install -r requirements.txt
    ```

2.  **Environment Variables**:
    Create a `.env` file in the `engines` directory (or use the one in the project root). `BACKEND_URL` and `API_KEY` are required. Deployment-specific UUIDs used as test inputs also live here; configs reference them with `${VAR}` (e.g. `"image_uuid": "${STILL_UUID}"`). You can copy `.env.example` and replace the API_KEY.
    ```
    BACKEND_URL=https://api-stage.infinidream.ai/api/v1   # stage
    # BACKEND_URL=https://api.infinidream.ai/api/v1       # alpha
    API_KEY=your_api_key_here                             # from the same environment as BACKEND_URL
    STILL_UUID=an-image-dream-uuid                        # source for i2i / i2v configs
    STILL_PLAYLIST_UUID=an-image-playlist-uuid            # source playlist for job.json (Wan i2v)
    DREAM_UUID=a-video-dream-uuid                         # source for video-input tests
    ```

    The UUIDs only exist in the environment they were created in, so stage and alpha need different values.

## Guidance / CFG

Each model family names this knob differently and accepts a different range:

| Model                       | Param       | Range | Low / Mid / High |
| --------------------------- | ----------- | ----- | ---------------- |
| `kling-i2v`, `kling-25-i2v` | `cfg_scale` | 0–1   | 0 / 0.5 / 1      |
| `ltx-i2v`                   | `guidance`  | 1–5   | 1 / 3 / 5        |
| `wan-i2v`                   | `guidance`  | 0–10  | 0 / 5 / 10       |

The scripts reject an out-of-range value rather than letting the worker clamp it,
and warn if the config uses the other model's param name. The configured value is
stamped into each dream's name (e.g. `[cfg_scale=0.5]`) so results from several
runs into one playlist stay identifiable, and it is part of the resume key so
re-running the same prompt at a different value is not skipped as already-done.

## Batch Processing Scripts

These scripts are located in `engines/scripts/` and use the `infinidream` package to interact with the API directly.

### 1. Wan Image-to-Video Batch (`run_wan_i2v_batch.py`)

Generates videos from image dreams using the Wan I2V algorithm with various prompt combinations. Source images come from an `image_playlist_uuid` (typically the output playlist of `run_qwen_image_batch.py` or `run_z_image_turbo_batch.py`), or from a single `image_uuid`.

**Configuration (`engines/configs/job.json`):**

```json
{
    "image_playlist_uuid": "${STILL_PLAYLIST_UUID}",
    "prompt": "A cinematic shot of...",
    "combos": ["in a cyberpunk city", "underwater"],
    "playlist_uuid": "optional-existing-playlist-uuid",
    "playlist": {
        "name": "My Batch Videos",
        "description": "Generated from batch script",
        "nsfw": false
    },
    "size": "1280x720",
    "duration": 5,
    "num_inference_steps": 30,
    "guidance": 5
}
```

Guidance is `guidance`, range **0–10** (default 5).

**Usage:**

```bash
python3 scripts/run_wan_i2v_batch.py
```

### 2. Uprez Batch — removed

`run_uprez_batch.py` has been removed. It predated the backend's native
`enhance_playlist` algorithm (then called `uprez_playlist`) and hand-built the derived dreams, which produced a
playlist that could not be re-run, could not requeue failed dreams, could not be
cancelled as a unit, and had no keyframes. It also appended a tracking marker to
each _source_ dream's description, corrupting descriptions that carry real
metadata.

Use `python-api/scripts/enhance_playlist.py` instead. It creates a derived playlist
whose own prompt names the source, and lets the backend materialize and link the
dreams:

```bash
python scripts/enhance_playlist.py <source_playlist_uuid> \
    --upscale-factor 2 --interpolation-factor 2
```

### 3. Qwen Image Batch (`run_qwen_image_batch.py`)

Generates multiple images from a prompt and downloads them locally.

**Configuration (`engines/configs/qwen-image-config.json`):**

```json
{
    "prompt": "A futuristic cityscape...",
    "num_generations": 5,
    "output_folder": "generated_images",
    "size": "1024x1024",
    "seed": -1
}
```

Example (use an existing playlist):

```json
{
    "prompt": "A futuristic cityscape...",
    "num_generations": 5,
    "output_folder": "generated_images",
    "size": "1024x1024",
    "seed": -1,
    "playlist_uuid": "existing-playlist-uuid"
}
```

Example (create a new playlist):

```json
{
    "prompt": "A futuristic cityscape...",
    "num_generations": 5,
    "output_folder": "generated_images",
    "size": "1024x1024",
    "seed": -1,
    "playlist": {
        "name": "Qwen Image Batch",
        "description": "Generated from qwen image batch script",
        "nsfw": false
    }
}
```

**Usage:**

```bash
python3 scripts/run_qwen_image_batch.py
```

### 4. LTX Image-to-Video Batch (`run_ltx_i2v_batch.py`)

Generates videos from a playlist of image dreams using LTX 2.3.

**Configuration (`engines/configs/ltx-i2v-config.json`):**

Single image:

```json
{
    "image_uuid": "${STILL_UUID}",
    "prompt": "A cinematic shot of...",
    "duration": 5,
    "guidance": 1,
    "seed": -1,
    "playlist": { "name": "LTX I2V Output", "nsfw": false }
}
```

Batch from playlist:

```json
{
    "image_playlist_uuid": "source-image-playlist-uuid",
    "prompt": "A cinematic shot of...",
    "combos": ["in a cyberpunk city", "underwater"],
    "playlist_uuid": "optional-existing-playlist-uuid",
    "playlist": { "name": "LTX I2V Batch Output", "nsfw": false },
    "duration": 5,
    "seed": -1,
    "lora": "ltx-2-19b-lora-camera-control-static.safetensors",
    "lora_strength": 0.4
}
```

Guidance is `guidance`, range **1–5** (default 1). LTX uses a distilled few-step
sampler tuned near 1.0, so higher values change the image far less than on Wan.

**Usage:**

```bash
python3 scripts/run_ltx_i2v_batch.py
```

### 5. Disco Diffusion Batch (`run_disco_batch.py`)

Generates images or animations using Disco Diffusion v5.2 (CLIP-guided diffusion with optional optical-flow warp).

**Configuration (`engines/configs/disco-config.json`):**

Single image:

```json
{
    "batch_name": "DiscoTest",
    "animation_mode": "None",
    "width": 512,
    "height": 512,
    "steps": 50,
    "skip_steps": 10,
    "clip_guidance_scale": 5000,
    "cutn_batches": 1,
    "clip_vit_b32": true,
    "seed": 1337,
    "text_prompts": {
        "0": ["A beautiful painting of a cosmic nebula, trending on artstation"]
    },
    "playlist": { "name": "Disco Output", "nsfw": false }
}
```

2D animation (dream zoom):

```json
{
    "batch_name": "DreamZoom",
    "animation_mode": "2D",
    "max_frames": 24,
    "fps": 6,
    "zoom": "0:(1.02)",
    "angle": "0:(0)",
    "frames_skip_steps": "70%",
    "steps": 50,
    "clip_guidance_scale": 3000,
    "cutn_batches": 1,
    "clip_vit_b32": true,
    "seed": 42,
    "text_prompts": {
        "0": ["A cosmic nebula, trending on artstation, by Greg Rutkowski"]
    },
    "playlist": { "name": "Disco Output", "nsfw": false }
}
```

Video Input (optical-flow stylization of a source video):

```json
{
    "batch_name": "VideoWarp",
    "animation_mode": "Video Input",
    "flow_warp": true,
    "flow_blend": 0.5,
    "check_consistency": true,
    "source_dream_uuid": "your-source-video-dream-uuid",
    "steps": 50,
    "clip_guidance_scale": 3000,
    "cutn_batches": 1,
    "clip_vit_b32": true,
    "text_prompts": {
        "0": ["A painting in the style of Van Gogh, trending on artstation"]
    },
    "playlist": { "name": "Disco Output", "nsfw": false }
}
```

**Animation modes:** `None` (single image), `2D` (zoom/rotate/translate), `3D` (depth-warped), `Video Input` (optical-flow warp)

**Usage:**

```bash
python3 scripts/run_disco_batch.py
```

---

### 6. Nvidia VSR Batch — removed

`run_nvidia_vsr_batch.py` has been removed for the same reason as
`run_uprez_batch.py` above: it hand-built the derived dreams, so the playlists
it produced had no `source_dream_uuid` linking them to their sources and could
not be re-run, requeued, cancelled as a unit, or played continuously.

Use `python-api/scripts/enhance_playlist.py` with the VSR algorithm. RTX VSR is
resolution-only, so it takes no interpolation factor and its quality is the
NVIDIA enum (LOW/MEDIUM/HIGH/ULTRA), not the x264 preset:

```bash
python scripts/enhance_playlist.py <source_playlist_uuid> \
    --dream-algorithm nvidia-uprez --upscale-factor 2 --quality ULTRA
```

### 6. Z-Image Turbo Batch (`run_z_image_turbo_batch.py`)

Generates images using the Z-Image Turbo model. Supports text-to-image and image-to-image generation.

**Configuration (`engines/configs/z-image-turbo-config.json`):**

```json
{
    "prompt": "a beautiful landscape with mountains and a lake",
    "num_generations": 2,
    "output_folder": "generated-images",
    "output_filename": "z-image-turbo",
    "size": "1024*1024",
    "seed": -1,
    "output_format": "png",
    "enable_safety_checker": true,
    "playlist": {
        "name": "Z-Image Turbo Batch",
        "description": "Generated from z-image-turbo batch script",
        "nsfw": false
    }
}
```

For image-to-image, add `image` (URL) and optionally `strength` (0.0–1.0):

```json
{
    "prompt": "a futuristic version of this scene",
    "image": "https://example.com/input.jpg",
    "strength": 0.8,
    "output_format": "jpeg"
}
```

Valid `size` options: `512*512`, `768*768`, `1024*1024`, `1280*1280`, `1024*768`, `768*1024`, `1280*720`, `720*1280`

Valid `output_format` options: `png`, `jpeg`, `webp`

**Usage:**

```bash
python3 scripts/run_z_image_turbo_batch.py
```

---

### 7. FLUX Schnell Batch (`run_flux_schnell_batch.py`)

Text-to-image generation with FLUX.1 [schnell] (fal). Downloads results locally.

**Configuration (`engines/configs/flux-schnell-config.json`):**

```json
{
    "prompt": "A vibrant sunset over ocean waves, photorealistic.",
    "num_generations": 2,
    "output_folder": "generated-images",
    "output_filename": "flux-schnell",
    "size": "1280*720",
    "num_inference_steps": 4,
    "seed": -1,
    "playlist": { "name": "FLUX Schnell Batch", "nsfw": false }
}
```

Valid `size` options: `1024*768`, `1024*1024`, `768*1024`, `1280*720`, `720*1280`

**Usage:**

```bash
python3 scripts/run_flux_schnell_batch.py
```

### 8. FLUX Kontext Image-to-Image Batch (`run_flux_kontext_i2i_batch.py`)

Re-imagines source images with an edit prompt using FLUX.1 Kontext (fal). Output
follows the source size, so there is no `size` parameter. Sources come from a
single `image_uuid` or an `image_playlist_uuid`.

**Configuration (`engines/configs/flux-kontext-i2i-config.json`):**

```json
{
    "image_uuid": "${STILL_UUID}",
    "prompt": "Turn it into a watercolor painting with soft pastel colors.",
    "seed": -1,
    "output_folder": "generated-images",
    "output_filename": "flux-kontext",
    "playlist": { "name": "FLUX Kontext I2I Batch", "nsfw": false }
}
```

**Usage:**

```bash
python3 scripts/run_flux_kontext_i2i_batch.py
```

### 9. Kling Image-to-Video Batch (`run_kling_i2v_batch.py`)

Animates source images with a prompt using Kling (fal). Set `model` to
`kling-i2v` (Kling 3.0 Pro) or `kling-25-i2v` (Kling 2.5 Turbo Pro). Video results
are auto-uploaded to their dream, so nothing is downloaded locally.

**Configuration (`engines/configs/kling-i2v-config.json`):**

```json
{
    "model": "kling-i2v",
    "image_uuid": "${STILL_UUID}",
    "prompt": "The scene comes alive with gentle, cinematic motion.",
    "duration": 5,
    "negative_prompt": "",
    "cfg_scale": 0.5,
    "playlist": { "name": "Kling I2V Batch", "nsfw": false }
}
```

Durations: `kling-i2v` allows 3–15s; `kling-25-i2v` allows 5s or 10s. Optionally
set `end_source_uuid` for an end frame.

Guidance is `cfg_scale`, range **0–1** (default 0.5). Kling does not accept a
`guidance` key — setting one is ignored, and the scripts warn when they see it.

**Usage:**

```bash
python3 scripts/run_kling_i2v_batch.py
```

### 10. Krea 2 Turbo Batch (`run_krea_2_turbo_batch.py`)

Text-to-image generation. Edit `configs/krea-2-turbo-config.json`,
then run from the `engines/` directory:

```bash
python3 scripts/run_krea_2_turbo_batch.py
```

Set `prompt`, `num_generations`, `size`, and optionally `seed`. The configured
seed is used for the first generation; subsequent generations use random seeds,
matching the FLUX Schnell batch workflow. Omit `seed` or set it to `-1` for random
generation. Results are added to the configured playlist and downloaded locally.

### 11. Krea 2 Turbo Style Batch (`run_krea_2_turbo_style_batch.py`)

Generates new images guided by a prompt and a style reference. Edit
`configs/krea-2-turbo-style-config.json`, then run:

```bash
python3 scripts/run_krea_2_turbo_style_batch.py
```

Set `image_uuid` to a source dream, or replace it with `image_playlist_uuid` to
generate one image per reference in that playlist. The sample config uses
`${STILL_UUID}` from your environment. Each job sends one reference as
`source_dream_uuid`; the worker resolves it for fal. A configured seed is reused
for each reference. Results are added to the output playlist and downloaded.

Both Krea models support `size`: `1024*768`, `1024*1024`, `768*1024`, `1280*720`,
or `720*1280`.

### 12. Deforum Batch (`run_deforum_batch.py`)

Renders the same Deforum dream several times, each with a few settings
changed, into one playlist so the results can be compared side by side. Edit
`configs/deforum-config.json`, then run:

```bash
python3 scripts/run_deforum_batch.py
```

`settings` holds the Deforum settings every dream shares and must include
`prompts`. Each entry in `variants` has a `name`, which becomes the dream's
name, and its own `settings`, which are laid over the shared ones. The changed
settings are written to the dream's description. Keep `seed` fixed so the
variants differ only in what you changed.

```json
{
    "settings": {
        "prompts": { "0": "a fish on a bicycle, highly detailed" },
        "seed": 4242,
        "max_frames": 60,
        "fps": 16
    },
    "variants": [
        { "name": "baseline", "settings": {} },
        {
            "name": "RIFE x2",
            "settings": {
                "frame_interpolation_engine": "RIFE v4.6",
                "frame_interpolation_x_amount": 2
            }
        }
    ],
    "max_wait_seconds": 14400,
    "playlist": { "name": "Deforum interpolation and optical flow", "nsfw": false }
}
```

The sample config compares frame interpolation and optical flow:

| Setting | Values | Effect |
| ------- | ------ | ------ |
| `frame_interpolation_engine` | `None`, `FILM`, `RIFE v4.6` | After the render, add in-between frames with this model |
| `frame_interpolation_x_amount` | 2–10 | Multiplies the frame count and the fps: same length, smoother |
| `frame_interpolation_slow_mo_enabled` | `true`, `false` | Divide the fps by the amount below: slower and longer |
| `frame_interpolation_slow_mo_amount` | 2–10 | The slow-motion divisor |
| `diffusion_cadence` | 1–50 | Diffuse only every Nth frame; the frames between are warped and blended |
| `optical_flow_cadence` | `None`, `RAFT`, `DIS Medium`, `DIS Fine`, `Farneback` | With a cadence of 2 or more, warp the frames between along the measured motion |
| `cadence_flow_factor_schedule` | schedule, default `0: (1)` | How strongly that motion is applied |
| `optical_flow_redo_generation` | same methods | Generate each frame twice, the second time warped along the motion from the previous frame |
| `redo_flow_factor_schedule` | schedule, default `0: (1)` | How strongly that motion is applied |

The worker checks every setting: a value out of range fails the dream, and a
setting it doesn't know is ignored.

### 13. MiniMax H3 Batch (`run_minimax_h3_batch.py`)

Morphs 2 to 8 keyframe images into one video with audio, using MiniMax H3 and
the AnimateDiff V2 LoRA. It submits one dream and waits for it. Edit
`configs/minimax-h3-config.json`, then run:

```bash
python3 scripts/run_minimax_h3_batch.py
```

The keyframes come from one of two places:

- `images`: a list of image dream UUIDs (or https URLs on a host the worker
  allows), used in that order.
- `image_playlist_uuid` with `keyframes`: the first `keyframes` images of that
  playlist. Used when `images` is not set.

```json
{
    "image_playlist_uuid": "${STILL_PLAYLIST_UUID}",
    "keyframes": 3,
    "name": "MiniMax H3 morph",
    "settings": {
        "prompt": "smooth organic morph, flowing liquid colors, dreamlike motion",
        "audio_prompt": "ambient electronic music",
        "width": 576,
        "height": 768,
        "length": 56,
        "loop": true,
        "seed": 42
    },
    "playlist": { "name": "MiniMax H3 Output", "nsfw": false }
}
```

| Setting | Values | Effect |
| ------- | ------ | ------ |
| `prompt` | text | One motion prompt for every transition |
| `prompts` | list of text | One prompt per transition, instead of `prompt`. A loop has as many transitions as images, otherwise one fewer |
| `audio_prompt` | text | Describes the music or sound |
| `width`, `height` | 256–1344 in steps of 32, at most 1344x768 pixels in total | Render size; every keyframe is cropped to it |
| `length` | 56, 73, 90, 107, 124 | Frames per transition, at 24 fps |
| `loop` | `true`, `false` | Add a transition from the last image back to the first |
| `seed` | integer, `-1` for random | Keep it fixed to compare runs |
| `turbo` | `true`, `false` | 8 steps with the turbo LoRA, or 20 without |
| `realism` | `true`, `false` | Apply the realism refiner LoRA |
| `motion_strength` | 0–2, default 0.78 | Strength of the AnimateDiff V2 LoRA |

The worker checks every setting: a value out of range fails the dream.

