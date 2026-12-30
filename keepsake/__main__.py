import logging
import os
import re

from .bot import Bot
from .store import Store
from .telegram import Api


def setting(name, default=""):
    return os.environ.get(name, "").strip() or default


def numbers(name):
    return {int(x) for x in re.findall(r"\d+", setting(name))}


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    for name in ("BOT_TOKEN", "OWNER_ID"):
        if not setting(name):
            raise SystemExit(f"{name} is empty. See settings.example.env.")
    group = setting("GROUP_ID")
    sites = [s.removeprefix("www.") for s in setting("LINK_SITES").lower().replace(",", " ").split()]
    Bot(Api(setting("BOT_TOKEN"), setting("TELEGRAM_API", "https://api.telegram.org")),
        Store(setting("DB_PATH", "keepsake.db")), int(group) if group else None, int(setting("OWNER_ID")),
        numbers("HELPER_IDS"), numbers("MENU_IDS"), sites, setting("KEEP_EMOJI", "🏆")).run()


if __name__ == "__main__":
    main()
