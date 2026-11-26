import argparse
import shutil
import subprocess
import sys
from pathlib import Path

DEFAULT_DIR = Path("downloaded_course")


def is_valid_webm(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(4) == b"\x1a\x45\xdf\xa3"
    except OSError:
        return False


def convert_file(src: Path, delete_source: bool, crf: int, preset: str) -> None:
    dst = src.with_suffix(".mp4")
    tmp = src.with_name(src.stem + ".tmp.mp4")

    if dst.exists() and dst.stat().st_size > 0:
        print(f"  -> пропуск (уже есть {dst.name})")
        if delete_source:
            src.unlink(missing_ok=True)
        return

    if not is_valid_webm(src):
        raise RuntimeError("файл не является валидным WebM (битый или HTML)")

    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel", "error",
        "-stats",
        "-i", str(src),
        "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2",
        "-c:v", "libx264",
        "-preset", preset,
        "-crf", str(crf),
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "128k",
        "-movflags", "+faststart",
        str(tmp),
    ]

    try:
        result = subprocess.run(cmd)
        if result.returncode != 0:
            raise RuntimeError(f"ffmpeg завершился с кодом {result.returncode}")
        if not tmp.exists() or tmp.stat().st_size == 0:
            raise RuntimeError("получился пустой .mp4")

        tmp.replace(dst)
        size_mb = dst.stat().st_size / (1024 * 1024)
        print(f"\n  OK -> {dst.name} ({size_mb:.2f} MB)")

        if delete_source:
            src.unlink(missing_ok=True)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description="Конвертация всех .webm в папке курса в .mp4.")
    parser.add_argument("--dir", type=Path, default=DEFAULT_DIR, help="Папка с курсом")
    parser.add_argument("--delete-webm", action="store_true", help="Удалять исходный .webm после конвертации")
    parser.add_argument("--crf", type=int, default=23, help="Качество видео (18..28, меньше = лучше)")
    parser.add_argument("--preset", default="fast", help="Скорость кодирования (ultrafast..slow)")
    args = parser.parse_args()

    if not shutil.which("ffmpeg"):
        print("FFmpeg не найден в PATH. Установи его: winget install Gyan.FFmpeg (и перезапусти терминал).")
        sys.exit(1)

    root = args.dir.resolve()
    if not root.exists():
        print(f"Папка не найдена: {root}")
        sys.exit(1)

    webm_files = sorted(root.rglob("*.webm"))
    print(f"Найдено .webm файлов: {len(webm_files)}\n")

    failed = []
    for idx, webm in enumerate(webm_files, start=1):
        rel = webm.relative_to(root)
        print(f"[{idx}/{len(webm_files)}] {rel}")
        try:
            convert_file(webm, delete_source=args.delete_webm, crf=args.crf, preset=args.preset)
        except Exception as exc:
            print(f"\n  ОШИБКА: {exc}")
            failed.append((rel, str(exc)))

    print("\nГотово.")
    if failed:
        print(f"Ошибки конвертации ({len(failed)}):")
        for rel, err in failed:
            print(f"  - {rel}: {err}")
        sys.exit(2)


if __name__ == "__main__":
    main()
