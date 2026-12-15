"""Inspection discussion thread: posting, scoping, permissions and cascade."""
from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import AdminRole
from companies.models import Company, Location
from inspections.models import InspectionComment, StoreInspection

User = get_user_model()


def _role(code):
    role, _created = AdminRole.objects.get_or_create(code=code, defaults={'name': code})
    return role


class InspectionCommentTests(TestCase):
    def setUp(self):
        for code in ('inspection_engineer', 'it_administrator'):
            _role(code)
        self.company = Company.objects.create(name='Kering', code='KER')
        self.location = Location.objects.create(
            company=self.company, name='SZOL', code='22149',
            location_type=Location.LocationType.STORE)
        self.owner = User.objects.create_user(username='fe_owner', password='pw')
        self.owner.set_admin_roles(['inspection_engineer'])
        self.outsider = User.objects.create_user(username='fe_outsider', password='pw')
        self.outsider.set_admin_roles(['inspection_engineer'])
        self.manager = User.objects.create_user(username='fe_manager', password='pw')
        self.manager.set_admin_roles(['it_administrator'])
        self.inspection = StoreInspection.objects.create(
            company=self.company, location=self.location, jda_code='22149',
            brand_name='Gucci', store_name='SZOL', store_label='22149 Gucci SZOL',
            inspection_date=date(2026, 10, 5), slot=StoreInspection.Slot.AM,
            engineer=self.owner)

    def create_url(self):
        return reverse('inspections:comment_create', args=[self.inspection.id])

    def delete_url(self, comment):
        return reverse('inspections:comment_delete', args=[self.inspection.id, comment.pk])

    def test_assigned_engineer_can_comment_and_sees_whitespace_trimmed(self):
        self.client.force_login(self.owner)
        response = self.client.post(self.create_url(), {'body': '  needs a cable  '})
        self.assertEqual(response.status_code, 302)
        comment = InspectionComment.objects.get(store_inspection=self.inspection)
        self.assertEqual(comment.body, 'needs a cable')
        self.assertEqual(comment.author, self.owner)

    def test_empty_comment_rejected(self):
        self.client.force_login(self.owner)
        self.client.post(self.create_url(), {'body': '   '})
        self.assertFalse(InspectionComment.objects.exists())

    def test_anonymous_cannot_comment(self):
        self.assertEqual(self.client.post(self.create_url(), {'body': 'x'}).status_code, 302)
        self.assertFalse(InspectionComment.objects.exists())

    def test_engineer_without_scope_cannot_comment(self):
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.post(self.create_url(), {'body': 'x'}).status_code, 404)
        self.assertFalse(InspectionComment.objects.exists())

    def test_author_deletes_own(self):
        self.client.force_login(self.owner)
        self.client.post(self.create_url(), {'body': 'mine'})
        comment = InspectionComment.objects.get()
        self.client.post(self.delete_url(comment))
        self.assertFalse(InspectionComment.objects.filter(pk=comment.pk).exists())

    def test_manager_deletes_any_comment(self):
        comment = InspectionComment.objects.create(
            store_inspection=self.inspection, author=self.owner, body='by owner')
        self.client.force_login(self.manager)
        self.client.post(self.delete_url(comment))
        self.assertFalse(InspectionComment.objects.filter(pk=comment.pk).exists())

    def test_deleting_inspection_cascades(self):
        InspectionComment.objects.create(store_inspection=self.inspection, body='gone too')
        self.inspection.delete()
        self.assertFalse(InspectionComment.objects.exists())

    def test_deleting_author_keeps_comment(self):
        comment = InspectionComment.objects.create(
            store_inspection=self.inspection, author=self.owner, body='kept')
        self.owner.delete()
        comment.refresh_from_db()
        self.assertIsNone(comment.author)

    def test_detail_page_renders_thread(self):
        InspectionComment.objects.create(
            store_inspection=self.inspection, author=self.owner, body='visible thread')
        self.client.force_login(self.manager)
        response = self.client.get(reverse('inspections:inspection_detail', args=[self.inspection.id]))
        self.assertContains(response, 'visible thread')
