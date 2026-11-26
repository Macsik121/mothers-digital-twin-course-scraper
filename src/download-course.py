import argparse
import re
import shutil
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urljoin, urlparse, urlsplit, urlunsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

DEFAULT_CDP_URL = "http://127.0.0.1:9222"
DEFAULT_OUTPUT_ROOT = Path("downloaded_course")

RESOLVE_TIMEOUT_SEC = 18.0
DOWNLOAD_START_TIMEOUT_SEC = 20.0
DOWNLOAD_STALL_TIMEOUT_SEC = 90.0

FILE_EXTENSIONS = {
    ".pdf", ".webm", ".mp4", ".mkv", ".mov", ".avi",
    ".mp3", ".pptx", ".ppt", ".docx", ".doc", ".xlsx", ".xls", ".zip", ".rar",
}

CONTENT_TYPE_TO_EXT = {
    "application/pdf": ".pdf",
    "video/webm": ".webm",
    "video/mp4": ".mp4",
    "video/x-matroska": ".mkv",
    "video/quicktime": ".mov",
    "video/x-msvideo": ".avi",
    "audio/mpeg": ".mp3",
}

WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

HTML_MARKERS = (b"<!doctype", b"<html", b"<head", b"<body", b"<script", b"<meta")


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


def ext_from_url(url: str) -> str:
    path = urlparse(url).path
    suffix = Path(unquote(path)).suffix.lower()
    return suffix if suffix in FILE_EXTENSIONS else ""


def ext_from_headers(headers: dict) -> str:
    ctype = (headers.get("content-type") or "").split(";")[0].strip().lower()
    if ctype in CONTENT_TYPE_TO_EXT:
        return CONTENT_TYPE_TO_EXT[ctype]
    if ctype.startswith("video/"):
        sub = ctype.split("/", 1)[1]
        if sub.isalnum():
            return f".{sub}"

    cdisp = headers.get("content-disposition") or ""
    m = re.search(r"filename\*?=(?:UTF-8''|\"?)([^\";]+)", cdisp, re.IGNORECASE)
    if m:
        suffix = Path(unquote(m.group(1).strip(' "\''))).suffix.lower()
        if suffix in FILE_EXTENSIONS:
            return suffix
    return ""


def normalize_url(url: str) -> str:
    parts = urlsplit(url)
    clean_path = quote(unquote(parts.path), safe="/:@!$&'()*+,;=-._~")
    return urlunsplit((parts.scheme, parts.netloc, clean_path, parts.query, parts.fragment))


def decode_redirect_target(redirect_url: str, base_url: str) -> tuple[str | None, str]:
    """Извлекает прямой URL файла из redirect.asp?url=... (UTF-8 или Windows-1251)."""
    query = urlparse(redirect_url).query
    for enc, err_mode in (("utf-8", "strict"), ("cp1251", "strict"), ("cp1251", "replace")):
        try:
            qs = parse_qs(query, encoding=enc, errors=err_mode)
        except UnicodeDecodeError:
            continue
        raw_list = qs.get("url")
        if not raw_list:
            continue
        target = raw_list[0].strip()
        if not target:
            continue
        full_url = normalize_url(urljoin(base_url, target))
        ext = ext_from_url(full_url)
        if ext:
            return full_url, ext
    return None, ""


def validate_file(path: Path, expected_ext: str | None = None) -> tuple[bool, str]:
    """Проверяет, что скачан реальный документ/видео, а не HTML-заглушка или пустой файл."""
    ext = (expected_ext or path.suffix).lower()
    if ext in (".part", ".crdownload"):
        return False, "незавершённая загрузка"

    try:
        size = path.stat().st_size
    except OSError as exc:
        return False, f"ошибка чтения: {exc}"

    if size == 0:
        return False, "пустой файл (0 B)"

    with open(path, "rb") as f:
        head = f.read(1024)
        if size > 4096:
            f.seek(max(0, size - 4096))
            tail = f.read(4096)
        else:
            tail = head

    stripped = head.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if any(stripped.startswith(m) for m in HTML_MARKERS) or b"<html" in stripped[:512]:
        snippet = head[:120].decode("cp1251", errors="replace").replace("\r", " ").replace("\n", " ")
        return False, f"внутри HTML вместо {ext} ({format_size(size)}): {snippet}"

    if ext == ".pdf":
        if b"%PDF-" not in head:
            return False, f"нет PDF-заголовка ({format_size(size)})"
        if b"%%EOF" not in tail:
            return False, f"PDF обрезан — нет %%EOF ({format_size(size)})"
    elif ext in (".webm", ".mkv"):
        if not head.startswith(b"\x1a\x45\xdf\xa3"):
            return False, f"нет заголовка WebM/MKV ({format_size(size)})"
    elif ext in (".mp4", ".mov"):
        if b"ftyp" not in head[:32]:
            return False, f"нет заголовка MP4/MOV ({format_size(size)})"
    elif ext == ".avi":
        if not (head.startswith(b"RIFF") and head[8:12] == b"AVI "):
            return False, f"некорректный AVI ({format_size(size)})"
    elif ext in (".zip", ".docx", ".pptx", ".xlsx"):
        if not head.startswith(b"PK\x03\x04"):
            return False, f"некорректный ZIP/Office ({format_size(size)})"

    return True, format_size(size)


def find_course_frame(browser):
    for context in browser.contexts:
        for page in context.pages:
            for frame in page.frames:
                try:
                    if frame.locator("#elements .element[type='book']").count() > 0:
                        return context, page, frame
                except PlaywrightError:
                    continue
    return None, None, None


def extract_course_items(frame) -> dict:
    return frame.evaluate(
        """() => {
            const clean = (s) => (s || "").replace(/\\s+/g, " ").trim();
            const courseTitle = clean(document.querySelector(".content-header h1")?.textContent) || "course";
            const html = document.documentElement.innerHTML;
            const orderMatch = html.match(/orderId=(\\{[0-9A-Fa-f-]+\\})/i);
            const orderId = orderMatch ? orderMatch[1] : "";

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
                        elid: el.getAttribute("elid") || "",
                        subtype: el.getAttribute("subtype") || "",
                    });
                });
            });
            return { courseTitle, orderId, items };
        }"""
    )


def resolve_media_url(context, worker_page, viewer_url: str) -> tuple[str | None, str]:
    captured = {"url": None, "ext": ""}
    popups = []
    redirect_seen = {"done": False, "url": None}

    def handle_route(route):
        url = route.request.url
        ext = ext_from_url(url)
        if ext and "redirect.asp" not in url.lower() and "viewer.html" not in url.lower():
            if not captured["url"]:
                captured["url"] = url
                captured["ext"] = ext
            try:
                route.abort()
            except PlaywrightError:
                pass
            return
        try:
            route.continue_()
        except PlaywrightError:
            pass

    def handle_response(resp):
        if captured["url"]:
            return
        headers = {k.lower(): v for k, v in resp.headers.items()}
        status = resp.status

        if 300 <= status < 400 and "location" in headers:
            loc_url = urljoin(resp.url, headers["location"])
            ext = ext_from_url(loc_url)
            if ext and "redirect.asp" not in loc_url.lower():
                captured["url"] = loc_url
                captured["ext"] = ext
                return

        if "redirect.asp" in resp.url.lower() and status == 200:
            redirect_seen["done"] = True
            redirect_seen["url"] = resp.url
            return

        if status in (200, 206):
            if "text/html" in headers.get("content-type", "").lower():
                return
            ext = ext_from_headers(headers) or ext_from_url(resp.url)
            if ext and "redirect.asp" not in resp.url.lower():
                captured["url"] = resp.url
                captured["ext"] = ext

    def handle_new_page(new_page):
        if new_page is not worker_page:
            popups.append(new_page)

    worker_page.route("**/*", handle_route)
    worker_page.on("response", handle_response)
    context.on("page", handle_new_page)

    try:
        try:
            worker_page.goto(viewer_url, wait_until="domcontentloaded", timeout=25000)
        except PlaywrightError:
            pass

        deadline = time.monotonic() + RESOLVE_TIMEOUT_SEC
        redirect_wait_until = None

        while not captured["url"] and time.monotonic() < deadline:
            for pop in list(popups):
                try:
                    pop_url = pop.url
                    ext = ext_from_url(pop_url)
                    if ext and "redirect.asp" not in pop_url.lower():
                        captured["url"] = pop_url
                        captured["ext"] = ext
                        break
                except PlaywrightError:
                    pass
            if captured["url"]:
                break

            if redirect_seen["done"]:
                if redirect_wait_until is None:
                    redirect_wait_until = time.monotonic() + 1.2
                elif time.monotonic() >= redirect_wait_until:
                    for frame in worker_page.frames:
                        if "redirect.asp" in frame.url.lower():
                            try:
                                html = frame.content()
                                m = re.search(
                                    r"""(?:https?://[^"'<>\\\s]+|/close/store/[^"'<>\\\s]+)\.(?:webm|mp4|mkv|pdf)""",
                                    html,
                                    re.IGNORECASE,
                                )
                                if m:
                                    found = normalize_url(urljoin(frame.url, m.group(0)))
                                    captured["url"] = found
                                    captured["ext"] = ext_from_url(found)
                                    break
                            except PlaywrightError:
                                pass
                    if not captured["url"] and redirect_seen["url"]:
                        target_url, target_ext = decode_redirect_target(redirect_seen["url"], viewer_url)
                        if target_url:
                            captured["url"] = target_url
                            captured["ext"] = target_ext
                    break

            worker_page.wait_for_timeout(200)

        if not captured["url"]:
            iframe = worker_page.locator("iframe#viewer")
            if iframe.count() > 0:
                src = iframe.first.get_attribute("src") or ""
                if src:
                    full_src = urljoin(viewer_url, src)
                    qs = parse_qs(urlparse(full_src).query)
                    if "file" in qs and qs["file"]:
                        file_url = normalize_url(urljoin(full_src, qs["file"][0]))
                        captured["url"] = file_url
                        captured["ext"] = ext_from_url(file_url)
                    elif "redirect.asp" in full_src.lower():
                        target_url, target_ext = decode_redirect_target(full_src, viewer_url)
                        if target_url:
                            captured["url"] = target_url
                            captured["ext"] = target_ext
    finally:
        worker_page.remove_listener("response", handle_response)
        context.remove_listener("page", handle_new_page)
        try:
            worker_page.unroute("**/*", handle_route)
        except PlaywrightError:
            pass
        for pop in popups:
            try:
                if not pop.is_closed():
                    pop.close()
            except PlaywrightError:
                pass

    return captured["url"], captured["ext"]


def move_with_retry(src: Path, dst: Path) -> None:
    for attempt in range(10):
        try:
            if dst.exists():
                dst.unlink()
            shutil.move(str(src), str(dst))
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.25)


def download_via_chrome(
    cdp,
    worker_page,
    course_frame,
    tmp_dir: Path,
    file_url: str,
    target_dir: Path,
    base_name: str,
    hint_ext: str,
) -> Path:
    state = {
        "guid": None,
        "suggested": "",
        "url": file_url,
        "received": 0,
        "total": 0,
        "status": "waiting",
        "last_activity": time.monotonic(),
    }

    def on_begin(event):
        if state["guid"] is None:
            state["guid"] = event.get("guid")
            state["suggested"] = event.get("suggestedFilename") or ""
            state["url"] = event.get("url") or file_url
            state["status"] = "inProgress"
            state["last_activity"] = time.monotonic()

    def on_progress(event):
        if state["guid"] and event.get("guid") != state["guid"]:
            return
        if state["guid"] is None:
            state["guid"] = event.get("guid")
        rx = event.get("receivedBytes", 0)
        if rx != state["received"]:
            state["received"] = rx
            state["last_activity"] = time.monotonic()
        state["total"] = event.get("totalBytes", 0)
        st = event.get("state")
        if st:
            state["status"] = st

    cdp.on("Browser.downloadWillBegin", on_begin)
    cdp.on("Browser.downloadProgress", on_progress)

    try:
        eval_target = (
            worker_page
            if urlparse(worker_page.url).netloc == urlparse(file_url).netloc
            else course_frame
        )
        eval_target.evaluate(
            """(url) => {
                const a = document.createElement("a");
                a.href = url;
                a.setAttribute("download", "");
                document.body.appendChild(a);
                a.click();
                a.remove();
            }""",
            file_url,
        )

        start_deadline = time.monotonic() + DOWNLOAD_START_TIMEOUT_SEC
        last_print = 0.0

        while True:
            worker_page.wait_for_timeout(200)
            now = time.monotonic()

            if state["status"] == "waiting":
                if now > start_deadline:
                    raise RuntimeError("Chrome не начал скачивание файла за отведённое время")
                continue

            if state["status"] == "inProgress":
                if now - last_print >= 0.4:
                    rx_str = format_size(state["received"])
                    if state["total"] > 0:
                        tot_str = format_size(state["total"])
                        print(f"\r    Скачивание: {rx_str} / {tot_str}   ", end="", flush=True)
                    else:
                        print(f"\r    Скачивание: {rx_str}   ", end="", flush=True)
                    last_print = now

                if now - state["last_activity"] > DOWNLOAD_STALL_TIMEOUT_SEC:
                    if state["guid"]:
                        try:
                            cdp.send("Browser.cancelDownload", {"guid": state["guid"]})
                        except PlaywrightError:
                            pass
                    raise RuntimeError("Загрузка зависла (нет данных более 90 сек)")
                continue

            if state["status"] == "completed":
                break

            if state["status"] == "canceled":
                raise RuntimeError("Загрузка была отменена браузером")

        if last_print > 0:
            print("\r", end="")

        downloaded_file = tmp_dir / state["guid"]
        for _ in range(20):
            if downloaded_file.exists():
                break
            time.sleep(0.1)

        if not downloaded_file.exists():
            raise RuntimeError("Скачанный файл не найден во временной папке")

        sugg_ext = Path(state["suggested"]).suffix.lower()
        ext = (
            hint_ext
            or (sugg_ext if sugg_ext in FILE_EXTENSIONS else "")
            or ext_from_url(state["url"])
            or ".bin"
        )

        ok, reason = validate_file(downloaded_file, ext)
        if not ok:
            downloaded_file.unlink(missing_ok=True)
            raise RuntimeError(reason)

        final_path = target_dir / f"{base_name}{ext}"
        move_with_retry(downloaded_file, final_path)

        print(f"    OK -> {final_path.name} ({format_size(final_path.stat().st_size)})          ")
        return final_path

    finally:
        cdp.remove_listener("Browser.downloadWillBegin", on_begin)
        cdp.remove_listener("Browser.downloadProgress", on_progress)


def find_valid_existing(target_dir: Path, base_name: str) -> Path | None:
    """Возвращает существующий валидный файл (PDF/WebM/MP4), а битые заглушки удаляет."""
    for p in target_dir.iterdir():
        if not p.is_file() or p.stem != base_name:
            continue
        ok, reason = validate_file(p)
        if ok:
            return p
        print(f"    Удаляю битый файл {p.name} ({reason})")
        p.unlink(missing_ok=True)
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description="Скачивание материалов курса (PDF и видео) через Chrome CDP.")
    parser.add_argument("--dir", type=Path, default=DEFAULT_OUTPUT_ROOT, help="Корневая папка сохранения")
    parser.add_argument("--cdp", default=DEFAULT_CDP_URL, help="Адрес CDP Chrome")
    args = parser.parse_args()

    with sync_playwright() as p:
        print(f"Подключаюсь к Chrome по {args.cdp}...")
        try:
            browser = p.chromium.connect_over_cdp(args.cdp)
        except Exception as exc:
            print(f"Не удалось подключиться к Chrome: {exc}")
            sys.exit(1)

        context, course_page, course_frame = find_course_frame(browser)
        if not course_frame:
            print("Не найдена открытая страница курса (#elements). Открой страницу курса в Chrome и повтори запуск.")
            sys.exit(1)

        data = extract_course_items(course_frame)
        course_title = sanitize_name(data["courseTitle"], max_len=60)
        order_id = data["orderId"]
        items = data["items"]
        base_frame_url = course_frame.url

        if not order_id:
            print("Не удалось найти orderId на странице курса.")
            sys.exit(1)

        print(f"Курс: {data['courseTitle']}")
        print(f"Найдено материалов (PDF/видео): {len(items)}\n")

        course_dir = (args.dir / course_title).resolve()
        tmp_dir = course_dir / "_tmp_downloads"
        tmp_dir.mkdir(parents=True, exist_ok=True)

        cdp = browser.new_browser_cdp_session()
        cdp.send(
            "Browser.setDownloadBehavior",
            {
                "behavior": "allowAndName",
                "downloadPath": str(tmp_dir),
                "eventsEnabled": True,
            },
        )

        worker_page = context.new_page()
        failed = []
        external_links = []

        try:
            for idx, item in enumerate(items, start=1):
                mod_folder = f"{item['module_idx']:02d}_{sanitize_name(item['module_name'], max_len=65)}"
                target_dir = course_dir / mod_folder
                target_dir.mkdir(parents=True, exist_ok=True)

                base_name = f"{item['item_idx']:02d}_{sanitize_name(item['title'], max_len=110)}"
                prefix = f"[{idx}/{len(items)}] {item['title'][:75]}"

                subtype = item["subtype"]
                if subtype.startswith("rn-"):
                    ext_url = subtype[3:]
                    print(f"{prefix} -> внешняя ссылка: {ext_url}")
                    external_links.append(f"{mod_folder} | {item['title']} | {ext_url}")
                    continue

                existing = find_valid_existing(target_dir, base_name)
                if existing:
                    print(f"{prefix} -> пропуск (уже есть: {existing.name})")
                    continue

                viewer_url = urljoin(
                    base_frame_url,
                    f"viewer.asp?id={item['elid']}&orderId={order_id}&mode={subtype}",
                )
                print(f"{prefix}...")

                try:
                    file_url, hint_ext = resolve_media_url(context, worker_page, viewer_url)
                    if not file_url:
                        raise RuntimeError("Не удалось перехватить ссылку на файл за отведённое время")

                    download_via_chrome(
                        cdp=cdp,
                        worker_page=worker_page,
                        course_frame=course_frame,
                        tmp_dir=tmp_dir,
                        file_url=file_url,
                        target_dir=target_dir,
                        base_name=base_name,
                        hint_ext=hint_ext,
                    )
                except Exception as exc:
                    print(f"\n    ОШИБКА: {exc}")
                    failed.append((item["module_name"], item["title"], str(exc)))
                finally:
                    try:
                        worker_page.goto("about:blank", wait_until="commit", timeout=5000)
                    except PlaywrightError:
                        pass
        finally:
            try:
                cdp.send("Browser.setDownloadBehavior", {"behavior": "default"})
            except PlaywrightError:
                pass
            try:
                worker_page.close()
            except PlaywrightError:
                pass
            shutil.rmtree(tmp_dir, ignore_errors=True)

        if external_links:
            links_file = course_dir / "external_links.txt"
            links_file.write_text("\n".join(external_links), encoding="utf-8")
            print(f"\nВнешние ссылки сохранены в: {links_file}")

        print(f"\nГотово. Папка: {course_dir}")
        if failed:
            print(f"Не удалось скачать ({len(failed)}):")
            for mod, title, err in failed:
                print(f"  - [{mod}] {title}: {err}")
            sys.exit(2)


if __name__ == "__main__":
    main()
