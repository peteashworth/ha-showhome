"""The Wi-Fi tree protocol, checked against packets captured from the Holiday ShowHome app."""
from custom_components.showhome import tree as T

MAC = bytes.fromhex("cc50e370a55d")
# The app's "off" command (seq 0x15, flag 4) with the phone's client id and session token.
APP_OFF = bytes.fromhex(
    "510115ad0100f0905f85532a01000000000200000001cc50e370a55d010100000000000000000a117d5b33be"
    "1a0012e3bdb8bc43b5f1655075c007859686d26a00786b543cf85770163f27fe8ad40000")
APP_REPLY = bytes.fromhex(
    "510115040100f0905f85532a010100000000000000000a117d5b33be01000000000200000001cc50e370a55d"
    "09006139eee3fcf1992fa3787669443395660000")
DISCOVERY_REPLY = bytes.fromhex(
    "5100004e" + "00" * 40 + "2800" + "64c8000000000000dd061001000000000200000001cc50e370a55d"
    + "3139322e3136382e312e313637" + "0000")


def test_header_checksum_is_crc8_of_ciphertext():
    assert T.crc8(APP_OFF[46:-2]) == APP_OFF[3]


def test_rebuilds_the_apps_off_packet_exactly():
    body = b"\x10\xff" + T.tree_command(T.CMD_SWITCH, b"\x00", flag=4)
    client = bytes.fromhex("f090") + bytes.fromhex("7d5b33be")
    pkt = T.build_packet(0x15, MAC, client, bytes.fromhex("5f85532a"), body + b"\0")
    assert pkt == APP_OFF


def test_decrypts_a_reply():
    assert T.decrypt_reply(APP_REPLY) == bytes.fromhex("64c815000000000020")


def test_parses_discovery_reply():
    assert T.parse_discovery(DISCOVERY_REPLY) == ("cc:50:e3:70:a5:5d", "192.168.1.167")
    assert T.parse_discovery(APP_OFF) is None


def test_mode_colour_command_layout():
    cmd = T.tree_command(T.CMD_MODE_COLOR, bytes([6, 4, 4, 10, 2, 0xFE, 0, 0, 0, 0xFE, 0]), flag=7)
    assert cmd[:6] == bytes([2, 0x61, 7, 0, 19, 0])  # wrapper + length of the inner block
    inner = cmd[6:]
    assert inner[5] == T.CMD_MODE_COLOR and inner[8:] == bytes([6, 4, 4, 10, 2, 0xFE, 0, 0, 0, 0xFE, 0])
    x = inner[0]
    for i, b in enumerate(inner[1:], 1):
        if i != 4:
            x ^= b
    assert x == inner[4]


async def test_drawing_mode_doesnt_replace_the_last_effect():
    """After pixels/sections the tree reports a drawing mode; "back to normal" must still know the effect."""
    from unittest.mock import AsyncMock
    c = T.TreeClient("192.0.2.1", "cc:50:e3:70:a5:5d")
    c.state.mode = c.state.effect = 6  # Twinkle
    status = bytes([0, 0, 0, 0, 0, 0x81, 0, 0, 0x19, 0])  # the tree's reply while it shows pixels
    c._command = AsyncMock(side_effect=[status, b""])
    await c.refresh()
    assert c.state.mode == 0x19 and c.state.effect == 6
    c._command = AsyncMock(return_value=b"")
    await c.set_mode(9)
    assert c.state.effect == 9
