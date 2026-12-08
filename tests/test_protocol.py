import unittest

from erv_saanet.protocol import (
    MODE_VALUES,
    parse_reply,
    read_request,
    write_request,
)


class FrameTests(unittest.TestCase):
    def test_read_power_frame(self):
        self.assertEqual(read_request(0x00).hex().upper(), "060E00FFFF08")

    def test_write_mode_ordinary(self):
        # verified against a live FY-25ZY1W: mode 2 = 普通換氣
        self.assertEqual(write_request(0x15, 2).hex().upper(), "060E9500029F")

    def test_write_mode_heat_exchange(self):
        self.assertEqual(write_request(0x15, 1).hex().upper(), "060E9500019C")

    def test_write_fan_strong(self):
        self.assertEqual(write_request(0x56, 1).hex().upper(), "060ED60001DF")


class ReplyTests(unittest.TestCase):
    def test_ok(self):
        request = read_request(0x00)
        value, status = parse_reply(bytes.fromhex("060E00000109"), request)
        self.assertEqual((value, status), (1, "ok"))

    def test_echo_is_not_a_value(self):
        request = read_request(0x15)
        value, status = parse_reply(request, request)
        self.assertIsNone(value)
        self.assertEqual(status, "echo")

    def test_unsupported(self):
        request = read_request(0x01)
        value, status = parse_reply(bytes.fromhex("060E01FFFF0E"), request)
        self.assertIsNone(value)
        self.assertEqual(status, "unsupported")

    def test_short(self):
        self.assertEqual(parse_reply(b"\x06\x0e", read_request(0x00)), (None, "short"))


class MappingTests(unittest.TestCase):
    def test_mode_values(self):
        self.assertEqual(MODE_VALUES[1], "全熱換氣")
        self.assertEqual(MODE_VALUES[2], "普通換氣")


if __name__ == "__main__":
    unittest.main()
