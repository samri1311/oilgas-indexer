"""Collect dated PDF documents from listing pages such as the petroleum ministry's "What's New".

These requests are fetched directly (not in the browser), slowly, one at a time. PDFs go to
data/documents/mopng/, their text beside them, and one row per document into a CSV file.
"""
import csv
import hashlib
import io
import os
import re
from datetime import datetime, timezone
from urllib.parse import unquote, urlparse

import scrapy
from pypdf import PdfReader

LISTING_PAGES = ["https://mopng.gov.in/en/home/whatsnew"]
ALLOWED_HOSTS = {"mopng.gov.in", "www.mopng.gov.in"}
MAX_LISTING_PAGES = 30

DOCUMENTS_DIR = os.path.join("data", "documents")
PDF_DIR = os.path.join(DOCUMENTS_DIR, "mopng")
INDEX_FILE = os.path.join(DOCUMENTS_DIR, "mopng_documents.csv")
COLUMNS = ["date", "title", "url", "pdf_file", "text_file", "characters", "downloaded_at"]

# Used by the settings to space these requests out
DOWNLOAD_SLOT = "documents"


def request_meta(**extra):
    return {
        "no_browser": True,
        "download_slot": DOWNLOAD_SLOT,
        "autothrottle_dont_adjust_delay": True,
        # the browser blocks Scrapy while a page loads, so allow plenty of time
        "download_timeout": 120,
        **extra,
    }


def iso_date(text):
    """The site writes month/day/year."""
    try:
        return datetime.strptime(text.strip(), "%m/%d/%Y").date().isoformat()
    except ValueError:
        return text.strip()


def is_pdf_link(url):
    parsed = urlparse(url)
    return (parsed.hostname or "") in ALLOWED_HOSTS and parsed.path.lower().endswith(".pdf")


def read_rows(response):
    """Rows of the listing table: title in the first cell, date in the last."""
    rows = []
    for row in response.css("table tr"):
        cells = row.css("td")
        if len(cells) < 2:
            continue
        title = " ".join(" ".join(cells[0].css("::text").getall()).split())
        date = iso_date(" ".join(cells[-1].css("::text").getall()))
        for href in row.css("a::attr(href)").getall():
            url = response.urljoin(href.strip())
            if is_pdf_link(url):
                rows.append({"title": title, "date": date, "url": url})
                break
    return rows


class DocumentCollector:
    def __init__(self, logger):
        self.logger = logger
        self.listing_pages = set()
        # A file name can be reused for a new upload, so the date is part of the key
        self.downloaded = set()
        if os.path.exists(INDEX_FILE):
            with open(INDEX_FILE, encoding="utf-8-sig", newline="") as f:
                self.downloaded = {(row["url"], row["date"]) for row in csv.DictReader(f)}

    def start_requests(self):
        for url in LISTING_PAGES:
            yield self.listing_request(url)

    def listing_request(self, url):
        self.listing_pages.add(url)
        return scrapy.Request(url, callback=self.parse_listing, errback=self.failed,
                              meta=request_meta(), priority=10, dont_filter=True)

    def parse_listing(self, response):
        rows = read_rows(response)
        if not rows:
            self.logger.warning(f"No documents found on {response.url}; the page layout may have changed")
        for row in rows:
            if (row["url"], row["date"]) not in self.downloaded:
                yield scrapy.Request(row["url"], callback=self.save_pdf, errback=self.failed,
                                     meta=request_meta(row=row), priority=10, dont_filter=True)
        for href in response.css("ul.pagination a::attr(href)").getall():
            url = response.urljoin(href.strip())
            if ("page=" in url and url not in self.listing_pages
                    and len(self.listing_pages) < MAX_LISTING_PAGES):
                yield self.listing_request(url)

    def save_pdf(self, response):
        row = response.meta["row"]
        if not response.body.startswith(b"%PDF"):
            self.logger.warning(f"Not a PDF, skipped: {response.url}")
            return
        os.makedirs(PDF_DIR, exist_ok=True)
        stem = self.file_stem(row)
        pdf_file = os.path.join(PDF_DIR, stem + ".pdf")
        with open(pdf_file, "wb") as f:
            f.write(response.body)

        text = self.extract_text(response.body, row["url"])
        text_file = ""
        if text:
            text_file = os.path.join(PDF_DIR, stem + ".txt")
            with open(text_file, "w", encoding="utf-8") as f:
                f.write(text)
        else:
            self.logger.info(f"No text in PDF (probably scanned, needs OCR): {pdf_file}")

        self.add_to_index({
            **row,
            "pdf_file": pdf_file,
            "text_file": text_file,
            "characters": len(text),
            "downloaded_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        })
        self.downloaded.add((row["url"], row["date"]))
        self.logger.info(f"📄 Saved document {pdf_file} ({len(text)} characters of text)")

    def file_stem(self, row):
        name = os.path.splitext(unquote(os.path.basename(urlparse(row["url"]).path)))[0]
        name = re.sub(r"[^A-Za-z0-9._()-]+", "_", name).strip("._")[:80] or "document"
        tag = hashlib.sha1(row["url"].encode()).hexdigest()[:6]
        return f"{re.sub(r'[^0-9-]', '', row['date']) or 'undated'}_{name}_{tag}"

    def extract_text(self, body, url):
        try:
            pages = PdfReader(io.BytesIO(body)).pages
            text = "\n".join(page.extract_text() or "" for page in pages)
        except Exception as error:  # damaged or protected PDFs raise many kinds of error
            self.logger.warning(f"Could not read text from {url}: {error}")
            return ""
        # drop characters that cannot be written as UTF-8
        return text.encode("utf-8", "ignore").decode("utf-8").strip()

    def add_to_index(self, entry):
        is_new = not os.path.exists(INDEX_FILE)
        # utf-8-sig lets Excel show non-English titles correctly
        with open(INDEX_FILE, "a", encoding="utf-8-sig" if is_new else "utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=COLUMNS)
            if is_new:
                writer.writeheader()
            writer.writerow(entry)

    def failed(self, failure):
        self.logger.warning(f"Document request failed, will try again next run: {failure.request.url}")
