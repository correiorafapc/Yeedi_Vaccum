"""Tests for the login, config flow, migration and vacuum.

Based on the config flow tests by KennebecRiver66 (pull request #1).
"""

from unittest.mock import AsyncMock, Mock, patch

from deebot_client import const as deebot_const
from deebot_client.authentication import Authenticator, _AuthClient
from deebot_client.command import DeviceCommandResult
from deebot_client.commands.json.charge_state import GetChargeState
from deebot_client.commands.json.clean import GetCleanInfo
from deebot_client.device import Device
from deebot_client.events import AvailabilityEvent
from deebot_client.exceptions import (
    DeviceVerificationRequiredError,
    InvalidAuthenticationError,
    InvalidVerificationCodeError,
)
from deebot_client.models import Credentials
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.yeedi.const import CONF_ACCOUNT_TYPE, DOMAIN
from custom_components.yeedi.yeedi_auth import YeediAuthenticator, create_authenticator
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType

CREDENTIALS = {"username": "user@example.com", "password": "hunter2", "country": "US"}
ENTRY_DATA = CREDENTIALS | {"device_id": "OLDID123", CONF_ACCOUNT_TYPE: "yeedi"}
VACUUM = {
    "did": "E0000000000000000001",
    "name": "E0000000000000000001",
    "class": "mnx7f4",
    "resource": "abcd",
    "company": "eco-ng",
    "deviceName": "yeedi vac station",
    "nick": "Robo",
}


@pytest.fixture(name="cloud")
def cloud_fixture():
    """Mock the cloud; `vacuums` can be changed by a test."""
    vacuums = [VACUUM]

    async def post(path, json, **kwargs):
        if path == deebot_const.PATH_API_APPSVR_APP:
            return {"code": 0, "devices": vacuums, "errno": "0"}
        return {"todo": "result", "result": "ok", "devices": vacuums}

    base = "custom_components.yeedi."
    with (
        patch(f"{base}controller.create_authenticator") as create,
        patch(f"{base}config_flow.create_authenticator", new=create),
        patch(f"{base}controller.MqttClient", autospec=True) as mqtt,
        patch(f"{base}config_flow.MqttClient", new=mqtt),
        patch(f"{base}controller.EcovacsController.TEARDOWN_DRAIN_S", 0),
        patch.object(
            Device,
            "_execute_command",
            return_value=DeviceCommandResult(device_reached=True),
        ) as execute,
    ):
        auth = Mock(spec=Authenticator)
        auth.authenticate = AsyncMock(return_value=Credentials("token", "user", 0))
        auth.post_authenticated = AsyncMock(side_effect=post)
        auth.subscribe.return_value = lambda: None
        create.return_value = auth
        mqtt.return_value.subscribe.return_value = lambda: None
        yield Mock(create=create, auth=auth, execute=execute, vacuums=vacuums)


async def _setup(hass, data=ENTRY_DATA, minor_version=3):
    entry = MockConfigEntry(domain=DOMAIN, data=dict(data), minor_version=minor_version)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def _start_flow(hass, user_input):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"mode": "cloud"}
    )
    assert result["step_id"] == "auth"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input
    )
    await hass.async_block_till_done()
    return result


@pytest.mark.parametrize(
    ("user_input", "expected"),
    [({}, "yeedi"), ({CONF_ACCOUNT_TYPE: "ecovacs"}, "ecovacs")],
)
async def test_account_type(hass, cloud, user_input, expected) -> None:
    """The chosen account type is stored and used by the flow and the setup."""
    result = await _start_flow(hass, CREDENTIALS | user_input)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_ACCOUNT_TYPE] == expected
    assert result["data"]["device_id"]
    assert result["result"].state is ConfigEntryState.LOADED
    assert [c.kwargs["account_type"] for c in cloud.create.call_args_list] == [
        expected,
        expected,
    ]


async def test_device_verification(hass, cloud) -> None:
    """An unverified device asks for a code and reports a wrong one."""
    cloud.auth.authenticate.side_effect = DeviceVerificationRequiredError("1013")
    result = await _start_flow(hass, CREDENTIALS)
    assert result["step_id"] == "device_verification"
    cloud.auth.request_device_verification_code.assert_awaited_once()

    cloud.auth.verify_device.side_effect = InvalidVerificationCodeError("1012")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"verification_code": "000000"}
    )
    assert result["errors"] == {"base": "invalid_verification_code"}

    cloud.auth.verify_device.side_effect = None
    cloud.auth.authenticate.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"verification_code": "123456"}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_reauth(hass, cloud) -> None:
    """Re-authentication keeps the verified device ID and account type."""
    cloud.auth.authenticate.side_effect = InvalidAuthenticationError("bad")
    data = ENTRY_DATA | {CONF_ACCOUNT_TYPE: "ecovacs"}
    entry = await _setup(hass, data)
    (flow,) = hass.config_entries.flow.async_progress()
    assert flow["step_id"] == "reauth_confirm"

    cloud.auth.authenticate.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"password": "new"}
    )
    await hass.async_block_till_done()
    assert result["reason"] == "reauth_successful"
    assert dict(entry.data) == data | {"password": "new"}
    assert entry.state is ConfigEntryState.LOADED


@pytest.mark.parametrize(
    ("data", "minor_version", "expected"),
    [
        (CREDENTIALS, 1, "ecovacs"),  # 1.0.0
        (CREDENTIALS | {"device_id": "OLDID123"}, 2, "yeedi"),  # 1.2.0 and 1.2.1
    ],
)
async def test_migration(hass, cloud, data, minor_version, expected) -> None:
    """Old entries keep the account type their version logged in to."""
    entry = await _setup(hass, data, minor_version)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.minor_version == 3
    assert entry.data[CONF_ACCOUNT_TYPE] == expected
    assert entry.data["device_id"] == data.get("device_id", entry.data["device_id"])
    assert cloud.create.call_args.kwargs["account_type"] == expected


async def test_no_vacuum_warning(hass, cloud, caplog) -> None:
    """An account without vacuums is reported."""
    cloud.vacuums.clear()
    await _setup(hass)
    assert "No supported vacuum found in this Yeedi account" in caplog.text


async def test_vacuum(hass, cloud, caplog) -> None:
    """The vacuum reports its state and accepts commands."""
    entry = await _setup(hass)
    assert "No supported vacuum" not in caplog.text
    (vacuum,) = hass.states.async_entity_ids("vacuum")
    events = entry.runtime_data.devices[0].events
    events.notify(AvailabilityEvent(available=True))

    async def handle(command, data):
        command.handle(events, {"body": {"code": 0, "msg": "ok", "data": data}})
        await hass.async_block_till_done()
        return hass.states.get(vacuum).state

    assert await handle(GetChargeState, {"isCharging": 1, "mode": "slot"}) == "docked"
    # "alert" is only the trigger of the last change, not an error
    alert = {"trigger": "alert", "state": "idle"}
    assert await handle(GetCleanInfo, alert) == "docked"

    for service in ("start", "pause", "stop", "return_to_base", "locate"):
        cloud.execute.reset_mock()
        await hass.services.async_call(
            "vacuum", service, {"entity_id": vacuum}, blocking=True
        )
        cloud.execute.assert_called_once()

    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("account_type", "cls", "host", "org"),
    [
        ("yeedi", YeediAuthenticator, "https://gl-us-api.yeedi.com/", "ECOYDWW"),
        ("ecovacs", Authenticator, "https://gl-us-api.ecovacs.com/", "ECOWW"),
    ],
)
async def test_login_server(account_type, cls, host, org) -> None:
    """Each account type logs in to its own servers."""
    urls, orgs = [], []

    async def do_auth(self, url, params):
        urls.append(url)
        return {"authCode": "code", "uid": "user", "accessToken": "access"}

    async def post(self, path, json, **kwargs):
        orgs.append(json["org"])
        return {"result": "ok", "userId": "user", "token": "tok", "last": 604800000}

    auth = create_authenticator(
        Mock(),
        account_type=account_type,
        device_id="ABCDEFGH",
        alpha_2_country="US",
        override_rest_url=None,
        account_id="user",
        password_hash="hash",
    )
    assert type(auth) is cls
    with (
        patch.object(_AuthClient, "_AuthClient__do_auth_response", do_auth),
        patch.object(_AuthClient, "post", post),
        patch.object(
            _AuthClient, "_AuthClient__encrypt_account", AsyncMock(return_value="x")
        ),
    ):
        assert (await auth.authenticate()).token == "tok"
        await auth.teardown()
    assert urls[0].startswith(host)
    assert orgs == [org]
