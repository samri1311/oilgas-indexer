"""Tests for the ministry document collection. They use no network."""
import csv
import io
import logging
import os
import tempfile
import unittest

from pypdf import PdfWriter
from scrapy.http import HtmlResponse, Request, Response

from oilgas_indexer import documents
from oilgas_indexer.middlewares import SmartSeleniumMiddleware
from oilgas_indexer.spiders.ind_spider import OilGasSpider

LISTING = "https://mopng.gov.in/en/home/whatsnew"
TABLE = """<table>
<tr><th>Title</th><th>Download/Details</th><th>Date On</th></tr>
<tr><td>Gas  circular</td><td><a href="/files/Whatsnew/Circular.pdf">PDF</a></td><td>12/04/2026</td></tr>
<tr><td>Elsewhere</td><td><a href="https://other.example/a.pdf">PDF</a></td><td>10/23/2026</td></tr>
</table>
<ul class="pagination"><li><a href="">1</a></li><li><a href="/en/home/whatsnew?page=2">2</a></li>
<li><a href="/en/home/whatsnew?page=2">Next</a></li></ul>"""


def listing(url=LISTING):
    return HtmlResponse(url, body=TABLE, encoding="utf-8", request=Request(url))


def blank_pdf():
    writer, buffer = PdfWriter(), io.BytesIO()
    writer.add_blank_page(width=100, height=100)
    writer.write(buffer)
    return buffer.getvalue()


class DocumentTests(unittest.TestCase):
    def setUp(self):
        previous = os.getcwd()
        folder = tempfile.TemporaryDirectory()
        os.chdir(folder.name)
        self.addCleanup(folder.cleanup)
        self.addCleanup(os.chdir, previous)
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.collector = documents.DocumentCollector(logging.getLogger("t"))

    def download(self, request, body):
        response = Response(request.url, body=body, request=request)
        self.collector.save_pdf(response)

    def requests(self):
        output = list(self.collector.parse_listing(listing()))
        pdfs = [r for r in output if r.url.endswith(".pdf")]
        pages = [r.url for r in output if not r.url.endswith(".pdf")]
        return pdfs, pages

    def test_listing_gives_dated_pdfs_from_the_ministry_only_and_the_next_page(self):
        pdfs, pages = self.requests()
        self.assertEqual([r.url for r in pdfs], ["https://mopng.gov.in/files/Whatsnew/Circular.pdf"])
        self.assertEqual(pdfs[0].meta["row"]["date"], "2026-12-04")
        self.assertEqual(pdfs[0].meta["row"]["title"], "Gas circular")
        self.assertEqual(pages, [LISTING + "?page=2"])

    def test_a_downloaded_pdf_is_recorded_and_not_fetched_again(self):
        self.download(self.requests()[0][0], blank_pdf())
        with open(documents.INDEX_FILE, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 1)
        self.assertTrue(os.path.exists(rows[0]["pdf_file"]))
        self.assertEqual(rows[0]["text_file"], "")  # a blank page has no text
        self.collector = documents.DocumentCollector(logging.getLogger("t"))
        self.assertEqual(self.requests()[0], [])

    def test_an_error_page_is_not_saved_as_a_pdf(self):
        self.download(self.requests()[0][0], b"<html>Internal Server Error</html>")
        self.assertFalse(os.path.exists(documents.INDEX_FILE))

    def test_documents_are_not_loaded_in_the_browser(self):
        middleware = SmartSeleniumMiddleware.__new__(SmartSeleniumMiddleware)
        request = next(iter(self.collector.start_requests()))
        self.assertIsNone(middleware.process_request(request, spider=None))

    def test_spider_modes(self):
        def starts(**kwargs):
            return [r.url for r in OilGasSpider(**kwargs).start_requests()]

        self.assertEqual(starts(documents="only"), documents.LISTING_PAGES)
        self.assertNotIn(LISTING, starts(documents="no"))
        everything = starts()
        self.assertIn(LISTING, everything)
        self.assertIn("https://www.rigzone.com/", everything)


if __name__ == "__main__":
    unittest.main()
