# ghost-to-textbundle

Converts a [Ghost](https://ghost.org/) notes export (Markdown + images) into [TextBundle](https://textbundle.org/) files suitable for import into [Craft](https://www.craft.do/) on macOS.

## Background

Ghost exports notes as a flat folder of `.md` files with associated images. Craft imports `.textbundle` packages — a folder format that bundles a Markdown file together with its assets and metadata. This script bridges the two.

## Features

- Recursively converts all `.md` files in the input directory, preserving the subfolder hierarchy in the output
- Copies referenced images into each bundle's `assets/` folder and rewrites paths accordingly
- Sanitizes image filenames (removes spaces and parentheses) to maximise compatibility
- Sets alt text to the image filename, matching Craft's own export format
- Skips Ghost image-container notes (`type: Image` in front matter) and removes links to them
- Strips YAML front matter; converts `tags` to `#hashtags` prepended to the document body
- Handles URL-encoded paths, case-insensitive filename matching, and asset filename collisions
- Ignores remote image URLs (leaves them unchanged)
- Prints a summary report with warning details after each run

## Requirements

Python 3.10+ — stdlib only, no dependencies.

## Usage

```bash
python convert_to_textbundle.py [input_dir] [output_dir]
```

| Argument | Default | Description |
|---|---|---|
| `input_dir` | `.` (current directory) | Root folder of your Ghost export |
| `output_dir` | `output/` | Destination for generated `.textbundle` files |

### Example

```bash
python convert_to_textbundle.py "Ghost Notes" "Ghost Notes Output"
```

### Output structure

```
Ghost Notes Output/
  Charts/
    My Chart.textbundle/
      text.markdown
      info.json
      assets/
        image_1.png
  Pages/
    My Page.textbundle/
      ...
```

## Importing into Craft

1. Run the script and copy the output folder to a location accessible from your Mac (e.g. Google Drive)
2. In Craft, use **Import** and select the output folder
3. Craft will recreate the folder hierarchy and resolve all images automatically
