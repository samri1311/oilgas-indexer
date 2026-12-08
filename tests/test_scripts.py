"""Tests for the seed discovery scripts. They use no network."""
import contextlib
import io
import os
import sys
import tempfile
import unittest
from unittest import mock

# the scripts adjust sys.stdout when imported, which needs a real stream
with mock.patch.object(sys, "stdout", io.TextIOWrapper(io.BytesIO())):
    import discover_seeds
    import feed_collector
    import index_search
import seed_files


class Entry(dict):
    __getattr__ = dict.__getitem__


class ScriptTests(unittest.TestCase):
    def setUp(self):
        previous = os.getcwd()
        folder = tempfile.TemporaryDirectory()
        os.chdir(folder.name)
        self.addCleanup(folder.cleanup)
        self.addCleanup(os.chdir, previous)
        quiet = contextlib.redirect_stdout(io.StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)

    def write(self, path, text):
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def test_domains_are_stored_in_one_form(self):
        self.write("known_domains.txt", "https://www.bp.com\n")
        added = seed_files.add_domains(["https://BP.com/x", "www.shell.com", "shell.com"])
        self.assertEqual(added, 1)
        self.assertIn("shell.com", seed_files.read_lines("known_domains.txt"))

    def test_keywords_match_whole_words_in_any_case(self):
        self.assertTrue(seed_files.has_keyword("BP signs LNG deal", ["bp"]))
        self.assertFalse(seed_files.has_keyword("The right choice", ["rig"]))

    def test_discovery_keeps_existing_seeds(self):
        self.write("external_seeds.txt", "https://old.example\n")
        rows = [{"website": {"value": "https://new.example"}}]
        with mock.patch.object(discover_seeds, "fetch_sparql_results", return_value=rows), \
                mock.patch.object(discover_seeds.time, "sleep"):
            discover_seeds.main()
        self.assertEqual(seed_files.read_lines("external_seeds.txt"),
                         ["https://new.example", "https://old.example"])
        self.assertIn("wd:Q862571", discover_seeds.WIKIDATA_QUERY)

    def test_feed_search_tries_further_addresses_until_one_has_a_feed(self):
        self.write("known_domains.txt", "https://site.example\n")
        asked = []

        def fake_feed(url):
            asked.append(url)
            if url == "https://site.example/feed":
                return [Entry(title="New oil refinery", link="https://site.example/a")]
            return []

        with mock.patch.object(feed_collector, "fetch_feed", fake_feed):
            feed_collector.collect_feeds()
        self.assertEqual(asked[:2], ["https://site.example/rss", "https://site.example/feed"])
        self.assertNotIn("https://site.example/feeds", asked)
        self.assertEqual(seed_files.read_lines("external_seeds.txt"), ["https://site.example/a"])

    def test_google_news_adds_the_publisher_not_the_google_link(self):
        entry = Entry(title="Offshore drilling rises", link="https://news.google.com/rss/articles/x",
                      source={"href": "https://www.publisher.example"})

        def fake_feed(url):
            return [entry] if "news.google.com" in url else []

        with mock.patch.object(feed_collector, "fetch_feed", fake_feed):
            feed_collector.collect_feeds()
        self.assertEqual(seed_files.read_lines("external_seeds.txt"), [])
        self.assertEqual(seed_files.read_lines("known_domains.txt"), ["publisher.example"])

    def test_feed_addresses_are_separate(self):
        for url in feed_collector.GOOGLE_NEWS_FEEDS + feed_collector.SITE_FEEDS:
            self.assertEqual(url.count("https://"), 1, url)

    def test_index_search_without_pages_does_not_crash(self):
        index_search.extract_external_links()
        self.assertFalse(os.path.exists("new_external_seeds.txt"))

    def test_index_search_finds_new_sites(self):
        os.mkdir("crawled_pages")
        self.write("crawled_pages/a.html",
                   '<a href="https://new.example/oil-and-gas">x</a><a href="/oil">y</a>'
                   '<a href="https://cakes.example/bread">z</a>')
        index_search.extract_external_links()
        self.assertEqual(seed_files.read_lines("new_external_seeds.txt"),
                         ["https://new.example/oil-and-gas"])


if __name__ == "__main__":
    unittest.main()
