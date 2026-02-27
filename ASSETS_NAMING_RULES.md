# Naming Rules for Originals

This document defines the naming convention for all files and folders located within `originals` directories. These rules ensure consistency across the asset library.

## General Principles

**Allowed characters:** only lowercase letters (`a`–`z`) and hyphens (`-`). No other characters are permitted.

1.  **Lowercase Only**: All characters must be lowercase. No uppercase letters are allowed.
2.  **No Spaces**: Spaces are strictly prohibited. Replace every space with a single dash (`-`).
3.  **No Underscores**: Underscores (`_`) are not allowed. Replace them with a single dash (`-`).
4.  **No Commas, Ampersands, or Other Special Characters**: Only letters and hyphens are allowed. Commas (`,`), ampersands (`&`), and any other characters are forbidden. Use the letter `n` where they stand for “and” (e.g. `&` → `n`). Examples: `rain & wet` → `rain-n-wet`, `brass, gold mesh` → `brass-n-gold-mesh`.
5.  **No Postfixes or Trailing Numbers**: Remove all versioning, iteration numbers, or IDs at the end of the name. This includes:
    *   Numbers in parentheses: e.g., `(1)`, `(2)`
    *   Trailing sequences: e.g., `_0001`, `-0002`
    *   Version tags: e.g., `-v2`, `_v1`
6.  **Hyphenated Separation**: Use a single dash (`-`) to separate words. Avoid double dashes (`--`).

---

## Examples

### Folders
| Original Name | Correct Name |
| :--- | :--- |
| `Action Props` | `action-props` |
| `EXTERIOR` | `exterior` |
| `TEXTURE SPHERES` | `texture-spheres` |
| `video-v2` | `video` |

### Files
| Original Name | Correct Name |
| :--- | :--- |
| `Active Lifestyle.png` | `active-lifestyle.png` |
| `EXT_CAMERA_PAN_RIGHT.mp4` | `ext-camera-pan-right.mp4` |
| `Sea_0001.png` | `sea.png` |
| `pale dusk (2).png` | `pale-dusk.png` |
| `business Formal (1).png` | `business-formal.png` |
| `INT_sky_to_Source.mp4` | `int-sky-to-source.mp4` |
| `rain & wet.png` | `rain-n-wet.png` |
| `brass, gold mesh.png` | `brass-n-gold-mesh.png` |

---

## Application
These rules apply recursively to all content inside any folder named `originals`. When renaming, ensure no duplicate names are created after removing postfixes.
