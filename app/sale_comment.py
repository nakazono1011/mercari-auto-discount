from pathlib import Path

import config
from logger import get_module_logger

logger = get_module_logger(__name__)

SALE_COMMENT_FILE = Path(__file__).with_name("sale_comment.txt")


def load_sale_comment(path=SALE_COMMENT_FILE):
    """手元の sale_comment.txt があればその文、無ければ config.py の文を返す。"""
    path = Path(path)
    if path.exists():
        try:
            comment = path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            raise ValueError(
                f"{path.name} を読めません。標準テキスト・UTF-8 で保存し直してください。"
            ) from None
        if not comment.strip():
            raise ValueError(f"{path.name} が空です。コメントの文を書いてください。")
        source = path.name
    else:
        comment, source = config.WEEKLY_SALE_COMMENT, "config.py"

    message = f"[コメントの文] {source} の文を使います\n{comment.strip()}"
    if "★" not in comment:
        message += "\n[注意] 文に★が無いので、コメント削除.command では消せません"
    print(message, flush=True)
    logger.info(message)
    return comment
