"""Views for the printers app: printer config CRUD and label-job APIs."""

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.http import FileResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse_lazy
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_GET
from django.views.generic import CreateView, DeleteView, ListView, UpdateView

from oms.deliveries.models import DeliveryOrder

from .forms import PrinterConfigForm
from .models import MODEL_SPECS, PrinterConfig
from .services.labels import (
    DEFAULT_ASSET_COPIES,
    DEFAULT_RECIPIENT_COPIES,
    HELPDESK_MAX_COPIES,
    HELPDESK_VARIANTS,
    build_helpdesk_label_job,
    build_test_label_job,
    clamp_copies,
    get_label_job_data,
)


class SuperadminRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    """Restrict to superadmins, the same gate as the System SMTP settings block."""

    def test_func(self):
        return self.request.user.is_superadmin()


class PrinterListView(SuperadminRequiredMixin, ListView):
    """List all configured label printers."""

    model = PrinterConfig
    template_name = 'printers/printer_list.html'
    context_object_name = 'printers'
    paginate_by = 20

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = _('Printer Configurations')
        context['helpdesk_printers'] = (
            PrinterConfig.objects
            .filter(
                is_active=True,
                purpose=PrinterConfig.Purpose.HELPDESK,
                model__in=[code for code, spec in MODEL_SPECS.items() if spec['language'] == 'zpl'],
            )
            .order_by('name')
        )
        context['helpdesk_variants'] = list(HELPDESK_VARIANTS.items())
        context['helpdesk_max_copies'] = HELPDESK_MAX_COPIES
        return context


class PrinterCreateView(SuperadminRequiredMixin, CreateView):
    """Create a label printer configuration."""

    model = PrinterConfig
    form_class = PrinterConfigForm
    template_name = 'printers/printer_form.html'
    success_url = reverse_lazy('printers:printer_list')

    def form_valid(self, form):
        messages.success(self.request, _('Printer created successfully.'))
        return super().form_valid(form)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = _('Create Printer')
        context['action'] = _('Create')
        return context


class PrinterUpdateView(SuperadminRequiredMixin, UpdateView):
    """Edit a label printer configuration."""

    model = PrinterConfig
    form_class = PrinterConfigForm
    template_name = 'printers/printer_form.html'
    success_url = reverse_lazy('printers:printer_list')

    def form_valid(self, form):
        messages.success(self.request, _('Printer updated successfully.'))
        return super().form_valid(form)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = _('Edit Printer')
        context['action'] = _('Update')
        return context


class PrinterDeleteView(SuperadminRequiredMixin, DeleteView):
    """Delete a label printer configuration."""

    model = PrinterConfig
    template_name = 'printers/printer_confirm_delete.html'
    success_url = reverse_lazy('printers:printer_list')

    def delete(self, request, *args, **kwargs):
        messages.success(request, _('Printer deleted successfully.'))
        return super().delete(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = _('Delete Printer')
        return context


def _printer_api_payload(printer):
    return {
        'id': printer.pk,
        'name': printer.name,
        'purpose': printer.purpose,
        'model': printer.model,
        'language': printer.language,
        'media': printer.media,
        'media_material': printer.media_material,
        'ip_address': str(printer.ip_address),
        'port': printer.port,
    }


@login_required
@require_GET
def printers_api_view(request):
    """Active printers for the delivery page's label-print modal selects."""
    if not request.user.can_manage_orders():
        return JsonResponse({'error': str(_('You do not have access to Order Management.'))}, status=403)
    printers = PrinterConfig.objects.filter(is_active=True).order_by('purpose', 'name')
    return JsonResponse({'printers': [_printer_api_payload(printer) for printer in printers]})


@login_required
@require_GET
def printer_test_label_view(request, pk):
    """One test-label job for a single printer; the printers page sends it to the agent."""
    if not request.user.is_superadmin():
        return JsonResponse({'error': str(_('You do not have access.'))}, status=403)
    printer = get_object_or_404(PrinterConfig, pk=pk)
    return JsonResponse({'jobs': [build_test_label_job(printer)]})


@login_required
@require_GET
def agent_download_view(request):
    """Serve the local print agent Windows executable, if it has been built."""
    exe_path = settings.PRINT_AGENT_EXE_PATH
    if not exe_path.exists():
        messages.error(
            request,
            _('The print agent executable has not been built yet. Run printers/agent/build_exe.py.'),
        )
        return redirect('printers:printer_list')
    return FileResponse(
        exe_path.open('rb'),
        as_attachment=True,
        filename='waypost-print-agent.exe',
        content_type='application/vnd.microsoft.portable-executable',
    )


def _resolve_printer(raw_value, purpose):
    """Return ``(printer, error_message)`` for a query-param printer id.

    An absent/blank param means "not requested" -> ``(None, None)``.
    """
    if raw_value is None or str(raw_value).strip() == '':
        return None, None
    try:
        printer_id = int(raw_value)
    except (TypeError, ValueError):
        return None, str(_('Invalid printer id: %(value)s') % {'value': raw_value})
    printer = PrinterConfig.objects.filter(pk=printer_id).first()
    if printer is None:
        return None, str(_('Printer %(id)s was not found.') % {'id': printer_id})
    if not printer.is_active:
        return None, str(_('Printer "%(name)s" is inactive.') % {'name': printer.name})
    if printer.purpose != purpose:
        return None, str(
            _('Printer "%(name)s" is not configured for %(purpose)s labels.')
            % {'name': printer.name, 'purpose': purpose}
        )
    return printer, None


def _parse_copies(raw_value, default):
    if raw_value is None or str(raw_value).strip() == '':
        return default
    try:
        value = int(raw_value)
    except (TypeError, ValueError):
        return default
    return clamp_copies(value, default)


@login_required
@require_GET
def label_jobs_api_view(request, pk):
    """Return print jobs for a delivery; the browser forwards them to the agent."""
    if not request.user.can_manage_orders():
        return JsonResponse({'error': str(_('You do not have access to Order Management.'))}, status=403)

    delivery = get_object_or_404(DeliveryOrder, pk=pk)

    recipient_printer, error = _resolve_printer(request.GET.get('recipient_printer'), 'recipient')
    if error:
        return JsonResponse({'error': error}, status=400)
    asset_printer, error = _resolve_printer(request.GET.get('asset_printer'), 'asset')
    if error:
        return JsonResponse({'error': error}, status=400)
    if recipient_printer is None and asset_printer is None:
        return JsonResponse({'error': str(_('Select at least one printer.'))}, status=400)

    recipient_copies = _parse_copies(request.GET.get('recipient_copies'), DEFAULT_RECIPIENT_COPIES)
    asset_copies = _parse_copies(request.GET.get('asset_copies'), DEFAULT_ASSET_COPIES)

    selected_item_ids = None
    if 'items' in request.GET:
        selected_item_ids = []
        for token in request.GET.get('items', '').split(','):
            token = token.strip()
            if not token:
                continue
            try:
                selected_item_ids.append(int(token))
            except ValueError:
                return JsonResponse({'error': str(_('Invalid item selection.'))}, status=400)

    data = get_label_job_data(
        delivery,
        recipient_printer=recipient_printer,
        asset_printer=asset_printer,
        recipient_copies=recipient_copies,
        asset_copies=asset_copies,
        selected_item_ids=selected_item_ids,
    )
    return JsonResponse(data)


@login_required
@require_GET
def helpdesk_label_jobs_view(request):
    """One helpdesk-label job (``^PQ`` copies) for the printers page batch button."""
    if not request.user.is_superadmin():
        return JsonResponse({'error': str(_('You do not have access.'))}, status=403)

    raw_printer = request.GET.get('printer')
    if raw_printer is None or str(raw_printer).strip() == '':
        return JsonResponse({'error': str(_('Select a printer.'))}, status=400)
    try:
        printer_id = int(raw_printer)
    except (TypeError, ValueError):
        return JsonResponse({'error': str(_('Invalid printer id.'))}, status=400)
    printer = PrinterConfig.objects.filter(pk=printer_id).first()
    if printer is None:
        return JsonResponse({'error': str(_('Printer was not found.'))}, status=400)
    if not printer.is_active:
        return JsonResponse(
            {'error': str(_('Printer "%(name)s" is inactive.') % {'name': printer.name})},
            status=400,
        )
    if printer.purpose != PrinterConfig.Purpose.HELPDESK:
        return JsonResponse(
            {'error': str(
                _('Printer "%(name)s" is not configured for helpdesk labels.')
                % {'name': printer.name}
            )},
            status=400,
        )
    if printer.language != 'zpl':
        return JsonResponse(
            {'error': str(_('Helpdesk labels require a ZPL printer.'))}, status=400,
        )

    variant = (request.GET.get('variant') or 'office').strip()
    if variant not in HELPDESK_VARIANTS:
        return JsonResponse({'error': str(_('Invalid label variant.'))}, status=400)

    copies = clamp_copies(request.GET.get('copies'), default=1, maximum=HELPDESK_MAX_COPIES)
    job = build_helpdesk_label_job(printer, variant=variant, copies=copies)
    return JsonResponse({'jobs': [job]})
