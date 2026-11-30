"""Split each long dream of a playlist into short pieces that play back seamlessly.

Each source dream's original video is downloaded, cut into pieces of about
``--piece-minutes`` and uploaded as new dreams on a target playlist. The cut
between piece i and piece i+1 gets a keyframe (an image of the first frame of
piece i+1) that is set as the end keyframe of piece i and the start keyframe of
piece i+1, so the client joins them with a seamless (no fade) transition.

Cuts are stream copies taken on the source's keyframes (I-frames), so nothing
is re-encoded here and the pieces laid end to end are bit-identical to the
source. Each cut lands on the source keyframe nearest its ideal position, so
pieces differ in length by at most one GOP. Audio and data tracks are dropped.
The video service still re-encodes each uploaded piece for playback, keeping
the frame count.

With ``--inverse-pulldown``, a source that holds each picture for a repeating
number of frames (e.g. 12 fps content held 2,3,2,3 frames in a 30 fps file, as
DaVinci Resolve's "Nearest" retime makes) is first restored: the hold pattern is
detected from frame differences, the first frame of each hold is kept, and the
result is re-encoded at the true rate (12 fps) with a keyframe every second.
The client plays it at that rate (the video service sets activityLevel =
30/fps). The re-encode is checked against the kept source frames by PSNR.

Every cut is verified before anything is uploaded: piece frame counts must sum
to the source's, and the decoded frames on either side of each cut must hash
the same as the source's frames there (``--verify full`` hashes every frame).

Rerunnable: progress is recorded in ``<workdir>/<source dream>/manifest.json``
and ``<workdir>/<source playlist>.json`` (the target playlist), so an
interrupted run picks up where it stopped. Nothing on the source is written.

Usage:
    python3 scripts/split_playlist.py --env alpha --source UUID --dream UUID --dry-run
    python3 scripts/split_playlist.py --env alpha --source UUID --dream UUID
    python3 scripts/split_playlist.py --env alpha --source UUID --target UUID
    python3 scripts/split_playlist.py --env alpha --source UUID --dream UUID --piece-minutes 1 \\
        --inverse-pulldown --workdir work/split_playlist_ivtc
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
import sys
import time
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1] / "utils"))
sys.path.append(str(Path(__file__).resolve().parent))

from dotenv import dotenv_values

from edream_batch import ENGINES_DIR
from edream_sdk.client import create_edream_client
from edream_sdk.types.playlist_types import PlaylistItemType

from run_style_preset_playlist import fetch_items

BOUNDARY_FRAMES = 4  # frames hashed on each side of a cut in boundary verification


def connect(env: str) -> Any:
    env_file = ENGINES_DIR / f".env.{env}"
    if not env_file.exists():
        sys.exit(f"Error: {env_file} not found")
    values = dotenv_values(env_file)
    return create_edream_client(backend_url=values["BACKEND_URL"], api_key=values["API_KEY"])


def run(cmd: list[str], **kwargs: Any) -> str:
    result = subprocess.run(cmd, check=True, capture_output=True, text=True, **kwargs)
    return result.stdout


# ---------------------------------------------------------------- video


@dataclass
class VideoInfo:
    fps: Fraction
    frames: int
    keyframes: list[int]  # display-order frame indexes of I-frames


def probe(path: Path) -> VideoInfo:
    rate = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                "stream=avg_frame_rate", "-of", "csv=p=0", str(path)]).strip()
    packets = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                   "packet=pts,flags", "-of", "csv=p=0", str(path)])
    rows = [line.split(",") for line in packets.splitlines() if line.strip()]
    pts = sorted(int(r[0]) for r in rows)
    index = {p: i for i, p in enumerate(pts)}
    keyframes = sorted(index[int(r[0])] for r in rows if "K" in r[1])
    return VideoInfo(fps=Fraction(rate), frames=len(pts), keyframes=keyframes)


def choose_cuts(info: VideoInfo, piece_seconds: float) -> list[int]:
    """Frame indexes where pieces 2..n start: source keyframes nearest equal splits."""
    piece_frames = piece_seconds * float(info.fps)
    n = max(1, round(info.frames / piece_frames))
    cuts: list[int] = []
    for i in range(1, n):
        ideal = i * info.frames / n
        nearest = min(info.keyframes, key=lambda k: abs(k - ideal))
        if 0 < nearest < info.frames and (not cuts or nearest > cuts[-1]):
            cuts.append(nearest)
    return cuts


def split(source: Path, cuts: list[int], out_dir: Path) -> list[Path]:
    """Stream-copy the video track into pieces starting at the given keyframes."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("piece_*.mp4"):
        old.unlink()
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(source), "-map", "0:v:0", "-c", "copy",
           "-an", "-dn", "-sn", "-f", "segment", "-reset_timestamps", "1",
           "-segment_format_options", "movflags=+faststart",
           "-segment_frames", ",".join(str(c) for c in cuts) if cuts else "999999999",
           str(out_dir / "piece_%03d.mp4")]
    run(cmd)
    return sorted(out_dir.glob("piece_*.mp4"))


def frame_hashes(path: Path, start: int, count: int, fps: Fraction) -> list[str]:
    """MD5 of decoded frames [start, start+count) in display order."""
    cmd = ["ffmpeg", "-v", "error"]
    if start > 0:
        # Accurate seek: keeps frames whose time is >= this, i.e. from `start` on.
        # Offset by the stream's start time, which B-frame delay can make nonzero.
        origin = float(run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=start_time", "-of", "csv=p=0", str(path)]).strip() or 0)
        cmd += ["-ss", f"{origin + (start - 0.5) / float(fps):.6f}"]
    cmd += ["-i", str(path), "-map", "0:v:0"]
    if count >= 0:
        cmd += ["-frames:v", str(count)]
    cmd += ["-f", "framemd5", "-"]
    lines = run(cmd).splitlines()
    return [line.rsplit(",", 1)[1].strip() for line in lines if line and not line.startswith("#")]


def verify(source: Path, info: VideoInfo, cuts: list[int], pieces: list[Path], full: bool) -> list[int]:
    """Check pieces reproduce the source exactly; return each piece's frame count."""
    if len(pieces) != len(cuts) + 1:
        raise RuntimeError(f"expected {len(cuts) + 1} pieces, ffmpeg wrote {len(pieces)}")
    starts = [0] + cuts
    ends = cuts + [info.frames]
    counts: list[int] = []
    for piece, a, b in zip(pieces, starts, ends):
        piece_info = probe(piece)
        if piece_info.frames != b - a:
            raise RuntimeError(f"{piece.name}: {piece_info.frames} frames, expected {b - a} ({a}..{b})")
        if piece_info.fps != info.fps:
            raise RuntimeError(f"{piece.name}: fps {piece_info.fps}, expected {info.fps}")
        counts.append(piece_info.frames)

    if full:
        whole = frame_hashes(source, 0, -1, info.fps)
        joined: list[str] = []
        for piece in pieces:
            joined += frame_hashes(piece, 0, -1, info.fps)
        if whole != joined:
            raise RuntimeError("decoded frames of the pieces differ from the source")
        print(f"    verified all {len(whole)} frames")
        return counts

    k = BOUNDARY_FRAMES
    for i, cut in enumerate(cuts):
        expect = frame_hashes(source, cut - k, 2 * k, info.fps)
        tail = frame_hashes(pieces[i], counts[i] - k, k, info.fps)
        head = frame_hashes(pieces[i + 1], 0, k, info.fps)
        if tail + head != expect:
            raise RuntimeError(f"frames around cut at {cut} differ from the source")
    print(f"    verified {len(cuts)} cut(s), {k} frames each side")
    return counts


def frame_diffs(path: Path) -> list[float]:
    """Mean absolute luma difference of each frame from the one before (small greyscale copy)."""
    import numpy as np

    w, h = 480, 270
    proc = subprocess.Popen(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:v:0",
                             "-vf", f"scale={w}:{h},format=gray", "-f", "rawvideo", "-"],
                            stdout=subprocess.PIPE)
    diffs: list[float] = []
    prev = None
    while True:
        buf = proc.stdout.read(w * h)
        if len(buf) < w * h:
            break
        frame = np.frombuffer(buf, np.uint8).astype(np.int16)
        diffs.append(float("inf") if prev is None else float(np.abs(frame - prev).mean()))
        prev = frame
    if proc.wait() != 0:
        raise RuntimeError(f"ffmpeg failed decoding {path}")
    return diffs


@dataclass
class Cadence:
    period: int
    keep: list[int]  # residues mod period that start a new picture
    agreement: float  # share of clear-cut frames the pattern explains


def detect_cadence(diffs: list[float], change: float = 2.0, hold: float = 0.5) -> Cadence | None:
    """Find a repeating hold pattern, e.g. period 5 keeping residues {0, 3} for 12 fps in 30.

    Only frames that clearly change (diff > change) or clearly repeat (diff < hold)
    vote; fades and slow passages in between are decided by the pattern.
    """
    votes = [(i, d > change) for i, d in enumerate(diffs[1:], 1) if d > change or d < hold]
    if not any(not moved for _, moved in votes):
        return None  # no repeated frames at all
    for period in range(2, 13):
        tally = [[0, 0] for _ in range(period)]  # [changes, holds] per residue
        for i, moved in votes:
            tally[i % period][0 if moved else 1] += 1
        keep = [r for r in range(period) if tally[r][0] > tally[r][1]]
        if not keep or len(keep) == period:
            continue
        agree = sum(max(c, h) for c, h in tally) / len(votes)
        if agree >= 0.995:
            return Cadence(period, keep, agree)
    return None


def inverse_pulldown(source: Path, info: VideoInfo, out: Path, crf: int) -> tuple[Path, int]:
    """Drop the repeated frames of a pulled-down video and re-encode at the true frame rate."""
    diffs = frame_diffs(source)
    cadence = detect_cadence(diffs)
    if cadence is None:
        raise RuntimeError("no regular pattern of repeated frames found; not a pulldown")
    keep_frames = [n for n in range(info.frames) if n % cadence.period in cadence.keep]
    fps = info.fps * len(cadence.keep) / cadence.period
    gop = max(1, round(fps))  # a keyframe every second, so pieces can be cut by stream copy
    print(f"    cadence: keep frames n % {cadence.period} in {cadence.keep} "
          f"({cadence.agreement:.2%} of clear frames agree) -> {len(keep_frames)} frames at {fps} fps")

    select = "+".join(f"eq(mod(n\\,{cadence.period})\\,{r})" for r in cadence.keep)
    vf = f"select='{select}',setpts=N/({fps.numerator}/{fps.denominator}*TB)"
    tmp = out.with_suffix(".partial.mp4")
    run(["ffmpeg", "-v", "error", "-y", "-i", str(source), "-map", "0:v:0", "-an", "-dn", "-sn",
         "-vf", vf, "-r", f"{fps.numerator}/{fps.denominator}", "-fps_mode", "cfr",
         "-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-pix_fmt", "yuv420p",
         "-g", str(gop), "-keyint_min", str(gop), "-sc_threshold", "0",
         "-movflags", "+faststart", str(tmp)])

    # Check alignment: each output frame against the source frame it should be.
    got = probe(tmp)
    if got.frames != len(keep_frames) or got.fps != fps:
        raise RuntimeError(f"encoded {got.frames} frames at {got.fps}, expected {len(keep_frames)} at {fps}")
    log = subprocess.run(
        ["ffmpeg", "-v", "info", "-i", str(tmp), "-i", str(source), "-lavfi",
         f"[1:v]{vf}[ref];[0:v]setpts=N/({fps.numerator}/{fps.denominator}*TB)[enc];[enc][ref]psnr",
         "-f", "null", "-"], capture_output=True, text=True, check=True).stderr
    psnr = float(log.rsplit("average:", 1)[1].split()[0])
    if psnr < 35:
        raise RuntimeError(f"re-encode PSNR {psnr:.1f} dB vs the source frames; misaligned?")
    print(f"    re-encoded, {psnr:.1f} dB PSNR against the kept source frames")
    tmp.replace(out)
    return out, len(keep_frames)


def extract_frame(piece: Path, out: Path) -> None:
    run(["ffmpeg", "-v", "error", "-y", "-i", str(piece), "-frames:v", "1", "-q:v", "2", str(out)])


def download(url: str, dest: Path, expected_size: int | None) -> None:
    if dest.exists() and expected_size and dest.stat().st_size == expected_size:
        print(f"    already downloaded ({expected_size / 1e9:.2f} GB)")
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    began = time.time()
    subprocess.run(["curl", "-sS", "--fail", "--retry", "5", "-C", "-", "-o", str(dest), url], check=True)
    size = dest.stat().st_size
    if expected_size and size != expected_size:
        raise RuntimeError(f"downloaded {size} bytes, expected {expected_size}")
    secs = time.time() - began
    print(f"    downloaded {size / 1e9:.2f} GB in {secs:.0f}s ({size * 8 / secs / 1e6:.0f} Mbit/s)")


def remote_size(url: str) -> int | None:
    head = run(["curl", "-sSI", "--fail", url])
    for line in head.splitlines():
        if line.lower().startswith("content-length:"):
            return int(line.split(":", 1)[1])
    return None


# ---------------------------------------------------------------- state


def load_json(path: Path, default: Any) -> Any:
    return json.loads(path.read_text()) if path.exists() else default


def save_json(path: Path, data: Any) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2))
    tmp.replace(path)


def file_md5(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- main work


def prepare(dream: dict[str, Any], work: Path, piece_seconds: float, full_verify: bool,
            pulldown: bool, crf: int) -> dict[str, Any]:
    """Download, (optionally) undo pulldown, cut and verify one source dream; return its manifest."""
    manifest_path = work / "manifest.json"
    manifest = load_json(manifest_path, {})
    if (manifest.get("verified") and manifest.get("piece_seconds") == piece_seconds
            and manifest.get("inverse_pulldown", False) == pulldown):
        pieces = [work / "pieces" / p["file"] for p in manifest["pieces"]]
        if all(p.exists() for p in pieces):
            print("    pieces already cut and verified")
            return manifest

    url = dream.get("original_video") or dream.get("video")
    if not url:
        raise RuntimeError("dream has no video")
    source = work / "original.mp4"
    download(url, source, remote_size(url))

    if pulldown:
        restored = work / "inverse_pulldown.mp4"
        if not restored.exists():
            inverse_pulldown(source, probe(source), restored, crf)
        source = restored

    info = probe(source)
    cuts = choose_cuts(info, piece_seconds)
    gops = sorted({b - a for a, b in zip(info.keyframes, info.keyframes[1:])})
    print(f"    {info.frames} frames @ {info.fps} fps ({info.frames / float(info.fps) / 60:.1f} min), "
          f"{len(info.keyframes)} keyframes, GOP {gops[:3]}; cutting at {cuts}")

    pieces = split(source, cuts, work / "pieces")
    counts = verify(source, info, cuts, pieces, full_verify)

    manifest = {
        "source_dream": dream["uuid"],
        "source_name": dream.get("name"),
        "fps": str(info.fps),
        "frames": info.frames,
        "piece_seconds": piece_seconds,
        "inverse_pulldown": pulldown,
        "cuts": cuts,
        "verified": True,
        "pieces": [
            {"file": p.name, "start": s, "frames": c, "md5": file_md5(p)}
            for p, s, c in zip(pieces, [0] + cuts, counts)
        ],
        "keyframes": [{"frame": cut} for cut in cuts],
    }
    save_json(manifest_path, manifest)
    return manifest


def publish(client: Any, target: str, manifest: dict[str, Any], work: Path) -> None:
    """Create keyframes, upload pieces, link them; skip whatever the manifest says is done."""
    manifest_path = work / "manifest.json"
    base = manifest["source_name"] or manifest["source_dream"]
    n = len(manifest["pieces"])

    for i, kf in enumerate(manifest["keyframes"]):
        if kf.get("uuid"):
            continue
        image = work / f"keyframe_{i + 1:03d}.jpg"
        extract_frame(work / "pieces" / manifest["pieces"][i + 1]["file"], image)
        name = f"{base} - cut {i + 1}/{n - 1} (frame {kf['frame']})"
        keyframe = client.add_keyframe_to_playlist({"uuid": target}, name, str(image))
        kf["uuid"] = keyframe["uuid"]
        save_json(manifest_path, manifest)
        print(f"    keyframe {i + 1}: {keyframe['uuid']}")

    for i, piece in enumerate(manifest["pieces"]):
        if not piece.get("dream_uuid"):
            name = f"{base} - part {i + 1}/{n}"
            began = time.time()
            dream = client.add_file_to_playlist(target, str(work / "pieces" / piece["file"]), name=name)
            piece["dream_uuid"] = dream["uuid"]
            save_json(manifest_path, manifest)
            print(f"    uploaded part {i + 1}/{n} in {time.time() - began:.0f}s: {dream['uuid']}")
        if not piece.get("keyframes_set"):
            update: dict[str, Any] = {}
            if i > 0:
                update["startKeyframe"] = manifest["keyframes"][i - 1]["uuid"]
            if i < n - 1:
                update["endKeyframe"] = manifest["keyframes"][i]["uuid"]
            if update:
                client.update_dream(piece["dream_uuid"], update)
            piece["keyframes_set"] = True
            save_json(manifest_path, manifest)


def get_target(client: Any, args: argparse.Namespace, source: dict[str, Any], state_path: Path) -> str:
    state = load_json(state_path, {})
    target = args.target or state.get("target")
    if not target:
        name = args.name or f"{source['name']} (split)"
        data: dict[str, Any] = {"name": name, "description": f"Split from playlist {source['uuid']}"}
        if source.get("nsfw") is not None:
            data["nsfw"] = source["nsfw"]
        target = client.create_playlist(data)["uuid"]
        print(f"Created target playlist {target}: {name}")
    state.update({"source": source["uuid"], "target": target})
    save_json(state_path, state)
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--env", required=True, help="loads engines/.env.<ENV>")
    parser.add_argument("--source", required=True, help="source playlist uuid")
    parser.add_argument("--target", help="target playlist uuid (default: the one recorded in workdir, else create)")
    parser.add_argument("--name", help="name for a newly created target playlist")
    parser.add_argument("--dream", action="append", help="only this source dream uuid (repeatable)")
    parser.add_argument("--piece-minutes", type=float, default=4.0)
    parser.add_argument("--workdir", default=str(ENGINES_DIR / "work" / "split_playlist"))
    parser.add_argument("--verify", choices=["boundary", "full"], default="boundary")
    parser.add_argument("--inverse-pulldown", action="store_true",
                        help="drop repeated frames (e.g. 12 fps held 2:3 in 30 fps) and re-encode at the true rate")
    parser.add_argument("--crf", type=int, default=14, help="x264 quality for --inverse-pulldown re-encodes")
    parser.add_argument("--dry-run", action="store_true", help="download, cut and verify; upload nothing")
    args = parser.parse_args()

    client = connect(args.env)
    source = client.get_playlist(args.source, auto_populate=False)
    items = sorted(fetch_items(client, args.source), key=lambda i: i["order"])
    dreams = [i["dreamItem"] for i in items if i.get("type") == "dream" and i.get("dreamItem")]
    if args.dream:
        dreams = [d for d in dreams if d["uuid"] in args.dream]
        missing = set(args.dream) - {d["uuid"] for d in dreams}
        if missing:
            sys.exit(f"Error: not in source playlist: {', '.join(sorted(missing))}")
    dreams = [d for d in dreams if d.get("mediaType", "video") == "video"]

    workdir = Path(args.workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    target = None if args.dry_run else get_target(client, args, source, workdir / f"{args.source}.json")

    for dream in dreams:
        print(f"{dream['uuid']}  {dream.get('name')}")
        work = workdir / dream["uuid"]
        manifest = prepare(dream, work, args.piece_minutes * 60, args.verify == "full",
                           args.inverse_pulldown, args.crf)
        if target:
            publish(client, target, manifest, work)
    if target:
        print(f"Done. Target playlist: {target}")


if __name__ == "__main__":
    main()
