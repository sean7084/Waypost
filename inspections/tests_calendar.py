"""Month view renders as a weekday x week-of-month calendar grid."""
from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import AdminRole
from companies.models import Company, Location
from inspections.models import StoreInspection

User = get_user_model()


class CalendarMonthViewTests(TestCase):
    def setUp(self):
        AdminRole.objects.get_or_create(code='it_administrator', defaults={'name': 'IT Administrator'})
        self.admin = User.objects.create_user(username='cal_admin', password='pw')
        self.admin.set_admin_roles(['it_administrator'])
        self.company = Company.objects.create(name='Kering', code='KER')
        self.location = Location.objects.create(
            company=self.company, name='SZOL', code='22149',
            location_type=Location.LocationType.STORE)
        # 2026-10-05 is a Monday; 2026-10-10 is a Saturday.
        for day, slot in [(date(2026, 10, 5), 'am'), (date(2026, 10, 10), 'pm')]:
            StoreInspection.objects.create(
                company=self.company, location=self.location, jda_code='22149',
                brand_name='Gucci', store_name='SZOL', store_label='22149 Gucci SZOL',
                inspection_date=day, slot=slot)
        self.client.force_login(self.admin)

    def month(self):
        return self.client.get(reverse('inspections:dashboard'), {'view': 'month', 'date': '2026-10-07'})

    def test_days_json_shape_is_unchanged(self):
        response = self.month()
        self.assertEqual(response.status_code, 200)
        days = __import__('json').loads(response.context['days_json'])
        self.assertEqual(len(days), 31)
        self.assertTrue(all({'date', 'weekday', 'am', 'pm'} <= set(d) for d in days))

    def test_calendar_markup_is_present(self):
        response = self.month()
        for marker in ('calCard', 'calHead', 'calBody', 'slotBodyOverflow', 'WEEKDAYS'):
            self.assertContains(response, marker)

    def test_dates_use_local_formatting_only(self):
        response = self.month()
        html = response.content.decode('utf-8')
        self.assertIn('function isoLocal(', html)
        self.assertNotIn('toISOString()', html)

    def test_week_view_keeps_the_flat_grid(self):
        response = self.client.get(reverse('inspections:dashboard'), {'view': 'week', 'date': '2026-10-07'})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="slotBody"')
