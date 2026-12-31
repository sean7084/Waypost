"""Models for the printers app: warehouse label printer configurations."""

from django.db import models
from django.utils.translation import gettext_lazy as _

# Command language and native resolution per supported printer model.
# These are derived from ``model`` (never stored as fields) so a configuration
# row can never disagree with the hardware it points at.
MODEL_SPECS = {
    'zd421_203': {'language': 'zpl', 'dpi': 203},
    'gt800': {'language': 'epl', 'dpi': 203},
    'tsc_t300a': {'language': 'tspl', 'dpi': 300},
}

# Physical label sizes in millimetres: ``media choice -> (width_mm, height_mm)``.
MEDIA_SIZES_MM = {
    '70x30': (70, 30),
    '40x15': (40, 15),
    '70x15': (70, 15),
}


class PrinterConfig(models.Model):
    """A network label printer on the warehouse LAN."""

    class Purpose(models.TextChoices):
        RECIPIENT = 'recipient', _('Recipient Label')
        ASSET = 'asset', _('Asset Label')
        HELPDESK = 'helpdesk', _('Helpdesk Label')

    class Model(models.TextChoices):
        ZD421_203 = 'zd421_203', _('Zebra ZD421 (203 dpi, ZPL)')
        GT800 = 'gt800', _('Zebra GT800 (203 dpi, EPL)')
        TSC_T300A = 'tsc_t300a', _('TSC T-300A (300 dpi, TSPL)')

    class Media(models.TextChoices):
        SIZE_70X30 = '70x30', _('70 x 30 mm')
        SIZE_40X15 = '40x15', _('40 x 15 mm')
        SIZE_70X15 = '70x15', _('70 x 15 mm')

    class MediaMaterial(models.TextChoices):
        SILVER_POLYESTER = 'silver_polyester', _('Silver polyester')
        PAPER = 'paper', _('Paper')

    name = models.CharField(max_length=100, verbose_name=_('Name'))
    purpose = models.CharField(
        max_length=20,
        choices=Purpose.choices,
        verbose_name=_('Purpose'),
    )
    model = models.CharField(
        max_length=20,
        choices=Model.choices,
        verbose_name=_('Model'),
    )
    ip_address = models.GenericIPAddressField(verbose_name=_('IP Address'))
    port = models.PositiveIntegerField(default=9100, verbose_name=_('Port'))
    media = models.CharField(
        max_length=10,
        choices=Media.choices,
        verbose_name=_('Media Size'),
    )
    media_material = models.CharField(
        max_length=20,
        choices=MediaMaterial.choices,
        verbose_name=_('Media Material'),
    )
    is_active = models.BooleanField(default=True, verbose_name=_('Active'))

    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_('Created At'))
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_('Updated At'))

    class Meta:
        verbose_name = _('Printer Configuration')
        verbose_name_plural = _('Printer Configurations')
        ordering = ['purpose', 'name']

    def __str__(self):
        return f'{self.name} ({self.purpose} / {self.model})'

    @property
    def language(self):
        """Printer command language derived from the model (zpl/epl/tspl)."""
        return MODEL_SPECS.get(self.model, {}).get('language', '')

    @property
    def dpi(self):
        """Native print resolution derived from the model."""
        return MODEL_SPECS.get(self.model, {}).get('dpi', 203)

    @property
    def media_mm(self):
        """``(width_mm, height_mm)`` tuple for the configured media size."""
        return MEDIA_SIZES_MM.get(self.media, (70, 30))
