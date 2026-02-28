#!/usr/bin/env python3
"""
OS Installer Hub (official sources only)

Interactive CLI that lists installer downloads from official vendor sources
(Microsoft, Apple, Linux distributions) and can download selected files.

Notes:
- Some vendors (mainly Microsoft ISO pages) generate temporary links dynamically.
  In those cases this app shows the official download page and direct tools where possible.
"""

from __future__ import annotations

import os
import re
import sys
import plistlib
import textwrap
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Iterable

USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome Safari"
TIMEOUT = 25


@dataclass
class DownloadItem:
    name: str
    url: str
    source: str
    note: str = ""
    language: str | None = None
    kind: str = "file"  # file | page


def fetch_bytes(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return resp.read()


def fetch_text(url: str, encoding: str = "utf-8") -> str:
    data = fetch_bytes(url)
    return data.decode(encoding, errors="replace")


def resolve_redirect(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return resp.geturl()


def sanitize_filename(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._") or "download.bin"


def stream_download(url: str, out_path: str) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp, open(out_path, "wb") as f:
        total = resp.headers.get("Content-Length")
        total_i = int(total) if total and total.isdigit() else None
        downloaded = 0
        while True:
            chunk = resp.read(1024 * 128)
            if not chunk:
                break
            f.write(chunk)
            downloaded += len(chunk)
            if total_i:
                pct = downloaded * 100 / total_i
                print(f"\r  {downloaded/1024/1024:.1f} MB / {total_i/1024/1024:.1f} MB ({pct:.1f}%)", end="", flush=True)
            else:
                print(f"\r  {downloaded/1024/1024:.1f} MB", end="", flush=True)
        print()


def parse_links(base_url: str, html: str, pattern: str) -> list[str]:
    hrefs = re.findall(r'href=["\']([^"\']+)["\']', html, flags=re.IGNORECASE)
    compiled = re.compile(pattern, flags=re.IGNORECASE)
    out = []
    for href in hrefs:
        full = urllib.parse.urljoin(base_url, href)
        if compiled.search(full):
            out.append(full)
    # dedupe preserve order
    dedup = []
    seen = set()
    for u in out:
        if u not in seen:
            dedup.append(u)
            seen.add(u)
    return dedup


def get_windows_items() -> list[DownloadItem]:
    items: list[DownloadItem] = []

    # Official pages (ISO links are often generated dynamically per session)
    items.extend([
        DownloadItem(
            name="Windows 11 (official download page)",
            url="https://www.microsoft.com/software-download/windows11",
            source="Microsoft",
            note="ISO links are generated dynamically by Microsoft on this page.",
            kind="page",
        ),
        DownloadItem(
            name="Windows 10 (official download page)",
            url="https://www.microsoft.com/software-download/windows10",
            source="Microsoft",
            note="ISO links are generated dynamically by Microsoft on this page.",
            kind="page",
        ),
    ])

    # Direct tools via Microsoft fwlinks (official)
    fwlinks = {
        "Windows 11 Installation Assistant": "https://go.microsoft.com/fwlink/?linkid=2171764",
        "Windows 11 Media Creation Tool": "https://go.microsoft.com/fwlink/?linkid=2156295",
        "Windows 10 Media Creation Tool": "https://go.microsoft.com/fwlink/?LinkId=691209",
    }
    for name, fw in fwlinks.items():
        try:
            final = resolve_redirect(fw)
            items.append(DownloadItem(name=name, url=final, source="Microsoft", note="Resolved from official go.microsoft.com link"))
        except Exception:
            items.append(DownloadItem(name=name, url=fw, source="Microsoft", note="Official link (resolve failed right now)"))

    return items


def get_ubuntu_items(limit: int = 12) -> list[DownloadItem]:
    url = "https://releases.ubuntu.com/"
    html = fetch_text(url)
    rel_dirs = parse_links(url, html, r"https://releases\.ubuntu\.com/[0-9]{2}\.[0-9]{2}(?:\.[0-9])?/")

    items: list[DownloadItem] = []
    for rel in rel_dirs[:6]:
        try:
            rel_html = fetch_text(rel)
        except Exception:
            continue
        iso_links = parse_links(rel, rel_html, r"\.iso$")
        for iso in iso_links:
            fname = iso.rsplit("/", 1)[-1]
            items.append(DownloadItem(name=f"Ubuntu {fname}", url=iso, source="Canonical (Ubuntu)"))
            if len(items) >= limit:
                return items
    return items


def get_debian_items(limit: int = 10) -> list[DownloadItem]:
    base = "https://cdimage.debian.org/debian-cd/current/amd64/iso-cd/"
    html = fetch_text(base)
    iso_links = parse_links(base, html, r"\.iso$")
    return [
        DownloadItem(name=f"Debian {u.rsplit('/',1)[-1]}", url=u, source="Debian")
        for u in iso_links[:limit]
    ]


def get_fedora_items(limit: int = 12) -> list[DownloadItem]:
    base = "https://download.fedoraproject.org/pub/fedora/linux/releases/"
    html = fetch_text(base)
    rel_dirs = parse_links(base, html, r"/releases/[0-9]+/")

    items: list[DownloadItem] = []
    for rel in reversed(rel_dirs[-6:]):
        workstation = urllib.parse.urljoin(rel, "Workstation/x86_64/iso/")
        try:
            w_html = fetch_text(workstation)
        except Exception:
            continue
        isos = parse_links(workstation, w_html, r"\.iso$")
        for iso in isos:
            items.append(DownloadItem(name=f"Fedora {iso.rsplit('/',1)[-1]}", url=iso, source="Fedora Project"))
            if len(items) >= limit:
                return items
    return items


def get_linux_items() -> list[DownloadItem]:
    items: list[DownloadItem] = []
    for getter in (get_ubuntu_items, get_debian_items, get_fedora_items):
        try:
            items.extend(getter())
        except Exception as e:
            items.append(DownloadItem(name=f"{getter.__name__} (error)", url="", source="Linux", note=str(e), kind="page"))
    return items


def get_macos_items(limit: int = 12) -> list[DownloadItem]:
    # Official Apple software catalog (contains InstallAssistant.pkg packages)
    catalog_url = (
        "https://swscan.apple.com/content/catalogs/others/"
        "index-14-13-12-10.16-10.15-10.14-10.13-10.12-10.11-10.10-10.9-"
        "mountainlion-lion-snowleopard-leopard.merged-1.sucatalog"
    )

    data = fetch_bytes(catalog_url)
    pl = plistlib.loads(data)
    products = pl.get("Products", {})
    items: list[DownloadItem] = []

    for pid, info in products.items():
        pkgs = info.get("Packages", [])
        post_date = info.get("PostDate")
        post_txt = ""
        if isinstance(post_date, datetime):
            post_txt = post_date.strftime("%Y-%m-%d")
        for pkg in pkgs:
            purl = pkg.get("URL", "")
            if "InstallAssistant.pkg" in purl:
                name = f"macOS InstallAssistant ({pid})"
                note = f"Apple Software Update catalog; post date: {post_txt}" if post_txt else "Apple Software Update catalog"
                items.append(DownloadItem(name=name, url=purl, source="Apple", note=note))
                break

    # sort newest first by post date in note if present (best-effort)
    def key_fn(it: DownloadItem) -> str:
        m = re.search(r"(\d{4}-\d{2}-\d{2})", it.note)
        return m.group(1) if m else "0000-00-00"

    items.sort(key=key_fn, reverse=True)
    return items[:limit]


def get_office_items() -> list[DownloadItem]:
    items: list[DownloadItem] = []

    # ODT landing + try scraping direct official binary URL
    odt_page = "https://www.microsoft.com/en-us/download/details.aspx?id=49117"
    items.append(DownloadItem(name="Office Deployment Tool (official page)", url=odt_page, source="Microsoft", kind="page"))

    try:
        html = fetch_text(odt_page)
        links = parse_links(odt_page, html, r"download\.microsoft\.com/.+officedeploymenttool.+\.exe")
        if links:
            items.append(DownloadItem(name="Office Deployment Tool (direct EXE)", url=links[0], source="Microsoft"))
    except Exception:
        pass

    items.append(
        DownloadItem(
            name="Microsoft 365 Apps language docs",
            url="https://learn.microsoft.com/deployoffice/overview-deploying-languages-microsoft-365-apps",
            source="Microsoft",
            kind="page",
            note="Official language deployment guidance.",
        )
    )

    return items


def print_items(items: list[DownloadItem]) -> None:
    if not items:
        print("Žiadne položky sa nepodarilo načítať.")
        return

    for i, item in enumerate(items, start=1):
        print(f"[{i}] {item.name}")
        print(f"    URL: {item.url or '-'}")
        print(f"    Zdroj: {item.source}")
        if item.note:
            print(f"    Poznámka: {item.note}")


def choose(items: list[DownloadItem]) -> DownloadItem | None:
    if not items:
        return None
    raw = input("\nZadaj číslo položky na stiahnutie/otvorenie (Enter = späť): ").strip()
    if not raw:
        return None
    if not raw.isdigit():
        print("Neplatná voľba.")
        return None
    idx = int(raw) - 1
    if idx < 0 or idx >= len(items):
        print("Neplatné číslo.")
        return None
    return items[idx]


def do_download_or_show(item: DownloadItem) -> None:
    if item.kind == "page":
        print("\nToto je oficiálna stránka, nie priamy súbor:")
        print(item.url)
        return

    default_name = sanitize_filename(item.url.rsplit("/", 1)[-1] or item.name)
    target = input(f"Cieľový súbor [{default_name}]: ").strip() or default_name
    target = os.path.abspath(target)
    print(f"\nSťahujem do: {target}")
    try:
        stream_download(item.url, target)
        print("Hotovo ✅")
    except urllib.error.HTTPError as e:
        print(f"HTTP chyba: {e}")
    except urllib.error.URLError as e:
        print(f"Sieťová chyba: {e}")
    except Exception as e:
        print(f"Chyba: {e}")


def menu_choice() -> str:
    print("\n=== OS Installer Hub (Official Sources) ===")
    print("1) Windows (Microsoft)")
    print("2) macOS (Apple)")
    print("3) Linux (Ubuntu/Debian/Fedora)")
    print("4) Microsoft Office")
    print("5) Koniec")
    return input("Voľba: ").strip()


def run_category(title: str, getter: Callable[[], list[DownloadItem]]) -> None:
    print(f"\n--- {title} ---")
    try:
        items = getter()
    except Exception as e:
        print(f"Nepodarilo sa načítať dáta: {e}")
        return

    print_items(items)
    chosen = choose(items)
    if chosen:
        do_download_or_show(chosen)


def main() -> int:
    print(textwrap.dedent(
        """
        Oficiálne zdroje iba:
        - Microsoft (Windows/Office)
        - Apple (macOS)
        - Linux distribúcie (Ubuntu, Debian, Fedora)
        """
    ).strip())

    while True:
        c = menu_choice()
        if c == "1":
            run_category("Windows", get_windows_items)
        elif c == "2":
            run_category("macOS", get_macos_items)
        elif c == "3":
            run_category("Linux", get_linux_items)
        elif c == "4":
            run_category("Microsoft Office", get_office_items)
        elif c == "5":
            print("Koniec.")
            return 0
        else:
            print("Neznáma voľba.")


if __name__ == "__main__":
    raise SystemExit(main())
