"""Render one local file with a recipe and a subtitle track (S1.0 demonstration).

    uv run python -m affilio.scripts.studio_recipe_demo \\
        --recipe recipe.json --subtitles track.json --source /abs/clip.mp4 --output /abs/out.mp4

A development tool: no database, no queue, no media roots, no network. It reads the source,
writes the .ass file and the video beside each other, and prints what it made. Do not point it
at the NAS; Studio's render worker (S1.1) is what will read sources there.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from affilio.core.config import Settings
from affilio.modules.media.probe import FFprobe, ProbeError
from affilio.modules.studio import render, subtitles
from affilio.modules.studio.recipes import RecipeError, load_recipe, load_track
from affilio.modules.studio.video import FfmpegError, run_ffmpeg


def installed_font(family: str) -> str | None:
    """The family fontconfig would really use, or None when it cannot be asked."""
    fc_match = shutil.which("fc-match")
    if fc_match is None:
        return None
    done = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [fc_match, "-f", "%{family}", family], capture_output=True, timeout=20, check=False
    )
    return done.stdout.decode("utf-8", "replace") or None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--recipe", type=Path, required=True)
    parser.add_argument("--subtitles", type=Path)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--fonts-dir", type=Path)
    parser.add_argument("--preview", action="store_true")
    args = parser.parse_args(argv)

    settings = Settings()
    source, output = args.source.resolve(), args.output.resolve()
    try:
        recipe = load_recipe(args.recipe.read_bytes())
        track = load_track(args.subtitles.read_bytes()) if args.subtitles else None
        probe = FFprobe(settings.media_ffprobe_path).probe(source)
        info = render.SourceInfo.from_probe(probe)
        profile = render.PREVIEW if args.preview else recipe.profile
        ass_path = None
        if track is not None and recipe.subtitles.enabled:
            if args.fonts_dir is None:
                found = installed_font(recipe.subtitles.font)
                if found is not None and recipe.subtitles.font not in found.split(","):
                    print(
                        f"font {recipe.subtitles.font!r} is not installed "
                        f"(fontconfig would use {found!r}); choose another or give --fonts-dir",
                        file=sys.stderr,
                    )
                    return 2
            ass_path = output.with_suffix(".ass")
            ass_path.write_text(
                subtitles.build_ass(track, recipe.subtitles, profile), encoding="utf-8"
            )
        temp = output.with_name(f".{output.stem}.tmp.mp4")
        plan = render.plan(
            recipe,
            info,
            settings=settings,
            source_path=source,
            target_path=temp,
            subtitles_path=ass_path,
            track=track,
            fonts_dir=args.fonts_dir.resolve() if args.fonts_dir else None,
            preview=args.preview,
        )
        started = time.monotonic()
        try:
            run_ffmpeg(list(plan.args), settings=settings, timeout=3600, beat=lambda: None)
            os.replace(temp, output)
        finally:
            temp.unlink(missing_ok=True)
        seconds = time.monotonic() - started
        made = FFprobe(settings.media_ffprobe_path).probe(output)
    except (RecipeError, ProbeError, FfmpegError) as exc:
        print(f"{getattr(exc, 'code', 'probe')}: {getattr(exc, 'message', exc)}", file=sys.stderr)
        return 1
    print(
        json.dumps(
            {
                **plan.describe(),
                "output": str(output),
                "bytes": output.stat().st_size,
                "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
                "render_seconds": round(seconds, 1),
                "probe": made.columns(),
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
