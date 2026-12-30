"""Finding links in messages, and working out when two links lead to the same place."""
import http.client
import ipaddress
import re
import socket
import ssl
import time
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit, urlunsplit

TELEGRAM = {"t.me", "telegram.me", "telegram.dog"}
TRACKING = re.compile(r"utm_\w+|fbclid|gclid|igsh(id)?|mc_[ce]id|si|ref|ref_src", re.I)
DOOR = re.compile(r"log-?in|sign-?in|consent|captcha|checkpoint|/auth\b|/sso\b", re.I)
MAX_LINKS = 4       # per post
MAX_HOPS = 6


def links_in(msg):
    """Every web address in a message, including bare ones, hidden ones and buttons."""
    raw = (msg.get("text") or msg.get("caption") or "").encode("utf-16-le")   # Telegram counts in UTF-16
    found = []
    for e in msg.get("entities") or msg.get("caption_entities") or []:
        if e.get("url"):
            found.append(e["url"])
        elif e["type"] == "url":
            found.append(raw[e["offset"] * 2:(e["offset"] + e["length"]) * 2].decode("utf-16-le", "ignore"))
    for row in msg.get("reply_markup", {}).get("inline_keyboard", []):
        found += [b["url"] for b in row if b.get("url")]
    found = [u if "://" in u else "https://" + u for u in found]
    return [u for u in dict.fromkeys(found) if u.lower().startswith(("http://", "https://"))][:MAX_LINKS]


def host_of(url):
    try:
        return (urlsplit(url).hostname or "").removeprefix("www.")
    except ValueError:
        return ""


def same_place(url):
    """A key that is equal for two links to the same page: no scheme, www, tracking or fragment."""
    try:
        u = urlsplit(url)
    except ValueError:
        return url
    query = sorted((k, v) for k, v in parse_qsl(u.query, keep_blank_values=True) if not TRACKING.fullmatch(k))
    return host_of(url) + u.path.rstrip("/") + ("?" + urlencode(query) if query else "")


def on_site(url, sites):
    host = host_of(url)
    return any(host == s or host.endswith("." + s) for s in sites)


class Follower:
    """Follows a link to where it lands, so a short link and the page behind it count as the same thing.

    Anyone in the group can post a link, so every hop is checked: addresses on this machine or its private
    network are never contacted, and the address that was checked is the one that is connected to.
    Raises OSError when a site is down."""

    def __init__(self, public_only=True):
        self.public_only, self.seen, self.tls = public_only, {}, ssl.create_default_context()

    def __call__(self, url):
        hit = self.seen.get(url)
        if not hit or hit[1] < time.time():
            self.seen = {k: v for k, v in self.seen.items() if v[1] >= time.time()}
            hit = self.seen[url] = (self.walk(url), time.time() + 600)
        return hit[0]

    def walk(self, url):
        start = url
        for _ in range(MAX_HOPS):
            if host_of(url) in TELEGRAM:
                return url
            hop = self.next_hop(url)
            if not hop:
                return url
            # Different pages can share a login wall or bounce to a home page. That doesn't make them the same.
            home = host_of(hop) == host_of(url) and not urlsplit(hop).path.strip("/") and urlsplit(url).path.strip("/")
            if home or DOOR.search(host_of(hop) + urlsplit(hop).path):
                return url
            url = hop
        return start

    def next_hop(self, url):
        try:
            u = urlsplit(url)
            host = (u.hostname or "").encode("idna").decode()
            port = u.port or {"http": 80, "https": 443}.get(u.scheme)
        except ValueError:
            return None
        if u.scheme not in ("http", "https") or not host or (self.public_only and port not in (80, 443)):
            return None
        try:
            found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except socket.gaierror as e:
            if e.errno == socket.EAI_NONAME:
                return None
            raise
        ips = sorted({f[4][0] for f in found}, key=lambda ip: ":" in ip)
        if self.public_only and not all(ipaddress.ip_address(ip).is_global for ip in ips):
            return None
        path = quote(urlunsplit(("", "", u.path or "/", u.query, "")), safe="/?&=%:;,+@!$'()*~")
        for method in ("HEAD", "GET"):      # some sites refuse HEAD
            sock = socket.create_connection((ips[0], port), 6)
            conn = http.client.HTTPConnection(host, port, timeout=6)
            try:
                conn.sock = self.tls.wrap_socket(sock, server_hostname=host) if u.scheme == "https" else sock
                conn.request(method, path, headers={"User-Agent": "Mozilla/5.0"})
                r = conn.getresponse()
                if r.status in (301, 302, 303, 307, 308) and r.getheader("Location"):
                    return urljoin(url, r.getheader("Location"))
                if r.status < 400:
                    return None
            except http.client.HTTPException as e:
                raise OSError(type(e).__name__) from None
            finally:
                conn.close()
                sock.close()
        return None
