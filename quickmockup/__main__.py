"""Command line entry point.

    python -m quickmockup inspect PSDs/Scene-5.psd
    python -m quickmockup prepare PSDs/*.psd
    python -m quickmockup render PSDs/*.psd --art artWork/*.png [--format jpg]
    python -m quickmockup serve [--data data] [--port 8000]

inspect writes <templates>/<psd name>/template.json, preview.png (the
flattened template) and placements.png (the preview with each smart object's
quad outlined).

prepare inspects and then calibrates: the once-per-template work done on
upload, so that rendering is fast.

render fits every artwork into every template, preparing templates first if
needed, and writes <out>/<psd name>/<artwork name>.<format>. --exact renders
with psd-tools instead of the lookup table, for comparison.
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

from PIL import Image

from .pipeline import inspect_template, prepare_template
from .render import ExactRenderer, Job, is_calibrated, render_batch, save


def inspect(psd_path: Path, templates_root: Path) -> Path:
    out_dir = templates_root / psd_path.stem
    spec = inspect_template(psd_path, out_dir)

    print(f"{spec.source_file}: {spec.width}x{spec.height} {spec.color_mode} "
          f"{spec.bit_depth}-bit, {len(spec.smart_objects)} smart object(s)")
    for so in spec.smart_objects:
        print(f"  - {so.path}: content {so.content_width}x{so.content_height}, "
              f"quad {[(round(x), round(y)) for x, y in so.quad]}, warp={so.warp_style}")
    for warning in spec.warnings:
        print(f"  ! {warning}")
    print(f"  -> {out_dir}")
    return out_dir


def prepare(psd_path: Path, templates_root: Path) -> Path:
    template_dir = templates_root / psd_path.stem
    if not (template_dir / "template.json").exists():
        inspect(psd_path, templates_root)
    if not is_calibrated(template_dir):
        print(f"{psd_path.name}: calibrating...")
    started = time.perf_counter()
    prepare_template(psd_path, template_dir)
    print(f"{psd_path.name}: ready ({time.perf_counter() - started:.1f}s)")
    return template_dir


def render(psds: list[Path], artworks: list[Path], templates_root: Path,
           out_root: Path, margin: float, fmt: str, workers: int | None,
           exact: bool) -> None:
    if exact:
        for psd_path in psds:
            template_dir = templates_root / psd_path.stem
            if not (template_dir / "template.json").exists():
                inspect(psd_path, templates_root)
            renderer = ExactRenderer(psd_path, template_dir)
            for artwork_path in artworks:
                started = time.perf_counter()
                with Image.open(artwork_path) as artwork:
                    out_path = out_root / psd_path.stem / f"{artwork_path.stem}.{fmt}"
                    save(renderer.render(artwork, margin), out_path)
                print(f"  {out_path} ({time.perf_counter() - started:.1f}s)")
        return

    jobs = [
        Job(prepare(psd_path, templates_root), artwork_path,
            out_root / psd_path.stem / f"{artwork_path.stem}.{fmt}", margin)
        for psd_path in psds
        for artwork_path in artworks
    ]
    started = time.perf_counter()
    failed = 0
    for result in render_batch(jobs, workers):
        if result.error:
            failed += 1
            print(f"  FAILED {result.job.artwork} in {result.job.template_dir.name}: "
                  f"{result.error}")
        else:
            print(f"  {result.job.output} ({result.seconds:.2f}s)")
    elapsed = time.perf_counter() - started
    print(f"{len(jobs) - failed}/{len(jobs)} rendered in {elapsed:.1f}s "
          f"({len(jobs) / elapsed:.1f} images/s)")


def main() -> None:
    parser = argparse.ArgumentParser(prog="quickmockup")
    parser.add_argument("--templates", type=Path, default=Path("output/templates"))
    commands = parser.add_subparsers(dest="command", required=True)

    cmd = commands.add_parser("inspect", help="Parse PSD templates into template.json")
    cmd.add_argument("psds", nargs="+", type=Path)

    cmd = commands.add_parser("prepare", help="Inspect and calibrate PSD templates")
    cmd.add_argument("psds", nargs="+", type=Path)

    cmd = commands.add_parser("render", help="Render artworks into PSD templates")
    cmd.add_argument("psds", nargs="+", type=Path)
    cmd.add_argument("--art", nargs="+", type=Path, required=True)
    cmd.add_argument("-o", "--out", type=Path, default=Path("output/renders"))
    cmd.add_argument("--margin", type=float, default=0.0,
                     help="free space on every side, as a fraction of the shorter side")
    cmd.add_argument("--format", choices=("png", "jpg"), default="png")
    cmd.add_argument("--workers", type=int, help="processes to use (default: all cores)")
    cmd.add_argument("--exact", action="store_true",
                     help="composite with psd-tools instead of the lookup table (slow)")

    cmd = commands.add_parser("serve", help="Run the web API")
    cmd.add_argument("--data", type=Path, default=Path("data"))
    cmd.add_argument("--host", default="127.0.0.1")
    cmd.add_argument("--port", type=int, default=8000)
    cmd.add_argument("--workers", type=int, help="render processes (default: all cores)")

    args = parser.parse_args()
    if args.command == "serve":
        import uvicorn

        from .web import create_app
        uvicorn.run(create_app(args.data, args.workers), host=args.host, port=args.port)
    elif args.command == "inspect":
        for psd_path in args.psds:
            inspect(psd_path, args.templates)
    elif args.command == "prepare":
        for psd_path in args.psds:
            prepare(psd_path, args.templates)
    elif args.command == "render":
        render(args.psds, args.art, args.templates, args.out, args.margin,
               args.format, args.workers, args.exact)


if __name__ == "__main__":
    main()
