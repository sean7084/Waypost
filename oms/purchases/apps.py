from django.apps import AppConfig


class PurchasesConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'oms.purchases'
    label = 'purchases'
    verbose_name = 'Purchase Management'
