"""
Management command to set up demo admin users with different roles.
"""
from django.core.management.base import BaseCommand
from django.contrib.auth import get_user_model
from companies.models import Company, Location

User = get_user_model()


class Command(BaseCommand):
    help = 'Set up demo admin users with different roles'

    def handle(self, *args, **options):
        self.stdout.write('Setting up demo admin users...')
        
        # Set existing admin as superadmin
        try:
            admin_user = User.objects.get(username='admin')
            admin_user.is_superuser = True
            admin_user.save(update_fields=['is_superuser'])
            self.stdout.write(self.style.SUCCESS('Updated admin user to Superadmin'))
        except User.DoesNotExist:
            self.stdout.write(self.style.WARNING('Admin user not found'))
        
        # Create sample companies if they don't exist
        company1, created = Company.objects.get_or_create(
            code='ACME',
            defaults={
                'name': 'ACME Corporation',
                'description': 'Technology company specializing in software solutions',
                'email': 'contact@acme.com',
                'phone_number': '+1-555-0123',
                'address_line1': '123 Tech Street',
                'city': 'San Francisco',
                'state_province': 'CA',
                'postal_code': '94105',
                'country': 'United States'
            }
        )
        
        company2, created = Company.objects.get_or_create(
            code='GLOB',
            defaults={
                'name': 'Global Industries',
                'description': 'Manufacturing and logistics company',
                'email': 'info@global.com',
                'phone_number': '+1-555-0456',
                'address_line1': '456 Industrial Ave',
                'city': 'Chicago',
                'state_province': 'IL',
                'postal_code': '60601',
                'country': 'United States'
            }
        )
        
        
        
        
        # Create locations
        try:
            sf_office, created = Location.objects.get_or_create(
                company=company1,
                code='SF-HQ',
                defaults={
                    'name': 'San Francisco Headquarters',
                    'location_type': Location.LocationType.OFFICE,
                    'address_line1': '123 Tech Street',
                    'city': 'San Francisco',
                    'state_province': 'CA',
                    'postal_code': '94105',
                    'country': 'United States'
                }
            )
            if created:
                self.stdout.write(self.style.SUCCESS(f'Created location: {sf_office.name}'))
            else:
                self.stdout.write(f'Location already exists: {sf_office.name}')
        except Exception as e:
            self.stdout.write(self.style.WARNING(f'Location SF-HQ might already exist: {e}'))
            sf_office = Location.objects.filter(company=company1, code='SF-HQ').first()
        
        try:
            chicago_warehouse, created = Location.objects.get_or_create(
                company=company2,
                code='CHI-WH',
                defaults={
                    'name': 'Chicago Warehouse',
                    'location_type': Location.LocationType.WAREHOUSE,
                    'address_line1': '456 Industrial Ave',
                    'city': 'Chicago',
                    'state_province': 'IL',
                    'postal_code': '60601',
                    'country': 'United States'
                }
            )
            if created:
                self.stdout.write(self.style.SUCCESS(f'Created location: {chicago_warehouse.name}'))
            else:
                self.stdout.write(f'Location already exists: {chicago_warehouse.name}')
        except Exception as e:
            self.stdout.write(self.style.WARNING(f'Location CHI-WH might already exist: {e}'))
            chicago_warehouse = Location.objects.filter(company=company2, code='CHI-WH').first()
        
        # Create IT Administrator admin
        try:
            it_administrator, created = User.objects.get_or_create(
                username='itadmin1',
                defaults={
                    'email': 'it@acme.com',
                    'first_name': 'Alice',
                    'last_name': 'Tech',
                    'is_active': True,
                    'is_staff': True
                }
            )
            if created:
                it_administrator.set_password('itadmin123')
                it_administrator.save()
                self.stdout.write(self.style.SUCCESS(f'Created IT Administrator: {it_administrator.username}'))
            else:
                self.stdout.write(f'IT Administrator already exists: {it_administrator.username}')
            it_administrator.set_admin_roles([User.AdminRole.IT_ADMINISTRATOR])
            
            # Scope the admin to the company (group expansion covers sub-clients)
            it_administrator.managed_companies.set([company1])
        except Exception as e:
            self.stdout.write(self.style.ERROR(f'Error creating IT Administrator: {e}'))
        
        # Create Viewer admin
        try:
            viewer_user, created = User.objects.get_or_create(
                username='viewer1',
                defaults={
                    'email': 'viewer@global.com',
                    'first_name': 'Bob',
                    'last_name': 'Observer',
                    'is_active': True,
                    'is_staff': True
                }
            )
            if created:
                viewer_user.set_password('viewer123')
                viewer_user.save()
                self.stdout.write(self.style.SUCCESS(f'Created Viewer: {viewer_user.username}'))
            else:
                self.stdout.write(f'Viewer already exists: {viewer_user.username}')
            viewer_user.set_admin_roles([User.AdminRole.VIEWER])
            
            # Set managed locations (this is safe to run multiple times)
            if chicago_warehouse:
                viewer_user.managed_locations.set([chicago_warehouse])
        except Exception as e:
            self.stdout.write(self.style.ERROR(f'Error creating Viewer: {e}'))
        
        self.stdout.write(self.style.SUCCESS('\nDemo admin users created successfully!'))
        self.stdout.write('Users created:')
        self.stdout.write('  - admin (superadmin): full access')
        self.stdout.write('  - itadmin1 (IT Administrator): access to Company 1 clients')
        self.stdout.write('  - viewer1 (viewer): read-only access to Chicago Warehouse')
