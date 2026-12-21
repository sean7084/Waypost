"""Forms for the printers app."""

from django import forms
from django.utils.translation import gettext_lazy as _

from .models import PrinterConfig


class PrinterConfigForm(forms.ModelForm):
    """Create/update form for a label printer configuration."""

    class Meta:
        model = PrinterConfig
        fields = [
            'name',
            'purpose',
            'model',
            'ip_address',
            'port',
            'media',
            'media_material',
            'is_active',
        ]
        widgets = {
            'name': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': _('e.g. Warehouse Recipient Printer'),
            }),
            'purpose': forms.Select(attrs={
                'class': 'form-select',
            }),
            'model': forms.Select(attrs={
                'class': 'form-select',
            }),
            'ip_address': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': '192.168.1.50',
            }),
            'port': forms.NumberInput(attrs={
                'class': 'form-control',
                'min': 1,
                'max': 65535,
            }),
            'media': forms.Select(attrs={
                'class': 'form-select',
            }),
            'media_material': forms.Select(attrs={
                'class': 'form-select',
            }),
            'is_active': forms.CheckboxInput(attrs={
                'class': 'form-check-input',
            }),
        }
