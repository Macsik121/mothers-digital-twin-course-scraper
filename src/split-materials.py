import argparse
import re
import shutil
import sys
from pathlib import Path

DEFAULT_SRC_DIR = Path("downloaded_course")
DEFAULT_OUT_DIR = Path("sorted_course")

DOC_EXTENSIONS = {
    ".pdf", ".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls", ".rtf",
}
VIDEO_EXTENSIONS = {
    ".mp4", ".webm", ".mkv", ".mov", ".avi",
}
IGNORED_SUFFIXES = {".part", ".crdownload"}
IGNORED_NAMES = {"external_links.txt"}


def format_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    if size_bytes < 1024 * 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.2f} MB"
    return f"{size_bytes / (1024 * 1024 * 1024):.2f} GB"


def is_ignored(path: Path) -> bool:
    if path.name in IGNORED_NAMES:
        return True
    if path.suffix.lower() in IGNORED_SUFFIXES or path.name.lower().endswith(".tmp.mp4"):
        return True
    if "_tmp_downloads" in path.parts:
        return True
    return False


def build_flat_name(src_file: Path) -> str:
    """Формирует имя для плоского режима с префиксом модуля, чтобы сохранить порядок."""
    parent_name = src_file.parent.name
    m = re.match(r"^(\d{2})_", parent_name)
    if m:
        return f"M{m.group(1)}_{src_file.name}"
    return src_file.name


def resolve_flat_target(target_dir: Path, src_file: Path) -> Path:
    """Подбирает путь в плоской папке, не затирая разные файлы с одинаковыми именами."""
    base_name = build_flat_name(src_file)
    candidate = target_dir / base_name
    src_size = src_file.stat().st_size

    if not candidate.exists() or candidate.stat().st_size == src_size:
        return candidate

    stem = candidate.stem
    suffix = candidate.suffix
    counter = 2
    while True:
        alt = target_dir / f"{stem}_{counter}{suffix}"
        if not alt.exists() or alt.stat().st_size == src_size:
            return alt
        counter += 1


def copy_item(src: Path, dst: Path) -> tuple[bool, int]:
    """Копирует файл, если его ещё нет или размер отличается. Возвращает (copied, bytes)."""
    size = src.stat().st_size
    if dst.exists() and dst.stat().st_size == size:
        return False, size

    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return True, size


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Разделение PDF/документов и видео в отдельную папку без изменения исходного курса."
    )
    parser.add_argument("--dir", type=Path, default=DEFAULT_SRC_DIR, help="Исходная папка с курсом")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_DIR, help="Папка для разделённых файлов")
    parser.add_argument(
        "--docs-only",
        action="store_true",
        help="Вынести только документы (PDF и др.), видео не копировать",
    )
    parser.add_argument(
        "--flat",
        action="store_true",
        help="Сложить файлы в плоские папки без подпапок модулей",
    )
    args = parser.parse_args()

    src_root = args.dir.resolve()
    out_root = args.out.resolve()

    if not src_root.exists():
        print(f"Исходная папка не найдена: {src_root}")
        sys.exit(1)

    if out_root == src_root or out_root.is_relative_to(src_root):
        print("Ошибка: папка назначения (--out) не должна находиться внутри исходной папки (--dir).")
        sys.exit(1)

    docs_root = out_root / "documents"
    videos_root = out_root / "videos"

    stats = {
        "docs_copied": 0,
        "docs_skipped": 0,
        "docs_bytes": 0,
        "videos_copied": 0,
        "videos_skipped": 0,
        "videos_bytes": 0,
        "other": 0,
    }

    files = sorted(p for p in src_root.rglob("*") if p.is_file() and not is_ignored(p))
    print(f"Источник (без изменений): {src_root}")
    print(f"Назначение:               {out_root}")
    print(f"Режим:                    {'только документы' if args.docs_only else 'документы + видео'}, "
          f"{'плоские папки' if args.flat else 'с сохранением модулей'}\n")

    for src_file in files:
        ext = src_file.suffix.lower()
        rel_path = src_file.relative_to(src_root)

        if ext in DOC_EXTENSIONS:
            dst = (
                resolve_flat_target(docs_root, src_file)
                if args.flat
                else docs_root / rel_path
            )
            copied, size = copy_item(src_file, dst)
            stats["docs_bytes"] += size
            if copied:
                stats["docs_copied"] += 1
                print(f"  [DOC]   {dst.relative_to(out_root)} ({format_size(size)})")
            else:
                stats["docs_skipped"] += 1

        elif ext in VIDEO_EXTENSIONS:
            if args.docs_only:
                continue
            dst = (
                resolve_flat_target(videos_root, src_file)
                if args.flat
                else videos_root / rel_path
            )
            copied, size = copy_item(src_file, dst)
            stats["videos_bytes"] += size
            if copied:
                stats["videos_copied"] += 1
                print(f"  [VIDEO] {dst.relative_to(out_root)} ({format_size(size)})")
            else:
                stats["videos_skipped"] += 1

        else:
            stats["other"] += 1

    print("\n" + "=" * 60)
    print(f"Документы: скопировано {stats['docs_copied']}, пропущено (уже есть) {stats['docs_skipped']} "
          f"({format_size(stats['docs_bytes'])})")
    if not args.docs_only:
        print(f"Видео:     скопировано {stats['videos_copied']}, пропущено (уже есть) {stats['videos_skipped']} "
              f"({format_size(stats['videos_bytes'])})")
    if stats["other"]:
        print(f"Прочих файлов пропущено: {stats['other']}")
    print(f"Итоговая папка: {out_root}")
    print("=" * 60)


if __name__ == "__main__":
    main()
