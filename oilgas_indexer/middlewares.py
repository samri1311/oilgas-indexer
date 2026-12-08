from scrapy.http import HtmlResponse
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, WebDriverException
import time
import logging
from urllib.parse import urlparse
from webdriver_manager.chrome import ChromeDriverManager


class SmartSeleniumMiddleware:
    def __init__(self):
        self.log = logging.getLogger("SmartSeleniumMiddleware")
        self.driver = self._create_driver()
        self.page_counter = 0
        self.last_visit = {}  # host -> when its last page finished loading

    def _wait_for_site(self, host, delay):
        """Pause only if this site was loaded less than `delay` seconds ago."""
        if host in self.last_visit:
            remaining = delay - (time.monotonic() - self.last_visit[host])
            if remaining > 0:
                time.sleep(remaining)

    def _create_driver(self):
        chrome_options = Options()
        chrome_options.add_argument("--headless=new")
        chrome_options.add_argument("--disable-gpu")
        chrome_options.add_argument("--no-sandbox")
        chrome_options.add_argument("--disable-dev-shm-usage")
        chrome_options.add_argument("--disable-extensions")
        chrome_options.add_argument("--disable-blink-features=AutomationControlled")
        chrome_options.add_argument("--window-size=1920,1080")
        chrome_options.add_argument("--log-level=3")

        # ✅ Key fixes for Chrome DNS crash and memory stability
        chrome_options.add_argument("--dns-prefetch-disable")       # Prevents DNS cache overload
        chrome_options.add_argument("--disable-background-timer-throttling")
        chrome_options.add_argument("--disable-background-networking")
        chrome_options.add_argument("--disable-software-rasterizer")
        chrome_options.add_argument("--no-first-run")
        chrome_options.add_argument("--no-default-browser-check")

        if not hasattr(self, "_service"):
            self._service = Service(ChromeDriverManager().install())

        driver = webdriver.Chrome(service=self._service, options=chrome_options)
        driver.set_page_load_timeout(25)
        return driver

    def _restart_driver(self, spider=None):
        """Restart driver to prevent memory leaks."""
        try:
            self.driver.quit()
        except Exception:
            pass
        time.sleep(2)
        self.driver = self._create_driver()
        msg = "🔄 Restarted Selenium driver due to invalid session."
        if spider:
            spider.logger.info(msg)
        else:
            self.log.warning(msg)

    def process_request(self, request, spider):
        """Render JS-heavy pages using Selenium before passing HTML to Scrapy."""
        parsed = urlparse(request.url)
        if parsed.path == "/robots.txt":
            return None  # let Scrapy fetch it as plain text; Chrome would wrap it in HTML
        if request.meta.get("no_browser"):
            return None  # documents and their listings are fetched directly

        host = parsed.netloc.lower().replace("www.", "")
        self._wait_for_site(host, spider.settings.getfloat("SITE_DELAY", 3))
        try:
            if self.driver is None:
                self._restart_driver(spider)
            self.driver.get(request.url)

            # Wait until the <body> tag exists or timeout
            WebDriverWait(self.driver, 15).until(
                EC.presence_of_element_located((By.TAG_NAME, "body"))
            )

            last_height = self.driver.execute_script("return document.body.scrollHeight")

            for _ in range(6):
                # Scroll a bit each time to trigger lazy-loading
                self.driver.execute_script("window.scrollBy(0, document.body.scrollHeight / 5);")
                time.sleep(1.5)

                # --- Try clicking "Load more" buttons if visible ---
                try:
                    # Buttons only: clicking a "View more" link would leave the page
                    label = "translate(normalize-space(.),'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')"
                    load_more = self.driver.find_elements(
                        "xpath",
                        f"//button[not(ancestor::a)][contains({label}, 'load more') or "
                        f"contains({label}, 'show more') or contains({label}, 'view more')]"
                    )
                    if load_more:
                        try:
                            self.driver.execute_script("arguments[0].scrollIntoView(true);", load_more[0])
                            self.driver.execute_script("arguments[0].click();", load_more[0])
                            time.sleep(2)
                        except Exception as e:
                            # Fallback: JS-based click
                            self.log.debug(f"[LoadMore] Click failed: {e}")
                    
                except Exception as e:
                    self.log.debug(f"[LoadMore] Skipped: {e}")

                # --- Try clicking pop-ups like Accept/OK/Close ---
                try:
                    self.driver.execute_script("""
                        // Buttons only, and the whole label must match, so links are never followed
                        const labels = /^(accept|accept all|accept cookies|accept all cookies|allow all|i accept|i agree|agree|got it|ok|okay|close)$/i;
                        for (let el of document.querySelectorAll('button, input[type="button"]')) {
                            if (labels.test((el.innerText || el.value || '').trim())) el.click();
                        }
                    """)
                except Exception:
                    pass

                # Stop scrolling if page stopped expanding
                new_height = self.driver.execute_script("return document.body.scrollHeight")
                if new_height == last_height:
                    break
                last_height = new_height

            # Wait for JS-heavy sections to stabilize
            time.sleep(2)
            html = self.driver.page_source
            current_url = self.driver.current_url  # read before any restart
            self.page_counter += 1

            # Restart Selenium after every 80 pages (memory cleanup)
            if self.page_counter % 80 == 0:
                spider.logger.info("♻️ Restarting Selenium driver after 80 pages")
                self._restart_driver(spider)

            # Return rendered HTML as Scrapy Response
            return HtmlResponse(
                url=current_url,
                body=html,
                encoding="utf-8",
                request=request,
            )

        except TimeoutException:
            spider.logger.warning(f"⏱️ Timeout loading {request.url}")
            try:
                self.driver.execute_script("window.stop();")
            except Exception:
                pass
            return HtmlResponse(url=request.url, status=408, request=request)

        except WebDriverException as e:
            spider.logger.info(f"💥 WebDriver crashed on {request.url}: {e}")
            self._restart_driver(spider)
            return HtmlResponse(url=request.url, status=500, request=request)

        except Exception as e:
            spider.logger.error(f"❌ Unexpected Selenium error on {request.url}: {e}")
            return HtmlResponse(url=request.url, status=500, request=request)

        finally:
            self.last_visit[host] = time.monotonic()

    def __del__(self):
        """Ensure driver quits cleanly on shutdown."""
        try:
            self.driver.quit()
        except Exception:
            pass
