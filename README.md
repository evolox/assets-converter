# Resource converter

Recursively finds `originals` folders and converts **images** to WebP via ImageMagick and **videos** to MP4 via ffmpeg. Settings are stacked from `settings.json` (base next to the script; overrides per path).

**Keep these files together:**
- `convert.py`
- `pyproject.toml`
- `settings.json` (required; base settings)

**System:** ImageMagick must be installed (`magick` in PATH). ffmpeg must also be installed (`ffmpeg` in PATH, or discoverable via Homebrew on macOS).

**Run:**
```bash
uv run convert.py [root_path]
```
No argument = current directory. Optional: `--workers N`.

## settings.json configuration

The converter is driven by `settings.json`. The **base** file must be next to `convert.py`. Subdirectories can have their own `settings.json` to override settings for that subtree.

### Default configuration (used in this repo)
```json
{
  "InputImageFormats": ["png", "jpg", "jpeg", "gif", "bmp", "tiff", "tif"],
  "ImageQuality": 90,
  "InputVideoFormats": ["mp4", "mov", "m4v", "avi", "webm"],
  "VideoQuality": 20,
  "KeepAudio": false,
  "KeepMetadata": false,
  "IdealSize": null
}
```

### Full configuration example
```json
{
  "InputImageFormats": ["png", "jpg"],
  "ImageQuality": 85,
  "InputVideoFormats": ["mp4", "mov"],
  "VideoQuality": 24,
  "KeepAudio": true,
  "KeepMetadata": true,
  "IdealSize": "1920x1080"
}
```

---

### Parameters reference

**Required** in the base `settings.json`:
- `ImageQuality`, `VideoQuality`, `InputImageFormats`, `InputVideoFormats`, `KeepAudio`, `KeepMetadata`, `IdealSize`.

#### Image settings
- **`InputImageFormats`**: array of extensions to process (without dots).
- **`ImageQuality`**: WebP quality (1–100). Recommended: 80–90.
- **`IdealSize`**: target resolution, e.g., `"1726x2234"`. 
  - Set to `null` to keep original resolution.
  - If set: resizes with Lanczos filter so the **smaller** side fills the target (`^`), then center-crops to exact size and lightly sharpens.

#### Video settings
- **`InputVideoFormats`**: array of extensions to process.
- **`VideoQuality`**: CRF value for ffmpeg (0–51). Recommended: 18–28.
- **`KeepAudio`**: boolean. If `false`, audio is stripped (`-an`).
- **`IdealSize`**: same as for images; set to `null` to keep original resolution. If set, enables center-crop resizing.

#### Metadata settings
- **`KeepMetadata`**: boolean.
  - If `false`, strips all metadata and adds AlphaRender comment/tags.
  - If `true`, preserves original metadata.

All code comments, console output, and this README are intentionally kept in English.
