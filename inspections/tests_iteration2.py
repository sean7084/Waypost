"""Tests for iteration-2 features: AM/PM slot move, review page, bundle export,
WiFi weak points, FE assignment, and the not-found mandatory-note validation.
"""
import io
import json
import zipfile
from datetime import date

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from accounts.models import AdminRole
from companies.models import Company, Location
from inspections.forms import WifiWeakPointFormSet
from inspections.models import (
    InspectionBatch, InspectionDevice, InspectionPhoto, InspectionWifiWeakPoint, StoreInspection,
)
from tests.storage import IsolatedMediaTestCase, png_bytes

User = get_user_model()


def _ensure_roles():
    for code, name in [('inspection_engineer', 'Field Engineer')]:
        AdminRole.objects.get_or_create(code=code, defaults={'name': name, 'is_active': True})


def _png_bytes(color='steelblue'):
    buffer = io.BytesIO()
    Image.new('RGB', (8, 8), color).save(buffer, format='PNG')
    return buffer.getvalue()


class Iteration2FixtureMixin:
    def setUp(self):
        _ensure_roles()
        # DRF client for the mini-program API endpoints (JSON payloads); the
        # Django client stays on self.client for the server-rendered web views.
        self.api = APIClient()
        self.company = Company.objects.create(name='Kering', code='KER')
        self.location = Location.objects.create(
            company=self.company, name='SZOL', code='22149',
            location_type=Location.LocationType.STORE,
        )
        self.superadmin = User.objects.create_user(username='admin', password='pw', is_superuser=True)
        self.engineer = User.objects.create_user(username='fe', password='pw')
        self.engineer.set_admin_roles([User.AdminRole.INSPECTION_ENGINEER])
        self.inspection = StoreInspection.objects.create(
            company=self.company, location=self.location,
            jda_code='22149', brand_name='Gucci', store_name='SZOL',
            store_label='22149 Gucci SZOL', inspection_date=date(2026, 10, 5),
            slot=StoreInspection.Slot.AM, engineer=self.engineer,
        )

    def make_device(self, **kwargs):
        defaults = {'client_device_uid': f'd{InspectionDevice.objects.count()}',
                    'category': 'Desktop', 'brand_model': 'Lenovo-M70Q', 'sn': 'SN1'}
        defaults.update(kwargs)
        return InspectionDevice.objects.create(store_inspection=self.inspection, **defaults)


class SlotMoveTests(Iteration2FixtureMixin, TestCase):
    def test_manager_can_move_to_pm(self):
        self.client.force_login(self.superadmin)
        response = self.client.post(
            reverse('inspections:inspection_move'),
            data=json.dumps({'inspection_id': str(self.inspection.id),
                             'date': '2026-10-06', 'slot': 'pm'}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200)
        self.inspection.refresh_from_db()
        self.assertEqual(self.inspection.inspection_date, date(2026, 10, 6))
        self.assertEqual(self.inspection.slot, StoreInspection.Slot.PM)

    def test_invalid_slot_rejected(self):
        self.client.force_login(self.superadmin)
        response = self.client.post(
            reverse('inspections:inspection_move'),
            data=json.dumps({'inspection_id': str(self.inspection.id),
                             'date': '2026-10-06', 'slot': 'night'}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 400)

    def test_engineer_cannot_move(self):
        self.client.force_login(self.engineer)
        response = self.client.post(
            reverse('inspections:inspection_move'),
            data=json.dumps({'inspection_id': str(self.inspection.id),
                             'date': '2026-10-06', 'slot': 'pm'}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 403)


class DashboardGridTests(Iteration2FixtureMixin, TestCase):
    def test_days_json_groups_by_slot(self):
        self.client.force_login(self.superadmin)
        response = self.client.get(reverse('inspections:dashboard'), {'month': '2026-10'})
        self.assertEqual(response.status_code, 200)
        days = json.loads(response.context['days_json'])
        target = next(d for d in days if d['date'] == '2026-10-05')
        self.assertEqual(len(target['am']), 1)
        self.assertEqual(target['am'][0]['label'], '22149 Gucci SZOL')
        self.assertEqual(target['pm'], [])


class ReviewPageTests(Iteration2FixtureMixin, TestCase):
    def test_review_counts(self):
        self.make_device()                      # expected, not collected
        self.make_device(client_device_uid='new1', is_new_device=True)
        self.client.force_login(self.superadmin)
        response = self.client.get(reverse('inspections:review'), {'period': 'custom',
                                                                   'date_from': '2026-10-01',
                                                                   'date_to': '2026-10-31'})
        self.assertEqual(response.status_code, 200)
        rows = response.context['rows']
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['expected'], 1)
        self.assertEqual(rows[0]['new_found'], 1)
        self.assertEqual(rows[0]['collected'], 0)

    def test_bulk_update_status(self):
        device = self.make_device()
        self.client.force_login(self.superadmin)
        response = self.client.post(
            reverse('inspections:review_bulk'),
            {'device_ids': [str(device.id)], 'status': 'not_in_store'},
        )
        self.assertEqual(response.status_code, 302)
        device.refresh_from_db()
        self.assertEqual(device.status, 'not_in_store')

    def test_bulk_update_by_site_only_touches_outstanding_devices(self):
        outstanding = self.make_device()
        collected = self.make_device(client_device_uid='c1', collected_at=timezone.now())
        self.client.force_login(self.superadmin)
        response = self.client.post(
            reverse('inspections:review_bulk'),
            {'inspection_ids': [str(self.inspection.id)], 'status': 'not_in_store'},
        )
        self.assertEqual(response.status_code, 302)
        outstanding.refresh_from_db()
        collected.refresh_from_db()
        self.assertEqual(outstanding.status, 'not_in_store')
        # The mandatory-note invariant holds: a not-found device carries a reason.
        self.assertTrue(outstanding.comment)
        self.assertNotEqual(collected.status, 'not_in_store')

    def test_engineer_cannot_bulk_update(self):
        device = self.make_device()
        self.client.force_login(self.engineer)
        response = self.client.post(
            reverse('inspections:review_bulk'),
            {'device_ids': [str(device.id)], 'status': 'not_in_store'},
        )
        self.assertEqual(response.status_code, 403)


class WifiWeakPointTests(Iteration2FixtureMixin, TestCase):
    def test_post_weak_points_sets_coverage_weak(self):
        self.api.force_authenticate(self.engineer)
        response = self.api.post(
            f"/api/v1/inspections/{self.inspection.id}/wifi-weak-points/",
            {'weak_points': [{'location': 'back office', 'description': 'dead zone'}]},
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.inspection.refresh_from_db()
        self.assertEqual(self.inspection.wifi_coverage, StoreInspection.WifiCoverage.WEAK)
        self.assertEqual(self.inspection.wifi_weak_points.count(), 1)

    def test_empty_weak_points_sets_coverage_good(self):
        InspectionWifiWeakPoint.objects.create(
            store_inspection=self.inspection, location='x', description='y')
        self.api.force_authenticate(self.engineer)
        response = self.api.post(
            f"/api/v1/inspections/{self.inspection.id}/wifi-weak-points/",
            {'weak_points': []}, format='json',
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.inspection.refresh_from_db()
        self.assertEqual(self.inspection.wifi_coverage, StoreInspection.WifiCoverage.GOOD)
        self.assertEqual(self.inspection.wifi_weak_points.count(), 0)


class DeviceNoteValidationTests(Iteration2FixtureMixin, TestCase):
    def test_mp_upsert_forces_in_store_ignoring_status_and_comment(self):
        self.api.force_authenticate(self.engineer)
        response = self.api.post(
            f"/api/v1/inspections/{self.inspection.id}/devices/",
            {'client_device_uid': 'nf1', 'status': 'not_in_store', 'comment': ''},
            format='json',
        )
        self.assertEqual(response.status_code, 201, response.content)
        device = InspectionDevice.objects.get(client_device_uid='nf1')
        self.assertEqual(device.status, InspectionDevice.Status.IN_STORE)

    def test_mp_upsert_not_in_store_with_comment_also_forced_in_store(self):
        self.api.force_authenticate(self.engineer)
        response = self.api.post(
            f"/api/v1/inspections/{self.inspection.id}/devices/",
            {'client_device_uid': 'nf2', 'status': 'not_in_store', 'comment': 'missing from store'},
            format='json',
        )
        self.assertEqual(response.status_code, 201, response.content)
        device = InspectionDevice.objects.get(client_device_uid='nf2')
        self.assertEqual(device.status, InspectionDevice.Status.IN_STORE)

    def test_serializer_still_requires_comment_for_not_in_store(self):
        from api.inspection_serializers import InspectionDeviceSerializer
        serializer = InspectionDeviceSerializer(data={'status': 'not_in_store', 'comment': ''})
        self.assertFalse(serializer.is_valid())
        self.assertIn('comment', serializer.errors)


class AssignFeTests(Iteration2FixtureMixin, TestCase):
    def test_assign_creates_fe_when_missing(self):
        self.client.force_login(self.superadmin)
        response = self.client.post(
            reverse('inspections:assign_fe', args=[self.inspection.id]),
            {'query': 'Zhang San', 'create_if_missing': '1'},
        )
        self.assertEqual(response.status_code, 302)
        self.inspection.refresh_from_db()
        self.assertEqual(self.inspection.engineer.chinese_name, 'Zhang San')
        self.assertTrue(self.inspection.engineer.is_field_engineer())

    def test_phone_query_leaves_display_name_blank(self):
        self.client.force_login(self.superadmin)
        response = self.client.post(
            reverse('inspections:assign_fe', args=[self.inspection.id]),
            {'query': '13800000000'},
        )
        self.assertEqual(response.status_code, 302)
        self.inspection.refresh_from_db()
        created = self.inspection.engineer
        self.assertEqual(created.chinese_name, '')
        self.assertEqual(created.phone_number, '13800000000')

    def test_roster_id_assigns_without_creating(self):
        self.inspection.engineer = None
        self.inspection.save(update_fields=['engineer'])
        before = User.objects.count()
        self.client.force_login(self.superadmin)
        response = self.client.post(
            reverse('inspections:assign_fe', args=[self.inspection.id]),
            {'engineer_id': self.engineer.pk},
        )
        self.assertEqual(response.status_code, 302)
        self.inspection.refresh_from_db()
        self.assertIsNotNone(self.inspection.engineer)
        self.assertEqual(self.inspection.engineer.pk, self.engineer.pk)
        self.assertEqual(User.objects.count(), before)

    def test_empty_submission_is_rejected(self):
        self.client.force_login(self.superadmin)
        response = self.client.post(
            reverse('inspections:assign_fe', args=[self.inspection.id]), {})
        self.assertEqual(response.status_code, 302)
        self.inspection.refresh_from_db()
        self.assertEqual(self.inspection.engineer.pk, self.engineer.pk)

    def test_detail_page_offers_roster(self):
        self.client.force_login(self.superadmin)
        response = self.client.get(reverse('inspections:inspection_detail', args=[self.inspection.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'fe-picker')
        self.assertIn(str(self.engineer.pk), response.context['fe_options_json'])

    def test_detail_page_shows_unassigned_when_no_engineer(self):
        self.inspection.engineer = None
        self.inspection.save(update_fields=['engineer'])
        self.client.force_login(self.superadmin)
        response = self.client.get(reverse('inspections:inspection_detail', args=[self.inspection.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Unassigned')
        self.assertNotContains(response, 'Invite Code')

    def test_device_column_control_is_labelled_customize_view(self):
        self.client.force_login(self.superadmin)
        response = self.client.get(reverse('inspections:inspection_detail', args=[self.inspection.id]))
        self.assertContains(response, 'Customize View')
        self.assertContains(response, 'thead.sticky-top { z-index: var(--wp-z-raised); }')

    def test_roster_id_rejects_malformed_uuid(self):
        self.inspection.engineer = None
        self.inspection.save(update_fields=['engineer'])
        before = User.objects.count()
        self.client.force_login(self.superadmin)
        response = self.client.post(
            reverse('inspections:assign_fe', args=[self.inspection.id]),
            {'engineer_id': 'not-a-uuid'},
        )
        self.assertEqual(response.status_code, 302)
        self.inspection.refresh_from_db()
        self.assertIsNone(self.inspection.engineer)
        self.assertEqual(User.objects.count(), before)

    def test_assign_matches_phone_ignoring_formatting(self):
        fe = User.objects.create_user(
            username='fe_phone', password=None, phone_number='138 0000 0000',
        )
        fe.set_admin_roles([User.AdminRole.INSPECTION_ENGINEER])
        before = User.objects.count()
        self.client.force_login(self.superadmin)
        response = self.client.post(
            reverse('inspections:assign_fe', args=[self.inspection.id]),
            {'query': '13800000000'},
        )
        self.assertEqual(response.status_code, 302)
        self.inspection.refresh_from_db()
        self.assertEqual(self.inspection.engineer.pk, fe.pk)
        self.assertEqual(User.objects.count(), before)

    def test_assign_matches_chinese_name(self):
        fe = User.objects.create_user(username='fe_cn', password=None, chinese_name='张三')
        fe.set_admin_roles([User.AdminRole.INSPECTION_ENGINEER])
        before = User.objects.count()
        self.client.force_login(self.superadmin)
        self.client.post(
            reverse('inspections:assign_fe', args=[self.inspection.id]),
            {'query': '张三'},
        )
        self.inspection.refresh_from_db()
        self.assertEqual(self.inspection.engineer.pk, fe.pk)
        self.assertEqual(User.objects.count(), before)

    def test_assign_ignores_non_engineer_and_inactive(self):
        self.client.force_login(self.superadmin)
        User.objects.create_user(username='admin_same', password='pw', chinese_name='李四')
        self.client.post(
            reverse('inspections:assign_fe', args=[self.inspection.id]),
            {'query': '李四'},
        )
        self.inspection.refresh_from_db()
        self.assertNotEqual(self.inspection.engineer.username, 'admin_same')
        self.assertTrue(self.inspection.engineer.is_field_engineer())

        inactive = User.objects.create_user(
            username='fe_off', password=None, chinese_name='王五', is_active=False,
        )
        inactive.set_admin_roles([User.AdminRole.INSPECTION_ENGINEER])
        self.client.post(
            reverse('inspections:assign_fe', args=[self.inspection.id]),
            {'query': '王五'},
        )
        self.inspection.refresh_from_db()
        self.assertNotEqual(self.inspection.engineer.pk, inactive.pk)

    def test_assign_creates_with_unique_username(self):
        User.objects.create_user(username='fe_Dup', password='pw')
        self.client.force_login(self.superadmin)
        self.client.post(
            reverse('inspections:assign_fe', args=[self.inspection.id]),
            {'query': 'Dup'},
        )
        self.inspection.refresh_from_db()
        created = self.inspection.engineer
        self.assertEqual(created.chinese_name, 'Dup')
        self.assertNotEqual(created.username, 'fe_Dup')
        self.assertTrue(created.username.startswith('fe_Dup_'))

    def test_no_invite_code_surfaces(self):
        self.client.force_login(self.superadmin)
        detail = self.client.get(reverse('inspections:inspection_detail', args=[self.inspection.id]))
        self.assertNotContains(detail, 'Invite Code')
        users = self.client.get(reverse('accounts:user_list'))
        self.assertNotContains(users, 'Invite Code')


class ProfileCompletionTests(Iteration2FixtureMixin, TestCase):
    """Phone-created field engineers complete their contact details on first login."""

    def _make_phone_engineer(self, username):
        fe = User.objects.create_user(username=username, password='pw')
        fe.set_admin_roles([User.AdminRole.INSPECTION_ENGINEER])
        fe.chinese_name = ''
        fe.phone_number = ''
        fe.save()
        return fe

    def test_profile_completion_fills_blank_fields(self):
        fe = self._make_phone_engineer('fe_invite2')
        self.api.force_authenticate(fe)
        response = self.api.post('/api/v1/auth/wechat/profile/', {
            'chinese_name': '张三', 'phone': '13800000000', 'wechat_id': 'zs_wx',
        }, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        fe.refresh_from_db()
        self.assertEqual(fe.chinese_name, '张三')
        self.assertEqual(fe.phone_number, '13800000000')
        self.assertEqual(fe.wechat_id, 'zs_wx')
        self.assertEqual(
            sorted(response.data['updated']),
            ['chinese_name', 'phone_number', 'wechat_id'],
        )

    def test_profile_completion_never_overwrites_admin_values(self):
        fe = User.objects.create_user(username='fe_complete', password='pw')
        fe.chinese_name = '李四'
        fe.phone_number = '13900000000'
        fe.save()
        self.api.force_authenticate(fe)
        response = self.api.post('/api/v1/auth/wechat/profile/', {
            'chinese_name': '王五',
        }, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        fe.refresh_from_db()
        self.assertEqual(fe.chinese_name, '李四')
        self.assertEqual(fe.phone_number, '13900000000')
        self.assertEqual(response.data['updated'], [])

    def test_profile_completion_phone_overwrites_existing(self):
        fe = User.objects.create_user(username='fe_attest', password='pw')
        fe.phone_number = '13900000000'
        fe.save()
        self.api.force_authenticate(fe)
        response = self.api.post('/api/v1/auth/wechat/profile/', {
            'phone': '13800000000',
        }, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        fe.refresh_from_db()
        self.assertEqual(fe.phone_number, '13800000000')
        self.assertEqual(response.data['updated'], ['phone_number'])

    def test_profile_completion_requires_auth(self):
        response = self.api.post('/api/v1/auth/wechat/profile/', {'chinese_name': 'x'}, format='json')
        self.assertIn(response.status_code, (401, 403))


class BackendEditPageTests(Iteration2FixtureMixin, TestCase):
    """Manual backend override of onsite-captured data (times, WiFi, weak points)."""

    def test_detail_page_lists_wifi_weak_points(self):
        InspectionWifiWeakPoint.objects.create(
            store_inspection=self.inspection, location='后仓', description='信号弱，扫码超时。')
        self.client.force_login(self.superadmin)
        response = self.client.get(
            reverse('inspections:inspection_detail', args=[self.inspection.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'WiFi Weak Points')
        self.assertContains(response, '后仓')

    def test_edit_page_renders_existing_weak_point(self):
        InspectionWifiWeakPoint.objects.create(
            store_inspection=self.inspection, location='后仓', description='信号弱。')
        self.client.force_login(self.superadmin)
        response = self.client.get(
            reverse('inspections:inspection_edit', args=[self.inspection.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'WiFi Weak Points')
        self.assertContains(response, '后仓')

    def test_edit_page_saves_times_and_weak_points(self):
        prefix = WifiWeakPointFormSet.get_default_prefix()
        self.client.force_login(self.superadmin)
        response = self.client.post(
            reverse('inspections:inspection_edit', args=[self.inspection.id]),
            {
                'engineer': self.engineer.id,
                'arriving_time': '09:15',
                'leaving_time': '11:45',
                'wifi_coverage': StoreInspection.WifiCoverage.GOOD,
                'it_support_rating': StoreInspection.ItSupportRating.SATISFIED,
                'it_support_comment': '响应及时',
                'notes': 'backend edit',
                f'{prefix}-TOTAL_FORMS': '1',
                f'{prefix}-INITIAL_FORMS': '0',
                f'{prefix}-MIN_NUM_FORMS': '0',
                f'{prefix}-MAX_NUM_FORMS': '1000',
                f'{prefix}-0-id': '',
                f'{prefix}-0-sort_index': '0',
                f'{prefix}-0-location': 'back office',
                f'{prefix}-0-description': 'dead zone',
            },
        )
        self.assertEqual(response.status_code, 302)
        self.inspection.refresh_from_db()
        self.assertEqual(str(self.inspection.arriving_time), '09:15:00')
        self.assertEqual(str(self.inspection.leaving_time), '11:45:00')
        self.assertEqual(self.inspection.wifi_weak_points.count(), 1)
        # Coverage is re-derived from the weak points, not taken from the form.
        self.assertEqual(self.inspection.wifi_coverage, StoreInspection.WifiCoverage.WEAK)

    def test_engineer_cannot_open_edit_page(self):
        self.client.force_login(self.engineer)
        response = self.client.get(
            reverse('inspections:inspection_edit', args=[self.inspection.id]))
        self.assertEqual(response.status_code, 403)


class BundleExportTests(Iteration2FixtureMixin, TestCase):
    def test_bundle_zip_contains_asset_list(self):
        self.make_device()
        self.client.force_login(self.superadmin)
        response = self.client.post(
            reverse('inspections:asset_list_export'),
            {'batch': '', 'brand': 'Gucci', 'include_asset_list': 'on',
             'include_photos': 'on'},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn('zip', response['Content-Type'])
        # Stream the response content into a zip and check the asset list entry.
        content = b''.join(response.streaming_content) if response.streaming else response.content
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            self.assertIn('asset_list.xlsx', zf.namelist())

    def test_bundle_folders_are_unique_when_a_store_has_two_slots(self):
        """AM and PM visits of one store must not collide inside the ZIP."""
        from inspections.models import InspectionPhoto
        from inspections.services.bundle_export import build_bundle

        pm = StoreInspection.objects.create(
            company=self.company, location=self.location,
            jda_code='22149', brand_name='Gucci', store_name='SZOL',
            store_label='22149 Gucci SZOL', inspection_date=date(2026, 10, 5),
            slot=StoreInspection.Slot.PM,
        )
        for inspection in (self.inspection, pm):
            photo = InspectionPhoto(store_inspection=inspection, kind='overall', sort_index=1)
            photo.image.save('overall.png', ContentFile(_png_bytes()), save=False)
            photo.save()

        tmp = build_bundle([self.inspection, pm], include_photos=True, include_reports=False)
        with zipfile.ZipFile(tmp) as zf:
            names = zf.namelist()
        self.assertEqual(len(names), len(set(names)), f'duplicate zip entries: {names}')
        self.assertTrue(any('2026-10-05 AM' in name for name in names), names)
        self.assertTrue(any('2026-10-05 PM' in name for name in names), names)


class InlineEditAndPhotoUploadTests(Iteration2FixtureMixin, IsolatedMediaTestCase):
    def _edit(self, target, field, value, obj_id=''):
        return self.client.post(
            reverse('inspections:inspection_inline_edit', args=[self.inspection.pk]),
            {'target': target, 'field': field, 'id': obj_id, 'value': value},
        )

    def test_engineer_cannot_inline_edit(self):
        self.client.force_login(self.engineer)
        res = self._edit('inspection', 'notes', 'nope')
        self.assertEqual(res.status_code, 403)

    def test_inline_edit_updates_summary_fields(self):
        self.client.force_login(self.superadmin)
        res = self._edit('inspection', 'it_support_rating', 'satisfied')
        self.assertEqual(res.status_code, 200, res.content)
        self.inspection.refresh_from_db()
        self.assertEqual(self.inspection.it_support_rating, 'satisfied')

        res = self._edit('inspection', 'store_issue_found_count', '3')
        self.assertEqual(res.status_code, 200, res.content)
        self.inspection.refresh_from_db()
        self.assertEqual(self.inspection.store_issue_found_count, 3)

        res = self._edit('inspection', 'arriving_time', '10:30')
        self.assertEqual(res.status_code, 200, res.content)
        self.inspection.refresh_from_db()
        self.assertEqual(self.inspection.arriving_time.strftime('%H:%M'), '10:30')

        res = self._edit('inspection', 'notes', 'line one')
        self.assertEqual(res.status_code, 200, res.content)
        self.inspection.refresh_from_db()
        self.assertEqual(self.inspection.notes, 'line one')

    def test_inline_edit_rejects_unknown_field_and_bad_value(self):
        device = self.make_device()
        self.client.force_login(self.superadmin)
        self.assertEqual(self._edit('inspection', 'bogus', 'x').status_code, 400)
        self.assertEqual(self._edit('inspection', 'it_support_rating', 'great').status_code, 400)
        self.assertEqual(self._edit('device', 'status', 'weird', obj_id=device.client_device_uid).status_code, 400)
        self.assertEqual(self._edit('device', 'bogus', 'x', obj_id=device.client_device_uid).status_code, 400)
        self.assertEqual(self._edit('engineer', 'username', 'x').status_code, 400)

    def test_inline_edit_updates_device_fields(self):
        device = self.make_device(category='laptop')
        self.client.force_login(self.superadmin)
        res = self._edit('device', 'sn', 'SN-NEW', obj_id=device.client_device_uid)
        self.assertEqual(res.status_code, 200, res.content)
        device.refresh_from_db()
        self.assertEqual(device.sn, 'SN-NEW')

        res = self._edit('device', 'status', 'not_in_store', obj_id=device.client_device_uid)
        self.assertEqual(res.status_code, 200, res.content)
        device.refresh_from_db()
        self.assertEqual(device.status, 'not_in_store')

        res = self._edit('device', 'intact_asset_tag', 'Y', obj_id=device.client_device_uid)
        self.assertEqual(res.status_code, 200, res.content)
        device.refresh_from_db()
        self.assertEqual(device.intact_asset_tag, 'Y')

        res = self._edit('device', 'category', 'iPhone', obj_id=device.client_device_uid)
        self.assertEqual(res.status_code, 200, res.content)
        device.refresh_from_db()
        self.assertEqual(device.category, 'IOS_Device')

    def test_inline_edit_engineer_rating(self):
        self.client.force_login(self.superadmin)
        res = self._edit('engineer', 'fe_rating', '4')
        self.assertEqual(res.status_code, 200, res.content)
        self.engineer.refresh_from_db()
        self.assertEqual(self.engineer.fe_rating, 4)
        self.assertEqual(self._edit('engineer', 'fe_rating', '9').status_code, 400)
        res = self._edit('engineer', 'fe_rating', '')
        self.assertEqual(res.status_code, 200)
        self.engineer.refresh_from_db()
        self.assertIsNone(self.engineer.fe_rating)

    def test_device_photo_upload_replaces_same_kind(self):
        device = self.make_device()
        self.client.force_login(self.superadmin)
        url = reverse('inspections:device_photo_upload', args=[self.inspection.pk, device.client_device_uid])
        upload = SimpleUploadedFile('overall.png', png_bytes(), content_type='image/png')
        res = self.client.post(url, {'kind': 'overall', 'image': upload})
        self.assertEqual(res.status_code, 200, res.content)
        data = res.json()
        self.assertTrue(data['ok'])
        self.assertTrue(data['thumbnail_url'])
        photo = InspectionPhoto.objects.get(device=device, kind='overall')
        self.assertTrue(photo.image.name)

        upload2 = SimpleUploadedFile('overall2.png', png_bytes(color='blue'), content_type='image/png')
        res = self.client.post(url, {'kind': 'overall', 'image': upload2})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(InspectionPhoto.objects.filter(device=device, kind='overall').count(), 1)

        res = self.client.post(url, {'kind': 'rack1', 'image': upload2})
        self.assertEqual(res.status_code, 400)

    @override_settings(MAX_UPLOAD_SIZE=10)
    def test_device_photo_upload_rejects_oversized(self):
        device = self.make_device()
        self.client.force_login(self.superadmin)
        url = reverse('inspections:device_photo_upload', args=[self.inspection.pk, device.client_device_uid])
        upload = SimpleUploadedFile('big.png', png_bytes(), content_type='image/png')
        res = self.client.post(url, {'kind': 'serial', 'image': upload})
        self.assertEqual(res.status_code, 400)

    def test_engineer_cannot_upload_photo(self):
        device = self.make_device()
        self.client.force_login(self.engineer)
        url = reverse('inspections:device_photo_upload', args=[self.inspection.pk, device.client_device_uid])
        upload = SimpleUploadedFile('overall.png', png_bytes(), content_type='image/png')
        res = self.client.post(url, {'kind': 'overall', 'image': upload})
        self.assertEqual(res.status_code, 403)

    def test_detail_page_renders_editable_controls_and_issue_list(self):
        self.make_device()
        self.client.force_login(self.superadmin)
        response = self.client.get(reverse('inspections:inspection_detail', args=[self.inspection.pk]))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('issue-list-card', html)
        self.assertIn('data-target="inspection"', html)
        self.assertIn('data-target="device"', html)
        self.assertIn('data-target="engineer"', html)
        self.assertIn('data-upload-zone', html)
        self.assertIn('data-skip-empty="1"', html)
