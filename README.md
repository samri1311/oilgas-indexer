# Oil & Gas Intelligent Web Indexer

A domain-specific web crawler that discovers, crawls, filters and saves oil & gas industry web content.

It uses focused crawling and keyword-based relevance checks to collect text from corporate websites, regulatory portals, industry news platforms and research institutions.

This project demonstrates how automated web intelligence systems can be built for specialized industries using Python-based crawling frameworks.

---

## Project Overview

The oil & gas industry generates large volumes of unstructured information across websites, regulatory portals, research platforms, and industry publications.

Manually collecting this information is inefficient and difficult to scale.

This project implements an **Oil & Gas Web Crawler** that:

- Starts from a hand-picked list of industry websites and discovers more from their links
- Extracts and cleans textual data
- Filters pages using domain-specific relevance detection
- Stores text datasets for analytics and research

---

## Key Features

• Focused crawling for the oil & gas domain  
• Web crawling using Scrapy  
• Dynamic website rendering using Selenium and headless Chrome  
• Keyword-based relevance detection  
• Data cleaning and text extraction  
• Sites take turns, so one large site does not crowd out the others  
• Follows `robots.txt` and pauses before revisiting a site  
• Skips sign-in pages, anti-bot block pages and repeatedly failing sites  
• Resumes unfinished URLs on the next run  

---

## Technology Stack

| Purpose | Tool |
|---|---|
| Programming language | Python (tested on 3.11) |
| Web crawling | Scrapy |
| Dynamic page rendering | Selenium WebDriver with Google Chrome |
| HTML parsing and text cleaning | BeautifulSoup and lxml |
| Data storage | One text file per website |

---

## How It Works

1. URLs are loaded from the seed list, `known_domains.txt`, `external_seeds.txt` and any unfinished URLs from the last run
2. Each page is rendered in headless Chrome, if the site's `robots.txt` allows it
3. The page text is cleaned
4. Pages from seed sites are kept; pages from other sites are kept only if their text passes the relevance check
5. The site's own links are followed. Links to other sites are followed if their address or link text looks relevant
6. Kept pages are saved to `data/corpus/`

---

## Sample Keywords Used for Relevance Detection

- oil, gas, petroleum, crude oil
- refinery, pipeline, drilling
- upstream, midstream, downstream
- offshore, onshore
- petrochemical, LPG, bitumen

The full list is `OILGAS_KEYWORDS` in `oilgas_indexer/spiders/ind_spider.py`.

---

## Project Structure

```text
oilgas-indexer/
├── oilgas_indexer/
│   ├── spiders/
│   │   └── ind_spider.py      # crawler, seed list, relevance checks
│   ├── utils/
│   │   ├── text_cleaner.py    # HTML to clean text
│   │   └── crawler_brain.py   # per-domain statistics
│   ├── middlewares.py         # page loading in Chrome, delay between visits
│   ├── pipelines.py           # saves pages to the corpus
│   ├── documents.py           # ministry PDF documents
│   └── settings.py
├── tests/
├── data/corpus/               # collected text
├── discover_seeds.py          # company websites from Wikidata and DBpedia
├── feed_collector.py          # articles and publishers from news feeds
├── index_search.py            # new sites from saved HTML pages
├── seed_files.py              # shared by the three scripts above
├── requirements.txt
└── scrapy.cfg
```

---

## Installation

You need Python and Google Chrome.

```bash
git clone https://github.com/samri1311/oilgas-indexer.git
cd oilgas-indexer
python -m pip install -r requirements.txt
```

---

## Running the Crawler

Run this from the project folder:

```bash
scrapy crawl oilgas_indexer
```

To also write a log file, create a `logs` folder first, then run:

```bash
scrapy crawl oilgas_indexer --logfile logs/run.txt
```

Press `Ctrl+C` once to stop cleanly. Unfinished URLs are saved to `pending_backup.txt` and resumed next time. Saved pages are recorded in `data/corpus/_saved_urls.index` and are not saved again. To start completely fresh, delete `pending_backup.txt` and move the `data/corpus` folder away.

### Settings

| Setting | Where | Default |
|---|---|---|
| Seed websites (`start_urls`) | `spiders/ind_spider.py` | Industry sites |
| Pages per website (`MAX_PAGES_PER_DOMAIN`) | `spiders/ind_spider.py` | 350 |
| Seconds before revisiting a site (`SITE_DELAY`) | `settings.py` | 3 |

---

## Ministry Documents

Every crawl also collects the PDF notices on the
[Ministry of Petroleum and Natural Gas "What's New" page](https://mopng.gov.in/en/home/whatsnew),
before other pages. Only documents not already downloaded are fetched, five seconds apart.

To collect just these, which suits a daily or weekly check:

```bash
scrapy crawl oilgas_indexer -a documents=only
```

Use `-a documents=no` to leave them out. Results are in `data/documents/`:

- `mopng_documents.csv`: date, title, address and file names
- `mopng/`: the PDFs, with their text in matching `.txt` files

Scanned PDFs have no text file, as they would need OCR. Check the site's terms before reusing its content.

---

## Finding More Seeds (optional)

Run these from the project folder before a crawl. They add to the seed files without removing what is there.

```bash
python discover_seeds.py
python feed_collector.py
```

They can add hundreds of addresses, which makes the next crawl much longer.

---

## Running the Tests

The tests need no network or browser.

```bash
python -m unittest discover tests -t .
```

---

## Output

Text is saved in `data/corpus/`, one file per website. Each entry contains:

- crawl timestamp (UTC)
- source URL
- text size
- cleaned text

Pages with less than 300 characters of text are not saved.

---

## Known Limitations

- Pages load one at a time, so large crawls are slow
- Some sites block automated visitors; their pages are skipped
- The crawler stores cleaned text only, so `index_search.py` has nothing to scan unless you put `.html` pages in `crawled_pages/`

---

## Applications

This system can support several real-world use cases:

- Oil & Gas market intelligence
- Regulatory monitoring
- Technology trend analysis
- ESG and sustainability tracking
- Data collection for AI and NLP research

---

## Future Improvements

Possible future enhancements include:

- Machine learning based relevance classification
- Distributed crawling infrastructure
- Scalable database storage
- Knowledge graph generation
- Interactive analytics dashboard

---

## Author

Samriddhi Shanker  
Python Developer | Data Engineering | AI Tools

LinkedIn:
https://www.linkedin.com/in/samriddhi-shanker-07o24
