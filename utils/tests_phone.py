from django.test import SimpleTestCase

from utils.phone import normalise_phone


class NormalisePhoneTests(SimpleTestCase):
    def test_plain_eleven_digits(self):
        self.assertEqual(normalise_phone('13764570476'), '13764570476')

    def test_plus_86_with_space(self):
        self.assertEqual(normalise_phone('+86 13818949185'), '13818949185')

    def test_plus_86_with_spaces_and_dashes(self):
        self.assertEqual(normalise_phone('+86 138 1894 9185'), '13818949185')

    def test_0086_prefix(self):
        self.assertEqual(normalise_phone('0086-138-1894-9185'), '13818949185')

    def test_bare_86_prefix(self):
        self.assertEqual(normalise_phone('8613818949185'), '13818949185')

    def test_too_short_is_empty(self):
        self.assertEqual(normalise_phone('123'), '')

    def test_empty_and_none(self):
        self.assertEqual(normalise_phone(''), '')
        self.assertEqual(normalise_phone(None), '')

    def test_long_digits_are_kept_verbatim(self):
        self.assertEqual(normalise_phone('123456789101'), '123456789101')
