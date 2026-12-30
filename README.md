# 🏛 telegram-keepsake-bot

Busy group chats fill up with links: the same event posted five times, a flat that went last week, a poster nobody took down. This bot treats the chat like a very small museum.

- **One copy of everything.** When someone posts a link that's already up, the older post is removed.
- **Nothing stays forever.** Posts with links fade after 2 hours.
- **Unless it's a keepsake.** If the owner reacts with 🏆, the post stays for good.
- **And there's a newspaper.** The log is written up each day by the museum's staff, who are doing their best.

> 🗞 **THE DAILY KEEPSAKE**
>
> Mildred the pigeon is now Head Curator. She accepted by sitting on the paperwork.
>
> 📬 9 new pieces arrived, all marked FRAGILE, all lying.
> 🖼 4 pieces gave up their frames to fresher versions.
> 🍂 3 pieces reached closing time and saw themselves out.
> 🗄 One keepsake was chosen. It is trying to act normal.
> ☎️ The telephone went dead 2 times. Mildred was on the cord.
>
> *The café is open. The soup is on loan from Belgium.*

Ordinary conversation is never touched, and the bot never posts in the group. Everything else lives in a private menu: what's on display, the time limit, pause, and a catalogue saying what became of every post.

## Try it

You need Python 3.11 or newer. There are no dependencies.

1. Create a bot with [@BotFather](https://t.me/BotFather) and add it to your group as an admin who can delete messages.
2. Copy `settings.example.env` to `settings.env` and fill in `BOT_TOKEN` and `OWNER_ID`.
3. Run it:
   ```sh
   set -a; . ./settings.env; set +a
   python3 -m keepsake
   ```
4. Write something in the group. Its id appears in the log: put that in `GROUP_ID` and restart.
5. Send the bot a private message to open the menu.

To track only certain sites, such as a ticket shop or a flat-share board, list them in `LINK_SITES`.

## The interesting parts

**When are two links the same?** `links.py` ignores tracking tags, `www` and fragments, and follows redirects, so a short link matches the page behind it. Two pages that both bounce to the same login screen are not treated as equal.

**Opening strangers' links safely.** Anyone in the group can post a link, which makes following it a classic server-side request forgery risk. Every hop is resolved first, private and local addresses are refused, and the connection goes to the exact address that was checked, so a DNS answer can't change in between.

**Knowing when a post was deleted by hand.** Telegram doesn't tell bots. But trying to edit someone else's message always fails, and the error differs depending on whether the message still exists. That makes a harmless way to ask.

**Restarts.** After downtime, the bot reads its whole backlog before deleting anything. Otherwise it could remove a post that was marked as a keepsake while it was away.

**Counting characters.** Telegram measures link positions in UTF-16 units, so one emoji before a link shifts everything if you count the Python way.

## Limits

- Bots can't read history, so posts from before the bot arrived are left alone.
- Telegram hides other bots' posts unless Bot-to-Bot Communication Mode is on for your bot.
- Keepers can't be anonymous admins, because their reactions arrive without a name.

## Tests

```sh
python3 -m unittest discover -s tests -t .
```

They cover the rules, the menu and link following, and run the whole program against a pretend Telegram. No token or network needed.

## Licence

[MIT](LICENSE)
