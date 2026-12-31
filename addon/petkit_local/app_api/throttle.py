"""Who is asking, and how long they must wait after getting the password wrong.

Two things a login endpoint on the open internet needs and nothing else here
does.

`client_address` decides which address a request is charged to. Behind a
reverse proxy every request arrives from the proxy, so the real address has to
come from a header — and a header is whatever the sender wrote. So a header is
believed only for who passed it on. `X-Forwarded-For` is followed back through
proxies: an address of the home network (where a reverse proxy runs, and where
nobody on the internet can call from) or one the owner listed in the panel, for
a proxy that is elsewhere. `CF-Connecting-IP` is read only when the address that
handed the request over is Cloudflare's own, because Cloudflare always writes
that header itself and anyone else can write anything in it. A caller on the
internet with no proxy in between is charged to its own address, whatever it
sends.

What that cannot tell: a network that hides every caller behind one local
address, and somebody already on the LAN, can still claim an address. The global
ceiling below holds for them, as it does for an attack from many addresses.

`LoginThrottle` makes a wrong password expensive. Each failure locks the
address out for twice as long as the one before (1 s, 2 s, 4 s ... capped at
15 min), and a success clears it. A second, global ceiling bounds failures
across ALL addresses, because a list of addresses is cheap to come by and each
attempt costs us a scrypt hash. An attempt under way counts as a failure until
it is judged (`begin`/`end`): the hash takes a moment, and attempts sent
together would otherwise all be let in before the first of them failed. Both
are in memory and bounded: a restart
forgets them, which costs an attacker nothing they could not get by waiting.
"""
from __future__ import annotations

import ipaddress
import time
from collections import OrderedDict, deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from aiohttp import web

IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network
IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

#: First lockout, in seconds. Doubles with every further failure.
BASE_DELAY = 1.0
#: The longest one address is ever made to wait.
MAX_DELAY = 15 * 60.0
#: A failure older than this no longer counts towards the next lockout.
FORGET_AFTER = 24 * 3600.0
#: Addresses remembered at once; the least recently failed is dropped first.
MAX_TRACKED = 4096
#: Failures from everywhere, within `GLOBAL_WINDOW`, before every login waits.
GLOBAL_MAX_FAILURES = 100
GLOBAL_WINDOW = 10 * 60.0

#: Where a proxy of the home's own calls from. Not `is_private`, which also
#: covers documentation ranges, nor 100.64.0.0/10: an internet provider puts its
#: other customers there.
LOCAL_NETWORKS = tuple(ipaddress.ip_network(net) for net in (
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
    "::1/128", "fc00::/7", "fe80::/10",
))

#: The addresses Cloudflare connects to an origin from: www.cloudflare.com/ips,
#: read on 2026-12-31. Nobody can send a request of their own making from one
#: (its VPN and its Workers' raw sockets leave from others). One missing here
#: costs little: its visitors then share a lockout.
CLOUDFLARE_NETWORKS = tuple(ipaddress.ip_network(net) for net in (
    "173.245.48.0/20", "103.21.244.0/22", "103.22.200.0/22", "103.31.4.0/22",
    "141.101.64.0/18", "108.162.192.0/18", "190.93.240.0/20", "188.114.96.0/20",
    "197.234.240.0/22", "198.41.128.0/17", "162.158.0.0/15", "104.16.0.0/13",
    "104.24.0.0/14", "172.64.0.0/13", "131.0.72.0/22",
    "2400:cb00::/32", "2606:4700::/32", "2803:f800::/32", "2405:b500::/32",
    "2405:8100::/32", "2a06:98c0::/29", "2c0f:f248::/32",
))


def parse_ip(value: str | None) -> IPAddress | None:
    """`value` as an address, IPv4-mapped IPv6 unwrapped; None if it is not one."""
    if not value:
        return None
    try:
        ip = ipaddress.ip_address(value.strip())
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def parse_networks(entries: Iterable[str]) -> list[IPNetwork]:
    """Each entry as a network; a bare address is a /32 or /128.

    Raises:
        ValueError: an entry is neither an address nor a CIDR. The message
            names it, so the panel can say which one.
    """
    networks: list[IPNetwork] = []
    for entry in entries:
        text = str(entry).strip()
        if not text:
            continue
        try:
            networks.append(ipaddress.ip_network(text, strict=False))
        except ValueError:
            raise ValueError(f"not an address or CIDR: {text!r}") from None
    return networks


def _within(ip: IPAddress, networks: Iterable[IPNetwork]) -> bool:
    return any(ip in net for net in networks)


def client_address(request: web.Request, trusted: list[IPNetwork]) -> str:
    """The address a request is charged to, as a string.

    Walks back from the TCP peer through `X-Forwarded-For`, right to left: each
    hop was written by the one after it, so it counts as long as that one is a
    proxy (`LOCAL_NETWORKS`, or `trusted`). The first address that is not a proxy
    is the client. If that is Cloudflare, the client is in `CF-Connecting-IP`.
    A malformed hop ends the walk: nobody vouched for what is to its left.

    With no such address, everyone in the chain is on the home network. The
    client is then the nearest one a proxy named that the owner did not list.

    Never raises; an unparseable peer is returned verbatim (aiohttp gives None
    for a Unix socket, which becomes "").
    """
    remote = request.remote or ""
    hops = [hop for header in request.headers.getall("X-Forwarded-For", [])
            for hop in header.split(",")]
    on_the_lan = ""
    for depth, text in enumerate((remote, *reversed(hops))):
        ip = parse_ip(text)
        if ip is None:
            break
        if _within(ip, CLOUDFLARE_NETWORKS):
            return str(parse_ip(request.headers.get("CF-Connecting-IP")) or ip)
        if _within(ip, trusted):
            continue
        if not _within(ip, LOCAL_NETWORKS):
            return str(ip)
        if depth and not on_the_lan:
            on_the_lan = str(ip)
    return on_the_lan or remote


@dataclass
class _Record:
    failures: int = 0
    locked_until: float = 0.0
    last_failure: float = 0.0


class LoginThrottle:
    """Per-address exponential lockout plus a global failure ceiling.

    `begin` is asked BEFORE the password is even hashed, so a locked-out
    address costs us a dictionary lookup and nothing else. An attempt it lets
    in must be closed with `end`, after `failure` or `success`.
    """

    def __init__(self, *, clock: Callable[[], float] = time.monotonic,
                 base_delay: float = BASE_DELAY, max_delay: float = MAX_DELAY,
                 forget_after: float = FORGET_AFTER, max_tracked: int = MAX_TRACKED,
                 global_max_failures: int = GLOBAL_MAX_FAILURES,
                 global_window: float = GLOBAL_WINDOW) -> None:
        self._clock = clock
        self._base = base_delay
        self._max = max_delay
        self._forget = forget_after
        self._max_tracked = max_tracked
        self._global_window = global_window
        self._records: OrderedDict[str, _Record] = OrderedDict()
        # Bounded by construction: only the newest `global_max_failures` matter.
        self._recent: deque[float] = deque(maxlen=global_max_failures)
        #: Addresses with an attempt under way, at most one each.
        self._pending: set[str] = set()

    def __len__(self) -> int:
        return len(self._records)

    def retry_after(self, address: str) -> float:
        """Seconds `address` must still wait before a login is even tried; 0 if none."""
        now = self._clock()
        waits = [0.0]
        if len(self._recent) == self._recent.maxlen and self._recent:
            # The ceiling is reached until its oldest failure leaves the window.
            waits.append(self._recent[0] + self._global_window - now)
        rec = self._records.get(address)
        if rec is not None:
            waits.append(rec.locked_until - now)
        return max(waits)

    def begin(self, address: str) -> float:
        """Let one attempt from `address` in (0), or say how long it must wait.

        One at a time per address, and never more under way than the global
        ceiling has room for. The check and the reservation are one step: no
        `await` may come between them.
        """
        wait = self.retry_after(address)
        if wait > 0:
            return wait
        if (address in self._pending
                or len(self._recent_failures()) + len(self._pending) >= self._recent.maxlen):
            return self._base
        self._pending.add(address)
        return 0.0

    def end(self, address: str) -> None:
        """The attempt `begin` let in has been judged, or given up."""
        self._pending.discard(address)

    def _recent_failures(self) -> list[float]:
        horizon = self._clock() - self._global_window
        return [t for t in self._recent if t > horizon]

    def failure(self, address: str) -> float:
        """Record a wrong password from `address`; returns the lockout it earned."""
        now = self._clock()
        self._recent.append(now)
        rec = self._records.pop(address, None)
        if rec is None or now - rec.last_failure > self._forget:
            rec = _Record()
        rec.failures += 1
        rec.last_failure = now
        delay = min(self._max, self._base * 2 ** min(rec.failures - 1, 32))
        rec.locked_until = now + delay
        self._records[address] = rec  # re-inserted last: the newest failure
        while len(self._records) > self._max_tracked:
            self._records.popitem(last=False)
        return delay

    def success(self, address: str) -> None:
        """A right password clears that address's record (not the global one)."""
        self._records.pop(address, None)
