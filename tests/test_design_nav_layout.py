"""Rule 5 (DESIGN_SYSTEM.md §9): single-row nav, verified in real Chromium.

Skips locally without playwright; in CI (CI=true) a missing install raises at
import so the required gate can never silently no-op.
"""
import os
import time
import unittest

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.urls import reverse
from django.utils import translation

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

_IN_CI = os.environ.get('CI', '').strip().lower() in ('1', 'true', 'yes', 'on')
if sync_playwright is None and _IN_CI:
    raise ImportError(
        'playwright is required in CI: pip install -r requirements-dev.txt '
        '&& python -m playwright install --with-deps chromium'
    )

# 992 = lg boundary; 1024/1280 = widest overflow pressure on the full nav.
DESKTOP_WIDTHS = (992, 1024, 1280, 1440)
TOLERANCE = 2  # border/rounding on top of --wp-nav-height

_STATE_JS = """() => {
  const nav = document.getElementById('wpNavbar');
  const menu = document.getElementById('wpNavMenu');
  const more = document.getElementById('wpNavMore');
  const box = el => { const b = el.getBoundingClientRect();
    return {top: b.top, bottom: b.bottom, right: b.right}; };
  const items = [...menu.querySelectorAll(':scope > .nav-item')].map(li => ({
    label: li.querySelector(':scope > a').textContent.trim(),
    hidden: li.classList.contains('wp-nav-hidden'), box: box(li)}));
  const vis = items.filter(i => !i.hidden);
  const tog = document.querySelector('.navbar-toggler');
  return {height: nav.getBoundingClientRect().height, items,
    menuRight: menu.getBoundingClientRect().right,
    lastRight: vis.length ? vis[vis.length - 1].box.right : 0,
    moreVisible: !more.classList.contains('wp-nav-hidden'),
    moreText: document.getElementById('wpNavMoreMenu').textContent,
    togglerVisible: tog && getComputedStyle(tog).display !== 'none',
    collapseShown: document.getElementById('wpNavCollapse').classList.contains('show')};
}"""


@unittest.skipUnless(
    sync_playwright is not None,
    'playwright not installed: pip install playwright && python -m playwright install chromium',
)
class NavSingleRowTests(StaticLiveServerTestCase):
    @classmethod
    def setUpClass(cls):
        cls._prev_async_unsafe = os.environ.get('DJANGO_ALLOW_ASYNC_UNSAFE')
        # Playwright's sync API leaves an event-loop marker in this thread's
        # context, which trips Django's async_unsafe guard; these DB calls run
        # synchronously on this thread, so allow them for the class duration.
        os.environ['DJANGO_ALLOW_ASYNC_UNSAFE'] = 'true'
        cls.addClassCleanup(cls._restore_async_unsafe)
        super().setUpClass()
        cls._pw = sync_playwright().start()
        cls.addClassCleanup(cls._pw.stop)
        cls.browser = cls._pw.chromium.launch(headless=True)
        cls.addClassCleanup(cls.browser.close)
        with translation.override('en-us'):
            cls.url = cls.live_server_url + reverse('dashboard:dashboard')

    @classmethod
    def _restore_async_unsafe(cls):
        if cls._prev_async_unsafe is None:
            os.environ.pop('DJANGO_ALLOW_ASYNC_UNSAFE', None)
        else:
            os.environ['DJANGO_ALLOW_ASYNC_UNSAFE'] = cls._prev_async_unsafe

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()

    def setUp(self):
        super().setUp()
        # TransactionTestCase flushes after every test: fixture/login per-test.
        self.user = get_user_model().objects.create_superuser(
            username='nav-admin', email='nav-admin@example.com', password='pw')
        self.client.force_login(self.user)
        self.context = self.browser.new_context(viewport={'width': 1440, 'height': 900})
        self.context.add_cookies([{
            'name': settings.SESSION_COOKIE_NAME,
            'value': self.client.cookies[settings.SESSION_COOKIE_NAME].value,
            'url': self.live_server_url,  # url form => session cookie, no expires
        }])
        self.page = self.context.new_page()

    def tearDown(self):
        self.context.close()
        super().tearDown()

    def _load(self):
        self.page.goto(self.url, wait_until='load', timeout=30000)
        self.page.wait_for_function('window.bootstrap !== undefined', timeout=30000)
        self.page.evaluate('document.fonts.ready.then(() => true)')
        self._settle()

    def _settle(self):
        # nav-overflow.js is rAF-debounced and re-runs on fonts.ready: wait for
        # two identical consecutive readings, never a fixed sleep/networkidle.
        prev, deadline = None, time.monotonic() + 10
        while time.monotonic() < deadline:
            cur = self.page.evaluate(_STATE_JS)
            if cur == prev:
                return
            prev = cur
            self.page.wait_for_timeout(100)
        self.fail('nav layout never settled')

    def _token(self):
        return self.page.evaluate(
            "parseFloat(getComputedStyle(document.documentElement)"
            ".getPropertyValue('--wp-nav-height'))"
        )

    def test_desktop_single_row_and_priority_overflow(self):
        self._load()
        token, overflow_seen = self._token(), False
        for width in DESKTOP_WIDTHS:
            with self.subTest(width=width):
                self.page.set_viewport_size({'width': width, 'height': 900})
                self._settle()
                s = self.page.evaluate(_STATE_JS)
                self.assertLessEqual(
                    s['height'], token + TOLERANCE, f'nav wrapped at {width}px')
                vis = [i for i in s['items'] if not i['hidden']]
                self.assertTrue(vis)
                self.assertLessEqual(
                    max(i['box']['bottom'] for i in vis)
                    - min(i['box']['top'] for i in vis),
                    token + TOLERANCE,
                )
                self.assertLessEqual(s['lastRight'], s['menuRight'] + 1)  # JS invariant
                hidden = [i for i in s['items'] if i['hidden']]
                self.assertEqual(s['moreVisible'], bool(hidden))
                for i in hidden:
                    self.assertIn(i['label'], s['moreText'])  # clones reachable in More
                overflow_seen = overflow_seen or bool(hidden)
        self.assertTrue(overflow_seen, 'no width exercised the More overflow path')

    def test_more_menu_reaches_hidden_items(self):
        self.page.set_viewport_size({'width': 1024, 'height': 900})
        self._load()
        hidden = [
            i['label'] for i in self.page.evaluate(_STATE_JS)['items'] if i['hidden']
        ]
        self.assertTrue(hidden, 'expected overflow at 1024px for the full superuser nav')
        self.page.click('#wpNavMore > a')
        self.page.wait_for_selector('#wpNavMoreMenu.show', timeout=5000)
        # text_content, not inner_text: dropdown-header is CSS-uppercased.
        menu_text = self.page.text_content('#wpNavMoreMenu') or ''
        for label in hidden:
            self.assertIn(label, menu_text)

    def test_mobile_hamburger_keeps_bar_single_row(self):
        self.page.set_viewport_size({'width': 360, 'height': 740})
        self._load()
        s = self.page.evaluate(_STATE_JS)
        self.assertLessEqual(s['height'], self._token() + TOLERANCE)
        self.assertTrue(s['togglerVisible'])
        self.assertFalse(s['collapseShown'])
        self.page.click('.navbar-toggler')
        self.page.wait_for_selector('#wpNavCollapse.show', timeout=5000)
        self._settle()  # reset() runs via rAF after expansion
        self.assertFalse(
            any(i['hidden'] for i in self.page.evaluate(_STATE_JS)['items']))
