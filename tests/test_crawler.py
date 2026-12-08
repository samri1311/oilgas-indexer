"""Tests for the crawler. They use no network and no browser.

Run from the project folder:  python -m unittest discover tests -t .
"""
import json
import logging
import os
import tempfile
import types
import unittest
from unittest import mock

from scrapy.exceptions import IgnoreRequest
from scrapy.http import HtmlResponse, Request
from scrapy.settings import Settings
from scrapy.spidermiddlewares.httperror import HttpError
from twisted.python.failure import Failure

from oilgas_indexer import middlewares
from oilgas_indexer.pipelines import PersistentQueuePipeline
from oilgas_indexer.spiders.ind_spider import OilGasSpider

OIL_TEXT = "Offshore drilling and refinery pipeline news about crude oil production. " * 8
BAKERY_TEXT = "Our bakery sells fresh cakes and warm bread every morning in town. " * 8


def page(url, links=(), text=OIL_TEXT, title="Title", request_url=None):
    """Build a response. Each link is an address or an (address, link text) pair."""
    anchors = "".join(
        '<a href="{}">{}</a>'.format(*(link if isinstance(link, tuple) else (link, "")))
        for link in links)
    body = f"<html><head><title>{title}</title></head><body><p>{text}</p>{anchors}</body></html>"
    return HtmlResponse(url, body=body, encoding="utf-8", request=Request(request_url or url))


class InTempFolder(unittest.TestCase):
    """The crawler reads and writes files in the current folder, so use an empty one."""

    def setUp(self):
        previous = os.getcwd()
        folder = tempfile.TemporaryDirectory()
        os.chdir(folder.name)
        self.addCleanup(folder.cleanup)
        self.addCleanup(os.chdir, previous)
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.spider = OilGasSpider()

    def crawl(self, response, spider=None):
        output = list((spider or self.spider).parse(response))
        requests = [x.url for x in output if isinstance(x, Request)]
        items = [x for x in output if isinstance(x, dict)]
        return requests, items


class LinkTests(InTempFolder):
    def test_internal_links_are_followed_once(self):
        links = ["/news", "about.html", "/news/", "/news#top", "mailto:a@b.c", "/report.PDF"]
        requests, _ = self.crawl(page("https://www.bp.com", links))
        self.assertEqual(requests, ["https://www.bp.com/news", "https://www.bp.com/about.html"])
        again, _ = self.crawl(page("https://www.bp.com/news", ["/about.html", "/news"]))
        self.assertEqual(again, [])

    def test_outside_links_are_judged_on_their_own_words(self):
        links = [("https://bakery.example", "Fresh cakes"), "https://www.oil-india.com",
                 ("https://bh.example", "Baker Hughes"), "https://twitter.com/oil",
                 "https://api.whatsapp.com/send?text=oil"]
        requests, _ = self.crawl(page("https://www.bp.com", links))
        # Scrapy adds a trailing slash to bare domains
        self.assertEqual(requests, ["https://www.oil-india.com/", "https://bh.example/"])

    def test_account_pages_are_skipped(self):
        links = ["/member-login/?redirect_to=x", "/account/signin", "/blog/login-security"]
        requests, _ = self.crawl(page("https://www.bp.com", links))
        self.assertEqual(requests, ["https://www.bp.com/blog/login-security"])

    def test_tracking_tags_do_not_create_duplicates(self):
        links = ["/r?utm_source=news&CampaignValue=1", "/r?utm_source=comment", "/s?id=7&utm_medium=x"]
        requests, _ = self.crawl(page("https://www.bp.com", links))
        self.assertEqual(requests, ["https://www.bp.com/r", "https://www.bp.com/s?id=7"])

    def test_filter_variations_are_limited_but_page_numbers_are_not(self):
        links = [f"/jobs?fl={i}" for i in range(20)] + [f"/news?page={i}" for i in range(8)]
        requests, _ = self.crawl(page("https://www.bp.com", links))
        self.assertEqual(sum("fl=" in url for url in requests), 3)
        self.assertEqual(sum("page=" in url for url in requests), 8)

    def test_one_site_is_capped_without_being_blacklisted(self):
        requests, _ = self.crawl(page("https://www.bp.com", [f"/p{i}" for i in range(1500)]))
        self.assertEqual(len(requests), 350)
        self.assertFalse(self.spider.blacklist)

    def test_sites_take_turns(self):
        output = list(self.spider.parse(page(
            "https://www.bp.com", ["/a", "/b", "/c", "https://www.oil-india.com/x"])))
        requests = sorted((x for x in output if isinstance(x, Request)), key=lambda r: -r.priority)
        self.assertIn("https://www.oil-india.com/x", [r.url for r in requests[:2]])


class SavingTests(InTempFolder):
    def test_only_relevant_pages_are_saved_from_unknown_sites(self):
        self.assertEqual(self.crawl(page("https://bakery.example", text=BAKERY_TEXT))[1], [])
        self.assertEqual(len(self.crawl(page("https://new.example"))[1]), 1)

    def test_pages_from_seed_sites_are_saved(self):
        self.assertEqual(len(self.crawl(page("https://www.bp.com/c", text=BAKERY_TEXT))[1]), 1)

    def test_block_pages_are_not_saved(self):
        blocked = page("https://www.opec.org", ["/data"], title="Attention Required! | Cloudflare")
        self.assertEqual(self.crawl(blocked), ([], []))

    def test_pipeline_writes_each_page_once(self):
        pipeline, spider = PersistentQueuePipeline(), self.spider
        pipeline.open_spider(spider)
        for item in self.crawl(page("https://new.example/a"), spider)[1]:
            pipeline.process_item(item, spider)
        with open("data/corpus/new.example.txt", encoding="utf-8") as f:
            self.assertEqual(f.read().count("https://new.example/a"), 1)


class StateTests(InTempFolder):
    def test_blacklist_is_loaded_and_kept(self):
        with open("blacklist.json", "w") as f:
            json.dump(["bad.example"], f)
        spider = OilGasSpider()
        self.assertEqual(spider.blacklist, {"bad.example"})
        spider.close("finished")
        with open("blacklist.json") as f:
            self.assertEqual(json.load(f), ["bad.example"])

    def test_resume_keeps_unfinished_urls(self):
        with open("pending_backup.txt", "w") as f:
            f.write("https://a.example/oil\n")
        urls = [request.url for request in self.spider.start_requests()]
        self.assertEqual(urls[0], "https://a.example/oil")
        self.assertIn("https://www.rigzone.com/", urls)
        self.spider.close("shutdown")
        with open("pending_backup.txt") as f:
            saved = {url.rstrip("/") for url in f.read().split()}
        self.assertEqual(saved, {url.rstrip("/") for url in urls})

    def test_failed_homepage_is_not_resumed(self):
        with open("pending_backup.txt", "w") as f:
            f.write("https://dead.example\n")
        request = next(iter(self.spider.start_requests()))
        failure = Failure(IOError("down"))
        failure.request = request
        self.spider.handle_error(failure)
        self.assertNotIn("https://dead.example", [url for _, url in self.spider.pending])

    def test_finished_run_removes_the_backup(self):
        spider = self.spider
        for number, request in enumerate(list(spider.start_requests())):
            # a redirect: the response address differs from the requested one
            self.crawl(page(f"https://moved.example/{number}", request_url=request.url))
        spider.close("finished")
        self.assertFalse(os.path.exists("pending_backup.txt"))


class FailureTests(InTempFolder):
    def fail(self, exception, url):
        failure = Failure(exception)
        failure.request = Request(url)
        self.spider.handle_error(failure)

    def test_repeated_http_errors_skip_a_site(self):
        for i in range(5):
            url = f"https://www.hpcl.in/{i}"
            self.fail(HttpError(HtmlResponse(url, status=404)), url)
        self.assertTrue(self.spider.detect_stall("hpcl.in"))
        self.assertFalse(self.spider.blacklist)

    def test_robots_refusals_do_not_skip_a_site(self):
        for i in range(10):
            self.fail(IgnoreRequest("Forbidden by robots.txt"), f"https://www.bp.com/{i}")
        self.assertFalse(self.spider.detect_stall("bp.com"))


class RelevanceTests(InTempFolder):
    def test_relevance(self):
        cases = [
            ("https://example.com/cakes", "our bakery sells fresh cakes and bread", False),
            ("https://example.com/spa", "relax as well as recharge your energy", False),
            ("https://example.com/n", "crude oil output from the offshore refinery rose", True),
            ("https://pemex.com", "petroleum refinery", True),
            ("https://x.com/oil", "oil and gas drilling rig", False),
        ]
        for url, text, expected in cases:
            with self.subTest(url=url):
                self.assertIs(self.spider.is_relevant(url, text), expected)


class MiddlewareTests(unittest.TestCase):
    def setUp(self):
        # skip __init__, which starts Chrome
        self.middleware = middlewares.SmartSeleniumMiddleware.__new__(middlewares.SmartSeleniumMiddleware)
        self.middleware.last_visit = {}

    def test_robots_txt_is_not_loaded_in_the_browser(self):
        spider = types.SimpleNamespace(settings=Settings())
        request = Request("https://a.example/robots.txt")
        self.assertIsNone(self.middleware.process_request(request, spider))

    def test_waits_only_when_revisiting_a_site_too_soon(self):
        self.middleware.last_visit["a.example"] = 100.0
        with mock.patch.object(middlewares.time, "monotonic", return_value=101.0), \
                mock.patch.object(middlewares.time, "sleep") as sleep:
            self.middleware._wait_for_site("b.example", 3)
            sleep.assert_not_called()
            self.middleware._wait_for_site("a.example", 3)
            sleep.assert_called_once_with(2.0)


if __name__ == "__main__":
    unittest.main()
