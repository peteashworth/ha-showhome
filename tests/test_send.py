"""Delivery, confirmation and status, with a fake Bluetooth connection in place of the radio."""
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.showhome import mesh as M
from custom_components.showhome import protocol as P

from .test_init import SETS, setup


class FakeClient:
    """Records packets; a set in `answering` replies to queries addressed to it."""

    def __init__(self, answering: set[int]) -> None:
        self.answering = answering
        self.sent: list[tuple[int, bytes]] = []
        self.is_connected = True
        self.link = None
        self._first = b""

    async def write_gatt_char(self, char, data, response=False):
        if char == P.CHAR_FIRST:
            self._first = bytes(data)
            return
        dest, plain = P.decrypt_packet(self._first + bytes(data))
        dest, body = int.from_bytes(plain[:2], "little"), plain[3:]
        self.sent.append((dest, body))
        if body[4] & 0x0F == 2 and dest in self.answering:  # a query: answer from the set itself
            reply = P.mesh_packet(0x8000, b"\x01" * 10, src=dest)
            self.link.client_notify(P.CHAR_FIRST, reply[:20])
            self.link.client_notify(P.CHAR_REST, reply[20:])

    async def disconnect(self):
        self.is_connected = False


class Char:
    def __init__(self, uuid):
        self.uuid = uuid


@pytest.fixture
def radio(hass: HomeAssistant):
    """Patch connections: each set gets a FakeClient; `answering` controls who replies."""
    answering: set[int] = set()
    clients: dict[int, FakeClient] = {}

    async def fake_link(self, target):
        mesh_id = target if target is not None else 0xEE3B
        if (link := self._links.get(mesh_id)) is None:
            client = FakeClient(answering)
            link = self._links[mesh_id] = M._Link(mesh_id, client)
            client.link = link
            link.client_notify = lambda c, d, link=link: self._on_notify(link, Char(c), bytearray(d))
            clients[mesh_id] = client
        return link

    with patch("homeassistant.components.bluetooth.async_register_callback", return_value=lambda: None), \
         patch("custom_components.showhome.mesh.bluetooth.async_discovered_service_info", return_value=SETS), \
         patch.object(M.ShowHomeMesh, "_link", fake_link), \
         patch.object(M, "REPEAT_GAP", 0), patch.object(M, "QUERY_WAITS", (0.02, 0.02)):
        yield answering, clients


async def test_confirmed_command_reports_got_it(hass: HomeAssistant, radio):
    answering, clients = radio
    answering.add(0x885B)
    await setup(hass)
    await hass.services.async_call("light", "turn_off", {"entity_id": "light.candy_canes_885b"}, blocking=True)
    assert hass.states.get("sensor.candy_canes_885b_status").state == "✓ Got it"
    assert hass.states.get("light.candy_canes_885b").state == "off"
    assert [d for d, _ in clients[0x885B].sent] == [0x885B] * 3  # cmd x2, then one query


async def test_unanswered_command_rolls_back_and_raises(hass: HomeAssistant, radio):
    await setup(hass)
    seen_during_send = []
    real_send = M.ShowHomeMesh.send

    async def watching_send(self, dest, *datas):
        seen_during_send.append(hass.states.get("light.candy_canes_ee3b").state)
        await real_send(self, dest, *datas)

    with patch.object(M.ShowHomeMesh, "send", watching_send), pytest.raises(HomeAssistantError):
        await hass.services.async_call("light", "turn_off", {"entity_id": "light.candy_canes_ee3b"}, blocking=True)
    assert seen_during_send == ["off"]  # shown straight away
    assert hass.states.get("light.candy_canes_ee3b").state == "on"  # then put back
    assert hass.states.get("sensor.candy_canes_ee3b_status").state == "⚠ No reply, try again"


async def test_all_reports_which_set_missed_it(hass: HomeAssistant, radio):
    answering, clients = radio
    answering.add(0xEE3B)
    await setup(hass)
    await hass.services.async_call("light", "turn_off", {"entity_id": "light.all_holiday_lights"}, blocking=True)
    assert hass.states.get("sensor.all_holiday_lights_status").state == "⚠ No reply from Candy Canes 885B"
    assert hass.states.get("light.all_holiday_lights").state == "off"  # one set got it: keep it
    # set 885B only heard the broadcast relayed, so it got its own copy
    assert any(d == 0x885B and b[4] & 0x0F == 3 for d, b in clients[0x885B].sent)
    # set EE3B carried the broadcast itself, so it was only asked to confirm
    assert not any(d == 0xEE3B and b[4] & 0x0F == 3 for d, b in clients[0xEE3B].sent)
