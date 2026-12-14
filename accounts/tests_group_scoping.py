from django.test import TestCase
from accounts.models import AdminRole, User
from companies.models import Company, Location


class GroupAwareScopingTests(TestCase):
    def setUp(self):
        role, _ = AdminRole.objects.get_or_create(
            code='it_administrator', defaults={'name': 'Waypost Administrator'})
        self.group = Company.objects.create(name='Grp', code='GRP')
        self.sub = Company.objects.create(name='Sub', code='SUB', parent_company=self.group)
        Location.objects.create(company=self.sub, name='SubLoc', code='S1', location_type='store')
        self.u = User.objects.create_user(username='adm@x.com', email='adm@x.com', password='pw')
        self.u.roles.add(role)
        self.u.managed_company = self.group
        self.u.save()

    def test_group_expands_to_subbrands(self):
        comps = set(self.u.get_accessible_companies().values_list('id', flat=True))
        self.assertIn(self.sub.id, comps)
        locs = set(self.u.get_accessible_locations().values_list('id', flat=True))
        self.assertEqual(locs, set(self.sub.locations.values_list('id', flat=True)))

    def test_flat_company_still_self(self):
        u2 = User.objects.create_user(username='adm2@x.com', email='adm2@x.com', password='pw')
        u2.roles.add(AdminRole.objects.get(code='it_administrator'))
        u2.managed_company = self.sub  # no children
        u2.save()
        self.assertEqual(set(u2.get_accessible_companies().values_list('id', flat=True)), {self.sub.id})
