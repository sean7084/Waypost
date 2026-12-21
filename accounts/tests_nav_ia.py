"""Navigation information architecture: one User Management menu, no dead entries."""
from django.test import TestCase
from django.urls import reverse
from django.utils import translation

from accounts.models import AdminRole, User


def _role(code, name):
    role, _created = AdminRole.objects.get_or_create(code=code, defaults={'name': name})
    return role


class NavInformationArchitectureTests(TestCase):
    def setUp(self):
        _role('hongwen_administrator', 'Hongwen Administrator')
        self.superuser = User.objects.create_superuser(
            username='nav_root', email='n@x.com', password='pw')

    def dashboard(self):
        with translation.override('zh-cn'):
            return self.client.get(reverse('dashboard:dashboard'))

    def test_user_management_menu_holds_every_directory_entry(self):
        self.client.force_login(self.superuser)
        response = self.dashboard()
        self.assertEqual(response.status_code, 200)
        for label in ('系统管理', 'Waypost用户', '泓问用户', '管理地点', '公司联系人', '添加用户', '打印机'):
            self.assertContains(response, label)

    def test_contacts_and_reports_entries_are_gone(self):
        self.client.force_login(self.superuser)
        html = self.dashboard().content.decode('utf-8')
        # fa-address-book was the Contacts dropdown and fa-chart-bar the Reports
        # one; neither icon survives anywhere else in the bar.
        self.assertNotIn('fa-address-book', html)
        self.assertNotIn('fa-chart-bar', html)

    def test_company_list_is_linked_once_from_the_nav(self):
        self.client.force_login(self.superuser)
        html = self.dashboard().content.decode('utf-8')
        nav = html.split('<nav', 1)[1].split('</nav>', 1)[0]
        # It used to appear twice: once under Clients, once under Hongwen.
        # Match the exact href - locations/ and users/ share the prefix.
        self.assertEqual(nav.count('href="/zh-cn/companies/"'), 1)

    def test_hongwen_admin_sees_only_the_hongwen_directory(self):
        admin = User.objects.create_user(username='hw_nav', password='pw')
        admin.set_admin_roles(['hongwen_administrator'])
        self.client.force_login(admin)
        response = self.dashboard()
        self.assertContains(response, '泓问用户')
        self.assertNotContains(response, 'Waypost用户')
