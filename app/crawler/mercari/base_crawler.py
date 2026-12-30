import os
import re
import time
import random
import traceback
from abc import ABCMeta, abstractclassmethod
from urllib.parse import urlsplit

from selenium import webdriver
from selenium.common.exceptions import (
    ElementClickInterceptedException,
    InvalidSessionIdException,
    NoSuchWindowException,
    StaleElementReferenceException,
)
from selenium.webdriver.common.by import By

import config
from logger import get_module_logger

logger = get_module_logger(__name__)

_IMPLICIT_WAIT_SECONDS = 15
# ログインが済むのを待つ上限
LOGIN_WAIT_SECONDS = 10 * 60
# 出品一覧が開くのを待つ上限
LISTINGS_WAIT_SECONDS = 30
# ログインの自動更新でもログイン用のページを一瞬通るため、続けて出ているときだけ切れたと見なす
LOGIN_PAGE_SETTLE_SECONDS = 5

LISTED_ITEM_LIST = "[data-testid='listed-item-list']"
# ログインしていないときだけ、画面の上に出るお知らせボタン
LOGGED_OUT_MARK = '[data-testid="notification-icon-button-nologin"]'


class CrawlStopped(Exception):
    """続けられないので止める。文はそのまま画面と記録に出す。"""


def is_login_page(url):
    parts = urlsplit(str(url))
    return (parts.hostname or "").startswith("login.") or parts.path.startswith(
        ("/login", "/signin")
    )


def describe_error(error):
    """記録用の1行。URL の引数には認証のコードが入ることがあるので落とす。"""
    lines = [line.strip() for line in str(error).splitlines() if line.strip()]
    text = re.sub(r"(https?://[^\s?#]*)[?#]\S*", r"\1", lines[0] if lines else "")
    return f"{type(error).__name__}: {text}"


def read_counts(item_element):
    """
    出品一覧の1件から (いいね数, コメント数) を読む。
    宣伝中の品は写真に数字の無い印 (svg) が付くので、文字の無いアイコンは飛ばし、先頭の2つを読む。
    """
    texts = []
    for svg in item_element.find_elements(By.TAG_NAME, "svg"):
        text = (svg.find_element(By.XPATH, "./parent::*").text or "").strip()
        if text:
            texts.append(text)
    counts = texts[:2]
    if len(counts) < 2 or not all(re.fullmatch(r"[\d,]+", t) for t in counts):
        raise ValueError(f"出品一覧から、いいね数とコメント数を読めませんでした {counts}")
    return tuple(int(t.replace(",", "")) for t in counts)


class BaseCrawler(metaclass=ABCMeta):
    def __init__(self):
        self.driver = None
        self.target_count = 0
        self.done_count = 0
        self.current_item = ""

    def _notify(self, message, error=False):
        """画面と記録の両方に出す。"""
        print(message, flush=True)
        (logger.error if error else logger.info)(message)

    def _wait_until(self, condition, seconds, interval=0.5):
        deadline = time.monotonic() + seconds
        while True:
            try:
                if condition():
                    return True
            except StaleElementReferenceException:
                pass  # 画面が描き変わる途中。もう一度見る
            if time.monotonic() >= deadline:
                return False
            time.sleep(interval)

    def _is_logged_out(self):
        return is_login_page(self.driver.current_url) or bool(
            self._find_optional_elements(By.CSS_SELECTOR, LOGGED_OUT_MARK)
        )

    def _stop_if_logged_out(self):
        """途中でログインが切れていたら、残りを続けずに止める。"""
        try:
            if self._wait_until(lambda: not self._is_logged_out(), LOGIN_PAGE_SETTLE_SECONDS):
                return
        except (NoSuchWindowException, InvalidSessionIdException):
            raise CrawlStopped("Chrome が閉じられたので、途中で止めました。") from None
        raise CrawlStopped(
            "メルカリのログインが切れたので、途中で止めました。もう一度起動して、開いた画面でログインしてください。"
        )

    def _open_listings(self):
        """出品一覧を開く。ログインが切れていたら、人がログインするのを待つ。"""
        self.driver.get(self.START_URL)
        if self._wait_for_listings():
            return

        minutes = LOGIN_WAIT_SECONDS // 60
        self._notify(
            "メルカリのログインが切れています。\n"
            f"開いている Chrome の画面で、ログインしてください。{minutes}分まで待ちます。\n"
            "ログインが済むと、自動で続きを始めます。Chrome は閉じないでください。"
        )
        deadline = time.monotonic() + LOGIN_WAIT_SECONDS
        while time.monotonic() < deadline:
            if not self._is_back_from_login():
                time.sleep(2)
                continue
            self.driver.get(self.START_URL)
            if self._wait_for_listings():
                self._notify("ログインを確かめました。続きを始めます。")
                return
        raise CrawlStopped(
            f"{minutes}分待ちましたが、ログインが済まなかったので終わります。もう一度起動して、ログインしてください。"
        )

    def _wait_for_listings(self):
        """一覧が開けば True、ログイン画面なら False。どちらでもなければ止める。"""
        login_since = None
        deadline = time.monotonic() + LISTINGS_WAIT_SECONDS
        while True:
            now = time.monotonic()
            if is_login_page(self.driver.current_url):
                login_since = now if login_since is None else login_since
                if now - login_since >= LOGIN_PAGE_SETTLE_SECONDS:
                    return False
            else:
                login_since = None
                if self._find_optional_elements(By.CSS_SELECTOR, LISTED_ITEM_LIST):
                    return True
                if now >= deadline:
                    raise CrawlStopped(
                        "出品した商品の一覧を開けませんでした。ログインできているか、出品中の品があるかを確かめてください。どちらも問題なければ、メルカリの画面が変わった可能性があります。"
                    )
            time.sleep(0.5)

    def _is_back_from_login(self):
        """ログインを終えてメルカリのページに戻り、移動が落ち着いたか。"""

        def back():
            parts = urlsplit(str(self.driver.current_url))
            return (
                parts.hostname == urlsplit(self.START_URL).hostname
                and not is_login_page(self.driver.current_url)
                and not parts.path.startswith("/auth")
            )

        if not back():
            return False
        time.sleep(3)
        return back()

    def _run(self, process, done_label):
        """
        起動から終了までの共通の流れ。最後まで進めたら True。
        done_label は最後に出す件数の名前。件数は、実際に済んだ件数。
        """
        logger.info("[イベント] 処理開始")
        finished = False
        try:
            self.driver = self._load_driver()
            self._open_listings()
            self._load_more()
            target_urls = self._scrape_target_urls()
            self.target_count = len(target_urls)
            process(target_urls)
            finished = True
        except CrawlStopped as e:
            self._notify(f"[停止] {e}", error=True)
        except Exception as e:
            frames = " < ".join(
                f"{os.path.basename(f.filename)}:{f.lineno} {f.name}"
                for f in reversed(traceback.extract_tb(e.__traceback__))
            )
            logger.error(f"[エラーの場所] {frames}")
            self._notify(f"[停止] エラーが起きたので止めました。{describe_error(e)}", error=True)
        finally:
            if not finished and self.current_item:
                self._notify(f"[止まった商品] {self.current_item}", error=True)
            self._notify(f"[{done_label}] {self.done_count}件（対象の商品 {self.target_count}件）")
            self._quit_driver()
            logger.info("[イベント] 処理完了" if finished else "[イベント] 途中で終了")
        return finished

    def _load_driver(self, profile_path=config.PROFILE_PATH):
        """
        driver の起動
        """
        options = webdriver.chrome.options.Options()
        options.add_argument("--user-data-dir=" + profile_path)
        options.add_argument("--no-sandbox")
        options.add_argument("--disable-gpu")
        options.add_argument("--disable-dev-shm-usage")

        # Homebrew 等の PATH 上 chromedriver が Chrome とズレていても、
        # Selenium Manager が合うバージョンを取るようにする
        os.environ["SE_SKIP_DRIVER_IN_PATH"] = "true"
        driver = webdriver.Chrome(options=options)
        driver.implicitly_wait(_IMPLICIT_WAIT_SECONDS)

        return driver

    def _find_optional_elements(self, by, value, parent=None):
        """存在しないことが多い要素は implicit wait せずに探す。parent があればその中を探す。"""
        self.driver.implicitly_wait(0)
        try:
            return (self.driver if parent is None else parent).find_elements(by, value)
        finally:
            self.driver.implicitly_wait(_IMPLICIT_WAIT_SECONDS)

    def _quit_driver(self):
        """driver が無い・既に閉じている場合でも落とさずに終了する。"""
        driver = getattr(self, "driver", None)
        if driver is None:
            return
        try:
            driver.quit()
        except Exception:
            pass
        self.driver = None

    def _safe_click(self, element):
        """固定ヘッダーに隠れないよう中央へスクロールしてからクリックする。"""
        self.driver.execute_script(
            "arguments[0].scrollIntoView({block: 'center', inline: 'nearest'});",
            element,
        )
        time.sleep(0.3)
        try:
            element.click()
        except ElementClickInterceptedException:
            self.driver.execute_script("arguments[0].click();", element)

    def _load_more(self):
        """
        出品ページの「もっと見る」ボタンが非表示になるまで押し続ける処理
        """
        LOAD_BUTTON_XPATH = "//button[descendant::*[contains(text(), 'もっと見る')]]"
        first = True

        while True:
            if first:
                buttons = self.driver.find_elements(By.XPATH, LOAD_BUTTON_XPATH)
                first = False
            else:
                buttons = self._find_optional_elements(By.XPATH, LOAD_BUTTON_XPATH)

            if not buttons:
                logger.info("[イベント] 出品リストの読み込み完了")
                return

            time.sleep(1)
            self._safe_click(buttons[0])
            time.sleep(random.randint(1, 4))
            logger.info("[イベント] もっと見る押下")

    def _get_listed_item_url(self, el):
        """出品一覧の要素から商品URLを取得する。"""
        href = el.get_attribute("href")
        if href:
            return href

        links = el.find_elements(By.TAG_NAME, "a")
        if links:
            return links[0].get_attribute("href")

        return None

    def _confirm_image_creation_if_needed(self):
        """
        画像著作権確認チェックボックスが表示されている場合にチェックする。
        全商品に表示されるわけではないため、存在しない場合は何もしない。
        """
        checkboxes = self._find_optional_elements(
            By.CSS_SELECTOR, '[data-testid="listing-alert-consent"]'
        )
        if not checkboxes:
            return

        checkbox = checkboxes[0]
        if checkbox.is_selected():
            logger.info("[イベント] 画像著作権確認チェックボックスは既にチェック済み")
            return

        self._safe_click(checkbox)
        time.sleep(0.3)
        logger.info("[イベント] 画像著作権確認チェックボックスをチェック")

    @abstractclassmethod
    def crawl(self):
        raise NotImplementedError("実装されていません")
