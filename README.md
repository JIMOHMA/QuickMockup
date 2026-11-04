# QuickMockup

Upload Photoshop mockup templates and artwork. QuickMockup places each artwork into
each template's smart object and gives you back finished PNG or JPEG mockups,
in batches.

It does what you would otherwise do by hand in Photoshop: open the smart
object, place the artwork, fit it, save, and export. It does this for every
artwork × template combination at once, and fast enough that a batch of
mockups takes seconds rather than minutes.

![The QuickMockup web app](docs/screenshot.png)

## Contents

- [QuickMockup](#quickmockup)
  - [Contents](#contents)
  - [Features](#features)
  - [How it works](#how-it-works)
  - [Requirements](#requirements)
  - [Installation](#installation)
  - [Usage](#usage)
    - [Web app](#web-app)
    - [Command line](#command-line)
    - [HTTP API](#http-api)
  - [Project structure](#project-structure)
  - [Running the tests](#running-the-tests)
  - [Limitations and known issues](#limitations-and-known-issues)
  - [Roadmap](#roadmap)
  - [Branches](#branches)

## Features

- **PSD templates with smart objects.** Reads `.psd` and `.psb` files, finds the
  smart object, its corners, warp and masks, and every layer above it
  (shadows, lighting, adjustments).
- **Prepare once, render many times.** Each template is analysed a single time
  when it is uploaded. After that, rendering an artwork into it takes about a
  second and never reopens the PSD.
- **Artwork fitted the way designers expect.** The whole artwork is fitted
  inside the smart object ("contain"), with an optional margin. Transparent
  artwork is supported.
- **Batches.** Any number of artworks × any number of templates, rendered in
  parallel on all CPU cores, downloadable as one ZIP.
- **Web app.** Drag-and-drop uploads with progress bars, template previews with
  the smart object outlined, live batch progress and an output gallery.
- **HTTP API and command line.** Everything the web app does is available as a
  JSON API, and the core steps are also available from the terminal.

## How it works

```
 PSD template ──► 1. Parse ──► 2. Calibrate ──► template directory ─┐
  (once)          template.json   lookup table    (reused forever)   │
                                                                     ▼
 Artwork ─────────────────────────────────► 3. Fit & warp ──► 4. Fast render ──► PNG/JPEG
  (every render)
```

1. **Parse** (`quickmockup/template/`). [psd-tools](https://github.com/psd-tools/psd-tools)
   reads the PSD. The result is `template.json`: canvas size, each smart
   object's four corners, warp, masks, and which layers sit above it. This
   file is the contract between ingestion and rendering. A flattened
   `preview.png` and a `placements.png` (smart objects outlined) are saved too.
2. **Calibrate** (`quickmockup/render/calibration.py`). Compositing every layer
   for every output is slow (seconds per image). But the layers above the
   smart object never change, so each output pixel depends only on the
   artwork colour that lands under it. QuickMockup renders the template exactly
   a few times with the smart object filled with flat greys, and records how
   every pixel responds. That recording is a per-pixel lookup table
   (`response.npy`). This takes about 2 minutes per template and only happens
   once.
3. **Fit and warp** (`quickmockup/render/placement.py`, `geometry.py`). The
   artwork is scaled to fit inside the smart object, then warped onto the
   canvas with a perspective transform (homography) from the smart object's
   corners.
4. **Fast render** (`quickmockup/render/fast.py`). Instead of re-compositing all
   the layers, each pixel's output is looked up from the table. The result
   matches an exact psd-tools composite (this is tested) in roughly 1–1.5
   seconds per image, most of which is decoding large artwork files.

An exact, slow renderer (`quickmockup/render/exact.py`) is kept for building the
lookup table and for checking the fast renderer's accuracy.

## Requirements

- Python 3.14 (the version it is developed and tested on; earlier 3.x versions are untested)
- macOS or Linux. Windows should work but is untested.
- Enough RAM for psd-tools to open your templates. A 140 MB PSD needs a few GB
  while it is being prepared.

Python packages are listed in [`requirements.txt`](requirements.txt): psd-tools,
NumPy and Pillow for image work; FastAPI, Uvicorn and python-multipart for the
web server; pytest and httpx for the tests.

## Installation

```bash
git clone https://github.com/JIMOHMA/QuickMockup.git
cd QuickMockup
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Usage

### Web app

```bash
python -m quickmockup serve
```

Then open <http://127.0.0.1:8000>.

1. **Templates:** drop one or more PSD files. Each one shows "Preparing…" for
   about 2 minutes, then "Ready" with a thumbnail. Click ⤢ to see it full size
   with the smart object outlined.
2. **Artwork:** drop your artwork images (PNG, JPEG, WebP or TIFF).
3. **Render:** select templates and artworks, choose a margin and JPEG or PNG,
   and click **Render**.
4. **Batches:** watch progress, click outputs to view them, and use
   **Download ZIP** to get everything.

Options:

| Option | Default | Meaning |
| --- | --- | --- |
| `--data DIR` | `data` | Where uploads, prepared templates and outputs are stored |
| `--host HOST` | `127.0.0.1` | Address to listen on |
| `--port PORT` | `8000` | Port to listen on |
| `--workers N` | all cores | Number of render processes |

Uploaded and generated files live in the `--data` directory, and survive
restarts. Interrupted work resumes when the server starts again.

### Command line

The same pipeline works without the server, which is handy for testing a
template:

```bash
# Parse a PSD and write template.json, preview.png and placements.png
python -m quickmockup inspect PSDs/Scene-5.psd

# Parse and calibrate (the once-per-template work)
python -m quickmockup prepare PSDs/*.psd

# Render every artwork into every template
python -m quickmockup render PSDs/Scene-5.psd --art artWork/*.png --format jpg

# Same, but with the slow exact renderer, for comparison
python -m quickmockup render PSDs/Scene-5.psd --art artWork/*.png --exact
```

By default, prepared templates go to `output/templates/` and renders to
`output/renders/<template>/<artwork>.<format>`. Run
`python -m quickmockup <command> --help` for every option.

### HTTP API

The web app is a thin layer over this JSON API. Interactive documentation is
served at <http://127.0.0.1:8000/docs> while the server runs.

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/templates` | Upload a PSD (`file` form field). Prepared in the background. |
| `GET` | `/templates` | List templates |
| `GET` | `/templates/{id}` | One template; `status` is `preparing`, `ready` or `failed` |
| `GET` | `/templates/{id}/preview` | Flattened template (`?placements=true` outlines the smart object) |
| `GET` | `/templates/{id}/thumbnail` | Small preview |
| `DELETE` | `/templates/{id}` | Delete a template |
| `POST` | `/artworks` | Upload one or more images (`files` form field) |
| `GET` | `/artworks` | List artworks |
| `GET` | `/artworks/{id}` | One artwork |
| `GET` | `/artworks/{id}/thumbnail` | Small preview |
| `DELETE` | `/artworks/{id}` | Delete an artwork |
| `POST` | `/batches` | Start a batch (JSON body, below) |
| `GET` | `/batches` | List batches |
| `GET` | `/batches/{id}` | Status (`queued`, `running`, `done`, `failed`) and progress |
| `GET` | `/batches/{id}/files` | Output file paths |
| `GET` | `/batches/{id}/files/{path}` | One output |
| `GET` | `/batches/{id}/thumbnails/{path}` | Small preview of one output |
| `GET` | `/batches/{id}/download` | Every output as a ZIP |
| `DELETE` | `/batches/{id}` | Delete a batch |

Starting a batch:

```bash
curl -X POST http://127.0.0.1:8000/batches \
  -H 'Content-Type: application/json' \
  -d '{"template_ids": ["a4895adf03550408"],
       "artwork_ids": ["4756bce2426b", "04f846e45d3d"],
       "margin": 0.05,
       "format": "jpg"}'
```

`margin` is the free space left on every side, as a fraction of the smart
object's shorter side (0 to 0.4). `format` is `jpg` or `png`.

Limits: PSDs up to 2 GB, artwork up to 300 MB and 400 megapixels, and up to
10,000 outputs per batch. Uploading the same PSD twice reuses the existing
template.

## Project structure

```
quickmockup/
├── __main__.py          Command line (inspect, prepare, render, serve)
├── pipeline.py          Template preparation shared by the CLI and web app
├── template/
│   ├── parser.py        Reads a PSD into a TemplateSpec
│   └── spec.py          TemplateSpec: what template.json contains
├── render/
│   ├── calibration.py   Builds a template's lookup table
│   ├── fast.py          Renders from the lookup table (used for batches)
│   ├── exact.py         Renders by re-compositing with psd-tools (slow, reference)
│   ├── placement.py     Fits artwork into a smart object
│   ├── geometry.py      Perspective transforms
│   └── batch.py         Runs many render jobs in parallel
└── web/
    ├── app.py           FastAPI routes
    ├── engine.py        Background template preparation and batch rendering
    ├── storage.py       Records and files on disk
    └── static/          The web frontend (HTML, CSS, JS; no build step)
tests/                   pytest suite
Features-To-Implement/   Design notes for upcoming features
```

Files kept out of Git (see [`.gitignore`](.gitignore)): `PSDs/` (sample
templates, too large for GitHub), `artWork/` (sample artwork), `output/`
and `data/` (generated files), and `.venv/`.

## Running the tests

```bash
pytest            # quick tests, about 2 seconds
pytest -m slow    # also renders with psd-tools; takes several minutes
```

The slow tests check that the fast renderer matches an exact psd-tools
composite, and run a full upload → prepare → batch → download cycle through
the API. They need `PSDs/Scene-5.psd` and the images in `artWork/`, and are
skipped if those are missing.

## Limitations and known issues

- **Preparing templates is slow.** Each template takes about 2 minutes, and
  templates are prepared one at a time, so uploading 4 PSDs takes around 9
  minutes before they are all ready.
- **One artwork per render.** If a template has several smart objects, the same
  artwork goes into all of them. Different artwork per smart object is being
  built on the `multi-slot` branch.
- **Template requirements.** RGB, 8-bit documents with at least one visible,
  embedded (not linked) smart object.
- **Fit mode.** Artwork is always fitted with "contain". Transparent parts of
  the artwork show whatever is under the smart object in the template.
- **Single machine.** Records and files are stored on local disk, and there are
  no user accounts. Run it locally or on a trusted network only.

## Roadmap

Build order so far: PSD parser → single renderer → batch rendering → web
backend → frontend (done).

Next:

- Faster template preparation
- Multiple smart objects with different artwork per slot (`multi-slot` branch)
- Accounts, a database and object storage, for hosting it as a service

## Branches

| Branch | Contents |
| --- | --- |
| `main` | Single smart object per render, with the web frontend |
| `multi-slot` | Work in progress: different artwork per smart object |

New work happens on a branch and is merged into `main` once it is tested.
