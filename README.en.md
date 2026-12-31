# HANIS Depth

**Offline depth analysis for photos and video** · [中文](README.md) | English

Drop a photo or video into the desktop app and zoom into the same detail across views. Compare window frames, rooflines and moving silhouettes. For photos, choose Depth Anything V2 Large, Depth Pro 2 H+ or regional fusion. For video, H+ processes consecutive frames. Step through the result, resume interrupted jobs or export a new version from the saved PNG sequence.

![SDQH0149 with the source photo, V2, diagnostic H+ and regional fusion](docs/images/sea.jpg)

In SDQH0149, V2 preserves the sea and window frames. Local checks determine where H+ can refine the furniture and cup rim. The Cividis scale runs from dark blue for far to yellow for near. H+ has diagnostic status for this image.

## Photos · Global alignment and local edges

```mermaid
flowchart TD
    A["Orient the source photo"] --> B["V2 Large relative inverse depth"]
    A --> C["H+ metric depth Z"]
    B --> D["Set the 0–100 scale with P02 and P98"]
    C --> E["Convert to 1/Z"]
    D --> F["Fit on calibration tiles"]
    E --> F
    F --> G["Check P50, P90 and rank correlation on held-out tiles"]
    D --> H["Keep the V2 depth structure"]
    E --> I["Check each edge along three parallel profiles"]
    A --> I
    I --> J{"Reliable edge outside a protected area?"}
    J -->|Yes| K["Refine the transition with H+"]
    J -->|No| H
    K --> L["Check for double edges and overshoot"]
    L -->|Risk| H
    L -->|Pass| M["Full-resolution 16-bit PNG"]
    H --> M
    G --> N["Alignment status and regional statistics"]
```

- **Common scale.** Map the 2nd and 98th percentiles of V2 inverse depth to 0 and 100 for each photo. The Cividis previews share this scale. A separate NPZ stores H+ metric depth and estimated focal length.
- **Global alignment.** Divide the image into a 24 × 16 grid. Hold out roughly a quarter of the tiles and fit `a × (1/Z) + b` robustly on the remaining valid tiles. P50 measures the typical absolute difference. P90 captures larger discrepancies. Passing requires P50 ≤ 5, P90 ≤ 15, Spearman ρ ≥ 0.85 and sufficient tile coverage and depth range.
- **Regional fusion.** Keep the V2 depth levels on each side of a boundary. Check H+ for edge position, direction and width. A distant edge can qualify. Mark a V2 protection zone or confirm a sky region, then recompute from cached predictions. Existing projects can also display the legacy 100% and 140% presets.

![The same crop of the distant roofline in all four views of SDQH0219](docs/images/roof.jpg)

SDQH0219 has diagnostic status for global alignment. The crop shows how H+ resolves a distant roofline. In SDQH0228, confirming the sky region removed 12 isolated bright spots. [Regional measurements for seven cases](docs/regional-validation.json)

## Video · Temporal inference and lossless export

```mermaid
flowchart TD
    A["MP4 or MOV"] --> B["Check timestamps, orientation and shot boundaries"]
    B --> C["Sample up to 16 frames for a fixed clip-wide scale"]
    C --> D["Run H+ per shot with 4-frame windows and 1-frame overlap"]
    D --> E["Verify and commit segments of up to 96 frames"]
    E --> F["16-bit PNG sequence and frame manifest"]
    F --> G["Cividis MP4 preview"]
    F --> H["Optional FFV1 MKV"]
    F --> I["Optional light deflicker"]
    I --> J["Separate export and synchronized comparison"]
```

Use constant-rate H.264 or HEVC footage at 24, 25 or 50 fps. Both dimensions must be even, up to 4096 × 2160 after orientation. Low-memory mode uses two-frame windows. Resume checks fingerprints for the source, weights and committed frames. Light deflicker estimates foreground fluctuations per shot with a smoothing scale of 2.5 frames and a maximum correction of one depth point per frame.

![First frame of a 4K 25 fps clip and the H+ depth preview](docs/images/video.jpg)

## Validation

| Test | Local results |
| --- | --- |
| [130 photos](docs/photo-validation.json) | All passed the 6192 × 4128, 16-bit output checks. Global alignment passed in 47 cases, remained diagnostic in 81 and was unavailable in 2. |
| [Portrait video and deflicker](docs/video-validation.json) | 361 frames at 1076 × 1926 and 24 fps. No missing or duplicate frames. Every decoded FFV1 pixel matched its PNG in both exports. |
| [Apple Silicon 4K clips](docs/video-validation.json) | 3840 × 2160 at 25 fps for 10 frames and 50 fps for 8 frames. The two-shot 50 fps trial resumed with the first four frames intact. |
| [Windows CUDA build](docs/windows-build.json) | The 0.1.3 test archive passed integrity checks. Hardware inference on the RTX 5080 and RTX PRO 6000 Blackwell is pending. |

Alignment measures agreement between models. Frame rates refer to the source and export formats. The repository contains anonymized statistics and previews. Original recordings and installers remain local.

## Desktop

The desktop test used the upstream example photo to check synchronized zoom and a protected region. The screenshot uses a sample output path.

![HANIS Depth desktop showing a synchronized selection on the source and fused depth map](docs/images/desktop.png)

## Run from source

Install Git, uv, Node.js 24 and npm. Review the model terms below. Initial setup downloads dependencies and about 4.6 GiB of model files. The downloader checks the [SHA-256 manifest](desktop/model-hashes.json). Inference runs offline after setup. Windows requires an NVIDIA driver compatible with CUDA 13.2.

### macOS · Apple Silicon

```bash
git clone --recurse-submodules https://github.com/ROCKCHENWEI/HANIS-Depth.git
cd HANIS-Depth
uv venv --python 3.12 .venv
source .venv/bin/activate
uv pip install -r desktop/requirements-engine.txt
export PYTHONPATH="$PWD/vendor/depth-pro-2/src"
python desktop/fetch_models.py
python web/hanis.py check-models
npm ci --prefix desktop
npm --prefix desktop start
```

### Windows 11 x64 · NVIDIA CUDA

```powershell
git clone --recurse-submodules https://github.com/ROCKCHENWEI/HANIS-Depth.git
Set-Location HANIS-Depth
uv venv --python 3.12 .venv
$env:PYTHONPATH = (Resolve-Path .\vendor\depth-pro-2\src).Path
$Python = ".\.venv\Scripts\python.exe"
uv pip install --python $Python -r desktop/windows/requirements-cuda.txt
& $Python desktop/fetch_models.py
& $Python web/hanis.py --device cuda check-models
npm ci --prefix desktop
npm --prefix desktop start
```

## CLI and tests

Run these commands from the repository root. On Windows, replace `python` with `& $Python`. Use your own `clip.mp4`. Run `resume` after an interruption. Use `assemble` on a completed job to export a deflickered version from the PNGs.

```bash
python web/hanis.py run --input vendor/depth-pro-2/assets/example.jpg --mode regional --project jobs/photo
python web/hanis.py run --input clip.mp4 --project jobs/video --lossless
python web/hanis.py resume --project jobs/video
python web/hanis.py assemble --project jobs/video --deflicker --lossless
```

```bash
python -m unittest discover -s web -p 'test_*.py'
npm --prefix desktop test
```

[Desktop and packaging guide](desktop/README.md) · [Windows hardware checks](desktop/windows/README.md) · [macOS batch processing and alignment](web/HANIS.md) · [Legacy fusion presets](web/融合方案.md)

## License and credits

Original HANIS code is under the MIT License. The pinned Apple Depth Pro 2 submodule retains its upstream software license. The H+ and focal length models are restricted to non-commercial scientific research and academic development. HANIS adapts the H+ output head for tiled computation on MPS and uses the original weights. Depth Anything V2 Large weights are licensed under CC BY-NC 4.0. Third-party dependencies retain their respective licenses.

[MIT](LICENSE) · [Apple software license](https://github.com/apple-aiml-research/ml-depth-pro-2/blob/aa389cbb0b74341664ed663a0966c859905cd6c0/LICENSE) · [Apple model license](https://github.com/apple-aiml-research/ml-depth-pro-2/blob/aa389cbb0b74341664ed663a0966c859905cd6c0/LICENSE_MODEL) · [Depth Anything V2 Large](https://huggingface.co/depth-anything/Depth-Anything-V2-Large-hf) · [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/)

> Apple Machine Learning Research Model is licensed under the Apple Machine Learning Research Model License Agreement.

## Adversarial Review

- Texture and haze can produce misleading edges. Inspect the contours at high zoom and protect the V2 region when necessary.
- The 0–100 scale is specific to each photo or clip. Comparing distances across scenes requires an independent reference.
- One minute of uncompressed 4K50 depth at 16 bits takes about 50 GB. Check free space and segment boundaries on longer jobs. The short-clip tests cover the frame counts listed above.
