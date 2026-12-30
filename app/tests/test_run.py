import contextlib
import io
import unittest
from unittest.mock import Mock, patch

from selenium.common.exceptions import (
    NoSuchWindowException,
    StaleElementReferenceException,
)
from selenium.webdriver.common.by import By

from crawler.mercari import base_crawler
from crawler.mercari import (
    DiscountCrawler,
    WeeklyCommentCreateCrawler,
    WeeklyCommentDeleteCrawler,
)
from crawler.mercari.base_crawler import (
    LISTED_ITEM_LIST,
    LOGGED_OUT_MARK,
    describe_error,
    is_login_page,
)

LISTINGS = "https://jp.mercari.com/mypage/listings"
SIGNIN = "https://login.jp.mercari.com/signin?state=himitsu"
ALL = (DiscountCrawler, WeeklyCommentCreateCrawler, WeeklyCommentDeleteCrawler)


class FakeSite:
    """ログインの有無で行き先が変わるブラウザ。login_at 秒にログインが済む。"""

    def __init__(self, login_at=0):
        self.now = 0.0
        self.login_at = login_at
        self.current_url = ""
        self.expired = False
        self.quit = Mock()

    def sleep(self, seconds):
        self.now += seconds
        if self.now >= self.login_at and is_login_page(self.current_url) and not self.expired:
            self.current_url = "https://jp.mercari.com/"

    def get(self, url):
        self.current_url = url if self.now >= self.login_at and not self.expired else SIGNIN

    def find_elements(self, by, value):
        return [Mock()] if value == LISTED_ITEM_LIST and self.current_url == LISTINGS else []

    def find_element(self, by, value):
        raise Exception("no such element")

    def implicitly_wait(self, seconds):
        pass


def run(crawler, site):
    out = io.StringIO()
    crawler._load_driver = Mock(return_value=site)
    crawler._load_more = Mock()
    with patch.object(base_crawler.time, "sleep", site.sleep), patch.object(
        base_crawler.time, "monotonic", lambda: site.now
    ), contextlib.redirect_stdout(out):
        result = crawler.crawl()
    return result, out.getvalue()


class LoginTest(unittest.TestCase):
    def test_waits_for_login_and_goes_on(self):
        for cls in ALL:
            with self.subTest(cls.__name__):
                site, crawler = FakeSite(login_at=60), cls()
                crawler._scrape_target_urls = Mock(return_value=[])
                result, out = run(crawler, site)
                self.assertTrue(result)
                self.assertIn("ログインしてください", out)
                self.assertIn("続きを始めます", out)
                self.assertLess(site.now, 120)

    def test_gives_up_after_the_limit(self):
        for cls in ALL:
            with self.subTest(cls.__name__):
                site, crawler = FakeSite(login_at=10**9), cls()
                with self.assertLogs(base_crawler.logger, "ERROR") as logs:
                    result, out = run(crawler, site)
                self.assertFalse(result)
                self.assertIn("ログインが済まなかった", out)
                self.assertIn("ログインが済まなかった", "".join(logs.output))
                self.assertNotIn("himitsu", out + "".join(logs.output))
                self.assertLess(site.now, base_crawler.LOGIN_WAIT_SECONDS + 60)
                site.quit.assert_called_once()

    def test_login_page_passed_through_by_automatic_renewal_is_not_logged_out(self):
        site, crawler = FakeSite(login_at=2), DiscountCrawler()
        site.sleep = lambda s: (
            setattr(site, "now", site.now + s),
            site.now >= 2 and setattr(site, "current_url", LISTINGS),
        )
        crawler._scrape_target_urls = Mock(return_value=[])
        result, out = run(crawler, site)
        self.assertTrue(result)
        self.assertNotIn("ログイン", out)

    def test_stops_midway_with_the_real_count_and_the_item(self):
        for cls in ALL:
            with self.subTest(cls.__name__):
                site, crawler = FakeSite(), cls()
                urls = [f"https://jp.mercari.com/item/m{i}" for i in (1, 2, 3)]
                crawler._scrape_target_urls = Mock(return_value=urls)
                crawler.done_count = 1
                opened = []
                get = site.get

                def expire(url):
                    site.expired = url != LISTINGS
                    opened.append(url)
                    get(url)

                site.get = expire
                with self.assertLogs(base_crawler.logger, "INFO") as logs:
                    result, out = run(crawler, site)
                self.assertFalse(result)
                for text in (out, "".join(logs.output)):
                    self.assertIn("途中で止めました", text)
                    self.assertIn("[止まった商品] https://jp.mercari.com/item/m1", text)
                    self.assertIn("1件（対象の商品 3件）", text)
                self.assertEqual(len(opened), 2)

    def test_logged_out_item_page_is_noticed_without_a_redirect(self):
        crawler = WeeklyCommentCreateCrawler()
        site = FakeSite()
        site.current_url = "https://jp.mercari.com/item/m1"
        site.find_elements = lambda by, value: [Mock()] if value == LOGGED_OUT_MARK else []
        crawler.driver = site
        with patch.object(base_crawler.time, "sleep", site.sleep), patch.object(
            base_crawler.time, "monotonic", lambda: site.now
        ), self.assertRaises(base_crawler.CrawlStopped):
            crawler._stop_if_logged_out()


class ClosedChromeTest(unittest.TestCase):
    def test_comment_crawlers_stop_when_chrome_is_closed(self):
        for cls in ALL[1:]:
            with self.subTest(cls.__name__):
                site, crawler = FakeSite(), cls()
                crawler._scrape_target_urls = Mock(return_value=["https://jp.mercari.com/item/m1"] * 3)

                def close(by, value):
                    site.find_elements = Mock(side_effect=NoSuchWindowException("closed"))
                    raise NoSuchWindowException("closed")

                site.find_element = close
                result, out = run(crawler, site)
                self.assertFalse(result)
                self.assertIn("Chrome が閉じられた", out)

    def test_stale_element_is_looked_at_again(self):
        condition = Mock(side_effect=[StaleElementReferenceException("x"), True])
        with patch.object(base_crawler.time, "sleep"):
            self.assertTrue(DiscountCrawler()._wait_until(condition, 5))


class ErrorRecordTest(unittest.TestCase):
    def test_error_is_recorded_with_its_place(self):
        crawler = DiscountCrawler()
        crawler._scrape_target_urls = Mock(side_effect=ValueError("読めません"))
        with self.assertLogs(base_crawler.logger, "ERROR") as logs:
            result, out = run(crawler, FakeSite())
        self.assertFalse(result)
        self.assertIn("読めません", out)
        self.assertIn("ValueError: 読めません", "".join(logs.output))
        self.assertIn("base_crawler.py", "".join(logs.output))

    def test_url_arguments_are_dropped(self):
        text = describe_error(Exception(f"failed at {SIGNIN} now\nStacktrace: x"))
        self.assertEqual(text, "Exception: failed at https://login.jp.mercari.com/signin now")


def icon(text):
    svg = Mock()
    svg.find_element.return_value = Mock(text=text)
    return svg


def row(item, like, comment, promoted=False, title="靴"):
    icons = [icon("")] * promoted + [icon(t) for t in (like, comment, "30")]
    el = Mock(text=f"{title} 1日前に更新")
    el.get_attribute.return_value = f"https://jp.mercari.com/item/{item}"
    el.find_elements.side_effect = lambda by, value: icons if value == "svg" else []
    el.find_element.return_value = Mock(text=title)
    return el


def scrape(cls, rows):
    crawler = cls()
    crawler.driver = Mock()
    crawler.driver.find_element.return_value.find_elements.return_value = rows
    return [u.rsplit("/", 1)[1] for u in crawler._scrape_target_urls()]


class PromotedItemTest(unittest.TestCase):
    ROWS = (("m1", "3", "1"), ("m2", "1", "5"), ("m3", "9", "0"), ("m4", "2", "2"))
    WANT = {
        DiscountCrawler: ["m1", "m2", "m3", "m4"],
        WeeklyCommentCreateCrawler: ["m1", "m3", "m4"],
        WeeklyCommentDeleteCrawler: ["m1", "m4"],
    }

    def test_same_targets_with_and_without_promotion(self):
        for cls, want in self.WANT.items():
            for promoted in ((), ("m1",), ("m2", "m3"), ("m1", "m2", "m3", "m4")):
                with self.subTest(f"{cls.__name__} {promoted}"):
                    rows = [row(*r, promoted=r[0] in promoted) for r in self.ROWS]
                    self.assertEqual(scrape(cls, rows), want)

    def test_unreadable_row_is_an_error_not_a_guess(self):
        with self.assertRaisesRegex(ValueError, "読めませんでした"):
            scrape(WeeklyCommentCreateCrawler, [row("m1", "", "")])
        with self.assertRaisesRegex(ValueError, "読めませんでした"):
            scrape(WeeklyCommentCreateCrawler, [row("m1", "999+", "0")])


@patch("crawler.mercari.weekly_comment_create_crawler._POST_WAIT_SECONDS", 0)
@patch.object(base_crawler.time, "sleep", lambda s: None)
class CommentCountTest(unittest.TestCase):
    def post(self, sent):
        crawler = WeeklyCommentCreateCrawler()
        box = Mock()
        value = {"now": ""}
        box.send_keys.side_effect = lambda t: value.update(now=t)
        box.get_attribute.side_effect = lambda name: value["now"]
        crawler.driver = Mock(current_url="https://jp.mercari.com/item/m1")
        crawler.driver.find_element.side_effect = (
            lambda by, v: box if by == By.XPATH else Mock(text="靴")
        )
        crawler.driver.find_elements.side_effect = (
            lambda by, v: [box] if by == By.XPATH else []
        )
        crawler._safe_click = Mock(side_effect=lambda el: sent and value.update(now=""))
        with patch(
            "crawler.mercari.weekly_comment_create_crawler.load_sale_comment",
            return_value="★セール★",
        ):
            crawler._comment_all(["https://jp.mercari.com/item/m1"])
        crawler._safe_click.assert_called_once()
        return crawler.done_count

    def test_counts_only_what_was_sent(self):
        self.assertEqual(self.post(sent=True), 1)
        self.assertEqual(self.post(sent=False), 0)


def comment(body):
    el = Mock()
    found = [] if body is None else [Mock(text=body)]
    el.find_elements.side_effect = lambda by, v: found if "'message-body'" in v else []
    return el


@patch("crawler.mercari.weekly_comment_delete_crawler._DELETE_WAIT_SECONDS", 0)
@patch.object(base_crawler.time, "sleep", lambda s: None)
class DeleteCountTest(unittest.TestCase):
    def delete(self, *bodies, closes=True, hidden=()):
        """bodies は見えているコメント、hidden は「コメントをもっと見る」で出るもの。None は海外の人のコメント。"""
        crawler = WeeklyCommentDeleteCrawler()
        state = {"open": False, "shown": [comment(b) for b in bodies]}
        more_button = Mock()
        icon_button, confirm = Mock(), Mock(text="削除する")
        dialog = Mock()
        dialog.is_displayed.side_effect = lambda: state["open"]
        dialog.find_elements.return_value = [confirm]
        for c in state["shown"]:
            c.find_element.return_value = icon_button
        crawler.driver = Mock(current_url="https://jp.mercari.com/item/m1")

        def find_elements(by, v):
            if "comment-list" in v:
                return list(state["shown"])
            if "dialog" in v:
                return [dialog]
            if by == By.XPATH and "コメントをもっと見る" in v:
                return [more_button] if len(state["shown"]) < len(bodies + hidden) else []
            return []

        def click(el):
            if el is more_button:
                added = [comment(b) for b in hidden[len(state["shown"]) - len(bodies) :][:20]]
                for c in added:
                    c.find_element.return_value = icon_button
                state["shown"] += added
            else:
                state["open"] = el is icon_button or not closes

        crawler.driver.find_elements.side_effect = find_elements
        crawler._safe_click = Mock(side_effect=click)
        with patch.object(base_crawler.time, "time", side_effect=range(0, 999, 3)):
            crawler._delete_comment_all(["https://jp.mercari.com/item/m1"])
        return crawler.done_count

    def test_counts_only_what_was_deleted(self):
        self.assertEqual(self.delete("★セール★"), 1)
        self.assertEqual(self.delete("★セール★", closes=False), 0)
        self.assertEqual(self.delete("値下げできますか"), 0)

    def test_deletes_comments_hidden_behind_the_more_button(self):
        hidden = ("質問です",) * 25 + ("★先週のセール★",)
        self.assertEqual(self.delete("★セール★", "はい", "はい", hidden=hidden), 2)

    def test_overseas_comment_does_not_stop_the_item(self):
        self.assertEqual(self.delete(None, "★セール★"), 1)
