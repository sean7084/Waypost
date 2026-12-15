from pathlib import Path

from django.conf import settings
from django.test import TestCase
from django.urls import reverse
from django.utils import translation

from accounts.models import User

PO = Path(settings.BASE_DIR) / 'locale' / 'zh_CN' / 'LC_MESSAGES' / 'django.po'
OUTER_MSGID = 'User {username} has been {status}.'


def _zh_catalog_available():
    """True only when a compiled catalog actually translates the status word.

    ``.mo`` files are gitignored, so an environment that has not run
    compile_translations.py has no catalog and gettext returns the English msgid.
    Asserting Chinese there would fail for an environment reason, not a defect.
    """
    with translation.override('zh-cn'):
        return str(translation.gettext('activated')) != 'activated'


class ActivationBannerTests(TestCase):
    """The banner read "已已激活": the outer zh string supplied 已 and so did {status}."""

    def setUp(self):
        self.admin = User.objects.create_superuser(
            username='banner_root', email='root@example.com', password='pw')
        self.target = User.objects.create_user(
            username='banner_target', email='target@example.com',
            password='pw', is_active=False)
        self.client.force_login(self.admin)

    def _toggle(self):
        response = self.client.post(
            reverse('accounts:user_toggle_status', args=[self.target.pk]), follow=True)
        msgs = list(response.context['messages']) if response.context else []
        return ' '.join(str(m) for m in msgs)

    def test_zh_source_does_not_double_the_prefix(self):
        """Checked against the tracked .po, so it holds with or without a compiled .mo."""
        text = PO.read_text(encoding='utf-8')
        idx = text.index(f'msgid "{OUTER_MSGID}"')
        msgstr = text[idx:].split('msgstr "', 1)[1].split('"', 1)[0]
        self.assertNotIn('已{status}', msgstr)
        self.assertIn('{status}', msgstr)
        self.assertIn('{username}', msgstr)

    def test_status_words_carry_the_prefix_themselves(self):
        text = PO.read_text(encoding='utf-8')
        for word in ('activated', 'deactivated'):
            idx = text.index(f'msgid "{word}"')
            msgstr = text[idx:].split('msgstr "', 1)[1].split('"', 1)[0]
            self.assertTrue(msgstr.startswith('已'), f'{word} -> {msgstr}')

    def test_banner_names_the_user_and_never_doubles_a_prefix(self):
        text = self._toggle()
        self.assertIn(self.target.username, text)
        self.assertNotIn('已已', text)

    def test_deactivate_banner_never_doubles_a_prefix(self):
        self.target.is_active = True
        self.target.save(update_fields=['is_active'])
        text = self._toggle()
        self.assertIn(self.target.username, text)
        self.assertNotIn('已已', text)

    def test_chinese_rendering_when_a_catalog_is_compiled(self):
        if not _zh_catalog_available():
            self.skipTest('no compiled zh catalog in this environment (.mo is gitignored)')
        with translation.override('zh-cn'):
            text = self._toggle()
        self.assertIn('已激活', text)
        self.assertNotIn('已已', text)

    def test_english_wording_is_unchanged(self):
        with translation.override('en-us'):
            text = self._toggle()
        self.assertIn('has been activated', text)
