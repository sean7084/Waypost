from django.contrib import admin

from .models import PrinterConfig


@admin.register(PrinterConfig)
class PrinterConfigAdmin(admin.ModelAdmin):
    list_display = (
        'name',
        'purpose',
        'model',
        'ip_address',
        'port',
        'media',
        'media_material',
        'is_active',
    )
    list_filter = ('purpose', 'model', 'media', 'media_material', 'is_active')
    search_fields = ('name', 'ip_address')
