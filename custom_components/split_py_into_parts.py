#!/usr/bin/env python3
# split_py_into_gpt_chunks.py

from __future__ import annotations

import re
from pathlib import Path
from datetime import datetime

# --- НАСТРОЙКИ ---
OUTPUT_DIR_NAME = "parser_output"
INDEX_NAME = "_index.md"

# Лимит на размер одного чанка (в символах). Под GPT обычно удобно 60k–120k.
# Если грузишь в веб-UI, 80k часто нормально. Если API и большой контекст, можно больше.
MAX_CHARS_PER_CHUNK = 80_000

# Папки, которые обычно не надо трогать
SKIP_DIRS = {
    ".git", "__pycache__", ".venv", "venv", "env", ".mypy_cache", ".pytest_cache",
    "node_modules", "dist", "build", ".idea", ".vscode", OUTPUT_DIR_NAME
}


def is_in_skipped_dir(rel_path: Path) -> bool:
    return any(part in SKIP_DIRS for part in rel_path.parts)


def read_text_best_effort(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return path.read_text(encoding="utf-8", errors="replace")


def make_file_block(rel: str, content: str) -> str:
    # Markdown-обёртка: чтобы в чанке был понятный разделитель и код-блок
    # (да, код в md, потому что людям нравится страдать красиво)
    return (
        f"\n\n"
        f"---\n"
        f"## FILE: `{rel}`\n"
        f"```python\n"
        f"{content.rstrip()}\n"
        f"```\n"
    )


def main() -> int:
    root = Path.cwd().resolve()
    self_path = Path(__file__).resolve()

    out_dir = root / OUTPUT_DIR_NAME
    out_dir.mkdir(parents=True, exist_ok=True)

    # Собираем список файлов
    py_files: list[Path] = []
    for p in root.rglob("*.py"):
        p = p.resolve()
        if p == self_path:
            continue
        rel = p.relative_to(root)
        if is_in_skipped_dir(rel):
            continue
        py_files.append(p)

    py_files.sort(key=lambda x: x.as_posix())

    # Делаем чанки
    chunks: list[str] = []
    chunk_files: list[list[str]] = []  # какие файлы в каждом чанке
    current = ""
    current_files: list[str] = []

    def flush_chunk():
        nonlocal current, current_files
        if current.strip():
            chunks.append(current)
            chunk_files.append(current_files)
        current = ""
        current_files = []

    header_common = (
        f"# GPT Code Chunk\n\n"
        f"- Root: `{root.as_posix()}`\n"
        f"- Generated: `{datetime.now().isoformat(timespec='seconds')}`\n"
        f"- Max chars per chunk: `{MAX_CHARS_PER_CHUNK}`\n"
    )

    for file_path in py_files:
        rel = file_path.relative_to(root).as_posix()
        content = read_text_best_effort(file_path)

        block = make_file_block(rel, content)

        # Если текущий чанк пустой, начнём с шапки
        if not current:
            current = header_common

        # Если один файл сам по себе больше лимита:
        # кладём его в отдельный чанк (он может превышать лимит, но иначе никак).
        if len(block) > MAX_CHARS_PER_CHUNK:
            flush_chunk()
            huge = header_common + "\n\n" + f"> NOTE: single file exceeds chunk limit.\n" + block
            chunks.append(huge)
            chunk_files.append([rel])
            continue

        # Если не влезает в текущий чанк, закрываем текущий и начинаем новый
        if len(current) + len(block) > MAX_CHARS_PER_CHUNK:
            flush_chunk()
            current = header_common

        current += block
        current_files.append(rel)

    flush_chunk()

    # Пишем чанки в файлы
    written_chunk_paths: list[str] = []
    for i, text in enumerate(chunks, start=1):
        chunk_name = f"chunk_{i:03d}.md"
        (out_dir / chunk_name).write_text(text, encoding="utf-8")
        written_chunk_paths.append(chunk_name)

    # Индекс: файл -> чанк
    file_to_chunk: dict[str, list[str]] = {}
    for i, files in enumerate(chunk_files, start=1):
        chunk_name = f"chunk_{i:03d}.md"
        for f in files:
            file_to_chunk.setdefault(f, []).append(chunk_name)

    index_lines: list[str] = []
    index_lines.append("# Index\n\n")
    index_lines.append(f"- Root: `{root.as_posix()}`\n")
    index_lines.append(f"- Generated: `{datetime.now().isoformat(timespec='seconds')}`\n")
    index_lines.append(f"- Output: `{OUTPUT_DIR_NAME}/`\n")
    index_lines.append(f"- Chunk size limit (chars): `{MAX_CHARS_PER_CHUNK}`\n\n")

    index_lines.append("## Chunks\n\n")
    for c in written_chunk_paths:
        # доп. инфа: сколько файлов внутри
        nfiles = 0
        for files in chunk_files:
            # chunk_files индексируется по порядку, но проще напрямую:
            pass
        # вычислим по номеру
        idx = int(re.search(r"chunk_(\d+)\.md", c).group(1)) - 1
        nfiles = len(chunk_files[idx])
        index_lines.append(f"- `{c}` ({nfiles} files)\n")

    index_lines.append("\n## File → Chunk\n\n")
    index_lines.append("| File | Chunk(s) |\n")
    index_lines.append("|---|---|\n")
    for f in sorted(file_to_chunk.keys()):
        chunks_md = "<br>".join(f"`{c}`" for c in file_to_chunk[f])
        index_lines.append(f"| `{f}` | {chunks_md} |\n")

    (out_dir / INDEX_NAME).write_text("".join(index_lines), encoding="utf-8")

    print(f"Done. Found {len(py_files)} files, wrote {len(chunks)} chunks to '{OUTPUT_DIR_NAME}/' and '{INDEX_NAME}'.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())