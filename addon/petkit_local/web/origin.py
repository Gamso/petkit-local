"""Refuse what another web site made the browser send to the panel.

The panel has no login by design (SECURITY.md): Home Assistant Ingress
authenticates in front of it, and a mapped 8099 is an open debug port. That
makes "who can reach the port" the whole access rule — and a browser breaks it,
because a page from anywhere can make the browser of somebody who CAN reach the
port send a request there. A blind `text/plain` POST to `api/settings` needs no
CORS answer to take effect, and a WebSocket is not covered by the same-origin
policy at all, so `api/ws` would stream the live log to any page that asked.

A browser cannot be stopped from sending those, but it always says where the
page came from, and page script cannot change that header. So this is a check
of `Origin` against the host the request was addressed to — not authentication,
and nothing a script or `curl` has to care about: no `Origin`, no check.

That comparison is blind to one attack, DNS rebinding: a site whose own name is
made to point at the panel's address IS the same site to the browser, so
`Origin` and `Host` agree, both naming the attacker, and it may read as well as
write. What gives it away is the name itself, so `known_hosts_only` answers only
under a name nobody outside the home can own, or one the operator listed.

PANEL ONLY. The device API must never answer a device 4xx (AGENTS.md), and no
firmware sends `Origin` anyway.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import os
from urllib.parse import urlsplit

from aiohttp import web

from petkit_local.web.appkeys import CFG

log = logging.getLogger(__name__)

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_DEFAULT_PORTS = {"http": ":80", "https": ":443", "ws": ":80", "wss": ":443"}

#: Endings no public registry sells, so no attacker can have a name under them.
#: A name without a dot (`nas`, an add-on's own hostname) is in the same case.
LOCAL_SUFFIXES = (".local", ".lan", ".home.arpa", ".internal", ".localhost", ".home",
                  ".localdomain")
#: Where the Supervisor's Ingress connects from, always. Home Assistant has
#: authenticated the request and passes on the name IT was reached under.
INGRESS_PEER = "172.30.32.2"


def _host_name(authority: str) -> str:
    """The host of `host[:port]`, lower-cased, without brackets or final dot."""
    value = authority.strip().lower()
    if value.startswith("["):
        return value[1:].partition("]")[0]
    return value.partition(":")[0].rstrip(".")


def _is_local_name(name: str) -> bool:
    """Whether `name` is an address or a name only this network can answer."""
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return "." not in name or name.endswith(LOCAL_SUFFIXES)


def is_known_host(request: web.Request) -> bool:
    """Whether the panel answers under the name this request was sent to.

    Only `Host` counts, which page script cannot set. A header such as
    `X-Forwarded-Host` or `X-Ingress-Path` it can, since a rebound page is
    same-origin and needs no preflight: Ingress is told by its address.
    """
    name = _host_name(request.headers.get("Host", ""))
    if not name or _is_local_name(name):
        return True  # every browser names a host
    if request.remote == INGRESS_PEER and os.environ.get("SUPERVISOR_TOKEN"):
        return True
    config = request.app[CFG]
    # The operator's own choice of name for this machine, so theirs already.
    if name == (urlsplit(str(config.get("api_url") or "")).hostname or ""):
        return True
    return name in {_host_name(str(host)) for host in config.get("panel_hosts") or ()}


@web.middleware
async def known_hosts_only(request: web.Request, handler):
    """Answer 403 under a name that is not this network's, reads included."""
    if is_known_host(request):
        return await handler(request)
    name = _host_name(request.headers.get("Host", ""))
    log.warning("panel: refused %s %s asked under the name %r; if it is yours, add it to "
                "panel_hosts (--panel-hosts)", request.method, request.path, name)
    message = ("The panel does not answer under this name. Open it by its IP address, or add "
               "the name to the panel_hosts option (--panel-hosts outside Home Assistant).")
    if request.path.startswith("/api/"):
        return web.Response(status=403, content_type="application/json",
                            text=json.dumps({"error": message}))
    return web.Response(status=403, text=message)


def _authority(value: str, scheme: str) -> str:
    """`host[:port]` lower-cased, with the scheme's default port dropped.

    `Origin` never carries a default port and a proxy's `Host` sometimes does,
    so the two are only comparable once it is gone from both.
    """
    value = value.strip().lower()
    default = _DEFAULT_PORTS.get(scheme, "")
    if default and value.endswith(default):
        value = value[: -len(default)]
    return value


def _addressed_hosts(request: web.Request, scheme: str) -> set[str]:
    """Every name the browser may have addressed this request to.

    `Host` is the answer on a direct `http://<lan-ip>:8099`. Behind Ingress, or
    the operator's own TLS proxy, the request reaches us from a proxy that may
    have rewritten `Host` to its upstream; Home Assistant records the original
    in `X-Forwarded-Host`, which is what the browser's `Origin` matches there.

    Trusting a forwarded header is safe HERE because of who the check is
    against: a cross-site page cannot add a custom header without a CORS
    preflight, which this app never grants. Anything that can set it freely is
    not a browser and could simply omit `Origin`.
    """
    hosts = {_authority(request.headers.get("Host", ""), scheme)}
    for value in request.headers.getall("X-Forwarded-Host", ()):
        hosts.update(_authority(part, scheme) for part in value.split(","))
    hosts.discard("")
    return hosts


def is_cross_site(request: web.Request) -> bool:
    """True when a browser says this request was made by another site's page."""
    # Set by the browser itself and unforgeable from page script (`Sec-` names
    # are forbidden to it). Only sent in a secure context, so it settles the
    # HTTPS installs and says nothing on a plain `http://<lan-ip>:8099`. It is
    # also what keeps a TLS proxy working that rewrites `Host` and forwards no
    # `X-Forwarded-Host`: the browser has already vouched for the page.
    fetch_site = request.headers.get("Sec-Fetch-Site", "").lower()
    if fetch_site == "same-origin":
        return False
    if fetch_site == "cross-site":
        return True

    origin = request.headers.get("Origin")
    if origin is None:
        # curl, a script, Home Assistant's own REST calls. Every current
        # browser sends Origin on a cross-origin write and on every WebSocket.
        return False
    parts = urlsplit(origin.strip())
    if not parts.scheme or not parts.netloc:
        # "null" — a sandboxed frame, a `data:` page, a redirect chain. Never
        # the panel itself, which is always loaded from a real http(s) origin.
        return True
    scheme = parts.scheme.lower()
    return _authority(parts.netloc, scheme) not in _addressed_hosts(request, scheme)


@web.middleware
async def same_origin_writes(request: web.Request, handler):
    """Answer 403 to a cross-site write or WebSocket upgrade.

    Reads are left alone: the same-origin policy already keeps another site
    from seeing a GET's answer, and no GET here changes anything. A WebSocket
    upgrade IS a GET, and is the one read that policy does not protect.
    """
    upgrade = request.headers.get("Upgrade", "").lower() == "websocket"
    if (request.method not in SAFE_METHODS or upgrade) and is_cross_site(request):
        log.warning("panel: refused cross-site %s %s from origin %r (host %r)",
                    request.method, request.path,
                    request.headers.get("Origin"), request.headers.get("Host"))
        return web.Response(status=403, content_type="application/json",
                            text=json.dumps({"error": "cross-site request refused"}))
    return await handler(request)
