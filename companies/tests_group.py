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
