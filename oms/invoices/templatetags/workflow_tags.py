from django import template
from django.utils.translation import gettext_lazy as _

from oms.deliveries.services import build_dispatch_asset_assignments, get_dispatch_asset_queryset

register = template.Library()


BADGE_MAP = {
    'quotation': {
        'draft': 'bg-secondary',
        'sent': 'bg-primary',
        'confirmed': 'bg-success',
        'expired': 'bg-warning text-dark',
        'cancelled': 'bg-danger',
    },
    'delivery': {
        'pending': 'bg-secondary',
        'dispatched': 'bg-primary',
        'completed': 'bg-success',
    },
    'invoice_dispatch': {
        'draft': 'bg-secondary',
        'sent': 'bg-primary',
        'client_confirmed': 'bg-success',
        'esker_forwarded': 'bg-info text-dark',
        'failed': 'bg-danger',
    },
    'purchase': {
        'ordered': 'bg-secondary',
        'receiving': 'bg-primary',
        'complete': 'bg-success',
    },
}


@register.filter
def workflow_badge_class(value, entity_type):
    mapping = BADGE_MAP.get(entity_type, {})
    return mapping.get(str(value), 'bg-secondary')


@register.filter
def quotation_next_action(quotation):
    status = getattr(quotation, 'status', None)
    if status == 'draft':
        return _('Mark as Sent')
    if status == 'sent':
        return _('Confirm Quotation')
    if status == 'confirmed':
        delivery_order = quotation.delivery_orders.order_by('-created_at').first()
        if delivery_order:
            return _('Open Delivery')
        can_dispatch_directly = getattr(quotation, 'can_dispatch_directly', None)
        if can_dispatch_directly is None:
            assignments = build_dispatch_asset_assignments(quotation, get_dispatch_asset_queryset(quotation))
            can_dispatch_directly = assignments is not None
        if can_dispatch_directly:
            return _('Create Delivery')
        purchase_order = getattr(quotation, 'purchase_order', None)
        if not purchase_order:
            return _('Continue Fulfillment')
        if purchase_order.status == 'complete':
            return _('Create Delivery')
        return _('Receive Stock')
    if status == 'expired':
        return _('Duplicate and Re-issue')
    if status == 'cancelled':
        return _('No Action')
    return _('Review')


@register.filter
def delivery_next_action(delivery):
    status = getattr(delivery, 'status', None)
    if status == 'pending':
        return _('Dispatch Delivery')
    if status == 'dispatched':
        if getattr(delivery, 'signed_file', None):
            return _('Mark Delivered')
        return _('Upload Signed Copy')
    if status == 'completed':
        return _('Generate / Send Invoice Docs')
    return _('Review')


@register.filter
def invoice_next_action(invoice):
    delivery = getattr(invoice, 'delivery_order', None)
    if not delivery:
        return _('Link Delivery Order')
    items_qs = getattr(invoice, 'items', None)
    if items_qs is not None and not items_qs.exists():
        return _('Recalculate from Delivery')
    return _('Generate Document / Send Email')


@register.filter
def dispatch_next_action(dispatch):
    status = getattr(dispatch, 'status', None)
    if status == 'draft':
        return _('Send Email')
    if status == 'sent':
        return _('Mark Client Confirmed')
    if status == 'client_confirmed':
        return _('Forward to Esker')
    if status == 'esker_forwarded':
        return _('Completed')
    if status == 'failed':
        return _('Retry Send')
    return _('Review')
