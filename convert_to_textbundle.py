#!/usr/bin/env python3
"""Convert a folder of Markdown files (with subfolders) into .textbundle files."""

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import unquote

INFO_JSON = {"version": 2, "type": "net.daringfireball.markdown"}

# Matches ![alt](path) — handles one level of balanced parens in the URL
# e.g. ./Media/image%20(1).png  — the (1) is balanced and must be included
_URL_BALANCED = r'[^()]*(?:\([^()]*\)[^()]*)*'
IMG_MD_RE = re.compile(r'!\[([^\]]*)\]\((' + _URL_BALANCED + r')\)')
# Matches <img src="path"> or <img src='path'>
IMG_HTML_RE = re.compile(r'<img\b[^>]*\bsrc=["\']([^"\']+)["\'][^>]*>', re.IGNORECASE)

# Single-backtick spans that contain at least one newline (Capacities multiline inline code)
INLINE_MULTILINE_CODE_RE = re.compile(r'(?<!`)`(?!`)((?:[^`]*\n)+[^`]*)`(?!`)')
_FENCE_OPEN_RE = re.compile(r'^(`{3,}|~{3,})')


def escape_leading_hashtags(text: str) -> str:
    """Escape # that opens a hashtag at the start of a line, skipping fenced code blocks."""
    result = []
    in_fence = False
    fence_marker = ''
    for line in text.split('\n'):
        if not in_fence:
            m = _FENCE_OPEN_RE.match(line)
            if m:
                in_fence = True
                fence_marker = m.group(1)
                result.append(line)
            else:
                result.append(re.sub(r'^(#\w)', r'\\\1', line))
        else:
            result.append(line)
            if re.match(r'^' + re.escape(fence_marker) + r'\s*$', line):
                in_fence = False
                fence_marker = ''
    return '\n'.join(result)

# Front matter type field — used to detect image-container notes
_FM_TYPE_RE = re.compile(r"^type:\s*['\"]?(\w+)['\"]?", re.MULTILINE)
# Matches plain [text](path) links (not image embeds)
LINK_MD_RE = re.compile(r'(?<!!)\[([^\]]*)\]\((' + _URL_BALANCED + r')\)')

IMAGE_EXTENSIONS = frozenset({
    '.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg',
    '.bmp', '.tiff', '.tif', '.ico', '.avif', '.heic', '.heif',
})


def is_image_container(md_file: Path) -> bool:
    """Return True if this .md file is a Ghost image-container note (type: Image in front matter)."""
    try:
        header = md_file.read_text(encoding='utf-8', errors='replace')[:512]
    except OSError:
        return False
    m = _FM_TYPE_RE.search(header)
    return m is not None and m.group(1).lower() == 'image'


def is_task(md_file: Path) -> bool:
    """Return True if this .md file is a Task note (type: Task in front matter)."""
    try:
        header = md_file.read_text(encoding='utf-8', errors='replace')[:512]
    except OSError:
        return False
    m = _FM_TYPE_RE.search(header)
    return m is not None and m.group(1).lower() == 'task'


def build_tasks_bundle(task_files: list[Path], output_dir: Path, warnings: list[str]) -> None:
    """Collect all Task notes into a single Tasks.textbundle in the output root."""
    _completed_re = re.compile(r'^completed:\s*(?!null)(\S+)', re.MULTILINE)
    _title_re = re.compile(r"^title:\s*['\"]?(.+?)['\"]?\s*$", re.MULTILINE)

    lines = ['# Tasks', '']
    for md_file in sorted(task_files):
        try:
            text = md_file.read_text(encoding='utf-8', errors='replace')
        except OSError as e:
            warnings.append(f'  [ERROR] {md_file}: {e}')
            continue

        end = text.find('\n---', 3)
        fm = text[3:end] if text.startswith('---') and end != -1 else ''

        m = _title_re.search(fm)
        title = m.group(1).strip() if m else md_file.stem
        done = bool(_completed_re.search(fm))
        checkbox = 'x' if done else ' '
        lines.append(f'- [{checkbox}] {title}')

    bundle_dir = output_dir / 'Tasks.textbundle'
    bundle_dir.mkdir(parents=True, exist_ok=True)
    (bundle_dir / 'assets').mkdir(exist_ok=True)
    (bundle_dir / 'text.markdown').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    (bundle_dir / 'info.json').write_text(json.dumps(INFO_JSON, indent=2), encoding='utf-8')


def is_remote(path: str) -> bool:
    return path.startswith(('http://', 'https://', 'ftp://', '//'))


def is_data_uri(path: str) -> bool:
    return path.startswith('data:')


def bundle_path(output_dir: Path, rel_path: Path) -> Path:
    """Mirror the input subfolder structure: notes/intro.md → output/notes/intro.textbundle."""
    return output_dir / rel_path.parent / (rel_path.stem + '.textbundle')


def unique_bundle_path(candidate: Path) -> Path:
    if not candidate.exists():
        return candidate
    base = candidate.parent / candidate.stem
    counter = 1
    while True:
        new_path = candidate.parent / f"{base.name}_{counter}.textbundle"
        if not new_path.exists():
            return new_path
        counter += 1


def sanitize_filename(name: str) -> str:
    """Remove spaces and parentheses from a filename, collapsing runs of underscores."""
    stem, ext = os.path.splitext(name)
    sanitized = re.sub(r'[\s()]+', '_', stem)   # spaces & parens → _
    sanitized = re.sub(r'_+', '_', sanitized)    # collapse runs
    sanitized = sanitized.strip('_')             # trim leading/trailing
    return sanitized + ext


def disambiguate_asset_name(existing: dict[str, Path], filename: str, src: Path) -> str:
    """Return a unique asset filename, adding a short hash suffix if there's a collision."""
    if filename not in existing:
        return filename
    # Check if it's literally the same file (resolved)
    if existing[filename].resolve() == src.resolve():
        return filename
    # Disambiguate with a 6-char hash of the source path
    h = hashlib.md5(str(src).encode()).hexdigest()[:6]
    stem, ext = os.path.splitext(filename)
    new_name = f"{stem}_{h}{ext}"
    # Recursive check in case even that collides (extremely unlikely)
    if new_name in existing and existing[new_name].resolve() != src.resolve():
        counter = 1
        while f"{stem}_{h}_{counter}{ext}" in existing:
            counter += 1
        new_name = f"{stem}_{h}_{counter}{ext}"
    return new_name


def resolve_image(ref_path: str, md_file: Path) -> Path | None:
    """Resolve a local image/file reference relative to the markdown file."""
    # Strip query strings / fragments, then URL-decode (e.g. %20 -> space)
    clean = unquote(ref_path.split('?')[0].split('#')[0])
    candidate = (md_file.parent / clean).resolve()
    # Case-insensitive fallback for macOS-style paths on case-sensitive FS
    if not candidate.exists():
        # Try case-insensitive search in the parent dir
        try:
            target_name = candidate.name.lower()
            for entry in candidate.parent.iterdir():
                if entry.name.lower() == target_name:
                    return entry.resolve()
        except (OSError, PermissionError):
            pass
        return None
    # Warn on broken symlinks
    if candidate.is_symlink() and not candidate.exists():
        return None
    return candidate


def strip_front_matter(text: str) -> tuple[str, list[str], str, str, str]:
    """Remove YAML front matter and return (remaining_text, tags, title, type, url).

    Handles both inline tags: [a, b, c] and null/empty lists.
    """
    if not text.startswith('---'):
        return text, [], '', '', ''
    end = text.find('\n---', 3)
    if end == -1:
        return text, [], '', '', ''
    fm = text[3:end]
    remaining = text[end + 4:].lstrip('\n')

    tags: list[str] = []
    m = re.search(r'^tags:\s*\[([^\]]*)\]', fm, re.MULTILINE)
    if m:
        inner = m.group(1).strip()
        if inner:
            tags = [t.strip().strip('\'"') for t in inner.split(',') if t.strip()]

    title = ''
    m = re.search(r"^title:\s*['\"]?(.+?)['\"]?\s*$", fm, re.MULTILINE)
    if m:
        title = m.group(1).strip()

    note_type = ''
    m = re.search(r"^type:\s*['\"]?(\w+)['\"]?", fm, re.MULTILINE)
    if m:
        note_type = m.group(1)

    url = ''
    m = re.search(r'^url:\s*(\S+)', fm, re.MULTILINE)
    if m:
        url = m.group(1).strip()

    return remaining, tags, title, note_type, url


def process_md_file(
    md_file: Path,
    bundle_dir: Path,
    warnings: list[str],
) -> None:
    assets_dir = bundle_dir / 'assets'
    assets_dir.mkdir(parents=True, exist_ok=True)

    text = md_file.read_text(encoding='utf-8', errors='replace')

    # Strip front matter; prepend title heading then hashtags before the body
    text, tags, title, note_type, url = strip_front_matter(text)
    if title:
        # Body always has a matching H1 — remove it to avoid duplication
        text = re.sub(r'^# [^\n]*\n?', '', text, count=1)

    prefix = ''
    if title:
        prefix += f'# {title}\n\n'
    if tags:
        prefix += 'Tags: ' + ' '.join(f'#{t}' for t in tags) + '\n\n'
    if note_type == 'Weblink' and url:
        prefix += f'[{title}]({url})\n\n'
    text = prefix + text

    # asset_map: asset filename -> source Path (to detect collisions)
    asset_map: dict[str, Path] = {}
    # ref_map: original reference string -> new reference string
    ref_map: dict[str, str] = {}

    def register_asset(ref_path: str) -> str | None:
        """Return the new asset reference or None if the ref should be left unchanged.

        Only copies actual image files; skips .md files and other non-image targets.
        """
        if is_remote(ref_path) or is_data_uri(ref_path):
            return None
        ext = os.path.splitext(ref_path.split('?')[0])[1].lower()
        if ext not in IMAGE_EXTENSIONS:
            return None
        src = resolve_image(ref_path, md_file)
        if src is None:
            warnings.append(f"  [MISSING] {md_file}: cannot resolve '{ref_path}'")
            return None
        filename = sanitize_filename(src.name)
        asset_name = disambiguate_asset_name(asset_map, filename, src)
        if asset_name not in asset_map:
            asset_map[asset_name] = src
            shutil.copy2(src, assets_dir / asset_name)
        return f'assets/{asset_name}'

    # ---- rewrite ![alt](path) ----
    def replace_img_md(m: re.Match) -> str:
        alt, path = m.group(1), m.group(2)
        if path in ref_map:
            new_path = ref_map[path]
        else:
            new_path = register_asset(path)
            ref_map[path] = new_path  # None means leave unchanged
        if new_path is None:
            return m.group(0)
        # Alt text = bare filename, matching Craft's own export format
        new_alt = new_path.split('/')[-1]
        return f'![{new_alt}]({new_path})'

    text = IMG_MD_RE.sub(replace_img_md, text)

    # ---- rewrite <img src="path"> ----
    def replace_img_html(m: re.Match) -> str:
        path = m.group(1)
        if path in ref_map:
            new_path = ref_map[path]
        else:
            new_path = register_asset(path)
            ref_map[path] = new_path
        if new_path is None:
            return m.group(0)
        return m.group(0).replace(path, new_path)

    text = IMG_HTML_RE.sub(replace_img_html, text)

    # ---- remove links whose target is an image-container note ----
    def remove_container_link(m: re.Match) -> str:
        path = m.group(2)
        if is_remote(path) or is_data_uri(path):
            return m.group(0)
        clean = unquote(path.split('?')[0].split('#')[0])
        if not clean.endswith('.md'):
            return m.group(0)
        target = (md_file.parent / clean).resolve()
        if target.exists() and is_image_container(target):
            return ''
        return m.group(0)

    text = LINK_MD_RE.sub(remove_container_link, text)
    # Drop lines that are now entirely whitespace due to link removal
    text = re.sub(r'^ +$', '', text, flags=re.MULTILINE)

    # Convert Capacities multiline inline code to fenced blocks
    text = INLINE_MULTILINE_CODE_RE.sub(
        lambda m: f'```\n{m.group(1)}\n```', text
    )

    # Escape hashtags at the start of a line in the body (would be parsed as headings)
    text = escape_leading_hashtags(text)

    # Write text.markdown and info.json (Craft expects .markdown, not .md)
    (bundle_dir / 'text.markdown').write_text(text, encoding='utf-8')
    (bundle_dir / 'info.json').write_text(
        json.dumps(INFO_JSON, indent=2), encoding='utf-8'
    )


def convert(input_dir: Path, output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)

    all_md = sorted(input_dir.rglob('*.md'))
    task_files = [f for f in all_md if is_task(f)]
    task_set = set(task_files)
    md_files = [f for f in all_md if not is_image_container(f) and f not in task_set]
    skipped_containers = len(all_md) - len(md_files) - len(task_files)
    total = len(md_files)
    created = 0
    warnings: list[str] = []

    if task_files:
        build_tasks_bundle(task_files, output_dir, warnings)
        created += 1

    for md_file in md_files:
        rel = md_file.relative_to(input_dir)
        candidate = bundle_path(output_dir, rel)
        bundle_dir = unique_bundle_path(candidate)

        if bundle_dir != candidate:
            warnings.append(f"  [COLLISION] '{candidate}' already existed; using '{bundle_dir.name}'")

        try:
            process_md_file(md_file, bundle_dir, warnings)
            created += 1
        except Exception as exc:
            warnings.append(f"  [ERROR] {md_file}: {exc}")

    # Summary
    print(f"\n{'='*50}")
    print(f"Conversion complete")
    print(f"  Markdown files found : {total} ({skipped_containers} image-container notes skipped, {len(task_files)} tasks collected)")
    print(f"  Bundles created      : {created}")
    print(f"  Warnings             : {len(warnings)}")
    if warnings:
        print("\nWarnings:")
        for w in warnings:
            print(w)
    print('='*50)


def main() -> None:
    parser = argparse.ArgumentParser(
        description='Convert Markdown + images to .textbundle files for Craft.'
    )
    parser.add_argument(
        'input_dir',
        nargs='?',
        default='.',
        help='Input directory containing .md files (default: current directory)',
    )
    parser.add_argument(
        'output_dir',
        nargs='?',
        default='output',
        help='Output directory for .textbundle files (default: output/)',
    )
    args = parser.parse_args()

    input_dir = Path(args.input_dir).resolve()
    output_dir = Path(args.output_dir).resolve()

    if not input_dir.is_dir():
        print(f"Error: input directory '{input_dir}' does not exist.", file=sys.stderr)
        sys.exit(1)

    # Guard: don't let output be inside input to avoid recursive discovery
    try:
        output_dir.relative_to(input_dir)
        # If we get here, output is inside input — warn but continue (rglob won't pick up .textbundle)
        print(
            f"Warning: output directory is inside the input directory. "
            f".textbundle files won't be scanned, but be careful.",
            file=sys.stderr,
        )
    except ValueError:
        pass  # output is outside input — fine

    print(f"Input : {input_dir}")
    print(f"Output: {output_dir}")
    convert(input_dir, output_dir)


if __name__ == '__main__':
    main()
