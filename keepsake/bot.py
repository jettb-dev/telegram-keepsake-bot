"""The rules, the menu and the main loop."""
import logging
import random
import time
from html import escape

from . import paper
from .links import Follower, host_of, links_in, on_site, same_place
from .store import Store
from .telegram import ApiError

UPDATES = ["message", "edited_message", "message_reaction", "my_chat_member", "callback_query"]
DEFAULT_HOURS = 2
HOUR_CHOICES = (1, 2, 4, 8)
RETRY = 300             # seconds before a refused deletion is tried again
LINK_TRIES = 6          # how often a link that won't open is tried again
BATCH = 100
PAPER_HOUR = 10         # local time, morning
PER_PAGE = 12           # catalogue entries per page

log = logging.getLogger("keepsake")


class Bot:
    def __init__(self, api, store: Store, group, owner, helpers=(), readers=(), sites=(), keep_emoji="🏆", follow=None):
        self.api, self.store, self.owner = api, store, owner
        self.keepers = {owner, *helpers}            # whose reaction protects a post
        self.menu_users = {owner, *helpers, *readers}
        self.sites, self.keep_emoji = set(sites), keep_emoji
        self.follow = follow or Follower()
        # Telegram gives a group a new id when it becomes a supergroup.
        self.configured = group
        self.group = int(store.get(f"moved:{group}", group)) if group else None
        self.waiting = {}       # message id -> (message, tries, when to try its links again)
        self.buttons = set()

    @property
    def paused(self):
        return self.store.get("paused") == "1"

    @property
    def hours(self):
        return int(self.store.get("hours", DEFAULT_HOURS))

    # ---- what happens in the group ----

    def handle(self, update):
        if "message_reaction" in update:
            return self.on_reaction(update["message_reaction"])
        if "callback_query" in update:
            return self.on_button(update["callback_query"])
        msg = update.get("message") or update.get("edited_message")
        event = msg or update.get("my_chat_member")
        if not event:
            return
        chat = event["chat"]
        if chat.get("type") == "private":
            if "message" in update and msg["from"]["id"] in self.menu_users:
                self.add_menu_button(chat["id"])
                self.show("sendMessage", chat_id=chat["id"])
        elif self.group is None:
            log.info("Heard from %r. To look after it, set GROUP_ID=%s", chat.get("title"), chat["id"])
        elif msg and chat["id"] == self.group:
            self.on_message(msg, edited="edited_message" in update)

    def on_message(self, msg, edited=False, tries=0):
        if msg.get("migrate_to_chat_id"):
            self.group = msg["migrate_to_chat_id"]
            self.store.set(f"moved:{self.configured}", self.group)
            self.store.start_over()
            log.info("The group was upgraded; now looking after %s", self.group)
            return
        mid, album = msg["message_id"], msg.get("media_group_id")
        grp = f"album:{album}" if album else f"msg:{mid}"
        known = self.store.is_tracked(grp)
        if edited and not known and msg["date"] < int(self.store.get("since")):
            return      # from before the bot arrived: not ours to tidy
        links, ignored, unsure = self.read_links(msg)
        self.waiting.pop(mid, None)
        if unsure and tries < LINK_TRIES:
            if not tries:
                self.store.note("unreachable", ", ".join(unsure), mid)
            self.waiting[mid] = (msg, tries, time.time() + 60 * (tries + 1))
        if not links:
            if unsure and known:
                return      # keep what we knew until the link can be checked
            for host in ignored if not unsure else ():
                log.info("Not tracked %s: links to %s", mid, host)
                self.store.note("ignored", host, mid)
            if not album:
                return self.store.drop(mid)
        self.store.save(mid, grp, msg["date"], links, self.hours)
        if not links:
            return
        posts = self.store.tracked()
        me = next(p for p in posts if p.grp == grp)
        if not known:
            log.info("Tracking %s: %s", mid, ", ".join(sorted(links)))
            self.store.note("arrived", me.link, me.id)
        for other in posts:
            if other is me:
                continue
            older, newer = sorted((me, other), key=lambda p: p.id)
            # A post with several links is only replaced by one that covers all of them.
            if older.links <= newer.links:
                self.store.replace(older, newer)

    def read_links(self, msg):
        """(keys of tracked links, hosts of untracked ones, hosts that could not be reached)"""
        links, ignored, unsure = set(), [], []
        for url in links_in(msg):
            try:
                landed = self.follow(url)
            except OSError as e:
                log.warning("Could not open a link in %s: %s", msg["message_id"], type(e).__name__)
                unsure.append(host_of(url))
                continue
            if not self.sites or on_site(url, self.sites) or on_site(landed, self.sites):
                links.add(same_place(landed))
            else:
                ignored.append(host_of(url))
        return links, ignored, unsure

    def retry_links(self, now):
        for msg, tries, at in list(self.waiting.values()):
            if at <= now:
                self.on_message(msg, tries=tries + 1)

    def on_reaction(self, r):
        if r["chat"]["id"] != self.group:
            return
        if "user" not in r:
            log.warning("Skipped an anonymous reaction; keepers can't be anonymous admins")
            return
        post, user = r["message_id"], r["user"]["id"]
        if user not in self.keepers:
            return
        emoji = {x.get("emoji") for x in r["new_reaction"]}
        premium = [x["custom_emoji_id"] for x in r["new_reaction"] if x.get("custom_emoji_id")]
        if premium:     # Premium emoji are pictures; ask which ordinary emoji each stands for
            emoji |= {s.get("emoji") for s in self.api("getCustomEmojiStickers", custom_emoji_ids=premium)}
        if self.keep_emoji not in emoji:
            self.store.unkeep(post, user)
        elif self.store.keep(post, user):
            log.info("Keepsake %s marked by %s", post, user)
            self.store.note("kept" if user == self.owner else "loaned", post=post)

    # ---- tidying ----

    def sweep(self, now):
        if self.paused:
            return
        for post in self.store.tracked():
            if post.kept_by & self.keepers or post.due_at > now:
                continue
            gone = False
            for mid in post.ids:
                try:
                    self.api("deleteMessage", chat_id=self.group, message_id=mid)
                except ApiError as e:
                    if e.code == 429:
                        raise
                    if "not found" in e.text.lower():
                        self.forget(post, mid)
                        continue
                    log.warning("Could not delete %s, will retry: %s", mid, e)
                    if not self.store.noted("refused", post.id):
                        self.store.note("refused", e.text, post.id)
                    self.store.retry_later(mid, now + RETRY)
                    continue
                self.store.drop(mid)
                gone = True
            if gone:
                kind = "replaced" if post.replaced_by else "faded"
                log.info("Deleted %s (%s)", post.id, kind)
                self.store.note(kind, post.link, post.id, post.replaced_by or None)
        self.store.tidy(now)

    def forget_deleted(self):
        """Stop tracking posts that someone deleted by hand.

        Telegram never tells bots about those, so ask: trying to edit another person's post always fails,
        and the reason it gives says whether the post still exists."""
        posts = self.store.tracked()
        for post in posts[-20:] + random.sample(posts[:-20], min(10, len(posts[:-20]))):
            for mid in post.ids:
                try:
                    self.api("editMessageReplyMarkup", chat_id=self.group, message_id=mid)
                except ApiError as e:
                    if e.code == 429:
                        return
                    if "message to edit not found" in e.text:
                        self.forget(post, mid)
                except OSError:
                    return

    def forget(self, post, mid):
        self.store.drop(mid)
        if not self.store.is_tracked(post.grp):
            log.info("Post %s was deleted by hand", post.id)
            self.store.note("removed", post.link, post.id)

    # ---- the private menu ----

    def add_menu_button(self, user):
        """Telegram refuses this until the person has started the bot."""
        if user in self.buttons:
            return
        try:
            self.api("setMyCommands", commands=[{"command": "menu", "description": "Open the menu"}],
                     scope={"type": "chat", "chat_id": user})
            self.api("setChatMenuButton", chat_id=user, menu_button={"type": "commands"})
            self.buttons.add(user)
        except (ApiError, OSError) as e:
            log.info("No menu button for %s yet: %s", user, e)

    def on_button(self, q):
        user = q["from"]["id"]
        if user not in self.menu_users or "message" not in q:
            return
        press, _, value = q.get("data", "").partition(":")
        if press in ("pause", "resume"):
            self.store.set("paused", int(press == "pause"))
        elif press == "hours" and value in map(str, HOUR_CHOICES):
            self.store.set("hours", value)
        elif press == "daily" and value in ("on", "off"):
            self.store.set(f"daily:{user}", value)
        log.info("Menu: %s by %s", q.get("data"), user)
        try:
            self.api("answerCallbackQuery", callback_query_id=q["id"])
        except (ApiError, OSError) as e:
            log.warning("Menu: %s", e)      # an old button; still show the menu
        page = (int(value) if value.isdecimal() else 0) if press in ("paper", "daily") else None
        self.show("editMessageText", page, chat_id=q["message"]["chat"]["id"], message_id=q["message"]["message_id"])

    def show(self, method, page=None, **where):
        self.forget_deleted()
        text, keys = self.home() if page is None else self.reading_room(page, where["chat_id"])
        keyboard = [[{"text": t, "callback_data": d} for t, d in row] for row in keys if row]
        try:
            self.api(method, **where, text=text, parse_mode="HTML", link_preview_options={"is_disabled": True},
                     reply_markup={"inline_keyboard": keyboard})
        except (ApiError, OSError) as e:
            if "not modified" not in str(e):
                log.warning("Menu: %s", e)

    def home(self):
        since = time.localtime(int(self.store.get("since")))
        out = ["⏸ <b>Paused</b>\n\nThe museum is closed and nothing gets cleared away. Anything overdue goes when you reopen." if self.paused else
               f"🏛 <b>Open</b>\n\nEach post is on show for {self.hours}h, unless a newer copy takes its frame first."]
        out += [x for x in self.trouble() if not x.startswith("⏸")]
        posts = self.store.tracked()[::-1]
        owners = [p for p in posts if self.owner in p.kept_by]
        loaned = [p for p in posts if p not in owners and p.kept_by & self.keepers]
        for title, some in (("⏳ On display right now", [p for p in posts if p not in owners and p not in loaned]),
                            (f"{self.keep_emoji} Keepsakes since {since.tm_mday} {time.strftime('%B', since)}", owners),
                            ("🏷 Held back by staff", loaned)):
            if some or some is not loaned:
                rows = [self.row(p) for p in some[:10]] + ([f"and {len(some) - 10} more"] if len(some) > 10 else [])
                out.append("\n".join([f"<b>{title}: {len(some)}</b>", *rows]))
        keys = [[(f"✓ {h}h" if h == self.hours else f"{h}h", f"hours:{h}") for h in HOUR_CHOICES],
                [("▶ Resume", "resume") if self.paused else ("⏸ Pause", "pause"), ("🔄 Refresh", "refresh")],
                [("🗞 The Daily Keepsake", "paper")]]
        return "\n\n".join(out), keys

    def reading_room(self, page, user):
        """The paper, a health check, and an entry for every post in the last 24 hours."""
        now = time.time()
        events = self.store.events(now - 86400)
        live = {p.id: self.state(p) for p in self.store.tracked()}
        entries = paper.catalogue(events, live, self.link_to)
        pages = max(1, -(-len(entries) // PER_PAGE))
        page = min(page, pages - 1)
        out = []
        if page == 0:
            drops = [e[0] for e in events if e[1] == "dropped"]
            health = self.trouble() or ["✅ Doors open, lights on, all permissions in order."]
            if drops:
                health.append(f"☎️ The line dropped {len(drops)}×, most recently at {paper.clock(drops[-1])}. It reconnects on its own.")
            out += [paper.edition(events, now), "\n".join(["🔦 <b>Night guard's report</b>", *health])]
        out.append("🗂 <b>Catalogue</b>" + (f" · page {page + 1} of {pages}" if pages > 1 else ""))
        out += entries[page * PER_PAGE:(page + 1) * PER_PAGE] or ["The shelves are empty."]
        out.append("<i>Something missing? Only posts with links are catalogued, and only ones Telegram passes on.</i>")
        daily = self.store.get(f"daily:{user}") == "on"
        keys = [[("◀ Newer", f"paper:{page - 1}")] * (page > 0) + [("Older ▶", f"paper:{page + 1}")] * (page < pages - 1),
                [(f"🔔 Daily at {PAPER_HOUR}am: on", "daily:off") if daily else ("🔕 Daily: off", "daily:on"), ("⬅ Back", "home")]]
        return "\n\n".join(out), keys

    def state(self, post):
        if self.owner in post.kept_by:
            return f"{self.keep_emoji} keepsake"
        if post.kept_by & self.keepers:
            return "🏷 held back by staff"
        left = int((post.due_at - time.time()) // 60)
        return f"⏳ {left // 60}h {left % 60:02d}m left" if left > 0 else "⏳ due now"

    def row(self, post):
        name = f'<a href="{self.address(post.id)}">{escape(post.link[:60])}</a>'
        return name if post.kept_by & self.keepers else f"{name} · {self.state(post).removeprefix('⏳ ')}"

    def address(self, post):
        return f"https://t.me/c/{str(self.group).removeprefix('-100')}/{post}"

    def link_to(self, post):
        return f'<a href="{self.address(post)}">#{post}</a>'

    def trouble(self):
        """Whatever is stopping the bot from doing its job, with the fix."""
        out = ["⏸ Closed for now. Press Resume to start clearing posts again."] if self.paused else []
        try:
            me = self.api("getChatMember", chat_id=self.group, user_id=self.api("getMe")["id"])
            if not me.get("can_delete_messages"):
                out.append("⚠ I'm missing the <b>Delete messages</b> admin right. Add it in the group's admin settings.")
            allowed = self.api("getChat", chat_id=self.group).get("available_reactions")
            if allowed is not None and not any(x.get("emoji") == self.keep_emoji for x in allowed):
                out.append(f"⚠ {self.keep_emoji} is switched off as a reaction here, so nobody can mark keepsakes.")
        except (ApiError, OSError):
            out.append("⚠ The group isn't answering. Give it a minute, then refresh.")
        return out

    def deliver(self, now):
        """Send today's paper to everyone who takes it daily."""
        t = time.localtime(now)
        today = time.strftime("%Y-%m-%d", t)
        if t.tm_hour < PAPER_HOUR:
            return
        for user in self.menu_users:
            if self.store.get(f"daily:{user}") != "on" or self.store.get(f"delivered:{user}") == today:
                continue
            try:
                self.api("sendMessage", chat_id=user, text=paper.edition(self.store.events(now - 86400), now),
                         parse_mode="HTML", link_preview_options={"is_disabled": True})
            except ApiError as e:
                if e.code == 429:
                    raise
                log.warning("Paper not delivered to %s: %s", user, e)
            self.store.set(f"delivered:{user}", today)

    # ---- the main loop ----

    def step(self, wait):
        """Handle one batch of updates. Returns True once the backlog is drained."""
        batch = self.api("getUpdates", offset=int(self.store.get("offset", 0)), limit=BATCH, timeout=wait,
                         allowed_updates=UPDATES)
        for update in batch:
            self.handle(update)
            self.store.set("offset", update["update_id"] + 1)
        return len(batch) < BATCH

    def greet(self):
        log.info("Running as @%s", self.api("getMe")["username"])
        for user in self.menu_users:
            self.add_menu_button(user)
        if self.group is None:
            log.warning("No GROUP_ID yet, so nothing will be deleted. Write something in the group and its id will appear here.")
            return
        for problem in self.trouble():
            log.warning(problem)
        log.info("Looking after group %s", self.group)

    def run(self):
        greeted, wait, looked = False, 0, 0
        while True:
            try:
                if not greeted:
                    self.greet()
                    greeted = True
                # Keepsakes marked while the bot was down must be read before anything is deleted.
                drained = self.step(wait)
                if self.group is None:
                    wait = 50
                    continue
                wait = 0
                if drained:
                    now = time.time()
                    self.deliver(int(now))
                    self.retry_links(now)
                    self.sweep(int(now))
                    if now - looked > 600:
                        self.forget_deleted()
                        looked = now
                    due = [w[2] for w in self.waiting.values()]
                    if not self.paused:
                        due += [p.due_at for p in self.store.tracked() if not p.kept_by & self.keepers]
                    wait = int(max(1, min([50, *(at - time.time() for at in due)])))
            except ApiError as e:
                log.error("Telegram: %s", e)
                self.stumble(e.retry_after)
                wait = 0
            except (OSError, ValueError) as e:
                log.error("Connection: %s", type(e).__name__)
                self.stumble()
                wait = 0

    def stumble(self, pause=0):
        self.store.note("dropped")
        time.sleep(max(pause, 5))
