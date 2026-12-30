from logging import getLogger, DEBUG, FileHandler, Formatter
import datetime
import os

now = datetime.datetime.now()


def get_module_logger(
    module=__name__, filepath=f"./log/{now.strftime('%Y%m%d')}_mercari.log"
):
    os.makedirs(os.path.dirname(filepath), exist_ok=True)
    logger = getLogger(module)
    logger.setLevel(DEBUG)
    handler = FileHandler(filepath)
    handler.setLevel(DEBUG)
    formatter = Formatter(
        "%(levelname)s  %(asctime)s  [%(name)s - %(funcName)s] %(message)s"
    )
    handler.setFormatter(formatter)
    logger.addHandler(handler)

    return logger
