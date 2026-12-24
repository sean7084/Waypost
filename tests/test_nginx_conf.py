"""Guard: the nginx body-size policy and shared-socket rules must not drift.

The site file is installed by hand on the host (CI never touches nginx), so a
commit-time check is the only thing standing between an edit and a broken
reload on the shared 443 socket. `default_server` in particular is owned by the
still-enabled helpdesk site: a second one fails `nginx -t`.
"""
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

CONF_PATH = Path(settings.BASE_DIR) / 'docker' / 'nginx' / 'waypost.conf'
KB_LOCATION_MARKER = r'location ~ ^/[a-z-]+/hongwen/kb/(upload|documents/\d+/replace)/$ {'


def _without_comments(text):
    return '\n'.join(line for line in text.splitlines() if not line.lstrip().startswith('#'))


class NginxConfTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.text = CONF_PATH.read_text(encoding='utf-8')
        cls.code = _without_comments(cls.text)

    def test_global_body_cap_stays_20m(self):
        self.assertEqual(self.code.count('client_max_body_size 20m;'), 1)

    def test_only_kb_multipart_routes_get_the_larger_cap(self):
        limit_mb = settings.HONGWEN_KB_MAX_UPLOAD_MB
        self.assertEqual(self.code.count('client_max_body_size '), 2)
        self.assertEqual(self.code.count(f'client_max_body_size {limit_mb}m;'), 1)
        self.assertIn(KB_LOCATION_MARKER, self.code)

        block = self.code.split(KB_LOCATION_MARKER, 1)[1].split('\n  }', 1)[0]
        self.assertIn(f'client_max_body_size {limit_mb}m;', block)
        self.assertIn('proxy_pass http://waypost_backend;', block)
        for header in (
            'Host $host',
            'X-Real-IP $remote_addr',
            'X-Forwarded-For $proxy_add_x_forwarded_for',
            'X-Forwarded-Proto $scheme',
            'Connection ""',
        ):
            self.assertIn(f'proxy_set_header {header};', block)

    def test_no_default_server_or_http2_on_the_shared_socket(self):
        self.assertNotIn('default_server', self.code)
        self.assertNotIn('http2', self.code)
