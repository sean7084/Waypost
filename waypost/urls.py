"""
URL configuration for waypost project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
"""
from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from django.conf.urls.i18n import i18n_patterns
from django.views.generic import RedirectView

from api.views import APIDocumentationView
from api.hongwen_views import HongwenProviderAudioView, HongwenUploadDownloadView
from waypost.health import healthz

# Non-internationalized URLs (API, admin, etc.)
urlpatterns = [
    # Liveness/readiness probe. Unauthenticated, no language prefix, and exempt
    # from SECURE_SSL_REDIRECT (see waypost/health.py) so the container
    # healthcheck and the deploy script can reach it over plain HTTP.
    path('healthz/', healthz, name='healthz'),

    # Admin interface
    path('admin/', admin.site.urls),

    # Media files (development only)
    *static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT),

    # Static files (development only)
    *static(settings.STATIC_URL, document_root=settings.STATIC_ROOT),

    # Language switching
    path('i18n/', include('django.conf.urls.i18n')),

    # API Documentation
    path('docs/', APIDocumentationView.as_view(), name='api-docs'),

    # REST API
    path('api/v1/', include('api.urls')),

    # Hongwen protected media downloads at the canonical helpdesk paths: every URL
    # hongwen.services.utils.file_store.build_protected_upload_url emits points at
    # /api/uploads/<...>, and Volcengine file ASR fetches /api/provider/audio/<id>.
    # These live outside the /api/v1/hongwen/ namespace deliberately (the namespaced
    # alias in api.urls serves the same view).
    path('api/uploads/<path:relative_path>', HongwenUploadDownloadView.as_view(), name='hongwen-upload-download-canonical'),
    path('api/provider/audio/<str:share_id>', HongwenProviderAudioView.as_view(), name='hongwen-provider-audio'),
]

# Internationalized URLs
urlpatterns += i18n_patterns(
    # Dashboard: home stays at /dashboard/, workflow moves to /oms/workflow/
    # (internal full paths in oms/dashboard/urls.py; single 'dashboard' namespace).
    path('', include('oms.dashboard.urls')),

    # Home page redirect to dashboard
    path('', RedirectView.as_view(url='/dashboard/', permanent=False)),

    # Authentication URLs
    path('accounts/', include('accounts.urls')),

    # Main application URLs
    path('assets/', include('assets.urls')),
    path('companies/', include('companies.urls')),
    path('printers/', include('printers.urls')),
    path('inspections/', include('inspections.urls')),
    path('reports/', include('reports.urls')),
    path('users/', include('users.urls')),

    # Product and Customer Management
    path('oms/products/',   include('oms.products.urls')),

    # Quotations
    path('oms/quotations/', include('oms.quotations.urls')),

    # Purchases
    path('oms/purchases/',  include('oms.purchases.urls')),

    # Deliveries
    path('oms/deliveries/', include('oms.deliveries.urls')),

    # Invoices (batches/, invoice-info/, emails/ mounted directly under oms/)
    path('oms/',            include('oms.invoices.urls')),

    # Hongwen (泓问) helpdesk staff administration
    path('hongwen/', include('hongwen.urls')),

    # Mobile interface
    path('m/', include('mobile.urls', namespace='mobile')),

    # Login/logout shortcuts
    path('login/', RedirectView.as_view(url='/accounts/login/', permanent=False)),
    path('logout/', RedirectView.as_view(url='/accounts/logout/', permanent=False)),

    # --- Legacy OMS URL shims: old prefixes -> /oms/... (temporary 302s) ---
    # TODO(remove after 2 releases): bookmark insurance only; staff emails do not link these.
    path('dashboard/workflow/', RedirectView.as_view(url='/oms/workflow/', permanent=False, query_string=True)),
    path('dashboard/workflow/<path:rest>', RedirectView.as_view(url='/oms/workflow/%(rest)s', permanent=False, query_string=True)),
    path('quotations/', RedirectView.as_view(url='/oms/quotations/', permanent=False, query_string=True)),
    path('quotations/<path:rest>', RedirectView.as_view(url='/oms/quotations/%(rest)s', permanent=False, query_string=True)),
    path('deliveries/', RedirectView.as_view(url='/oms/deliveries/', permanent=False, query_string=True)),
    path('deliveries/<path:rest>', RedirectView.as_view(url='/oms/deliveries/%(rest)s', permanent=False, query_string=True)),
    path('purchases/', RedirectView.as_view(url='/oms/purchases/', permanent=False, query_string=True)),
    path('purchases/<path:rest>', RedirectView.as_view(url='/oms/purchases/%(rest)s', permanent=False, query_string=True)),
    path('products/', RedirectView.as_view(url='/oms/products/', permanent=False, query_string=True)),
    path('products/<path:rest>', RedirectView.as_view(url='/oms/products/%(rest)s', permanent=False, query_string=True)),
    path('invoices/', RedirectView.as_view(url='/oms/batches/', permanent=False, query_string=True)),
    path('invoices/import/', RedirectView.as_view(url='/oms/batches/import/', permanent=False, query_string=True)),
    path('invoices/<int:pk>/', RedirectView.as_view(url='/oms/batches/%(pk)s/', permanent=False, query_string=True)),
    path('invoices/invoice-info/<path:rest>', RedirectView.as_view(url='/oms/invoice-info/%(rest)s', permanent=False, query_string=True)),
    path('invoices/emails/<path:rest>', RedirectView.as_view(url='/oms/emails/%(rest)s', permanent=False, query_string=True)),
    path('oms/', RedirectView.as_view(url='/oms/workflow/', permanent=False, query_string=True)),

    prefix_default_language=True,
)
