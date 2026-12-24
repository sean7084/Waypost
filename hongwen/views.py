"""Staff admin pages for the Hongwen (泓问) helpdesk (PR5).

Django CBVs + server-rendered templates under ``/hongwen/`` (i18n_patterns), the
Waypost-native replacement for the standalone helpdesk's FastAPI ``/admin/*``
pages. Functional canon (helpdesk/backend/app/main.py):

* customers - company CRUD (``/admin/customers``);
* users - customer account / permission-bit CRUD + token-version bump
  (``/admin/users``); the bump invalidates every JWT minted before it (tv claim);
* file_upload - KB source upload -> ingest, list, preview, replace, delete
  (``/admin/upload`` + ``/admin/kb/*``);
* chatbot - the PC chat console with a session sidebar (``/chatbot``), added
  with the admin streaming views below.

Authentication is Waypost's own session/account system - no separate helpdesk
login, and the helpdesk's forgot_password page and orphan upload.html are
deliberately not ported. Every view gates on ``User.can_manage_hongwen()``
(superadmin / it_administrator) through ``HongwenAdminMixin``, which mirrors
invoices.OrderManagementAccessMixin: denial is a message + dashboard redirect.

KB sources are operator-managed files under ``HONGWEN_KB_SOURCES_DIR`` (written
here with plain ``open()``, read by the PR3 ingest service); extracted images
and every customer-facing blob go through private storage inside the services.
No FieldFile path resolution or MEDIA_ROOT access anywhere (repo-hygiene gate).
"""
from __future__ import annotations

import json
import logging
import mimetypes
import os
import uuid
from typing import Dict, List, Optional
from urllib.parse import quote

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, OuterRef, Subquery
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.utils.translation import gettext_lazy as _
from django.views.generic import (
    CreateView, DeleteView, DetailView, FormView, ListView, RedirectView, TemplateView, UpdateView, View,
)

from companies.models import Company
from hongwen.forms import (
    KB_SOURCE_EXTENSIONS, KBUploadForm, HongwenProfileForm, HongwenProviderKeyForm,
    HongwenUserCreateForm, HongwenUserResetForm,
)
from hongwen.models import ChatSession, Message, HongwenProfile, HongwenProviderSettings, UploadFile
from hongwen.services import admin_chat, sse
from hongwen.services.account_info import build_account_info
from hongwen.services.reset import reset_customer_state, reset_impact
from hongwen.services.chat import (
    ChatError, ChatInputBlocked, ChatSessionNotFound, RegenerateConflict, RegenerateUnavailable,
    stream_start_meta,
)
from hongwen.services.kb import ingest
from hongwen.services.kb.paths import ensure_sources_root, resolve_stored_path
from hongwen.services.llm import probe
from hongwen.services.llm.provider_keys import SOURCE_DATABASE, resolve_credential
from hongwen.services.utils.file_store import (
    delete_file_if_exists, kb_document_display_name, open_upload, upload_exists,
)

logger = logging.getLogger(__name__)

User = get_user_model()


class HongwenAdminMixin(LoginRequiredMixin, UserPassesTestMixin):
    """Staff-only gate, mirroring invoices.OrderManagementAccessMixin."""

    def test_func(self):
        return self.request.user.can_manage_hongwen()

    def handle_no_permission(self):
        messages.error(self.request, _('You do not have access to Hongwen administration.'))
        return redirect('dashboard:dashboard')


class HongwenAdminRootView(HongwenAdminMixin, RedirectView):
    """``/hongwen/`` lands on the chat console, like the helpdesk's /admin/ root."""

    permanent = False

    def get_redirect_url(self, *args, **kwargs):
        return reverse('hongwen:chatbot')


# --- customers ---------------------------------------------------------------


class HongwenUserListView(HongwenAdminMixin, ListView):
    model = HongwenProfile
    template_name = 'hongwen/user_list.html'
    context_object_name = 'profiles'
    paginate_by = 20

    def get_queryset(self):
        last_message = (
            Message.objects.filter(user=OuterRef('user_id'))
            .order_by('-created_at', '-id').values('created_at')[:1]
        )
        queryset = (
            HongwenProfile.objects.select_related('user', 'customer')
            .annotate(last_chat_at=Subquery(last_message))
            .order_by('external_id')
        )
        search = self.request.GET.get('search', '').strip()
        if search:
            queryset = queryset.filter(external_id__icontains=search)
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['search'] = self.request.GET.get('search', '')
        return context


class HongwenUserCreateView(HongwenAdminMixin, FormView):
    form_class = HongwenUserCreateForm
    template_name = 'hongwen/user_form.html'
    success_url = reverse_lazy('hongwen:user_list')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['is_create'] = True
        context['title'] = _('Add Customer User')
        context['action'] = _('Create User')
        return context

    def form_valid(self, form):
        profile = form.save()
        messages.success(
            self.request,
            _('Customer user %(name)s created.') % {'name': profile.external_id},
        )
        return redirect(self.success_url)


class HongwenUserUpdateView(HongwenAdminMixin, UpdateView):
    model = HongwenProfile
    form_class = HongwenProfileForm
    template_name = 'hongwen/user_form.html'
    success_url = reverse_lazy('hongwen:user_list')
    context_object_name = 'profile'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['is_create'] = False
        context['title'] = _('Edit Customer User')
        context['action'] = _('Save Changes')
        context['profile_user'] = self.object.user
        context.update(build_account_info(self.object))
        return context

    def form_valid(self, form):
        messages.success(self.request, _('Hongwen profile updated.'))
        return super().form_valid(form)


class HongwenUserDetailView(HongwenAdminMixin, DetailView):
    model = HongwenProfile
    template_name = 'hongwen/user_detail.html'
    context_object_name = 'profile'

    def get_queryset(self):
        return HongwenProfile.objects.select_related('user', 'customer')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['profile_user'] = self.object.user
        context['title'] = _('User Details')
        context.update(build_account_info(self.object))
        return context


class HongwenUserBumpTokenView(HongwenAdminMixin, View):
    """POST-only: bump ``token_version`` so every JWT minted before it dies (tv)."""

    def post(self, request, pk):
        profile = get_object_or_404(HongwenProfile, pk=pk)
        profile.token_version += 1
        profile.save(update_fields=['token_version', 'updated_at'])
        messages.success(
            request,
            _('Token version bumped for %(name)s; all existing sign-ins are now invalid.')
            % {'name': profile.external_id},
        )
        return redirect('hongwen:user_list')


class HongwenUserResetView(HongwenAdminMixin, FormView):
    """Reset a customer's conversation state so identification can be re-tested.

    Unlike deletion this is allowed on staff-role accounts and on your own account: it never
    touches authority, credentials or the client-facing external_id.
    """

    form_class = HongwenUserResetForm
    template_name = 'hongwen/user_confirm_reset.html'
    success_url = reverse_lazy('hongwen:user_list')

    def setup(self, request, *args, **kwargs):
        super().setup(request, *args, **kwargs)
        self.profile = get_object_or_404(
            HongwenProfile.objects.select_related('user', 'customer'), pk=self.kwargs['pk'])

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        include = self.request.POST.get('include_uploads') == 'on' if self.request.method == 'POST' else False
        context['profile'] = self.profile
        context['impact'] = reset_impact(self.profile, include_uploads=include)
        context['upload_count'] = UploadFile.objects.filter(user=self.profile.user).count()
        context['kept'] = [
            _('Account, sign-in and roles'), _('Client-facing external ID'),
            _('Nickname, avatar and mobile'), _('Uploaded files (unless selected)'),
        ]
        return context

    def form_valid(self, form):
        include = form.cleaned_data['include_uploads']
        counts = reset_customer_state(self.profile, include_uploads=include)
        logger.warning('Hongwen data reset: actor=%s target=%s counts=%s',
                       self.request.user.username, self.profile.user.username, counts)
        messages.success(self.request, _('Customer data reset for %(name)s.') % {'name': self.profile.external_id})
        return super().form_valid(form)


class HongwenUserDeleteView(HongwenAdminMixin, DeleteView):
    """Delete the customer account (the User row); the profile cascades with it."""

    model = HongwenProfile
    template_name = 'hongwen/user_confirm_delete.html'
    success_url = reverse_lazy('hongwen:user_list')
    context_object_name = 'profile'

    def form_valid(self, form):
        user = self.object.user
        name = self.object.external_id
        if user.is_staff or user.is_superuser or user.roles.exists():
            # accounts/users/ is gated on can_manage_users(), so a Hongwen-only
            # administrator cannot open it - pointing them there is a dead end.
            if self.request.user.can_manage_users():
                hint = _('This account holds staff roles and must be deleted from '
                         'the users directory, not here.')
            else:
                hint = _('This account holds staff roles. Ask a Waypost administrator '
                         'to delete it from the Waypost users directory.')
            messages.error(self.request, hint)
            return redirect('hongwen:user_list')
        user.delete()
        messages.success(self.request, _('Customer user %(name)s deleted.') % {'name': name})
        return redirect(self.success_url)


# --- knowledge base -----------------------------------------------------------


def _selected_customer_id(request) -> Optional[int]:
    """Customer scope from the query string or form body; empty/invalid = global."""
    raw = str(request.POST.get('customer_id') or request.GET.get('customer_id') or '').strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _store_kb_source_upload(uploaded) -> str:
    """Write an uploaded source document under HONGWEN_KB_SOURCES_DIR.

    Mirrors the helpdesk's _store_kb_source_upload: a uuid4-hex prefix keeps
    same-name uploads distinct on disk while ``kb_document_display_name``
    strips it for the admin table. KB sources are operator files, not media -
    the ingest service reads them with plain open() (kb.paths).
    """
    root = ensure_sources_root()
    safe_name = os.path.basename(uploaded.name or 'document.txt')
    target = os.path.join(root, f'{uuid.uuid4().hex}_{safe_name}')
    with open(target, 'wb') as output_file:
        for chunk in uploaded.chunks():
            output_file.write(chunk)
    return target


class HongwenKBView(HongwenAdminMixin, TemplateView):
    """The KB operations hub: upload form + document table + preview panel."""

    template_name = 'hongwen/file_upload.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        customer_id = _selected_customer_id(self.request)
        context['form'] = KBUploadForm()
        context['customers'] = Company.hongwen_customers()
        context['selected_customer_id'] = customer_id
        context['initial_documents'] = ingest.list_customer_documents(customer_id=customer_id)
        context['kb_max_upload_mb'] = settings.HONGWEN_KB_MAX_UPLOAD_MB
        return context


class HongwenKBUploadView(HongwenAdminMixin, View):
    """POST multipart: store each source file, then ingest (or same-name replace)."""

    def post(self, request):
        form = KBUploadForm(request.POST, request.FILES)
        if not form.is_valid():
            return JsonResponse({'detail': _('Upload rejected.'), 'errors': form.errors}, status=400)

        customer = form.cleaned_data['customer_id']
        customer_id = customer.id if customer else None
        conflict_mode = form.cleaned_data['conflict_mode']
        uploads = form.cleaned_data['files']

        results = []
        success_count = 0
        for upload in uploads:
            display_name = os.path.basename(upload.name or 'document.txt')
            stored_path = None
            try:
                stored_path = _store_kb_source_upload(upload)
                existing = None
                if conflict_mode == 'overwrite':
                    existing = ingest.find_customer_document_by_display_name(
                        customer_id=customer_id, display_name=display_name,
                    )
                if existing is not None:
                    queued = ingest.enqueue_document(
                        stored_path, customer_id=customer_id, existing_document=existing,
                    )
                    action = 'replaced'
                else:
                    queued = ingest.enqueue_document(stored_path, customer_id=customer_id)
                    action = 'uploaded'
                message = _('Queued %(name)s for indexing.') % {'name': display_name}
                results.append({
                    'filename': display_name, 'status': 'success', 'action': action,
                    'message': str(message), 'document_id': queued.id, 'index_status': queued.status,
                })
                success_count += 1
            except Exception as exc:
                # A failed ingest must not leave an orphan source file behind.
                if stored_path:
                    delete_file_if_exists(stored_path)
                logger.exception('KB upload failed for %s', display_name)
                results.append({'filename': display_name, 'status': 'error', 'action': 'failed', 'message': str(exc)})

        failure_count = len(results) - success_count
        if failure_count == 0:
            summary = _('All %(count)s documents queued for indexing.') % {'count': success_count}
        elif success_count == 0:
            summary = _('All %(count)s documents failed.') % {'count': failure_count}
        else:
            summary = _('%(success)s queued, %(failure)s failed.') % {'success': success_count, 'failure': failure_count}
        return JsonResponse({
            'message': str(summary),
            'success_count': success_count,
            'failure_count': failure_count,
            'results': results,
            'documents': ingest.list_customer_documents(customer_id=customer_id),
        })


class HongwenKBDocumentsView(HongwenAdminMixin, View):
    """GET JSON: customer-scoped document list (hydrates the table on scope change)."""

    def get(self, request):
        customer_id = _selected_customer_id(request)
        return JsonResponse({'documents': ingest.list_customer_documents(customer_id=customer_id)})


class HongwenKBDocumentPreviewView(HongwenAdminMixin, View):
    """GET JSON: extracted chunk text - what retrieval actually searches against."""

    def get(self, request, document_id):
        customer_id = _selected_customer_id(request)
        preview = ingest.get_document_preview(customer_id=customer_id, document_id=document_id)
        if preview is None:
            return JsonResponse({'detail': str(_('Document not found.'))}, status=404)
        return JsonResponse(preview)


class HongwenKBDocumentDownloadView(HongwenAdminMixin, View):
    """GET: stream the original source file inline (never a static alias)."""

    def get(self, request, document_id):
        customer_id = _selected_customer_id(request)
        document = ingest.get_customer_document(customer_id=customer_id, document_id=document_id)
        if document is None:
            raise Http404('Document not found')
        stored = getattr(document, 'path')
        resolved = resolve_stored_path(stored)
        if not os.path.isfile(resolved):
            logger.warning('KB document %s has no file at %s (stored path: %s)', document_id, resolved, stored)
            raise Http404('Document not found')
        display_name = kb_document_display_name(stored)
        media_type = mimetypes.guess_type(display_name)[0] or 'application/octet-stream'
        response = FileResponse(open(resolved, 'rb'), content_type=media_type)
        response['Content-Disposition'] = f"inline; filename*=UTF-8''{quote(display_name)}"
        return response


class HongwenAdminMediaView(HongwenAdminMixin, View):
    """GET: stream a customer upload's blob to the staff console (voice playback).

    The customer /api/uploads route is JWT + HongwenProfile gated and rejects
    staff accounts, so the console plays audio through this admin-gated route.
    """

    def get(self, request, file_id):
        upload = UploadFile.objects.filter(file_id=str(file_id or '').strip()).first()
        if upload is None:
            raise Http404('File not found')
        name = str(upload.file.name or '').strip()
        relative = name[len('hongwen/'):] if name.startswith('hongwen/') else name
        if not relative or not upload_exists(relative):
            raise Http404('File not found')
        try:
            handle = open_upload(relative)
        except (FileNotFoundError, ValueError, OSError):
            raise Http404('File not found')
        media_type = str(upload.mime_type or mimetypes.guess_type(relative)[0] or 'application/octet-stream')
        response = FileResponse(handle, content_type=media_type)
        response['Content-Disposition'] = f"inline; filename*=UTF-8''{quote(os.path.basename(relative))}"
        return response


class HongwenAdminMediaPathView(HongwenAdminMixin, View):
    """GET: stream a stored attachment by relative path to the staff console.

    Covers KB page renders (kb_assets/), triage screenshots (triage_assets/) and
    other stored blobs with no UploadFile lookup - the customer /api/uploads
    route rejects profile-less staff accounts.
    """

    def get(self, request, relative_path):
        clean = str(relative_path or '').strip().replace('\\', '/')
        if not clean or clean.startswith('/') or '..' in clean.split('/'):
            raise Http404('File not found')
        if not upload_exists(clean):
            raise Http404('File not found')
        try:
            handle = open_upload(clean)
        except (FileNotFoundError, ValueError, OSError):
            raise Http404('File not found')
        media_type = mimetypes.guess_type(clean)[0] or 'application/octet-stream'
        response = FileResponse(handle, content_type=media_type)
        response['Content-Disposition'] = f"inline; filename*=UTF-8''{quote(os.path.basename(clean))}"
        return response


class HongwenKBDocumentReplaceView(HongwenAdminMixin, View):
    """POST multipart: row-level replacement, reusing the shared ingest logic."""

    def post(self, request, document_id):
        customer_id = _selected_customer_id(request)
        document = ingest.get_customer_document(customer_id=customer_id, document_id=document_id)
        if document is None:
            return JsonResponse({'detail': str(_('Document not found.'))}, status=404)
        uploaded = request.FILES.get('file')
        if uploaded is None:
            return JsonResponse({'detail': str(_('Please choose a replacement document.'))}, status=400)
        ext = os.path.splitext(uploaded.name or '')[1].lower()
        if ext not in KB_SOURCE_EXTENSIONS:
            return JsonResponse({'detail': str(_('Unsupported file type. Use PDF, DOCX, DOC, PPTX, PPT or TXT.'))}, status=400)
        limit_mb = settings.HONGWEN_KB_MAX_UPLOAD_MB
        if uploaded.size > limit_mb * 1024 * 1024:
            return JsonResponse({'detail': str(_('Uploaded files exceed the %(limit)s MB limit.') % {'limit': limit_mb})}, status=400)

        stored_path = _store_kb_source_upload(uploaded)
        try:
            ingest.enqueue_document(stored_path, customer_id=customer_id, existing_document=document)
        except Exception as exc:
            delete_file_if_exists(stored_path)
            logger.exception('KB replace failed for document %s', document_id)
            return JsonResponse({'detail': str(exc)}, status=400)
        display_name = kb_document_display_name(getattr(document, 'path'))
        return JsonResponse({
            'message': str(_('Queued %(name)s for indexing.') % {'name': display_name}),
            'documents': ingest.list_customer_documents(customer_id=customer_id),
        })


class HongwenKBDocumentReindexView(HongwenAdminMixin, View):
    """POST: re-queue one document (failed rows, and re-OCR after a fix)."""

    def post(self, request, document_id):
        customer_id = _selected_customer_id(request)
        document = ingest.get_customer_document(customer_id=customer_id, document_id=document_id)
        if document is None:
            return JsonResponse({'detail': str(_('Document not found.'))}, status=404)
        try:
            ingest.retry_document(document=document)
        except Exception as exc:
            logger.exception('KB reindex failed for document %s', document_id)
            return JsonResponse({'detail': str(exc)}, status=400)
        display_name = kb_document_display_name(getattr(document, 'path'))
        return JsonResponse({
            'message': str(_('Re-indexing %(name)s.') % {'name': display_name}),
            'documents': ingest.list_customer_documents(customer_id=customer_id),
        })


class HongwenKBDocumentDeleteView(HongwenAdminMixin, View):
    """POST: remove retrieval rows AND the source artifact together (ingest service)."""

    def post(self, request, document_id):
        customer_id = _selected_customer_id(request)
        document = ingest.get_customer_document(customer_id=customer_id, document_id=document_id)
        if document is None:
            return JsonResponse({'detail': str(_('Document not found.'))}, status=404)
        display_name = kb_document_display_name(getattr(document, 'path'))
        try:
            ingest.delete_document(document=document)
        except Exception as exc:
            logger.exception('KB delete failed for document %s', document_id)
            return JsonResponse({'detail': str(exc)}, status=500)
        return JsonResponse({
            'message': str(_('Deleted %(name)s.') % {'name': display_name}),
            'documents': ingest.list_customer_documents(customer_id=customer_id),
        })


# --- chatbot (staff PC console) ------------------------------------------------
#
# Session-authenticated admin views, NOT the customer API: those endpoints pin
# HongwenJWTAuthentication + HongwenCustomerPermission (a HongwenProfile and a live tv
# claim), which staff accounts do not have. The console therefore calls the
# shared services directly through hongwen.services.admin_chat (no identification
# branch, global KB scoping) and streams with the same hongwen.services.sse sync
# generators the customer SSE endpoints use. CSRF stays on: the page JS sends
# the X-CSRFToken header with every POST.


def _chat_error_response(exc: ChatError) -> JsonResponse:
    """Same status mapping as api.hongwen_views.chat_error_response, JSON shape."""
    if isinstance(exc, ChatInputBlocked):
        return JsonResponse({'detail': str(exc)}, status=400)
    if isinstance(exc, ChatSessionNotFound):
        return JsonResponse({'detail': str(exc)}, status=404)
    if isinstance(exc, RegenerateConflict):
        return JsonResponse({'detail': str(exc)}, status=409)
    if isinstance(exc, RegenerateUnavailable):
        return JsonResponse({'detail': str(exc)}, status=422)
    raise exc


def _json_payload(request) -> Optional[dict]:
    try:
        payload = json.loads(request.body or b'{}')
    except (ValueError, UnicodeDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


class HongwenChatbotView(HongwenAdminMixin, TemplateView):
    """The PC chat console: session sidebar + history + composer."""

    template_name = 'hongwen/chatbot.html'

    def get(self, request, *args, **kwargs):
        force_new = str(request.GET.get('force_new') or '').strip().lower() in {'1', 'true', 'yes', 'on'}
        requested = str(request.GET.get('session_id') or '').strip() or None
        search = str(request.GET.get('search') or '').strip()
        target = admin_chat.resolve_console_target_user(request.user, request.GET.get('user_id'))
        try:
            state = admin_chat.load_admin_chat_state(
                request.user, session_id=requested, force_new=force_new, target_user=target, search=search,
            )
        except ChatSessionNotFound:
            messages.error(request, _('Chat session not found.'))
            return redirect('hongwen:chatbot')
        own_session = (ChatSession.objects.filter(user=request.user)
                       .order_by('-created_at', '-id').values_list('session_id', flat=True).first() or '')
        context = self.get_context_data(**kwargs)
        context.update({
            'session_id': state['session_id'],
            'greeting': state['greeting'],
            'chat_history': state['page_history'],
            'latest_assistant_meta': state['latest_assistant_meta'],
            'session_summaries': state['session_summaries'],
            'staff_display': request.user.get_full_name_display(),
            'target_user': target,
            'is_own_console': target == request.user,
            'search': search,
            'composer_session_id': state['session_id'] if target == request.user else own_session,
            'user_options': User.objects.filter(hongwen_chat_sessions__isnull=False)
                            .exclude(pk=request.user.pk).select_related('hongwen_profile')
                            .distinct().order_by('username'),
        })
        return self.render_to_response(context)


class HongwenChatStreamView(HongwenAdminMixin, View):
    """POST JSON {session_id?, type, content} -> text/event-stream.

    Lifecycle mirrors the customer stream endpoint: moderation failure is a
    plain JSON 400 *before* the stream starts; triage turns deliver
    start/final/done with no deltas; RAG turns stream start -> delta* -> final
    -> done through hongwen.services.sse.chat_event_stream.
    """

    def post(self, request):
        payload = _json_payload(request)
        if payload is None:
            return JsonResponse({'detail': str(_('Invalid JSON payload.'))}, status=400)
        payload.setdefault('type', 'text')
        try:
            turn = admin_chat.prepare_admin_stream_turn(request.user, payload)
        except ChatError as exc:
            return _chat_error_response(exc)

        if turn.fixed_result is not None:
            return sse.sse_response(sse.fixed_reply_stream(
                session_id=turn.session_id, result=turn.fixed_result,
                start_meta=turn.fixed_start_meta or {},
            ))
        return sse.sse_response(sse.chat_event_stream(
            user=request.user, session_id=turn.session_id, preparation=turn.preparation,
            start_meta=stream_start_meta(turn.preparation),
            regenerate=False, temperature=0.2,
        ))


class HongwenChatRegenerateStreamView(HongwenAdminMixin, View):
    """POST JSON {session_id, message_id?} -> SSE at temperature 0.45."""

    def post(self, request):
        payload = _json_payload(request)
        if payload is None or not str(payload.get('session_id') or '').strip():
            return JsonResponse({'detail': str(_('session_id is required.'))}, status=400)
        try:
            preparation = admin_chat.prepare_admin_regenerate_stream(
                request.user, session_id=payload['session_id'], message_id=payload.get('message_id'),
            )
        except ChatError as exc:
            return _chat_error_response(exc)
        return sse.sse_response(sse.chat_event_stream(
            user=request.user, session_id=payload['session_id'], preparation=preparation,
            start_meta=stream_start_meta(preparation, regenerated=True),
            regenerate=True, temperature=0.45, final_meta_overrides={'regenerated': True},
        ))


class HongwenChatSessionRenameView(HongwenAdminMixin, View):
    """POST JSON {title}: rename (or clear) a console session's custom title."""

    def post(self, request, session_id):
        session = ChatSession.objects.filter(session_id=session_id).first()
        if session is None:
            return JsonResponse({'detail': str(_('Chat session not found.'))}, status=404)
        payload = _json_payload(request)
        if payload is None:
            return JsonResponse({'detail': str(_('Invalid JSON payload.'))}, status=400)
        title = ' '.join(str(payload.get('title') or '').split())
        if len(title) > 255:
            return JsonResponse({'detail': str(_('Title is too long (maximum 255 characters).'))}, status=400)
        session.title = title or None
        session.save(update_fields=['title', 'updated_at'])
        message = _('Session renamed.') if session.title else _('Session title cleared.')
        return JsonResponse({'message': str(message), 'session_id': session.session_id, 'title': session.title or ''})


class HongwenChatSessionDeleteView(HongwenAdminMixin, View):
    """POST JSON {current_session_id?}: delete a session and its messages."""

    def post(self, request, session_id):
        session = ChatSession.objects.filter(session_id=session_id).first()
        if session is None:
            return JsonResponse({'detail': str(_('Chat session not found.'))}, status=404)
        payload = _json_payload(request) or {}
        current = str(payload.get('current_session_id') or request.GET.get('current_session_id') or '').strip()
        deleted_id = str(session.session_id)
        Message.objects.filter(user=session.user, session_id=deleted_id).delete()
        session.delete()
        current_deleted = bool(current) and current == deleted_id
        result = {
            'message': str(_('Session deleted.')),
            'deleted_session_id': deleted_id,
            'current_session_deleted': current_deleted,
        }
        if current_deleted:
            state = admin_chat.load_admin_chat_state(request.user, target_user=session.user)
            result['current_session_id'] = state['session_id']
        return JsonResponse(result)


# --- provider models ---------------------------------------------------------

# Display order and wording for the capability table. ``credential`` rows are the
# ones the probe cannot exercise end-to-end.
CAPABILITY_LABELS = {
    'text': _('Text chat'),
    'vision': _('Vision chat'),
    'omni': _('Omni (streamed reply)'),
    'embed': _('Knowledge-base embedding'),
    'asr': _('Speech to text'),
    'tts': _('Text to speech'),
}

# key_name on HongwenProviderSettings -> (environment variable, label)
CREDENTIAL_LABELS = {
    'qwen': ('QWEN_API_KEY', _('Qwen (DashScope)')),
    'volcengine': ('VOLCENGINE_API_KEY', _('Volcengine Ark')),
    'volcengine_speech': ('VOLCENGINE_SPEECH_API_KEY', _('Volcengine Speech')),
}


def _recent_model_usage(*, limit: int = 300) -> Dict[str, int]:
    """Count ``meta.model_used`` over the newest assistant messages.

    The reply meta lives inside ``Message.content`` (a JSON-serialized text field,
    not a column), so this cannot be a SQL aggregation. It is the only real evidence
    of which model answered: the selector shows what *would* be used, this shows what
    *was*.
    """
    usage: Dict[str, int] = {}
    rows = Message.objects.filter(role='assistant').order_by('-created_at').values_list('content', flat=True)[:limit]
    for raw in rows:
        try:
            payload = json.loads(raw)
        except (ValueError, TypeError):
            continue
        if not isinstance(payload, dict):
            continue
        meta = payload.get('meta')
        model_used = meta.get('model_used') if isinstance(meta, dict) else None
        if model_used:
            usage[str(model_used)] = usage.get(str(model_used), 0) + 1
    return usage


def _credential_rows() -> List[Dict[str, object]]:
    """Per-key status for the page: source, last four characters, who set it.

    Only ever the tail of a key - never plaintext, never a Fernet token.
    """
    instance = HongwenProviderSettings.get_solo()
    rows = []
    for key_name, (env_name, label) in CREDENTIAL_LABELS.items():
        env_value = str(getattr(settings, env_name, '') or '').strip()
        value, source = resolve_credential(key_name=key_name, env_name=env_name, env_value=env_value)
        hint_field = HongwenProviderSettings.KEY_FIELDS[key_name][1]
        hint = str(getattr(instance, hint_field, '') or '') or (f'…{env_value[-4:]}' if env_value else '')
        rows.append({
            'name': key_name,
            'label': label,
            'env_name': env_name,
            'configured': bool(value),
            'source': source,
            'hint': hint,
            'stored_in_db': source == SOURCE_DATABASE,
        })
    return rows, instance


class HongwenSuperuserOnlyMixin(LoginRequiredMixin, UserPassesTestMixin):
    """Gate for the credential form.

    Key edits redirect every customer's traffic and spend real money, so this is
    deliberately narrower than ``HongwenAdminMixin``. ``is_superadmin()`` is now
    exactly ``is_superuser`` (the superadmin role was retired in v0.7.0), so this is
    one check with no role lookup.
    """

    def test_func(self):
        return self.request.user.is_superadmin()

    def handle_no_permission(self):
        messages.error(self.request, _('Only a Waypost superuser can change provider credentials.'))
        return redirect('dashboard:dashboard')


class HongwenModelsView(HongwenAdminMixin, TemplateView):
    """Read-only model map for Hongwen admins; the key form is superuser-only."""

    template_name = 'hongwen/models.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        usage = _recent_model_usage()
        capabilities = []
        for row in probe.capabilities():
            primary = row['primary'].qualified_name
            backup = row['backup'].qualified_name
            capabilities.append({
                'key': row['key'],
                'label': CAPABILITY_LABELS[row['key']],
                'primary': primary,
                'backup': backup,
                'kind': row['kind'],
                # Fallback that resolves to the same model is a silent no-op: the
                # router refuses to retry the identical ref.
                'fallback_is_noop': primary == backup,
                'used_primary': usage.get(primary, 0),
                'used_backup': usage.get(backup, 0),
            })
        credentials, instance = _credential_rows()
        context['capabilities'] = capabilities
        context['credentials'] = credentials
        context['settings_instance'] = instance
        context['can_edit_keys'] = self.request.user.is_superadmin()
        context['form'] = HongwenProviderKeyForm() if context['can_edit_keys'] else None
        context['probe_report'] = probe.last_probe()
        # Translated once here so the script never carries a literal UI string.
        context['probe_labels'] = {
            'running': str(_('Checking…')),
            'done': str(_('Last check took {seconds} ms')),
            'failed': str(_('The check request failed.')),
        }
        return context


class HongwenProviderKeyUpdateView(HongwenSuperuserOnlyMixin, View):
    """POST-only key rotation. Blank fields keep their current value."""

    def post(self, request):
        form = HongwenProviderKeyForm(request.POST)
        if not form.is_valid():
            messages.error(request, _('The submitted keys could not be read. Try again.'))
            return redirect('hongwen:models')
        provided = {name: value for name, value in form.provided_keys().items() if value}
        if not provided:
            messages.info(request, _('No new key was entered, so nothing changed.'))
            return redirect('hongwen:models')

        # Reload and write inside one locked transaction, and persist only the columns this
        # request changed. A full-row save of an instance read before another admin's rotation
        # committed would rewrite the untouched key columns with that stale value, so one of two
        # concurrent rotations is silently lost while the page still reports "Stored" - which
        # during an outage reads as "I replaced the key and it did not take effect".
        with transaction.atomic():
            instance = HongwenProviderSettings.objects.select_for_update().filter(pk=1).first()
            missing = instance is None
            if missing:
                instance = HongwenProviderSettings(pk=1)

            touched: List[str] = []
            for key_name, raw_value in provided.items():
                instance.set_stored_secret(key_name, raw_value)
                encrypted_field, hint_field = HongwenProviderSettings.KEY_FIELDS[key_name]
                touched += [encrypted_field, hint_field]
                # Identifiers only: never the key, its plaintext or its token.
                logger.info('Hongwen provider key "%s" replaced by user %s', key_name, request.user.id)

            instance.updated_by = request.user
            if missing:
                instance.save()
            else:
                # updated_at is auto_now, so it must be named or the timestamp would not move.
                instance.save(update_fields=touched + ['updated_by', 'updated_at'])
        cache.delete(probe.CACHE_KEY)
        names = ', '.join(str(CREDENTIAL_LABELS[name][1]) for name in provided)
        messages.success(request, _('Stored %(names)s. Takes effect on the next request.') % {'names': names})
        return redirect('hongwen:models')


class HongwenModelProbeView(HongwenAdminMixin, View):
    """POST-only, operator-clicked health check. Raw provider errors stay here.

    The failure text (``Arrearage``, quota) is returned to this admin page only -
    never into a customer reply.
    """

    def post(self, request):
        report = probe.run_probe()
        return JsonResponse({
            'checked_at': report['checked_at'],
            'duration_ms': report['duration_ms'],
            'results': report['results'],
            'failed': [row['capability'] for row in report['results'] if row['status'] == 'error'],
        })
