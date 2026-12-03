"""Offline compatibility checks for the existing FM browser and PDF runtime."""

import io
import os
from pathlib import Path

import pdftotext
import pyheif
from camoufox.sync_api import Camoufox
from lxml import etree
from playwright.sync_api import sync_playwright


cache = Path(os.environ["HOME"]) / ".cache" / "camoufox"
cache.parent.mkdir(parents=True, exist_ok=True)
cache.symlink_to("/opt/camoufox", target_is_directory=True)

xml = '<!DOCTYPE root [<!ENTITY greeting "hello">]><root>&greeting;</root>'
assert etree.fromstring(xml.encode()).text == "hello"
print("lxml internal entity: PASS; bundled libxml2:", etree.LIBXML_VERSION, flush=True)
print("pyheif native import: PASS", pyheif.__version__, flush=True)


def check_page(page):
    page.set_content("<html><title>libxml2 smoke</title><body>FM PDF smoke</body></html>")
    assert page.title() == "libxml2 smoke"
    assert page.evaluate("xml => new DOMParser().parseFromString(xml, 'application/xml').documentElement.textContent", xml) == "hello"


with sync_playwright() as playwright:
    browser = playwright.chromium.launch(executable_path="/usr/bin/chromium", headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
    page = browser.new_page()
    check_page(page)
    pdf = page.pdf()
    text = "".join(pdftotext.PDF(io.BytesIO(pdf)))
    assert "FM PDF smoke" in text
    browser.close()
print("Chromium HTML/XML, PDF generation, Poppler extraction: PASS", flush=True)

# Exercise the installed browser without downloading a fingerprint model.
binaries = list(Path("/opt/camoufox/browsers").rglob("camoufox"))
assert len(binaries) == 1, binaries
with Camoufox(from_options={"executable_path": str(binaries[0]), "headless": True}) as browser:
    page = browser.new_page(no_viewport=True)
    check_page(page)
print("Camoufox startup and HTML/XML: PASS", flush=True)
