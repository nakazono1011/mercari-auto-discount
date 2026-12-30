import time
import random

from selenium.webdriver.common.by import By

from crawler.mercari.base_crawler import BaseCrawler, describe_error, read_counts
from logger import get_module_logger
from sale_comment import load_sale_comment

logger = get_module_logger(__name__)


COMMENT_TEXTAREA_XPATH = "//textarea[@placeholder='コメントする']"
# 送信できると入力欄が空に戻る。それを待つ上限
_POST_WAIT_SECONDS = 15


class WeeklyCommentCreateCrawler(BaseCrawler):
    START_URL = "https://jp.mercari.com/mypage/listings"
    # 最低いいね数
    MIN_LIKE_COUNT = 2

    def _is_posted(self):
        textareas = self._find_optional_elements(By.XPATH, COMMENT_TEXTAREA_XPATH)
        return bool(textareas) and textareas[0].get_attribute("value") == ""

    def _comment_all(self, target_urls):
        comment = load_sale_comment()
        for target_url in target_urls:
            item_name = ""
            self.current_item = target_url
            try:
                self.driver.get(target_url)

                time.sleep(random.randint(1, 3))

                item_name = self.driver.find_element(
                    By.CSS_SELECTOR, '[data-testid="name"]'
                ).text
                self.current_item = f"{item_name} {target_url}"

                self.driver.find_element(
                    By.XPATH, COMMENT_TEXTAREA_XPATH
                ).send_keys(comment)
                if self._is_posted():
                    raise Exception("コメントを入力できませんでした")

                time.sleep(random.randint(1, 2))

                post_button = self.driver.find_element(
                    By.CSS_SELECTOR,
                    "[data-location='item_details:comment:post_button']",
                )
                self._safe_click(post_button)

                if not self._wait_until(self._is_posted, _POST_WAIT_SECONDS):
                    raise Exception("コメントを送信できたことを確かめられませんでした")

                self.done_count += 1
                time.sleep(random.randint(1, 2))
                logger.info(
                    f"[商品名] {item_name} [イベント] 週末セールコメント登録完了"
                )

            except Exception as e:
                logger.error(f"[商品名] {item_name} [URL] {target_url} [例外エラー] {describe_error(e)}")
                self._stop_if_logged_out()
                continue

    def _scrape_target_urls(self):
        """
        コメント対象のURLを生成する
        """

        # 商品リストの要素を取得
        listed_item_element = self.driver.find_element(
            By.CSS_SELECTOR, "[data-testid='listed-item-list']"
        )
        item_list = listed_item_element.find_elements(
            By.CSS_SELECTOR, "[data-testid='listed-item']"
        )

        # 要素内のコメント対象のURLを取得
        item_urls = []
        for el in item_list:
            # タイトル要素を取得
            title_element = el.find_element(
                By.CSS_SELECTOR, "[data-testid='item-label']"
            )
            title_text = title_element.text

            # タイトルに☆が含まれている場合はループを抜ける
            if "☆" in title_text:
                break

            like_count, _ = read_counts(el)
            if like_count < self.MIN_LIKE_COUNT:
                continue

            item_url = self._get_listed_item_url(el)
            if not item_url:
                logger.warning("[スキップ] 商品URLを取得できませんでした")
                continue
            item_urls.append(item_url)

        return item_urls

    def crawl(self):
        """
        メイン処理
        """
        return self._run(self._comment_all, "更新件数")
