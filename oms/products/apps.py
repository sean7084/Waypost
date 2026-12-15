from django.apps import AppConfig


class ProductsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'oms.products'
    label = 'products'
    verbose_name = 'Product Price List'
