"""Server-persisted column choice for the inspection list view."""
import json
from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import AdminRole
from companies.models import Company, Location
from inspections.models import InspectionListPreference, StoreInspection

User = get_user_model()


class ListColumnTests(TestCase):
    def setUp(self):
        AdminRole.objects.get_or_create(code='it_administrator', defaults={'name': 'IT Administrator'})
        self.admin = User.objects.create_user(username='cols_admin', password='pw')
        self.admin.set_admin_roles(['it_administrator'])
        self.company = Company.objects.create(name='Kering', code='KER')
        self.location = Location.objects.create(
            company=self.company, name='SZOL', code='22149',
            location_type=Location.LocationType.STORE,
            address_line1='1 Test Road', city='Shenzhen',
        )
        StoreInspection.objects.create(
            company=self.company, location=self.location, jda_code='22149',
            brand_name='Gucci', store_name='SZOL', store_label='22149 Gucci SZOL',
            inspection_date=date(2026, 10, 5), slot=StoreInspection.Slot.AM)
        self.client.force_login(self.admin)

    def save(self, columns):
        return self.client.post(
            reverse('inspections:list_columns'),
            data=json.dumps({'columns': columns}), content_type='application/json')

    def test_without_prefs_all_columns_render(self):
        response = self.client.get(reverse('inspections:inspection_list'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context['visible_columns']), [])
        self.assertContains(response, '<th data-col="address">')

    def test_saved_choice_persists_across_requests(self):
        response = self.save(['address', 'contact'])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(InspectionListPreference.objects.get(user=self.admin).columns,
                         ['address', 'contact'])
        page = self.client.get(reverse('inspections:inspection_list'))
        self.assertEqual(list(page.context['visible_columns']), ['address', 'contact'])
        self.assertNotContains(page, '<th data-col="jda">')
        self.assertContains(page, '<th data-col="address">')

    def test_unknown_column_rejected(self):
        response = self.save(['password'])
        self.assertEqual(response.status_code, 400)
        self.assertFalse(InspectionListPreference.objects.exists())

    def test_non_list_payload_rejected(self):
        self.assertEqual(self.save('address').status_code, 400)

    def test_anonymous_cannot_save(self):
        self.client.logout()
        self.assertEqual(self.save(['address']).status_code, 302)

    def test_real_address_and_contact_values_render(self):
        from companies.models import CompanyUser
        contact = CompanyUser.objects.create(
            company=self.company, name='Wang Li', work_phone='021-6666-8888',
            work_email='wang@kering.example', location=self.location)
        self.location.address_line1 = '1 Huaihai Middle Road'
        self.location.city = 'Shanghai'
        self.location.chinese_address = 'Shanghai Huangpu 1 Huaihai Middle Road'
        self.location.contact = contact
        self.location.save()

        response = self.client.get(reverse('inspections:inspection_list'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Shanghai Huangpu 1 Huaihai Middle Road')
        self.assertContains(response, 'Wang Li')
        self.assertContains(response, '021-6666-8888')

    def test_address_falls_back_to_composed_address(self):
        self.location.address_line1 = '7 Jufeng Road'
        self.location.city = 'Suzhou'
        self.location.chinese_address = ''
        self.location.save()
        response = self.client.get(reverse('inspections:inspection_list'))
        self.assertContains(response, '7 Jufeng Road, Suzhou')
