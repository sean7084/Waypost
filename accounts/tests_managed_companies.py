from django.test import TestCase

from accounts.models import AdminRole, User
from companies.models import Company


class ManagedCompaniesM2MTests(TestCase):
    """Item 5: an administrator can manage *multiple* clients, each group-expanded."""

    def setUp(self):
        self.role, _ = AdminRole.objects.get_or_create(
            code='it_administrator', defaults={'name': 'Waypost Administrator'})
        self.a = Company.objects.create(name='Alpha', code='ALPHA')
        self.b = Company.objects.create(name='Beta', code='BETA')
        self.group = Company.objects.create(name='Grp', code='GRP')
        self.child = Company.objects.create(name='Child', code='CHILD',
                                            parent_company=self.group)
        self.u = User.objects.create_user(
            username='multi@x.com', email='multi@x.com', password='pw')
        self.u.roles.add(self.role)

    def test_multiple_clients_are_all_accessible(self):
        self.u.managed_companies.set([self.a, self.b])
        comps = set(self.u.get_accessible_companies().values_list('id', flat=True))
        self.assertTrue({self.a.id, self.b.id}.issubset(comps))

    def test_group_client_expands_to_children(self):
        self.u.managed_companies.set([self.group])
        ids = self.u.managed_group_company_ids()
        self.assertEqual(ids, {self.group.id, self.child.id})

    def test_legacy_fk_and_m2m_are_unioned(self):
        self.u.managed_company = self.a
        self.u.save()
        self.u.managed_companies.set([self.b])
        self.assertTrue({self.a.id, self.b.id}.issubset(self.u.managed_group_company_ids()))

    def test_nothing_managed_grants_nothing(self):
        self.assertEqual(self.u.managed_group_company_ids(), set())
