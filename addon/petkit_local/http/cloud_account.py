"""The owner's PetKit account, for the questions PetKit answers no device.

Everything else asked of PetKit is signed as a device (`cloud_fetch.py`). A
Bluetooth fountain has no such identity: whether its firmware is current is
asked by PetKit's phone app, `ctw3/upgradeCheck`, in a signed-in account's
session. Asked without one, PetKit answers code 5, "session expired".

So the owner may give this add-on their account, in the panel, and it is used
for that one question. The rule of `cloud_fetch.py` holds: only on a press,
never on a schedule. Signing in happens at the first check, not when the account
is saved, because PetKit keeps ONE session per account: signing in here signs
the phone app out. The session is therefore kept and used again until PetKit
refuses it, and only then is another opened, once.

What is stored, in `{data_dir}/petkit_account.json` (0600, atomic, never an
add-on option): the address, the country, the session, and the password as the
MD5 PetKit's login takes. That digest signs in just as the password does, so it
is a secret like it: it is never sent back to the panel and never logged.

Seen in PetKit's Android app 14.1.2: `ctw3/upgradeCheck` with `id`, `hardware`
and `firmware`, and an update taken to exist exactly when the reply has a
`file`. The login is the one py-petkit-api uses, API version included: 14.1.2
encodes the address in a way that older versions do not.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlparse

import aiohttp

from petkit_local.http.cloud_fetch import USER_AGENT, CloudRefused
from petkit_local.utils.jsonio import atomic_write_text, read_json

log = logging.getLogger(__name__)

FILENAME = "petkit_account.json"

#: Lists the server of every country, China's excepted.
PASSPORT = "https://passport.petkt.com"
CHINA_GATEWAY = "https://api.petkit.cn/6/"
#: The only domains an account is ever sent to, whatever that list says.
GATEWAY_DOMAINS = ("petkt.com", "eu-pet.com", "petktasia.com", "petkit.cn", "petkit.com")

API_VERSION = "13.2.1"

#: PetKit's `error.code`s this module acts on.
SESSION_EXPIRED = 5
UNKNOWN_USERNAME = 102
WRONG_PASSWORD = 122
UNKNOWN_ACCOUNT = 125

MAX_FIELD = 256
_COUNTRY_RE = re.compile(r"^[A-Z]{2}$")


class AccountRejected(ValueError):
    """An account that cannot be stored as typed; the message says why."""


class _Answered(CloudRefused):
    """PetKit's own `error` object, with its code."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


def _check_gateway(gateway: Any) -> str:
    """`gateway` if an account may be sent there.

    Raises:
        CloudRefused: it is not https, or not one of PetKit's domains.
    """
    text = gateway if isinstance(gateway, str) else ""
    url = urlparse(text)
    host = url.hostname or ""
    if url.scheme != "https" or not any(
            host == d or host.endswith("." + d) for d in GATEWAY_DOMAINS):
        raise CloudRefused(f"PetKit named an unexpected server ({host or 'none'}), "
                           "so the account was not sent to it")
    return text.rstrip("/") + "/"


def _timezone_offset() -> str:
    return str(time.localtime().tm_gmtoff / 3600)


class CloudAccount:
    """The stored account and its session.

    Args:
        path: Where it is kept. Read once here; written on every change.
    """

    def __init__(self, path: str | os.PathLike[str]) -> None:
        self._path = path
        self._lock = asyncio.Lock()
        raw = read_json(path, {})
        kept = raw if isinstance(raw, dict) else {}
        self._data: dict[str, str] = {
            k: v for k in ("username", "password_md5", "country", "gateway", "session")
            if isinstance(v := kept.get(k), str)}

    @property
    def is_set(self) -> bool:
        return all(self._data.get(k) for k in ("username", "password_md5", "country"))

    def view(self) -> dict[str, Any]:
        """What the panel shows. Never the password, its digest or the session."""
        return {"set": self.is_set, "username": self._data.get("username", ""),
                "country": self._data.get("country", ""),
                "signed_in": bool(self._data.get("session"))}

    async def _save(self) -> None:
        await asyncio.to_thread(atomic_write_text, self._path, json.dumps(self._data))

    async def store(self, username: Any, password: Any, country: Any) -> None:
        """Keep a new account, or correct this one. Signs in to nothing.

        An empty password keeps the stored one, for the same address only.

        Raises:
            AccountRejected: a field is missing or unusable.
        """
        name = username.strip() if isinstance(username, str) else ""
        secret = password if isinstance(password, str) else ""
        where = country.strip().upper() if isinstance(country, str) else ""
        if not name or len(name) > MAX_FIELD:
            raise AccountRejected("type the account's email address")
        if len(secret) > MAX_FIELD:
            raise AccountRejected("this password is too long")
        if not _COUNTRY_RE.match(where):
            raise AccountRejected("the country is two letters, e.g. FR")
        async with self._lock:
            digest = (hashlib.md5(secret.encode(), usedforsecurity=False).hexdigest() if secret
                      else self._data.get("password_md5", "")
                      if name == self._data.get("username") else "")
            if not digest:
                raise AccountRejected("type the account's password")
            self._data = {"username": name, "password_md5": digest, "country": where}
            await self._save()

    async def forget(self) -> None:
        """Drop the account and its session."""
        async with self._lock:
            self._data = {}
            await self._save()

    async def ask(self, http: aiohttp.ClientSession, endpoint: str, fields: dict[str, str],
                  *, check_host: Callable[[str], Awaitable[None]]) -> Any:
        """POST one app endpoint in the account's session, and return its `result`.

        Signs in when there is no session, or once more when PetKit says it is
        over. A refused sign-in is never tried again.

        Args:
            check_host: Awaited with each server before anything is sent to it.

        Raises:
            CloudRefused: no account is set, or PetKit refused.
            aiohttp.ClientError / asyncio.TimeoutError: PetKit was not reached.
        """
        async with self._lock:
            if not self.is_set:
                raise CloudRefused("no PetKit account is set in Settings")
            fresh = not (self._data.get("session") and self._data.get("gateway"))
            if fresh:
                await self._sign_in(http, check_host)
            else:
                await check_host(_check_gateway(self._data["gateway"]))
            try:
                return await self._post(http, endpoint, fields)
            except _Answered as e:
                if e.code != SESSION_EXPIRED or fresh:
                    raise
            await self._sign_in(http, check_host)
            return await self._post(http, endpoint, fields)

    async def _sign_in(self, http: aiohttp.ClientSession,
                       check_host: Callable[[str], Awaitable[None]]) -> None:
        self._data.pop("session", None)
        gateway = await self._find_gateway(http, check_host)
        await check_host(gateway)
        self._data["gateway"] = gateway
        offset = _timezone_offset()
        client = {"locale": "en-US", "name": "petkit-local", "osVersion": "16",
                  "phoneBrand": "petkit-local", "platform": "android",
                  "source": "app.petkit-android", "timezone": offset, "version": API_VERSION}
        try:
            result = await self._post(http, "user/login", {
                "oldVersion": API_VERSION, "client": json.dumps(client), "encrypt": "1",
                "region": self._data["country"].lower(), "username": self._data["username"],
                "password": self._data["password_md5"]})
        except _Answered as e:
            if e.code in (UNKNOWN_USERNAME, WRONG_PASSWORD, UNKNOWN_ACCOUNT):
                raise CloudRefused("PetKit refused the account set in Settings: check its "
                                   "address, password and country") from None
            raise CloudRefused(f"PetKit refused to sign in: {e}") from None
        session = result.get("session") if isinstance(result, dict) else None
        token = session.get("id") if isinstance(session, dict) else None
        if not isinstance(token, str) or not token:
            raise CloudRefused("PetKit signed the account in without giving a session")
        self._data["session"] = token
        await self._save()
        log.info("Signed in to PetKit with the account set in the panel")

    async def _find_gateway(self, http: aiohttp.ClientSession,
                            check_host: Callable[[str], Awaitable[None]]) -> str:
        """The server holding this account's country."""
        country = self._data["country"]
        if country == "CN":
            return _check_gateway(CHINA_GATEWAY)
        await check_host(PASSPORT)
        async with http.get(f"{PASSPORT}/v1/regionservers", headers=self._headers(),
                            ssl=True) as resp:
            result = _result("regionservers", resp.status, await resp.read())
        servers = result.get("list") if isinstance(result, dict) else None
        for entry in servers if isinstance(servers, list) else []:
            if isinstance(entry, dict) and str(entry.get("id", "")).upper() == country:
                return _check_gateway(entry.get("gateway"))
        raise CloudRefused(f"PetKit has no server for the country {country}")

    async def _post(self, http: aiohttp.ClientSession, endpoint: str,
                    fields: dict[str, str]) -> Any:
        async with http.post(self._data["gateway"] + endpoint, data=fields,
                             headers=self._headers(), ssl=True) as resp:
            return _result(endpoint, resp.status, await resp.read())

    def _headers(self) -> dict[str, str]:
        # Without a User-Agent of ours, aiohttp sends its own, and PetKit's front
        # server answers that one 403 before the API sees the request.
        headers = {"User-Agent": USER_AGENT, "X-Api-Version": API_VERSION, "X-Locale": "en-US",
                   "X-Client": "android(16;petkit-local)", "X-Img-Version": "1",
                   "X-Timezone": _timezone_offset()}
        if session := self._data.get("session"):
            headers |= {"X-Session": session, "F-Session": session}
        return headers


def _result(endpoint: str, status: int, raw: bytes) -> Any:
    """The `result` of an app endpoint's reply; None when it has none."""
    if status != 200:
        raise CloudRefused(f"{endpoint}: PetKit answered HTTP {status}", status=status)
    try:
        payload = json.loads(raw)
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        raise CloudRefused(f"{endpoint}: PetKit sent something unreadable")
    error = payload.get("error")
    if isinstance(error, dict) and error:
        code = error.get("code")
        raise _Answered(code if isinstance(code, int) else 0,
                        f"{endpoint}: PetKit refused with {code} {error.get('msg', '')}".strip())
    return payload.get("result")
