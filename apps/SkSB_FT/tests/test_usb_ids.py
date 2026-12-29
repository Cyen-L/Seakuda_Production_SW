"""The '<vid>:<pid>' rule a step table and a devices file share.

The base is chosen for the pair, not for each half: '0403:6001' has to mean
0x0403/0x6001, or the station looks for a device that does not exist.

    env\\Scripts\\python.exe -m unittest discover -s apps/SkSB_FT/tests
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import usb_ids  # noqa: E402


class UsbIdTests(unittest.TestCase):
    """Parsing '<vid>:<pid>' out of step tables and devices files."""

    def test_plain_digits_are_decimal(self):
        self.assertEqual(usb_ids.parse("1342:5123"), (1342, 5123))

    def test_a_half_that_only_reads_as_hex_makes_the_pair_hex(self):
        self.assertEqual(usb_ids.parse("0403:6001"), (0x0403, 0x6001))

    def test_explicit_hex(self):
        self.assertEqual(usb_ids.parse("0x0403:0x6001"), (0x0403, 0x6001))

    def test_either_half_may_be_left_out(self):
        self.assertEqual(usb_ids.parse(":24577"), (None, 24577))
        self.assertEqual(usb_ids.parse("1027:"), (1027, None))
        self.assertEqual(usb_ids.parse(":"), (None, None))

    def test_a_visa_resource_is_not_a_pair(self):
        self.assertFalse(usb_ids.is_pair("USB0::0x1AB1::0x0E11::DP8B::INSTR"))
        self.assertFalse(usb_ids.is_pair("COM4"))
        with self.assertRaises(ValueError):
            usb_ids.parse("COM4")

    def test_a_second_colon_is_refused(self):
        self.assertFalse(usb_ids.is_pair("1027:24577:1"))
        with self.assertRaises(ValueError):
            usb_ids.parse("1027:24577:1")

    def test_a_half_that_is_not_a_number_is_refused(self):
        with self.assertRaises(ValueError):
            usb_ids.parse("zz:def")

    def test_a_serial_suffix_is_split_off_the_pair(self):
        """'<vid>:<pid>@<serial>' names one of two boards that share the ids."""
        self.assertEqual(usb_ids.split_serial("2184:0052@GEZ873356"),
                         ("2184:0052", "GEZ873356"))
        self.assertEqual(usb_ids.split_serial(" 2184:0052 @ GEZ873356 "),
                         ("2184:0052", "GEZ873356"))
        self.assertEqual(usb_ids.split_serial("2184:0052@"), ("2184:0052", None))
        self.assertEqual(usb_ids.split_serial("COM19"), ("COM19", None))
        self.assertEqual(usb_ids.split_serial(""), ("", None))


if __name__ == "__main__":
    unittest.main()
