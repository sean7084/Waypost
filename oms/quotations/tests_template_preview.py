from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from oms.quotations.models import Quotation
from oms.quotations.services import build_sample_quotation, split_quotation_items_for_pdf

User = get_user_model()


class QuotationTemplatePreviewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser(username='previewer', email='p@example.com', password='pw')
        self.client.force_login(self.user)
        self.url = reverse('quotations:template_preview')

    def test_each_registered_template_renders_pdf_without_persisting(self):
        for code in ['v1', 'v2_full', 'v2_mini']:
            with self.subTest(code=code):
                before = Quotation.objects.count()
                response = self.client.get(self.url, {'code': code})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response['Content-Type'], 'application/pdf')
                self.assertTrue(response.content.startswith(b'%PDF'))
                self.assertEqual(Quotation.objects.count(), before)

    def test_attachment_disposition(self):
        response = self.client.get(self.url, {'code': 'v2_full', 'disposition': 'attachment'})
        self.assertIn('attachment', response['Content-Disposition'])

    def test_unknown_code_is_404(self):
        self.assertEqual(self.client.get(self.url, {'code': 'nope'}).status_code, 404)

    def test_anonymous_is_redirected(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url, {'code': 'v2_full'}).status_code, 302)


class BuildSampleQuotationTests(TestCase):
    def test_is_transient_and_sections_split(self):
        quotation, items = build_sample_quotation('v2_full')
        self.assertEqual(Quotation.objects.count(), 0)
        self.assertEqual(len(items), 3)
        sections = split_quotation_items_for_pdf(items)
        self.assertEqual(len(sections['hardware_items']), 2)
        self.assertEqual(len(sections['service_items']), 1)
        self.assertEqual(quotation.total_with_tax, sum(i.line_total_with_tax for i in items))
