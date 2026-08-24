import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from models import parse_reward_input  # noqa: E402


class ParseRewardInputTests(unittest.TestCase):
    def test_plain_digits(self):
        self.assertEqual(parse_reward_input("745250"), 745250)

    def test_space_separated(self):
        self.assertEqual(parse_reward_input("745 250"), 745250)

    def test_comma_separated(self):
        self.assertEqual(parse_reward_input("745,250"), 745250)

    def test_blank_is_none(self):
        self.assertIsNone(parse_reward_input(""))
        self.assertIsNone(parse_reward_input(None))

    def test_invalid_raises(self):
        with self.assertRaises(ValueError):
            parse_reward_input("not a number")


if __name__ == "__main__":
    unittest.main()
