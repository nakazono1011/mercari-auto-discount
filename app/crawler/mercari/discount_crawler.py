import re
import time
import random

from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys

from crawler.mercari.base_crawler import BaseCrawler, describe_error
from logger import get_module_logger

logger = get_module_logger(__name__)

_UPDATE_TIME_RE = re.compile(r"\d+\s*(?:分前|時間前|日前|週間前|ヶ月前|か月前)")
_ITEM_ID_RE = re.compile(r"/item/(m\d+)")
# 「変更する」のあと、商品ページに移る（保存できた）のを待つ上限
_SAVE_WAIT_SECONDS = 15


def extract_update_time_text(icon_texts):
    """アイコン文言から前回更新時刻を取り出す。件数や並びが変わっても時刻表記を優先する。"""
    for text in reversed(icon_texts):
        match = _UPDATE_TIME_RE.search(text or "")
        if match:
            return match.group(0)
    return ""


def parse_price(text):
    """「3,444」「¥3,444」のような表記から数値を取り出す。数字が無ければ None。"""
    digits = re.sub(r"\D", "", text or "")
    return int(digits) if digits else None


def item_url_to_edit_url(item_url):
    """出品詳細URLから編集ページURLを作る。"""
    match = _ITEM_ID_RE.search(item_url or "")
    if not match:
        return None
    return f"https://jp.mercari.com/sell/edit/{match.group(1)}"


def should_skip_item(title, update_time_text):
    """直近更新（分前・時間前）またはタイトルに★がある商品は値下げしない。"""
    is_before_day = bool(re.search(r"(分前)|(時間前)", update_time_text or ""))
    is_contain_star = bool(re.search("★", title or ""))
    return is_before_day | is_contain_star


class DiscountCrawler(BaseCrawler):
    START_URL = "https://jp.mercari.com/mypage/listings"

    def _scrape_target_urls(self):
        """
        値引き対象のURLを生成する
        """

        # 商品リストの要素を取得
        listed_item_element = self.driver.find_element(
            By.CSS_SELECTOR, "[data-testid='listed-item-list']"
        )
        item_list = listed_item_element.find_elements(
            By.CSS_SELECTOR, "[data-testid='listed-item']"
        )

        # 要素内の値引き対象のURLを取得
        item_urls = []
        for el in item_list:
            try:
                if self._is_skip(el):
                    continue
            except Exception as e:
                logger.warning(f"[スキップ判定失敗] {e}")
                continue

            item_url = self._get_listed_item_url(el)
            if not item_url:
                logger.warning("[スキップ] 商品URLを取得できませんでした")
                continue

            item_urls.append(item_url)

        return item_urls

    def _is_skip(self, el):
        """
        スキップ対象の判定
        """
        icon_texts = []
        for svg in el.find_elements(By.TAG_NAME, "svg"):
            try:
                icon_texts.append(svg.find_element(By.XPATH, "./parent::*").text)
            except Exception:
                continue

        pre_update_time_text = extract_update_time_text(icon_texts)
        if not pre_update_time_text:
            pre_update_time_text = extract_update_time_text([el.text])

        title = el.find_element(By.CSS_SELECTOR, "[data-testid='item-label']").text
        is_target = should_skip_item(title, pre_update_time_text)

        logger.info(
            f"[タイトル]{title} [前回更新時刻]：{pre_update_time_text} [値引き対象Flg]：{not is_target}"
        )

        return is_target

    def _update_all(self, target_urls):
        """
        対象の商品について値下げを実行する処理
        """
        for target_url in target_urls:
            item_name = ""
            self.current_item = target_url
            try:
                if self.driver is None:
                    self.driver = self._load_driver()

                edit_url = item_url_to_edit_url(target_url)
                if not edit_url:
                    raise Exception(f"編集URLを作れませんでした: {target_url}")

                self.driver.get(edit_url)
                time.sleep(random.randint(1, 2))

                item_name = self.driver.find_element(By.NAME, "name").get_attribute(
                    "value"
                )
                self.current_item = f"{item_name} {target_url}"

                price_input_element = self.driver.find_element(
                    By.CSS_SELECTOR,
                    'input[name="price"]',
                )
                current_price = parse_price(price_input_element.get_attribute("value"))
                if current_price is None:
                    raise Exception("現在価格を読み取れませんでした")
                updated_price = self._discount(current_price)

                self._set_price(price_input_element, updated_price)

                self._confirm_image_creation_if_needed()

                edit_button = self.driver.find_element(
                    By.CSS_SELECTOR, '[data-testid="edit-button"]'
                )
                self._safe_click(edit_button)

                if not self._wait_until(
                    lambda: "/sell/edit/" not in str(self.driver.current_url),
                    _SAVE_WAIT_SECONDS,
                ):
                    raise Exception(f"保存できたことを確かめられませんでした [更新後] {updated_price}")

                self.done_count += 1
                logger.info(
                    f"[イベント] 価格更新 [商品名] {item_name} [更新前価格] {current_price} [更新後] {updated_price} [URL] {target_url}"
                )

                time.sleep(random.randint(1, 2))
            except Exception as e:
                logger.info(
                    f"[商品名] {item_name} [URL] {target_url} [例外エラー] {describe_error(e)}"
                )
                if "no such window" in str(e).lower() or "web view not found" in str(
                    e
                ).lower():
                    self._quit_driver()
                else:
                    self._stop_if_logged_out()
                continue

    def _set_price(self, price_input_element, price, max_attempts=3):
        """
        価格を入力し、画面上の値が意図した金額になっていることを確認する。
        入力欄は桁区切りで再描画されるため、打鍵が欠けて桁が変わることがある。
        一致しなければ入力し直し、最後まで一致しなければ例外にして保存させない。
        """
        actual = None
        for _ in range(max_attempts):
            price_input_element.click()
            price_input_element.send_keys(Keys.COMMAND + "a")
            price_input_element.send_keys(Keys.BACK_SPACE)
            time.sleep(0.3)
            price_input_element.send_keys(str(price))
            time.sleep(0.5)

            actual = parse_price(price_input_element.get_attribute("value"))
            if actual == price:
                return
            logger.warning(f"[警告] 価格入力が不一致 [期待] {price} [実際] {actual} 再入力します")

        raise Exception(f"価格を正しく入力できませんでした [期待] {price} [実際] {actual}")

    def _discount(self, price):
        """
        値下げ処理
        """
        if price <= 1000:
            raise Exception(f"1000円以下になるので値下げできません")

        # 下3桁が111円の場合は、値引き後に千の位が1桁下がるように、111円引き
        if str(price)[-3::] == "111":
            updated_price = price - 112
        else:
            updated_price = price - 111

        return updated_price

    def crawl(self):
        """
        メイン処理
        """
        return self._run(self._update_all, "更新件数")
