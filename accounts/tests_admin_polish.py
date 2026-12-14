from django.test import TestCase
from django.urls import reverse

from api.serializers import UserSerializer
from companies.models import Company
from hongwen.models import HongwenProfile
from accounts.forms import UserRegistrationForm
from accounts.models import AdminRole, User


class RegistrationTimezoneTests(TestCase):
    def test_timezone_field_defaults_to_shanghai(self):
        form = UserRegistrationForm()
        self.assertIn('timezone', form.fields)
        self.assertEqual(form.fields['timezone'].initial, 'Asia/Shanghai')

    def test_timezone_is_persisted(self):
        role, _ = AdminRole.objects.get_or_create(
            code='viewer', defaults={'name': 'Viewer'})
        form = UserRegistrationForm(data={
            'username': 'tzuser', 'email': 'tz@example.com',
            'first_name': 'TZ', 'last_name': 'User',
            'language_preference': 'zh-cn', 'timezone': 'Asia/Tokyo',
            'password1': 'Str0ngPass!23', 'password2': 'Str0ngPass!23',
            'roles': [role.pk], 'phone_number': '', 'chinese_name': '',
            'service_cities': [], 'must_change_password': True,
        })
        self.assertTrue(form.is_valid(), form.errors)
        user = form.save()
        self.assertEqual(user.timezone, 'Asia/Tokyo')


class UserTypeSerializerTests(TestCase):
    def test_staff_and_customer_are_distinguished(self):
        staff = User.objects.create_user(username='staff1', password='pw')
        cust = User.objects.create_user(username='cust1', password='pw')
        client_co = Company.objects.create(name='Acme', code='ACME',
                                           tags=[Company.HONGWEN_CUSTOMER])
        HongwenProfile.objects.create(user=cust, external_id='cust1',
                                      customer=client_co)
        st = UserSerializer(staff).data
        cu = UserSerializer(cust).data
        self.assertEqual(st['user_type'], 'staff')
        self.assertIsNone(st['hongwen_customer_name'])
        self.assertEqual(cu['user_type'], 'customer')
        self.assertEqual(cu['hongwen_customer_name'], 'Acme')


class UserTypeColumnTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            username='root_polish', email='r@x.com', password='pw')

    def test_type_column_renders_for_both_kinds(self):
        cust = User.objects.create_user(username='cust2', password='pw')
        HongwenProfile.objects.create(user=cust, external_id='cust2')
        self.client.force_login(self.admin)
        response = self.client.get(reverse('accounts:user_list'))
        self.assertContains(response, 'Staff')
        self.assertContains(response, 'Customer')
        self.assertContains(response, 'name="user_type"')

    def test_filter_narrows_to_customers(self):
        User.objects.create_user(username='plain_staff', password='pw')
        cust = User.objects.create_user(username='cust3', password='pw')
        HongwenProfile.objects.create(user=cust, external_id='cust3')
        self.client.force_login(self.admin)
        response = self.client.get(reverse('accounts:user_list'), {'user_type': 'customer'})
        self.assertContains(response, 'cust3')
        self.assertNotContains(response, 'plain_staff')


class DuplicateUsernameGuidanceTests(TestCase):
    """The original complaint: an account invisible in the list still blocked creation."""

    def setUp(self):
        AdminRole.objects.get_or_create(code='viewer', defaults={'name': 'Viewer'})

    def test_message_points_at_the_directory(self):
        User.objects.create_user(username='dup@x.com', password='pw')
        form = UserRegistrationForm(data={
            'username': 'dup@x.com', 'email': 'other@example.com',
            'first_name': 'A', 'last_name': 'B',
            'language_preference': 'zh-cn', 'timezone': 'Asia/Shanghai',
            'password1': 'Str0ngPass!23', 'password2': 'Str0ngPass!23',
            'roles': [], 'phone_number': '', 'chinese_name': '',
            'service_cities': [], 'must_change_password': True,
        })
        self.assertFalse(form.is_valid())
        message = str(form.errors['username'][0])
        self.assertIn('user directory', message)
        self.assertIn('already exists', message)
