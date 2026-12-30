"""The Daily Keepsake: the log, as reported by the staff of a very small museum."""
import random
import time
from collections import Counter
from html import escape

OPENINGS = [
    "The statues have swapped places again. It suits them.",
    "A visitor asked for the exit and was shown three.",
    "Mildred the pigeon is now Head Curator. She accepted by sitting on the paperwork.",
    "The gift shop has sold its last spoon. Staff are being brave.",
    "Somebody dusted the dinosaur. It is visibly pleased.",
    "The cloakroom has returned more umbrellas than it was given.",
    "The echo in the east wing has started answering first.",
    "Today's main exhibit is a locked door. Reviews are excellent.",
]
LINES = {   # kind: (icon, [when none, when one, when many])
    "arrived": ("📬", [
        ["No deliveries. The doorbell practised anyway.", "Nothing arrived. We re-labelled the chairs."],
        ["One new piece arrived, wrapped in newspaper. This one.", "One new piece arrived and asked where to stand."],
        ["{n} new pieces arrived, all marked FRAGILE, all lying.", "{n} new pieces arrived and formed an orderly queue."]]),
    "replaced": ("🖼", [
        ["Nothing was swapped out.", "Every frame kept its picture."],
        ["One piece was swapped for a newer copy of itself.", "One piece gave up its frame to a fresher version."],
        ["{n} pieces were swapped for newer copies of themselves.", "{n} pieces gave up their frames to fresher versions."]]),
    "faded": ("🍂", [
        ["Nothing faded.", "No labels curled at the edges."],
        ["One piece faded on schedule, with dignity.", "One piece reached closing time and saw itself out."],
        ["{n} pieces faded on schedule, with dignity.", "{n} pieces reached closing time and saw themselves out."]]),
    "kept": ("🗄", [
        ["Nothing joined the permanent collection. The cabinet is patient.", "No keepsakes today. Mildred kept the key warm."],
        ["One piece joined the permanent collection. There was cake.", "One keepsake was chosen. It is trying to act normal."],
        ["{n} pieces joined the permanent collection. There was cake.", "{n} keepsakes were chosen. The cabinet is humming."]]),
    "dropped": ("☎️", [
        ["The telephone behaved.", "The telephone line held all day. We are suspicious."],
        ["The telephone went dead once. Mildred was on the cord.", "The line dropped once, then apologised."],
        ["The telephone went dead {n} times. Mildred was on the cord.", "The line dropped {n} times, then apologised."]]),
}
CLOSINGS = [
    "Lost property: one glove, still waving.",
    "Please do not feed the portraits. They remember.",
    "The guided tour leaves at noon and has asked not to be followed.",
    "Volunteers needed to stand very still on Thursdays.",
    "The suggestion box has made a suggestion.",
    "The café is open. The soup is on loan from Belgium.",
    "Visitors are reminded that the stairs are also art.",
    "Tomorrow's edition has already happened and was lovely.",
]


def edition(events, now):
    """The short daily edition. The same day always picks the same words."""
    day = time.localtime(now)
    pick = random.Random(time.strftime("%Y-%j", day)).choice
    counts = Counter(kind for _, kind, *_ in events)
    out = [f"🗞 <b>THE DAILY KEEPSAKE</b>\n<i>{time.strftime('%A', day)} {day.tm_mday} {time.strftime('%B', day)}"
           " · a day in review</i>", pick(OPENINGS)]
    out.append("\n".join(f"{icon} " + pick(words[min(counts[kind], 2)]).format(n=counts[kind])
                         for kind, (icon, words) in LINES.items()))
    extra = []
    hosts = Counter(e[2].split("/")[0] for e in events if e[1] == "arrived" and e[2])
    if hosts:
        host, n = hosts.most_common(1)[0]
        if n > 1:
            extra.append(f"🏛 <b>Busiest wing:</b> {escape(host)}, {n} posts")
    hours = Counter(time.localtime(e[0]).tm_hour for e in events if e[1] == "arrived")
    if sum(hours.values()) > 3:
        h = hours.most_common(1)[0][0]
        extra.append(f"🕰 <b>Rush hour:</b> {h % 12 or 12}{'am' if h < 12 else 'pm'}")
    if counts["loaned"]:
        extra.append(f"🏷 <b>Held back by staff:</b> {counts['loaned']}")
    if extra:
        out.append("\n".join(extra))
    return "\n\n".join(out + [f"<i>{pick(CLOSINGS)}</i>"])


def clock(at):
    t = time.localtime(at)
    return f"{t.tm_hour % 12 or 12}:{t.tm_min:02d}{'am' if t.tm_hour < 12 else 'pm'}"


def catalogue(events, live, link_to):
    """One entry per post, newest first, saying what became of it. live: {post: its state now}."""
    posts = {}
    for at, kind, detail, post, other in events:
        if post:
            posts.setdefault(post, []).append((at, kind, detail, other))
    out = []
    for post, seen in sorted(posts.items(), reverse=True):
        at, kind, detail, other = seen[-1]
        page = next((d for _, k, d, _ in seen if k in ("arrived", "replaced", "faded", "removed") and d), "")
        refused = next((d for _, k, d, _ in reversed(seen) if k == "refused"), "")
        if post in live:
            fate = live[post] + (f"\n   ⚠ Telegram refused to delete it: {escape(refused)}" if refused else "")
        else:
            fate = {
                "replaced": "🖼 replaced" + (f" by {link_to(other)}" if other else "") + f" at {clock(at)}",
                "faded": f"🍂 faded at {clock(at)}",
                "removed": f"🚪 taken down by someone, spotted at {clock(at)}",
                "ignored": "🔍 not tracked, links to " + ", ".join(sorted({escape(d) for _, k, d, _ in seen if k == "ignored"})),
                "unreachable": f"☎️ its link to {escape(detail)} would not open",
                "kept": "🗄 marked as a keepsake", "loaned": "🏷 held back by staff",
            }.get(kind, "✂️ its link was edited out")
        out.append(f"{clock(seen[0][0])} {link_to(post)}" + (f" <b>{escape(page[:60])}</b>" if page else "") + f"\n   {fate}")
    return out
