from django.test import TestCase
from companies.models import Company
from companies.forms import CompanyForm


class GroupHierarchyTests(TestCase):
    def test_get_descendants(self):
        g = Company.objects.create(name='G', code='G')
        a = Company.objects.create(name='A', code='A', parent_company=g)
        b = Company.objects.create(name='B', code='B', parent_company=a)
        self.assertEqual(g.get_descendant_ids(), {g.pk, a.pk, b.pk})
        self.assertEqual(a.get_descendant_ids(), {a.pk, b.pk})
        self.assertEqual(b.get_descendant_ids(), {b.pk})

    def test_form_blocks_cycle(self):
        g = Company.objects.create(name='G2', code='G2')
        c = Company.objects.create(name='C2', code='C2', parent_company=g)
        form = CompanyForm(instance=g, data={'name': 'G2', 'code': 'G2', 'parent_company': c.pk})
        self.assertFalse(form.is_valid())
        self.assertIn('parent_company', form.errors)

    def test_parent_company_field_optional(self):
        form = CompanyForm()
        self.assertFalse(form.fields['parent_company'].required)
        self.assertEqual(form.fields['parent_company'].empty_label, 'Top level (no group)')

    def test_get_ancestors_upward_only(self):
        g = Company.objects.create(name='G3', code='G3')
        a = Company.objects.create(name='A3', code='A3', parent_company=g)
        b = Company.objects.create(name='B3', code='B3', parent_company=a)
        self.assertEqual(b.get_ancestor_ids(), {b.pk, a.pk, g.pk})
        self.assertEqual(a.get_ancestor_ids(), {a.pk, g.pk})
        self.assertEqual(g.get_ancestor_ids(), {g.pk})

    def test_group_scope_excludes_children(self):
        g = Company.objects.create(name='G4', code='G4')
        Company.objects.create(name='S4', code='S4', parent_company=g)
        self.assertEqual(Company.kb_scope_ids(g.pk), {g.pk})

    def test_get_ancestors_terminates_on_cycle(self):
        a = Company.objects.create(name='CA', code='CA')
        b = Company.objects.create(name='CB', code='CB', parent_company=a)
        Company.objects.filter(pk=a.pk).update(parent_company_id=b.pk)
        a.refresh_from_db()
        self.assertEqual(a.get_ancestor_ids(), {a.pk, b.pk})

    def test_kb_scope_ids_none_missing_and_sub_brand(self):
        g = Company.objects.create(name='G5', code='G5')
        sub = Company.objects.create(name='S5', code='S5', parent_company=g)
        self.assertIsNone(Company.kb_scope_ids(None))
        self.assertEqual(Company.kb_scope_ids(999999), {999999})
        self.assertEqual(Company.kb_scope_ids(sub.pk), {sub.pk, g.pk})
