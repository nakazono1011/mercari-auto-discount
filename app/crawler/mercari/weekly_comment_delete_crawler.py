import time
import random

from selenium.webdriver.common.by import By

from crawler.mercari.base_crawler import BaseCrawler, describe_error, read_counts
from logger import get_module_logger

logger = get_module_logger(__name__)

# 削除できると確認ダイアログが閉じる。それを待つ上限
_DELETE_WAIT_SECONDS = 15
# 「コメントをもっと見る」のあと、コメントが増えるのを待つ上限
_MORE_COMMENTS_WAIT_SECONDS = 10

COMMENTS = "[data-testid='comment-list']>div"
# 文字は button の中の span に入っている
MORE_COMMENTS_XPATH = (
    "//button[descendant-or-self::*[contains(text(), 'コメントをもっと見る')]]"
)


def pick_confirm_delete_button(buttons):
    """確認ダイアログの「削除する」は span 内テキストなので button.text で判定する。"""
    for button in buttons:
        if "削除する" in (getattr(button, "text", None) or ""):
            return button
    return None


def pick_visible_confirm_delete_button(dialogs):
    """未表示の空ダイアログは常時DOMにあるので、開いているものだけ見る。"""
    for dialog in dialogs:
        if not dialog.is_displayed():
            continue
        confirm = pick_confirm_delete_button(dialog.find_elements(By.TAG_NAME, "button"))
        if confirm is not None:
            return confirm
    return None


class WeeklyCommentDeleteCrawler(BaseCrawler):
    START_URL = "https://jp.mercari.com/mypage/listings"
    # 最低いいね数
    MIN_LIKE_COUNT = 2
    # 最低コメント数
    MIN_COMMENT_COUNT = 1
    # 削除対象の判定文字列
    DELETE_TARGET_CHARCTER = "★"

    def _is_dialog_closed(self):
        dialogs = self._find_optional_elements(
            By.CSS_SELECTOR, '[data-testid="confirm-delete-comment-dialog"]'
        )
        return pick_visible_confirm_delete_button(dialogs) is None

    def _show_all_comments(self):
        """
        隠れているコメントを全部出す。
        最初は3件だけ見えていて、押すたびに増え、全部出るとボタンが消える。
        """
        while True:
            buttons = self._find_optional_elements(By.XPATH, MORE_COMMENTS_XPATH)
            if not buttons:
                return
            shown = len(self._find_optional_elements(By.CSS_SELECTOR, COMMENTS))
            self._safe_click(buttons[0])
            if not self._wait_until(
                lambda: len(self._find_optional_elements(By.CSS_SELECTOR, COMMENTS)) > shown,
                _MORE_COMMENTS_WAIT_SECONDS,
            ):
                logger.warning(f"[警告] 隠れているコメントを開けませんでした [見えている件数] {shown}")
                return

    def _delete_comment_all(self, target_urls):
        for target_url in target_urls:
            item_name = ""
            deleted = 0
            self.current_item = target_url
            try:
                self.driver.get(target_url)

                time.sleep(random.randint(1, 4))

                item_name = self.driver.find_element(
                    By.CSS_SELECTOR, '[data-testid="name"]'
                ).text
                self.current_item = f"{item_name} {target_url}"

                # コメントが出るのを待ってから、隠れている分も出す
                self.driver.find_elements(By.CSS_SELECTOR, COMMENTS)
                self._show_all_comments()
                comment_elements = self._find_optional_elements(
                    By.CSS_SELECTOR, COMMENTS
                )

                for comment_element in comment_elements:
                    # 海外の人のコメントには message-body が無い
                    bodies = self._find_optional_elements(
                        By.CSS_SELECTOR, "[data-testid='message-body']", comment_element
                    )
                    if any(self.DELETE_TARGET_CHARCTER in body.text for body in bodies):
                        delete_icon = comment_element.find_element(
                            By.XPATH,
                            ".//span[normalize-space()='削除する']/following-sibling::button[@type='button']",
                        )
                        self._safe_click(delete_icon)

                        delete_button_element = None
                        deadline = time.time() + 10
                        while True:
                            dialogs = self._find_optional_elements(
                                By.CSS_SELECTOR,
                                '[data-testid="confirm-delete-comment-dialog"]',
                            )
                            delete_button_element = pick_visible_confirm_delete_button(
                                dialogs
                            )
                            if delete_button_element is not None:
                                break
                            if time.time() >= deadline:
                                raise Exception("確認削除ボタンが見つかりません")
                            time.sleep(0.2)
                        self._safe_click(delete_button_element)

                        if not self._wait_until(
                            self._is_dialog_closed, _DELETE_WAIT_SECONDS
                        ):
                            raise Exception("コメントを削除できたことを確かめられませんでした")
                        deleted += 1
                        self.done_count += 1

                        time.sleep(3)

                if deleted:
                    logger.info(
                        f"[商品名] {item_name} [イベント] 週末セールコメント削除完了"
                    )
                else:
                    logger.info(f"[商品名] {item_name} [イベント] 削除するコメントなし")

            except Exception as e:
                logger.error(f"[商品名] {item_name} [URL] {target_url} [例外エラー] {describe_error(e)}")
                self._stop_if_logged_out()
                continue

            if not deleted:
                self._stop_if_logged_out()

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
            like_count, comment_count = read_counts(el)

            if (
                like_count >= self.MIN_LIKE_COUNT
                and comment_count >= self.MIN_COMMENT_COUNT
            ):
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
        return self._run(self._delete_comment_all, "削除したコメント")
