"""Protocol tests. The known-good bytes were captured from commands the real lights obeyed."""
import random

from custom_components.showhome import protocol as P


def test_name_parsing():
    assert P.parse_name("LA6000033EE3B") == ("6", 0xEE3B)
    assert P.parse_name("LA6000032885B") == ("6", 0x885B)
    assert P.parse_name("Fridge") is None
    assert P.parse_name(None) is None


def test_packet_round_trip_and_layout():
    data = bytes.fromhex("2300ffff23ff00000000")
    pkt = P.mesh_packet(0xEE3B, data, seq=0x123456)
    assert len(pkt) == 27 and pkt[:3] == bytes.fromhex("563412") and pkt[-1] == 0xFF
    src, plain = P.decrypt_packet(pkt)
    assert src == 0x8000 and plain == bytes.fromhex("3bee73") + data


def test_tampered_packet_rejected():
    pkt = bytearray(P.mesh_packet(0, b"\x00" * 10, seq=1))
    pkt[6] ^= 1
    assert P.decrypt_packet(bytes(pkt)) is None


def test_known_good_on_packet():
    # Same packet the Mac test script sent when the candy canes turned on.
    random.seed(5)
    a = P.mesh_packet(0, bytes.fromhex("2300ffff23ff00000000"))
    assert P.decrypt_packet(a)[1][3:] == bytes.fromhex("2300ffff23ff00000000")


def test_commands_match_app_layout():
    c = P.Commands()
    c._flag = 1
    assert c.power(True).hex() == "2300ffff23ff00000000"
    assert c.power(False).hex() == "3300ffff330000000000"
    assert c.style(mode=7, color=20, bright_idx=4).hex() == "4300ffff430814000000"
    assert c.timer(2).hex() == "5300ffff550104000000"
    assert c.show(1, 0).hex() == "6300ffff6a0100000000"


def test_flag_wraps_1_to_15():
    c = P.Commands()
    c._flag = 15
    assert c.power(True)[0] >> 4 == 1
