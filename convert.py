#!/usr/bin/env python3
"""
WebP Image Converter: recursively find 'originals' folders, apply stack-based
settings.json overrides, and convert images to WebP via ImageMagick (magick).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

try:
    from rich.console import Console
    from rich.panel import Panel
except ImportError:
    Console = None  # type: ignore

# Folder name we look for (lowercase)
ORIGINALS_DIR = "originals"
CONVERTED_DIR = "converted"
SETTINGS_FILENAME = "settings.json"

# Cached ffmpeg path (resolved once)
_FFMPEG_PATH: str | None = None

# Hardcoded WebP tuning (max quality, as in original script)
WEBP_DEFINES = [
    "-define", "webp:method=6",
    "-define", "webp:pass=10",
    "-define", "webp:use-sharp-yuv=1",
    "-define", "webp:sns-strength=80",
    "-define", "webp:auto-filter=true",
]


def load_json(path: Path) -> dict:
    """Load standard JSON from path."""
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def merge_settings(base: dict, override: dict) -> dict:
    """Merge override into base (override wins). Shallow merge only."""
    out = dict(base)
    for k, v in override.items():
        out[k] = v
    return out


def _normalize_extensions(value: list[str] | str | None) -> list[str]:
    """Normalize a list or string of extensions to lowercase without leading dots."""
    if value is None:
        return []
    if isinstance(value, list):
        return [str(x).lower().lstrip(".") for x in value]
    if isinstance(value, str):
        return [x.strip().lower().lstrip(".") for x in value.replace(",", " ").split() if x.strip()]
    return []


def get_image_extensions(settings: dict) -> list[str]:
    """
    Return list of input image file extensions from settings.
    Uses InputImageFormats from settings.json only; no built-in defaults.
    """
    raw = settings.get("InputImageFormats")
    return _normalize_extensions(raw)


def get_video_extensions(settings: dict) -> list[str]:
    """
    Return list of input video file extensions from settings.
    Uses InputVideoFormats from settings.json only; no built-in defaults.
    """
    raw = settings.get("InputVideoFormats")
    return _normalize_extensions(raw)


def is_video_extension(ext: str, video_exts: set[str]) -> bool:
    """Return True if ext (without dot) is in the configured video extensions set."""
    return ext.lower().lstrip(".") in video_exts


def _settings_summary(settings: dict) -> str:
    """Return a short one-line summary of key settings for console output."""
    parts = []
    if settings.get("IdealSize"):
        parts.append(f"IdealSize={settings['IdealSize']}")
    if "ImageQuality" in settings:
        parts.append(f"ImageQuality={settings['ImageQuality']}")
    if "VideoQuality" in settings:
        parts.append(f"VideoQuality={settings['VideoQuality']}")
    if "KeepMetadata" in settings:
        parts.append(f"KeepMetadata={settings['KeepMetadata']}")
    return ", ".join(parts) if parts else "(defaults)"


def _print_settings_applied(
    indent: str,
    previous: dict,
    overrides: dict,
    merged: dict,
    console: Console | None,
) -> None:
    """Print applied settings block (Previous / Overrides / Active now) in unified style."""
    prev_summary = _settings_summary(previous)
    over_summary = _settings_summary(overrides)
    active_summary = _settings_summary(merged)
    if console:
        console.print(indent + "[dim]└─ settings.json applied[/dim]")
        console.print(indent + f"  [dim]Previous:[/dim] {prev_summary}")
        console.print(indent + f"  [dim]Overrides:[/dim] {over_summary}")
        console.print(indent + f"  [bold green]Active now:[/bold green] {active_summary}")
    else:
        print(indent + "  └─ settings.json applied")
        print(indent + f"    Previous: {prev_summary}")
        print(indent + f"    Overrides: {over_summary}")
        print(indent + f"    Active now: {active_summary}")


def _print_settings_reverted(
    indent: str,
    current: dict,
    previous: dict,
    popped_overrides: dict,
    console: Console | None,
) -> None:
    """Print reverted settings block (Active now + per-key) in unified style."""
    reverted_summary = _settings_summary(previous)
    if console:
        console.print(indent + "[dim]└─ settings reverted to parent[/dim]")
        console.print(indent + f"  [bold green]Active now:[/bold green] {reverted_summary}")
        for k in popped_overrides:
            from_val = current.get(k)
            to_val = previous.get(k) if k in previous else None
            to_str = repr(to_val) if to_val is not None else "(removed)"
            console.print(indent + f"  [dim]{k}: {from_val!r} → {to_str}[/dim]", style="dim")
    else:
        print(indent + "  └─ settings reverted to parent")
        print(indent + f"    Active now: {reverted_summary}")
        for k in popped_overrides:
            from_val = current.get(k)
            to_val = previous.get(k) if k in previous else None
            to_str = repr(to_val) if to_val is not None else "(removed)"
            print(indent + f"    {k}: {repr(from_val)} → {to_str}")


def parse_ideal_size(settings: dict) -> tuple[int | None, int | None]:
    """Return (width, height) from IdealSize (e.g. '1726x2234') or (None, None)."""
    raw = settings.get("IdealSize")

    if not raw:
        return None, None
    raw = str(raw).strip()
    # Latin x, multiplication sign ×, Cyrillic х/Х (so "512х512" is accepted)
    match = re.match(r"(\d+)\s*[x×\u0445\u0425]\s*(\d+)", raw, re.IGNORECASE)
    if match:
        return int(match.group(1)), int(match.group(2))
    return None, None


def check_magick() -> bool:
    """Return True if ImageMagick (magick) is available."""
    magick = shutil.which("magick")
    if not magick:
        return False
    try:
        subprocess.run(
            [magick, "identify", "-version"],
            capture_output=True,
            timeout=5,
            check=False,
        )
        return True
    except (subprocess.SubprocessError, FileNotFoundError):
        return False


def _find_ffmpeg() -> str | None:
    """
    Try to locate an ffmpeg executable, including common Homebrew locations.
    Returns an absolute path or None if not found.
    """
    global _FFMPEG_PATH
    if _FFMPEG_PATH is not None:
        return _FFMPEG_PATH

    candidates: list[str] = []

    ff = shutil.which("ffmpeg")
    if ff:
        candidates.append(ff)

    homebrew_ffmpeg = "/opt/homebrew/bin/ffmpeg"
    if os.path.isfile(homebrew_ffmpeg):
        candidates.append(homebrew_ffmpeg)

    # Try to locate ffmpeg inside Homebrew Cellar if available
    brew_cellar: str | None = None
    try:
        proc = subprocess.run(
            ["brew", "--cellar"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if proc.returncode == 0:
            path = proc.stdout.strip()
            if path and os.path.isdir(path):
                brew_cellar = path
    except (subprocess.SubprocessError, FileNotFoundError):
        brew_cellar = None

    if brew_cellar:
        try:
            for root, _dirs, files in os.walk(brew_cellar):
                if "ffmpeg" in files:
                    candidate = os.path.join(root, "ffmpeg")
                    if os.access(candidate, os.X_OK):
                        candidates.append(candidate)
                        break
        except OSError:
            pass

    for candidate in candidates:
        if candidate:
            _FFMPEG_PATH = candidate
            return _FFMPEG_PATH

    return None


def check_ffmpeg() -> bool:
    """Return True if ffmpeg is available."""
    return _find_ffmpeg() is not None


def get_image_dimensions(path: Path) -> tuple[int, int] | None:
    """Return (width, height) via magick identify, or None on error."""
    magick = shutil.which("magick")
    if not magick:
        return None
    try:
        out = subprocess.run(
            [magick, "identify", "-format", "%wx%h", str(path)],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if out.returncode != 0:
            return None
        w, h = out.stdout.strip().split("x")
        return int(w), int(h)
    except (ValueError, subprocess.SubprocessError):
        return None


def process_video(
    src: Path,
    out_path: Path,
    settings: dict,
    console: Console | None,
    output_prefix: str = "",
) -> tuple[bool, bool]:
    """
    Convert one video to MP4 using ffmpeg. Create parent dir of out_path.
    Returns (success, had_warning). output_prefix is prepended to all log lines.
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)

    ideal_w, ideal_h = parse_ideal_size(settings)
    # VideoQuality is mapped to ffmpeg CRF (0–51, lower is better).
    crf = int(settings["VideoQuality"])
    keep_metadata = bool(settings.get("KeepMetadata", False))
    keep_audio = bool(settings.get("KeepAudio", False))

    ffmpeg = _find_ffmpeg()
    if not ffmpeg:
        return (False, False)

    cmd: list[str] = [
        ffmpeg,
        "-nostdin",
        "-i",
        str(src),
    ]

    vf_filters: list[str] = []
    if ideal_w is not None and ideal_h is not None:
        # Scale up or down preserving aspect ratio, then crop to the target size (center crop).
        vf_filters.append(
            f"scale={ideal_w}:{ideal_h}:force_original_aspect_ratio=increase"
        )
        vf_filters.append(f"crop={ideal_w}:{ideal_h}")

    if vf_filters:
        cmd += ["-vf", ",".join(vf_filters)]

    cmd += [
        "-c:v",
        "libx264",
        "-crf",
        str(crf),
        "-preset",
        "slow",
        "-profile:v",
        "high",
        "-level",
        "4.1",
        "-pix_fmt",
        "yuv420p",
        "-f",
        "mp4",
    ]
    if not keep_audio:
        cmd = cmd[:-2] + ["-an", "-f", "mp4"]

    if not keep_metadata:
        cmd += [
            "-map_metadata",
            "-1",
            "-metadata",
            "title=Generated by AlphaRender",
            "-metadata",
            "comment=https://alpharender.ai",
        ]

    cmd += [
        "-y",
        str(out_path),
    ]

    try:
        subprocess.run(cmd, check=True, timeout=600, capture_output=True)
        msg = output_prefix + f"[✔] {src.name}"
        if console:
            console.print(msg, style="green")
        else:
            print(msg)
        return (True, False)
    except subprocess.CalledProcessError:
        msg = output_prefix + f"[ERROR] {src.name}"
        if console:
            console.print(msg, style="red")
        else:
            print(msg)
        return (False, False)
    except subprocess.TimeoutExpired:
        msg = output_prefix + f"[ERROR] timeout {src.name}"
        if console:
            console.print(msg, style="red")
        else:
            print(msg)
        return (False, False)


def process_image(
    src: Path,
    out_path: Path,
    settings: dict,
    console: Console | None,
    output_prefix: str = "",
) -> tuple[bool, bool]:
    """
    Convert one image to WebP. Create parent dir of out_path.
    Returns (success, had_warning). output_prefix is prepended to all log lines.
    On success, prints [✔] or [⚠] Upscaled by X% using rich or plain print.
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    had_warning = False

    ideal_w, ideal_h = parse_ideal_size(settings)
    # ImageQuality is required in settings.json; no implicit fallback.
    quality = int(settings["ImageQuality"])
    keep_metadata = bool(settings.get("KeepMetadata", False))

    magick = shutil.which("magick")
    if not magick:
        return (False, False)

    cmd = [magick, str(src)]
    if not keep_metadata:
        # Strip all profiles and add an AlphaRender comment.
        cmd += [
            "-strip",
            "-set",
            "comment",
            "Generated by AlphaRender - https://alpharender.ai",
        ]

    if ideal_w is not None and ideal_h is not None:
        dims = get_image_dimensions(src)
        if dims:
            orig_w, orig_h = dims
            # Resize so minimum dimension fills target, then crop to exact size
            cmd += [
                "-filter", "Lanczos",
                "-resize", f"{ideal_w}x{ideal_h}^",
                "-gravity", "center",
                "-extent", f"{ideal_w}x{ideal_h}",
                "-unsharp", "0x0.75+0.75+0.008",
            ]
            # Upscale detection: if we had to enlarge, warn
            scale_w = ideal_w / orig_w if orig_w else 0
            scale_h = ideal_h / orig_h if orig_h else 0
            scale = max(scale_w, scale_h)
            if scale > 1.0:
                had_warning = True
                pct = round((scale - 1.0) * 100)
                msg = output_prefix + f"[⚠] Upscaled by {pct}%: {src.name}"
                if console:
                    console.print(msg, style="yellow")
                else:
                    print(msg)
            else:
                msg = output_prefix + f"[✔] {src.name}"
                if console:
                    console.print(msg, style="green")
                else:
                    print(msg)
        else:
            cmd += [
                "-filter", "Lanczos",
                "-resize", f"{ideal_w}x{ideal_h}^",
                "-gravity", "center",
                "-extent", f"{ideal_w}x{ideal_h}",
                "-unsharp", "0x0.75+0.75+0.008",
            ]
            msg = output_prefix + f"[✔] {src.name}"
            if console:
                console.print(msg, style="green")
            else:
                print(msg)
    else:
        # No target size: convert as-is
        msg = output_prefix + f"[✔] {src.name}"
        if console:
            console.print(msg, style="green")
        else:
            print(msg)

    cmd += ["-quality", str(quality)] + WEBP_DEFINES + [str(out_path)]

    try:
        subprocess.run(cmd, check=True, timeout=120, capture_output=True)
        return (True, had_warning)
    except subprocess.CalledProcessError:
        msg = output_prefix + f"[ERROR] {src.name}"
        if console:
            console.print(msg, style="red")
        else:
            print(msg)
        return (False, False)
    except subprocess.TimeoutExpired:
        msg = output_prefix + f"[ERROR] timeout {src.name}"
        if console:
            console.print(msg, style="red")
        else:
            print(msg)
        return (False, False)


def process_originals_folder(
    originals_path: Path,
    settings: dict,
    console: Console | None,
    workers: int,
    stats: dict | None = None,
) -> int:
    """
    Process all supported images and videos under originals_path; write to a sibling
    converted/ tree. settings is the already merged settings for the directory that
    owns this originals/ folder. settings.json files inside originals/ and deeper
    directories are applied recursively and affect nested content.
    Walks folders recursively (output shows the tree); parallelism is used only
    within each folder. If stats is provided, it is updated with keys images, videos,
    errors, warnings. Returns count of successfully processed files.
    """
    parent = originals_path.parent
    converted_root = parent / CONVERTED_DIR
    max_workers = max(1, workers)
    if stats is None:
        stats = {"images": 0, "videos": 0, "errors": 0, "warnings": 0}

    stack: list[dict] = [dict(settings)]
    override_stack: list[tuple[Path, dict]] = []
    total_count = [0]  # mutable so walk can update

    def walk(path: Path, depth: int) -> None:
        indent = "  " * depth
        indent_inner = "  " * (depth + 1)
        did_push = False

        rel = path.relative_to(originals_path)
        dir_label = str(rel) if rel != Path(".") else "."
        if console:
            console.print(indent + f"[bold cyan]📁 {dir_label}[/bold cyan]")
        else:
            print(indent + f"📁 {dir_label}")

        settings_file = path / SETTINGS_FILENAME
        if settings_file.is_file():
            try:
                previous_settings = stack[-1]
                overrides = load_json(settings_file)
                merged = merge_settings(previous_settings, overrides)
                stack.append(merged)
                override_stack.append((path, overrides))
                did_push = True
                _print_settings_applied(
                    indent_inner, previous_settings, overrides, merged, console
                )
            except (json.JSONDecodeError, OSError) as e:
                if console:
                    console.print(
                        indent_inner
                        + f"[yellow]Warning: could not load {SETTINGS_FILENAME}: {e}[/yellow]"
                    )
                else:
                    print(indent_inner + f"  Warning: could not load settings: {e}")

        current_settings = stack[-1]
        image_exts = set(get_image_extensions(current_settings))
        video_exts = set(get_video_extensions(current_settings))
        out_dir = converted_root / rel

        try:
            entries = sorted(path.iterdir())
        except OSError as e:
            if console:
                console.print(indent_inner + f"[yellow]Warning: {e}[/yellow]")
            else:
                print(indent_inner + f"  Warning: {e}")
            entries = []

        files_here = [p for p in entries if p.is_file()]
        dirs_here = [p for p in entries if p.is_dir() and not p.name.startswith(".")]

        # Build jobs only for files in this directory (parallelism within this folder only).
        jobs_here: list[tuple[str, Path, Path, dict]] = []
        for src in files_here:
            suf = (src.suffix or "").lstrip(".").lower()
            if suf in image_exts:
                out_name = src.stem + ".webp"
                out_file = out_dir / out_name
                jobs_here.append(("image", src, out_file, dict(current_settings)))
            elif suf in video_exts:
                out_name = src.stem + ".mp4"
                out_file = out_dir / out_name
                jobs_here.append(("video", src, out_file, dict(current_settings)))

        # Process files in this directory only (parallel within folder).
        file_prefix = indent_inner
        if jobs_here:
            if console:
                console.print(
                    indent_inner
                    + f"[dim]Processing {len(jobs_here)} file(s) (workers={max_workers})[/dim]"
                )
            else:
                print(indent_inner + f"  Processing {len(jobs_here)} file(s) (workers={max_workers})")

            def run_one(
                kind: str, src: Path, out_file: Path, job_settings: dict
            ) -> tuple[bool, bool]:
                if kind == "image":
                    return process_image(
                        src, out_file, job_settings, console, output_prefix=file_prefix
                    )
                return process_video(
                    src, out_file, job_settings, console, output_prefix=file_prefix
                )

            def update_stats(success: bool, had_warning: bool, kind: str) -> None:
                if success:
                    total_count[0] += 1
                    if kind == "image":
                        stats["images"] = stats.get("images", 0) + 1
                    else:
                        stats["videos"] = stats.get("videos", 0) + 1
                else:
                    stats["errors"] = stats.get("errors", 0) + 1
                if had_warning:
                    stats["warnings"] = stats.get("warnings", 0) + 1

            if max_workers == 1 or len(jobs_here) == 1:
                for kind, src, out_file, job_settings in jobs_here:
                    success, had_warning = run_one(kind, src, out_file, job_settings)
                    update_stats(success, had_warning, kind)
            else:
                with ThreadPoolExecutor(max_workers=max_workers) as executor:
                    futures = {
                        executor.submit(
                            run_one, kind, src, out_file, job_settings
                        ): (kind,)
                        for kind, src, out_file, job_settings in jobs_here
                    }
                    for fut in as_completed(futures):
                        try:
                            success, had_warning = fut.result()
                            kind = futures[fut][0]
                            update_stats(success, had_warning, kind)
                        except Exception:
                            stats["errors"] = stats.get("errors", 0) + 1

        # Recurse into subdirectories.
        for child in dirs_here:
            walk(child, depth + 1)

        if did_push:
            popped_path, popped_overrides = override_stack.pop()
            current, previous = stack[-1], stack[-2]
            _print_settings_reverted(
                indent_inner, current, previous, popped_overrides, console
            )
            stack.pop()

    walk(originals_path, 0)
    return total_count[0]


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Convert images in originals/ folders to WebP (stack-based settings.json).",
    )
    parser.add_argument(
        "root",
        nargs="?",
        default=".",
        help="Root directory to search for 'originals' folders (default: current directory)",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=0,
        help="Max parallel conversions per originals/ folder (default: use CPU count).",
    )
    args = parser.parse_args()

    root = Path(args.root).resolve()
    if not root.is_dir():
        print("Error: root is not a directory:", root, file=sys.stderr)
        return 1

    try:
        console = Console() if Console else None
    except Exception:
        console = None

    if not check_magick():
        msg = "Error: ImageMagick (magick) is not installed or not in PATH."
        if console:
            console.print(Panel(msg, title="Error", border_style="red"))
        else:
            print(msg, file=sys.stderr)
        return 1

    if not check_ffmpeg():
        msg = "Error: ffmpeg is not installed or not in PATH."
        if console:
            console.print(Panel(msg, title="Error", border_style="red"))
        else:
            print(msg, file=sys.stderr)
        return 1

    script_dir = Path(__file__).resolve().parent
    base_settings_path = script_dir / SETTINGS_FILENAME
    if not base_settings_path.is_file():
        msg = f"Error: base settings file not found: {base_settings_path}"
        if console:
            console.print(Panel(msg, title="Error", border_style="red"))
        else:
            print(msg, file=sys.stderr)
        return 1

    try:
        base_settings = load_json(base_settings_path)
    except (json.JSONDecodeError, OSError) as e:
        msg = f"Error: failed to load base settings: {e}"
        if console:
            console.print(Panel(msg, title="Error", border_style="red"))
        else:
            print(msg, file=sys.stderr)
        return 1

    # Default workers = CPU count.
    cpu_count = os.cpu_count() or 1
    max_workers = args.workers if args.workers and args.workers > 0 else cpu_count

    # Stack of settings; we use recursive walk so we can pop when leaving a dir
    stack: list[dict] = [dict(base_settings)]
    override_stack: list[tuple[Path, dict]] = []  # (path, overrides) for each pushed level
    stats: dict = {"images": 0, "videos": 0, "errors": 0, "warnings": 0}

    # Show full base (first) settings at start
    if console:
        console.print(f"  [dim]Base settings from {base_settings_path}:[/dim]", style="dim")
        for k, v in base_settings.items():
            console.print(f"  [dim]  {k}: {v!r}[/dim]", style="dim")
    else:
        print("  Base settings from", base_settings_path, ":")
        for k, v in base_settings.items():
            print("    ", k + ":", repr(v))

    def recurse(path: Path) -> None:
        # 1. First thing when entering a folder: look for settings.json and apply (merge+push).
        #    These settings apply to this directory and all nested directories until we pop.
        did_push = False
        settings_file = path / SETTINGS_FILENAME
        if settings_file.is_file():
            try:
                previous = stack[-1]
                overrides = load_json(settings_file)
                merged = merge_settings(previous, overrides)
                stack.append(merged)
                override_stack.append((path, overrides))
                did_push = True
                if console:
                    console.print(f"  [dim]Read {settings_file}[/dim]")
                else:
                    print("  Read", settings_file)
                _print_settings_applied("  ", previous, overrides, merged, console)
            except (json.JSONDecodeError, OSError) as e:
                if console:
                    console.print(f"  [yellow]Warning: could not load settings from {settings_file}: {e}[/yellow]", style="dim")
                else:
                    print("  Warning: could not load settings from", settings_file, ":", e, file=sys.stderr)

        # 2. Process originals in this directory (using current stack = includes this level's settings).
        originals_path = path / ORIGINALS_DIR
        if originals_path.is_dir():
            active = stack[-1]
            if console:
                settings_lines = "\n".join(
                    f"  [dim]{k}:[/dim] {v!r}" for k, v in active.items()
                )
                console.print(
                    Panel(
                        f"[bold]{originals_path}[/bold]\n\n{settings_lines}",
                        title="Processing originals (current settings)",
                    )
                )
            else:
                print("Processing originals:", originals_path)
                for k, v in active.items():
                    print("  ", k + ":", repr(v))
            process_originals_folder(
                originals_path,
                stack[-1],
                console,
                max_workers,
                stats=stats,
            )

        # 3. Only then recurse into subfolders (each will apply its own settings first on entry).
        try:
            children = sorted(path.iterdir())
        except OSError as e:
            if console:
                console.print(f"  [yellow]Warning: cannot list directory {path}: {e}[/yellow]", style="dim")
            else:
                print("  Warning: cannot list directory", path, ":", e, file=sys.stderr)
            children = []
        for child in children:
            if child.is_dir() and child.name != ORIGINALS_DIR and not child.name.startswith("."):
                recurse(child)

        # 4. When leaving: if we had applied settings here, pop (revert).
        if did_push:
            popped_path, popped_overrides = override_stack.pop()
            current, previous = stack[-1], stack[-2]
            if console:
                console.print(f"  [dim]Left {popped_path / SETTINGS_FILENAME}[/dim]")
            else:
                print("  Left", popped_path / SETTINGS_FILENAME)
            _print_settings_reverted("  ", current, previous, popped_overrides, console)
            stack.pop()

    try:
        start = time.perf_counter()
        recurse(root)
        elapsed = time.perf_counter() - start
        total = stats["images"] + stats["videos"]
        if elapsed >= 60:
            time_str = f"{int(elapsed // 60)}m {elapsed % 60:.1f}s"
        else:
            time_str = f"{elapsed:.1f}s"
        summary_lines = [
            f"Images: {stats['images']}",
            f"Videos: {stats['videos']}",
            f"Total: {total}",
            f"Time: {time_str}",
        ]
        if stats["errors"]:
            summary_lines.append(f"Errors: {stats['errors']}")
        if stats["warnings"]:
            summary_lines.append(f"Warnings: {stats['warnings']} (e.g. upscaled images)")
        if not stats["errors"] and not stats["warnings"]:
            summary_lines.append("No errors or warnings.")
        summary_text = "\n".join(summary_lines)
        if console:
            console.print(Panel(summary_text, title="Summary"))
        else:
            print("Done.")
            print(summary_text)
        return 0
    except KeyboardInterrupt:
        if console:
            console.print("\n[dim]Interrupted (Ctrl+C).[/dim]", style="dim")
        else:
            print("\nInterrupted (Ctrl+C).", file=sys.stderr)
        return 130
    except Exception as e:
        if console:
            console.print(f"[ERROR] {e}", style="red")
        else:
            print("Error:", e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
