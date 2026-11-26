import argparse
import re
import sys
from pathlib import Path

DEFAULT_CDP_URL = "http://127.0.0.1:9222"
DEFAULT_OUTPUT_ROOT = Path("downloaded_course")

WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

HTML_MARKERS = (b"<!doctype", b"<html", b"<head", b"<body", b"<script", b"<!--")


def sanitize_name(name: str, max_len: int = 110) -> str:
    name = name.replace('"', "'")
    name = re.sub(r'[<>:/\\|?*\x00-\x1f]', " ", name)
    name = re.sub(r"\s+", " ", name).strip(" .")

    if len(name) > max_len:
        cut = name[:max_len].rsplit(" ", 1)[0]
        name = (cut if len(cut) > max_len // 2 else name[:max_len]).rstrip(" .,-_")

    if not name or name.upper() in WINDOWS_RESERVED:
        name = f"_{name or 'file'}"
    return name


def format_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.2f} MB"


def inspect_file(path: Path) -> tuple[str, str]:
    ext = path.suffix.lower()
    if ext in (".part", ".crdownload"):
        return "BROKEN", "незавершённая загрузка"

    try:
        size = path.stat().st_size
    except OSError as exc:
        return "BROKEN", f"не удалось прочитать: {exc}"

    if size == 0:
        return "BROKEN", "пустой файл (0 B)"

    with open(path, "rb") as f:
        head = f.read(4096)
        if size > 4096:
            f.seek(max(0, size - 4096))
            tail = f.read(4096)
        else:
            tail = head

    stripped = head.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if any(stripped.startswith(m) for m in HTML_MARKERS) or b"<html" in stripped[:512]:
        return "BROKEN", f"внутри HTML вместо {ext} ({format_size(size)})"

    if ext == ".pdf":
        if b"%PDF-" not in head[:1024]:
            return "BROKEN", f"нет PDF-заголовка ({format_size(size)})"
        if b"%%EOF" not in tail:
            return "BROKEN", f"PDF обрезан — нет %%EOF ({format_size(size)})"
        if size < 5 * 1024:
            return "WARN", f"валидный, но очень маленький PDF ({format_size(size)})"
        return "OK", format_size(size)

    if ext in (".webm", ".mkv"):
        if not head.startswith(b"\x1a\x45\xdf\xa3"):
            return "BROKEN", f"нет EBML-заголовка WebM/MKV ({format_size(size)})"
        if size < 100 * 1024:
            return "WARN", f"подозрительно маленькое видео ({format_size(size)})"
        return "OK", format_size(size)

    if ext in (".mp4", ".mov"):
        if b"ftyp" not in head[:32]:
            return "BROKEN", f"нет заголовка MP4/MOV ({format_size(size)})"
        if size < 100 * 1024:
            return "WARN", f"подозрительно маленькое видео ({format_size(size)})"
        return "OK", format_size(size)

    if ext == ".avi":
        if not (head.startswith(b"RIFF") and head[8:12] == b"AVI "):
            return "BROKEN", f"некорректный AVI-заголовок ({format_size(size)})"
        return "OK", format_size(size)

    if ext in (".zip", ".docx", ".pptx", ".xlsx"):
        if not head.startswith(b"PK\x03\x04"):
            return "BROKEN", f"некорректный ZIP/Office-заголовок ({format_size(size)})"
        return "OK", format_size(size)

    if ext == ".bin":
        return "WARN", f"неизвестное расширение .bin ({format_size(size)})"

    if size < 1024:
        return "WARN", f"слишком маленький файл ({format_size(size)})"

    return "OK", format_size(size)


def fetch_expected_from_chrome(cdp_url: str) -> dict | None:
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("Playwright не установлен — перехожу в локальный режим (--offline).")
        return None

    try:
        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp(cdp_url)
            course_frame = None
            for context in browser.contexts:
                for page in context.pages:
                    for frame in page.frames:
                        try:
                            if frame.locator("#elements .element[type='book']").count() > 0:
                                course_frame = frame
                                break
                        except PlaywrightError:
                            continue
                    if course_frame:
                        break
                if course_frame:
                    break

            if not course_frame:
                print("В Chrome не найдена страница курса (#elements) — проверяю только локальные файлы.\n")
                return None

            return course_frame.evaluate(
                """() => {
                    const clean = (s) => (s || "").replace(/\\s+/g, " ").trim();
                    const courseTitle = clean(document.querySelector(".content-header h1")?.textContent) || "course";
                    const items = [];
                    document.querySelectorAll("#elements .module").forEach((mod, modIdx) => {
                        const modName = clean(mod.querySelector(".module-name span:last-child")?.textContent) || `Module_${modIdx + 1}`;
                        mod.querySelectorAll(".element[type='book']").forEach((el, elIdx) => {
                            const link = el.querySelector(".name a");
                            if (!link) return;
                            items.push({
                                module_idx: modIdx + 1,
                                module_name: modName,
                                item_idx: elIdx + 1,
                                title: clean(link.textContent),
                                subtype: el.getAttribute("subtype") || "",
                            });
                        });
                    });
                    return { courseTitle, items };
                }"""
            )
    except Exception as exc:
        print(f"Не удалось подключиться к Chrome ({exc}) — проверяю только локальные файлы.\n")
        return None


def find_matching_files(target_dir: Path, base_name: str) -> list[Path]:
    if not target_dir.exists():
        return []
    return [p for p in target_dir.iterdir() if p.is_file() and p.stem == base_name]


def print_report(
    total: int,
    ok_count: int,
    ext_links: int,
    missing: list[str],
    broken: list[tuple[Path, str]],
    warnings: list[tuple[Path, str]],
    base_dir: Path,
    clean: bool,
) -> int:
    def rel(p: Path) -> str:
        try:
            return str(p.relative_to(base_dir))
        except ValueError:
            return str(p)

    print("=" * 60)
    print(f"Валидных файлов:    {ok_count} / {total}")
    if ext_links:
        print(f"Внешних ссылок:     {ext_links}")
    print(f"Отсутствуют:        {len(missing)}")
    print(f"Битые / пустые:     {len(broken)}")
    print(f"Предупреждения:     {len(warnings)}")
    print("=" * 60)

    if missing:
        print("\n[ОТСУТСТВУЮТ]:")
        for m in missing:
            print(f"  - {m}")

    if broken:
        print("\n[БИТЫЕ / ПУСТЫЕ]:")
        for p, reason in broken:
            print(f"  - {rel(p)} -> {reason}")
        if clean:
            print("\nУдаляю битые файлы (--clean)...")
            for p, _ in broken:
                try:
                    p.unlink(missing_ok=True)
                    print(f"  удалён: {rel(p)}")
                except OSError as exc:
                    print(f"  не удалось удалить {rel(p)}: {exc}")
        else:
            print("\nДля удаления битых файлов запусти проверку с флагом --clean.")

    if warnings:
        print("\n[ПРЕДУПРЕЖДЕНИЯ]:")
        for p, reason in warnings:
            print(f"  - {rel(p)} -> {reason}")

    return 0 if (not missing and not broken) else 2


def verify_online(course_data: dict, output_root: Path, clean: bool) -> int:
    course_title = sanitize_name(course_data["courseTitle"], max_len=60)
    course_dir = (output_root / course_title).resolve()
    items = course_data["items"]

    print(f"Курс: {course_data['courseTitle']}")
    print(f"Папка: {course_dir}")
    print(f"Ожидается материалов по странице курса: {len(items)}\n")

    ok_count = 0
    ext_links = 0
    missing = []
    broken = []
    warnings = []
    checked_paths = set()

    for idx, item in enumerate(items, start=1):
        if item["subtype"].startswith("rn-"):
            ext_links += 1
            continue

        mod_folder = f"{item['module_idx']:02d}_{sanitize_name(item['module_name'], max_len=65)}"
        target_dir = course_dir / mod_folder
        base_name = f"{item['item_idx']:02d}_{sanitize_name(item['title'], max_len=110)}"
        label = f"[{idx}/{len(items)}] {mod_folder} / {item['title']}"

        matches = find_matching_files(target_dir, base_name)
        if not matches:
            missing.append(label)
            continue

        has_valid = False
        for file_path in matches:
            checked_paths.add(file_path.resolve())
            status, reason = inspect_file(file_path)
            if status == "OK":
                has_valid = True
            elif status == "WARN":
                warnings.append((file_path, reason))
                has_valid = True
            else:
                broken.append((file_path, reason))

        if has_valid:
            ok_count += 1

    if course_dir.exists():
        for p in course_dir.rglob("*"):
            if not p.is_file() or p.resolve() in checked_paths or p.name == "external_links.txt":
                continue
            if p.suffix.lower() in (".part", ".crdownload"):
                broken.append((p, "незавершённая загрузка"))

    return print_report(
        total=len(items) - ext_links,
        ok_count=ok_count,
        ext_links=ext_links,
        missing=missing,
        broken=broken,
        warnings=warnings,
        base_dir=course_dir,
        clean=clean,
    )


def verify_offline(root_dir: Path, clean: bool) -> int:
    root_dir = root_dir.resolve()
    if not root_dir.exists():
        print(f"Папка не найдена: {root_dir}")
        return 1

    files = [
        p for p in sorted(root_dir.rglob("*"))
        if p.is_file() and p.name != "external_links.txt"
    ]
    print(f"Локальная проверка папки: {root_dir}")
    print(f"Найдено файлов на диске: {len(files)}\n")

    ok_count = 0
    broken = []
    warnings = []

    for p in files:
        status, reason = inspect_file(p)
        if status == "OK":
            ok_count += 1
        elif status == "WARN":
            warnings.append((p, reason))
        else:
            broken.append((p, reason))

    return print_report(
        total=len(files),
        ok_count=ok_count,
        ext_links=0,
        missing=[],
        broken=broken,
        warnings=warnings,
        base_dir=root_dir,
        clean=clean,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Проверка скачанных материалов курса.")
    parser.add_argument("--offline", action="store_true", help="Не подключаться к Chrome")
    parser.add_argument("--clean", action="store_true", help="Удалить битые/пустые файлы")
    parser.add_argument("--dir", type=Path, default=DEFAULT_OUTPUT_ROOT, help="Папка с курсом")
    parser.add_argument("--cdp", default=DEFAULT_CDP_URL, help="Адрес CDP Chrome")
    args = parser.parse_args()

    if args.offline:
        sys.exit(verify_offline(args.dir, clean=args.clean))

    course_data = fetch_expected_from_chrome(args.cdp)
    if course_data:
        sys.exit(verify_online(course_data, output_root=args.dir, clean=args.clean))
    sys.exit(verify_offline(args.dir, clean=args.clean))


if __name__ == "__main__":
    main()
