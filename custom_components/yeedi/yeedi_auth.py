"""Yeedi account login for deebot_client.

Yeedi runs its own account system, separate from Ecovacs. Logging in on the
Ecovacs backend (deebot_client's default) can succeed if the same email also
has an Ecovacs account, but that account holds no Yeedi vacuums, so the
integration ends up with zero devices.

Only the login differs; device list, commands and MQTT all use the shared
ecouser.net servers. This module swaps the login part of deebot_client's
auth client for the Yeedi one, mirroring ecovacs-deebot.js with
authDomain = "yeedi.com" (what matterbridge-ecovacs-yeedi uses):

* login host         gl-{country}-api.yeedi.com
* auth code host     gl-{country}-openapi.yeedi.com
* app code/version   yd_global_e / 1.3.0
* app keys           Yeedi keys instead of Ecovacs keys
* loginByItToken org ECOYDWW (ECOYDCN in China)

Everything else (request signing, email device verification, token refresh,
authenticated posts) is reused from deebot_client.
"""

from __future__ import annotations

import time
from typing import Any
from urllib.parse import urljoin

from aiohttp import ClientSession
from deebot_client import authentication as _auth
from deebot_client.authentication import (
    Authenticator,
    RestConfiguration,
    create_rest_config,
)
from deebot_client.const import COUNTRY_CHINA, PATH_API_USERS_USER, REALM
from deebot_client.exceptions import AuthenticationError
from deebot_client.util.continents import get_continent
from deebot_client.util.countries import get_ecovacs_country

from .const import AccountType

YEEDI_DOMAIN = "yeedi.com"
YEEDI_APP_CODE = "yd_global_e"
YEEDI_APP_VERSION = "1.3.0"
YEEDI_CLIENT_KEY = "1581917520081"
YEEDI_CLIENT_SECRET = "ed5b3dd9a0253de7d90305d077eb5fee"  # noqa: S105
YEEDI_AUTH_CLIENT_KEY = "1581923437995"
YEEDI_AUTH_CLIENT_SECRET = "304a71592690995b2bb304e66b5ddee6"  # noqa: S105

_AuthClient = _auth._AuthClient  # noqa: SLF001

# deebot_client internals this module relies on. Checked at import so an
# incompatible deebot_client version fails loudly instead of silently
# logging in to the wrong backend.
_REQUIRED = (
    "_AuthClient__do_auth_response",
    "_AuthClient__sign",
    "_AuthClient__request_metadata",
    "_AuthClient__call_private_api",
    "_AuthClient__call_auth_api",
    "_AuthClient__call_login_by_it_token",
    "login",
    "request_device_verification_code",
    "verify_device",
    "post",
)
_missing = [name for name in _REQUIRED if not hasattr(_AuthClient, name)]
if _missing or not hasattr(_auth, "_PRIVATE_API_PATH_FORMAT"):
    raise ImportError(
        "Installed deebot_client is incompatible with the Yeedi login "
        f"(missing: {', '.join(_missing) or '_PRIVATE_API_PATH_FORMAT'})"
    )


def create_yeedi_rest_config(
    session: ClientSession,
    *,
    device_id: str,
    alpha_2_country: str,
    override_rest_url: str | None = None,
) -> RestConfiguration:
    """Create a rest configuration pointing the login at Yeedi."""
    country = get_ecovacs_country(alpha_2_country)
    if override_rest_url:
        portal_url = login_url = auth_code_url = override_rest_url
    else:
        tld = "cn" if alpha_2_country == COUNTRY_CHINA else "com"
        domain = YEEDI_DOMAIN.replace(".com", f".{tld}")
        country_url = country.lower()
        login_url = f"https://gl-{country_url}-api.{domain}"
        auth_code_url = f"https://gl-{country_url}-openapi.{domain}"
        if alpha_2_country == COUNTRY_CHINA:
            portal_url = "https://portal.ecouser.net"
        else:
            # Same data-center host ecovacs-deebot.js uses for Yeedi
            portal_url = (
                f"https://api-app.dc-{get_continent(alpha_2_country)}.ww.ecouser.net"
            )

    return RestConfiguration(
        session=session,
        device_id=device_id,
        country=country,
        portal_url=portal_url,
        login_url=login_url,
        auth_code_url=auth_code_url,
    )


class YeediAuthClient(_AuthClient):
    """deebot_client auth client using the Yeedi account backend."""

    def __init__(
        self, config: RestConfiguration, account_id: str, password_hash: str
    ) -> None:
        """Initialize the client."""
        super().__init__(config, account_id, password_hash)
        self._meta["appCode"] = YEEDI_APP_CODE
        self._meta["appVersion"] = YEEDI_APP_VERSION

    # The overrides below replace name-mangled private methods of _AuthClient,
    # so every call inside it (login, device verification) goes through them.

    async def _AuthClient__call_private_api(  # noqa: N802
        self, endpoint: str, params: dict[str, str | int]
    ) -> Any:
        url = urljoin(
            self._config.login_url,
            _auth._PRIVATE_API_PATH_FORMAT.format(endpoint=endpoint, **self._meta),  # noqa: SLF001
        )
        return await self._AuthClient__do_auth_response(
            url,
            _AuthClient._AuthClient__sign(
                {**params, **_AuthClient._AuthClient__request_metadata()},
                self._meta,
                YEEDI_CLIENT_KEY,
                YEEDI_CLIENT_SECRET,
            ),
        )

    async def _AuthClient__call_auth_api(  # noqa: N802
        self, access_token: str, user_id: str
    ) -> str:
        params: dict[str, str | int] = {
            "uid": user_id,
            "accessToken": access_token,
            "bizType": "",  # as sent by ecovacs-deebot.js for Yeedi
            "deviceId": self._meta["deviceId"],
            "authTimespan": int(time.time() * 1000),
        }
        url = urljoin(self._config.auth_code_url, "/v1/global/auth/getAuthCode")
        response = await self._AuthClient__do_auth_response(
            url,
            _AuthClient._AuthClient__sign(
                params,
                {"openId": "global"},
                YEEDI_AUTH_CLIENT_KEY,
                YEEDI_AUTH_CLIENT_SECRET,
            ),
        )
        if not isinstance(response, dict) or "authCode" not in response:
            raise AuthenticationError("Invalid Yeedi auth code response")
        return str(response["authCode"])

    async def _AuthClient__call_login_by_it_token(  # noqa: N802
        self, user_id: str, auth_code: str
    ) -> dict[str, str]:
        china = self._config.country == COUNTRY_CHINA
        data = {
            "edition": "ECOGLOBLE",
            "userId": user_id,
            "token": auth_code,
            "realm": REALM,
            "resource": self._config.device_id,
            "org": "ECOYDCN" if china else "ECOYDWW",
            "last": "",
            "country": "Chinese" if china else self._config.country,
            "todo": "loginByItToken",
        }
        for _ in range(3):
            resp = await self.post(PATH_API_USERS_USER, data)
            if resp.get("result") == "ok":
                return resp
            if resp.get("error") == "set token error.":
                continue
            msg = (
                f"failure {resp.get('error')} ({resp.get('errno')}) "
                f"for call {PATH_API_USERS_USER}"
            )
            raise AuthenticationError(msg)
        raise AuthenticationError("failed to login with token")


class YeediAuthenticator(Authenticator):
    """deebot_client Authenticator that logs in to a Yeedi account."""

    def __init__(
        self, config: RestConfiguration, account_id: str, password_hash: str
    ) -> None:
        """Initialize the authenticator."""
        super().__init__(config, account_id, password_hash)
        self._auth_client = YeediAuthClient(config, account_id, password_hash)


def create_authenticator(
    session: ClientSession,
    *,
    account_type: str,
    device_id: str,
    alpha_2_country: str,
    override_rest_url: str | None,
    account_id: str,
    password_hash: str,
) -> Authenticator:
    """Create the authenticator for the account the vacuum is linked to."""
    if account_type == AccountType.ECOVACS:
        create_config, authenticator = create_rest_config, Authenticator
    else:
        create_config, authenticator = create_yeedi_rest_config, YeediAuthenticator

    return authenticator(
        create_config(
            session,
            device_id=device_id,
            alpha_2_country=alpha_2_country,
            override_rest_url=override_rest_url,
        ),
        account_id,
        password_hash,
    )
