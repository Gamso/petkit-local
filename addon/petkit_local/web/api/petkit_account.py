"""Settings -> PetKit cloud: the owner's PetKit account (`http/cloud_account.py`).

The password travels here once, in a POST body, and is never sent back.
"""
from __future__ import annotations

import logging

from aiohttp import web

from petkit_local.http.cloud_account import AccountRejected
from petkit_local.web.api._common import _json_body, _refuse
from petkit_local.web.appkeys import PETKIT_ACCOUNT

log = logging.getLogger(__name__)


async def api_petkit_account(request: web.Request) -> web.Response:
    """`GET` shows it, `POST {username, password, country}` keeps it, `DELETE` forgets it.

    Keeping one signs in to nothing: a wrong password shows at the first check.
    """
    account = request.app[PETKIT_ACCOUNT]
    if request.method == "DELETE":
        await account.forget()
        log.info("PetKit account removed from the panel")
    elif request.method == "POST":
        body = await _json_body(request)
        try:
            await account.store(body.get("username"), body.get("password"), body.get("country"))
        except AccountRejected as e:
            raise _refuse(web.HTTPBadRequest, str(e)) from None
        log.info("PetKit account set from the panel")
    return web.json_response({"ok": True, **account.view()})
