"""URL routes for the printers app."""

from django.urls import path

from . import views

app_name = 'printers'

urlpatterns = [
    path('', views.PrinterListView.as_view(), name='printer_list'),
    path('new/', views.PrinterCreateView.as_view(), name='printer_create'),
    path('<int:pk>/edit/', views.PrinterUpdateView.as_view(), name='printer_update'),
    path('<int:pk>/delete/', views.PrinterDeleteView.as_view(), name='printer_delete'),
    path('<int:pk>/test-label/', views.printer_test_label_view, name='printer_test_label'),
    path('agent/download/', views.agent_download_view, name='agent_download'),
    path('api/printers/', views.printers_api_view, name='printers_api'),
    path(
        'api/delivery/<int:pk>/label-jobs/',
        views.label_jobs_api_view,
        name='delivery_label_jobs',
    ),
    path(
        'api/helpdesk/label-jobs/',
        views.helpdesk_label_jobs_view,
        name='helpdesk_label_jobs',
    ),
]
