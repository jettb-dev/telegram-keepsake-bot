import time
import unittest

from keepsake import bot
from keepsake.store import Store
from keepsake.telegram import ApiError

GROUP, OWNER, HELPER, STRANGER = -1001, 7, 9, 8
KEEP = "🏆"
T0 = int(time.time())


class FakeApi:
    def __init__(self):
        self.deleted, self.fail, self.sent, self.by_hand, self.buttons = [], {}, [], set(), []

    def __call__(self, method, **p):
        if method == "deleteMessage":
            if p["message_id"] in self.fail:
                raise ApiError(400, self.fail[p["message_id"]])
            self.deleted.append(p["message_id"])
        elif method == "editMessageReplyMarkup":
            gone = p["message_id"] in self.by_hand or p["message_id"] in self.deleted
            raise ApiError(400, "Bad Request: message to edit not found" if gone else "Bad Request: message can't be edited")
        elif method == "getChatMember":
            return {"status": "administrator", "can_delete_messages": True}
        elif method == "getMe":
            return {"id": 99, "username": "x"}
        elif method == "getChat":
            return {"id": GROUP}
        elif method == "getCustomEmojiStickers":
            return [{"emoji": KEEP if i == "cup" else "x"} for i in p["custom_emoji_ids"]]
        elif method in ("setMyCommands", "setChatMenuButton"):
            self.buttons.append(p.get("chat_id") or p["scope"]["chat_id"])
        elif method in ("sendMessage", "editMessageText"):
            self.sent.append(p)
        elif method != "answerCallbackQuery":
            raise AssertionError(method)
        return True


class Case(unittest.TestCase):
    def setUp(self):
        self.api, self.lands = FakeApi(), {}
        self.store = Store(":memory:")
        self.addCleanup(self.store.db.close)
        self.bot = bot.Bot(self.api, self.store, GROUP, OWNER, {HELPER}, follow=self.land)

    def land(self, url):
        if self.lands.get(url) == "down":
            raise OSError("reset")
        return self.lands.get(url, url)

    def post(self, mid, *urls, text="look: ", at=0, chat=GROUP, kind="message", **extra):
        entities = []
        for url in urls:
            entities.append({"type": "url", "offset": len(text.encode("utf-16-le")) // 2, "length": len(url)})
            text += url + " "
        self.bot.handle({kind: {"message_id": mid, "date": T0 + at, "chat": {"id": chat, "type": "supergroup"},
                                "text": text, "entities": entities, **extra}})

    def react(self, mid, *emoji, user=OWNER, custom=()):
        new = [{"type": "emoji", "emoji": e} for e in emoji] + [{"type": "custom_emoji", "custom_emoji_id": c} for c in custom]
        self.bot.handle({"message_reaction": {"chat": {"id": GROUP}, "message_id": mid, "user": {"id": user}, "new_reaction": new}})

    def press(self, user, data):
        self.bot.handle({"callback_query": {"id": "q", "from": {"id": user}, "data": data,
                         "message": {"message_id": 5, "chat": {"id": user, "type": "private"}}}})
        return self.api.sent[-1]["text"] if self.api.sent else None

    def write(self, user):
        self.bot.handle({"message": {"message_id": 1, "date": T0, "chat": {"id": user, "type": "private"},
                                     "from": {"id": user}, "text": "/menu"}})

    def gone(self, at):
        self.bot.sweep(T0 + at)
        return sorted(self.api.deleted)

    def kinds(self):
        return [e[1] for e in self.store.events(0)]


class Fading(Case):
    def test_fades_at_two_hours_not_before(self):
        self.post(1, "a.example/x")
        self.assertEqual(self.gone(7199), [])
        self.assertEqual(self.gone(7200), [1])

    def test_ordinary_chat_and_other_groups_are_left_alone(self):
        self.post(1, text="hello"); self.post(2, "a.example/x", chat=-5)
        self.assertEqual(self.gone(99999), [])

    def test_new_time_limit_applies_to_new_posts_only(self):
        self.post(1, "a.example/x"); self.press(OWNER, "hours:1"); self.post(2, "b.example/x")
        self.assertEqual(self.gone(3600), [2])
        self.assertEqual(self.gone(7200), [1, 2])

    def test_refused_deletion_is_retried_and_reported_once(self):
        self.post(1, "a.example/x"); self.api.fail = {1: "Bad Request: not enough rights"}
        self.assertEqual(self.gone(7200), []); self.gone(7200 + bot.RETRY)
        self.api.fail = {}
        self.assertEqual(self.gone(7200 + 2 * bot.RETRY), [1])
        self.assertEqual(self.kinds().count("refused"), 1)

    def test_album_goes_whole_and_plain_album_stays(self):
        self.post(1, text="", media_group_id="a"); self.post(2, "a.example/x", media_group_id="a")
        self.post(3, text="", media_group_id="b")
        self.assertEqual(self.gone(7200), [1, 2])


class Replacing(Case):
    def test_newer_copy_replaces_older_and_gets_its_full_time(self):
        self.post(1, "https://www.a.example/x/?utm_source=chat"); self.post(2, "a.example/x", at=3600)
        self.assertEqual(self.gone(3600), [1])
        self.assertEqual(self.gone(3600 + 7199), [1])
        self.assertEqual(self.gone(3600 + 7200), [1, 2])

    def test_same_words_different_links_both_stay(self):
        self.post(1, "a.example/x?id=1"); self.post(2, "a.example/x?id=2")
        self.assertEqual(self.gone(1), [])

    def test_short_link_is_the_page_it_lands_on(self):
        self.lands["https://sho.rt/abc"] = "https://a.example/x"
        self.post(1, "sho.rt/abc", text="🏆 "); self.post(2, "a.example/x")
        self.assertEqual(self.gone(1), [1])

    def test_several_links_are_only_replaced_when_all_are_covered(self):
        self.post(1, "a.example/x", "b.example/x"); self.post(2, "a.example/x")
        self.assertEqual(self.gone(1), [])
        self.post(3, "b.example/x", "a.example/x")
        self.assertEqual(self.gone(1), [1, 2])

    def test_editing_an_old_post_never_removes_a_newer_one(self):
        self.post(1, "a.example/x"); self.post(2, "b.example/x"); self.post(1, "b.example/x", kind="edited_message")
        self.assertEqual(self.gone(1), [1])

    def test_edits_to_posts_from_before_the_bot_are_ignored(self):
        self.post(1, "a.example/x", at=-90000, kind="edited_message")
        self.assertEqual(self.gone(1), [])


class ChosenSites(Case):
    def test_only_chosen_sites_are_tracked(self):
        self.bot.sites = {"tickets.example"}; self.lands["https://sho.rt/t"] = "https://tickets.example/9"
        self.post(1, "www.tickets.example/1"); self.post(2, "sho.rt/t"); self.post(3, "news.example/1"); self.post(4, "nottickets.example/1")
        self.assertEqual(self.gone(7200), [1, 2])
        self.assertEqual(self.kinds().count("ignored"), 2)

    def test_link_that_is_down_is_tried_again(self):
        self.lands["https://a.example/x"] = "down"; self.post(1, "a.example/x")
        self.assertEqual(self.gone(7200), [])
        self.lands.clear(); self.bot.retry_links(time.time() + 61)
        self.assertEqual(self.gone(7200), [1])


class Keeping(Case):
    def test_keepsake_survives_time_and_replacement_until_unmarked(self):
        self.post(1, "a.example/x"); self.react(1, KEEP); self.post(2, "a.example/x")
        self.assertEqual(self.gone(99999), [2])
        self.react(1)
        self.assertEqual(self.gone(99999), [1, 2])

    def test_only_keepers_and_only_the_keep_emoji(self):
        self.post(1, "a.example/x"); self.react(1, KEEP, user=STRANGER)
        self.post(2, "b.example/x"); self.react(2, "🔥")
        self.post(3, "c.example/x"); self.react(3, custom=["cup"])
        self.assertEqual(self.gone(7200), [1, 2])

    def test_each_keeper_removes_only_their_own(self):
        self.post(1, "a.example/x"); self.react(1, KEEP, user=HELPER); self.react(1, KEEP)
        self.react(1); self.assertEqual(self.gone(7200), [])
        self.react(1, user=HELPER); self.assertEqual(self.gone(7200), [1])


class Menu(Case):
    def test_private_and_only_for_the_right_people(self):
        self.write(STRANGER); self.press(STRANGER, "pause")
        self.assertEqual((self.api.sent, self.api.buttons, self.bot.paused), ([], [], False))
        self.write(OWNER); self.write(HELPER); self.write(HELPER)
        self.assertEqual([p["chat_id"] for p in self.api.sent], [OWNER, HELPER, HELPER])
        self.assertEqual(self.api.buttons, [OWNER, OWNER, HELPER, HELPER])

    def test_pause_and_resume(self):
        self.post(1, "a.example/x")
        self.assertIn("closed", self.press(HELPER, "pause")); self.assertEqual(self.gone(7200), [])
        self.assertIn("Open", self.press(OWNER, "resume")); self.assertEqual(self.gone(7200), [1])

    def test_home_sorts_posts_and_drops_ones_deleted_by_hand(self):
        for i, site in enumerate("abcd", 1): self.post(i, f"{site}.example/x")
        self.react(2, KEEP); self.react(3, KEEP, user=HELPER); self.api.by_hand = {4}
        text = self.press(OWNER, "refresh")
        display, rest = text.split("🏆 Keepsakes"); kept, held = rest.split("🏷 Held back")
        self.assertIn("a.example/x", display); self.assertIn("b.example/x", kept); self.assertIn("c.example/x", held)
        self.assertNotIn("d.example/x", text)

    def test_catalogue_says_what_became_of_each_post(self):
        self.post(1, "a.example/x"); self.post(2, "a.example/x"); self.gone(0)
        self.post(3, "b.example/<x>", at=-8000); self.gone(0)
        self.bot.sites = {"a.example"}; self.post(4, "news.example/1")
        text = self.press(OWNER, "paper")
        for words in ("DAILY KEEPSAKE", "Night guard", "replaced by", "faded at", "links to news.example", "left"):
            self.assertIn(words, text)
        self.assertNotIn("<x>", text)

    def test_catalogue_pages(self):
        for i in range(1, 31): self.post(i, f"a.example/{i}")
        pages = [self.press(OWNER, f"paper:{n}") for n in (0, 1, 2, 99)]
        self.assertEqual({i for i in range(1, 31) if any(f">#{i}</a>" in p for p in pages)}, set(range(1, 31)))
        self.assertEqual(pages[2], pages[3])

    def test_daily_paper_is_per_person_and_once_a_day(self):
        nine, ten = (int(time.mktime((2026, 3, 3, h, 5, 0, 0, 0, -1))) for h in (9, 10))
        self.press(HELPER, "daily:on"); self.api.sent.clear()
        self.bot.deliver(nine); self.assertEqual(self.api.sent, [])
        self.bot.deliver(ten); self.bot.deliver(ten + 60); self.bot.deliver(ten + 86400)
        self.assertEqual([p["chat_id"] for p in self.api.sent], [HELPER, HELPER])
