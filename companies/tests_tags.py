from django.test import TestCase

from companies.forms import CompanyForm
from companies.models import Company


class CompanyTagsTests(TestCase):
    def test_new_company_has_no_tags(self):
        c = Company.objects.create(name='Plain', code='PLAIN')
        self.assertEqual(c.tags, [])
        self.assertFalse(c.is_hongwen_customer)

    def test_hongwen_customers_queryset(self):
        plain = Company.objects.create(name='Plain', code='PLAIN')
        served = Company.objects.create(
            name='Served', code='SERVED', tags=[Company.HONGWEN_CUSTOMER])
        self.assertEqual(list(Company.hongwen_customers()), [served])
        self.assertTrue(served.is_hongwen_customer)
        self.assertFalse(plain.is_hongwen_customer)

    def test_form_roundtrips_tags(self):
        form = CompanyForm(data={
            'name': 'Hengji Info', 'code': 'HENGJI-X',
            'status': Company.CompanyStatus.ACTIVE,
            'tags_input': [Company.HONGWEN_CUSTOMER],
        })
        self.assertTrue(form.is_valid(), form.errors)
        company = form.save()
        self.assertEqual(company.tags, [Company.HONGWEN_CUSTOMER])

        # Editing keeps the tag selectable and pre-checked.
        edit = CompanyForm(instance=company)
        self.assertEqual(list(edit.fields['tags_input'].initial),
                         [Company.HONGWEN_CUSTOMER])
        unset = CompanyForm(instance=company, data={
            'name': company.name, 'code': company.code, 'status': company.status,
            'tags_input': [],
        })
        self.assertTrue(unset.is_valid(), unset.errors)
        self.assertEqual(unset.save().tags, [])

    def test_non_list_tags_do_not_crash(self):
        """The column is JSON, so a hand-edited row may hold something other than a list."""
        c = Company.objects.create(name='Odd', code='ODD')
        Company.objects.filter(pk=c.pk).update(tags='not-a-list')
        c.refresh_from_db()
        self.assertFalse(c.is_hongwen_customer)
        self.assertNotIn(c, Company.hongwen_customers())

    def test_tags_field_copy_states_hongwen_membership_only(self):
        field = CompanyForm().fields['tags_input']
        self.assertEqual(str(field.label), 'Hongwen module')
        self.assertEqual(
            str(field.help_text),
            'Only marks whether this company belongs to the Hongwen helpdesk module.',
        )
