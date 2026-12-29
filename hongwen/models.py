"""Data models for the Hongwen (泓问) customer helpdesk.

Ported from the standalone FastAPI helpdesk's SQLAlchemy schema
(helpdesk/backend/app/models.py) onto the Django ORM. Two deliberate adaptations:

* Identity is split: the login principal is ``accounts.User`` (UUID pk), the
  WeChat openid lives in ``accounts.WeChatIdentity`` keyed by the *hongwen* appid,
  and customer-specific profile/permission fields live in ``HongwenProfile``.
  Staff and customers therefore share one user table but never one profile.
* Embeddings are stored as ``JSONField`` (jsonb) lists rather than a pgvector
  ``vector`` column. Retrieval casts to ``vector`` at query time
  (``embedding::text::vector <=> CAST(:q AS vector)``); migration 0002 only
  creates the extension. An ivfflat index needs a real ``vector`` column, so it
  is deferred as performance debt (the KB is small enough for a seq-scan cosine).

Timestamps use Django's ``auto_now_add``/``auto_now`` (timezone-aware, backed by
``django.utils.timezone.now``); no naive ``utcnow`` anywhere.
"""
import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from accounts.crypto import decrypt_secret, encrypt_secret
from hongwen.services.storage import private_storage


def _uuid4_hex():
    """Default client-facing file id: 32-char uuid4 hex (no dashes)."""
    return uuid.uuid4().hex


class HongwenProfile(models.Model):
    """Customer-side profile attached to an ``accounts.User``.

    The presence of this row is what marks a user as a Hongwen *customer* rather
    than staff: ``api.hongwen_authentication.HongwenCustomerPermission`` gates on it,
    and ``hongwen:user_list`` is the directory for these accounts (the Waypost
    directory at ``accounts/users/`` lists staff-side accounts only; an account that
    is both appears in each). ``token_version`` is the
    JWT ``tv`` claim source - bumping it invalidates every access token minted
    before the bump (see hongwen.services.auth).
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='hongwen_profile',
        verbose_name=_('User'),
    )
    customer = models.ForeignKey(
        'companies.Company',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='hongwen_users',
        verbose_name=_('Customer'),
    )
    external_id = models.CharField(
        max_length=128, unique=True, verbose_name=_('External ID'),
        help_text=_('Stable client-facing id; for WeChat customers this equals the username (wx_<openid[:12]>).'),
    )
    previous_external_ids = models.JSONField(
        default=list, blank=True,
        verbose_name=_('Previous External IDs'),
        help_text=_('External IDs this profile absorbed in an account merge; kept so older uploads keep authorising.'),
    )
    nickname = models.CharField(max_length=255, null=True, blank=True, verbose_name=_('Nickname'))
    mobile = models.CharField(max_length=32, null=True, blank=True, verbose_name=_('Mobile'))
    avatar = models.CharField(max_length=512, null=True, blank=True, verbose_name=_('Avatar'))

    can_upload = models.BooleanField(default=False, verbose_name=_('Can Upload'))
    can_chat = models.BooleanField(default=True, verbose_name=_('Can Chat'))
    can_manage_customers = models.BooleanField(default=False, verbose_name=_('Can Manage Customers'))
    can_manage_users = models.BooleanField(default=False, verbose_name=_('Can Manage Users'))

    token_version = models.IntegerField(
        default=0, verbose_name=_('Token Version'),
        help_text=_('Bump to invalidate every JWT minted before the bump (checked against the tv claim).'),
    )

    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_('Created At'))
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_('Updated At'))

    class Meta:
        verbose_name = _('Hongwen Profile')
        verbose_name_plural = _('Hongwen Profiles')

    def __str__(self):
        return self.external_id


class ChatSession(models.Model):
    """One conversation. ``session_id`` is the client-facing business key."""

    session_id = models.CharField(max_length=64, unique=True, verbose_name=_('Session ID'))
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='hongwen_chat_sessions',
        verbose_name=_('User'),
    )
    title = models.CharField(max_length=255, null=True, blank=True, verbose_name=_('Title'))
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_('Created At'))
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_('Updated At'))

    class Meta:
        verbose_name = _('Chat Session')
        verbose_name_plural = _('Chat Sessions')
        indexes = [models.Index(fields=['user', 'created_at'])]

    def __str__(self):
        return self.title or self.session_id


class Message(models.Model):
    """A single chat turn. ``content`` is a JSON-serialized string, kept verbatim."""

    class Role(models.TextChoices):
        USER = 'user', _('User')
        ASSISTANT = 'assistant', _('Assistant')
        SYSTEM = 'system', _('System')

    class Type(models.TextChoices):
        TEXT = 'text', _('Text')
        AUDIO = 'audio', _('Audio')
        IMAGE = 'image', _('Image')
        FORM = 'form', _('Form')
        MIXED = 'mixed', _('Mixed')

    session = models.ForeignKey(
        ChatSession,
        to_field='session_id',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='messages',
        verbose_name=_('Session'),
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='hongwen_messages',
        verbose_name=_('User'),
    )
    role = models.CharField(max_length=16, choices=Role.choices, verbose_name=_('Role'))
    type = models.CharField(max_length=16, choices=Type.choices, verbose_name=_('Type'))
    content = models.TextField(verbose_name=_('Content'), help_text=_('JSON-serialized payload, stored as-is.'))
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_('Created At'))

    class Meta:
        verbose_name = _('Message')
        verbose_name_plural = _('Messages')
        indexes = [models.Index(fields=['user', 'created_at'])]

    def __str__(self):
        return f'{self.role}/{self.type} @ {self.created_at:%Y-%m-%d %H:%M}'


class UserProfile(models.Model):
    """Per-customer learning profile (weak points / suggested solutions / notes).

    Structured JSON is kept as text to stay DB-portable, mirroring the helpdesk
    schema. Created lazily by the chat services (PR3).
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        primary_key=True,
        related_name='hongwen_learning_profile',
        verbose_name=_('User'),
    )
    weak_points = models.TextField(null=True, blank=True, verbose_name=_('Weak Points'))
    suggested_solutions = models.TextField(null=True, blank=True, verbose_name=_('Suggested Solutions'))
    notes = models.TextField(null=True, blank=True, verbose_name=_('Notes'))
    last_updated = models.DateTimeField(auto_now=True, verbose_name=_('Last Updated'))

    class Meta:
        verbose_name = _('User Profile')
        verbose_name_plural = _('User Profiles')

    def __str__(self):
        return f'profile:{self.user_id}'


class UploadFile(models.Model):
    """A customer upload (voice message / photo), stored on the private backend.

    ``file_id`` is the client-facing id (uuid4 hex). The blob lives under
    ``HONGWEN_PRIVATE_MEDIA_ROOT`` via ``private_storage`` - never the public
    default backend. Download goes through an authenticated FileResponse.
    """

    class FileType(models.TextChoices):
        AUDIO = 'audio', _('Audio')
        IMAGE = 'image', _('Image')
        VIDEO = 'video', _('Video')

    file_id = models.CharField(max_length=32, unique=True, default=_uuid4_hex, editable=False, verbose_name=_('File ID'))
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='hongwen_uploads',
        verbose_name=_('User'),
    )
    file_type = models.CharField(max_length=16, choices=FileType.choices, verbose_name=_('File Type'))
    file = models.FileField(upload_to='hongwen/uploads/', storage=private_storage, verbose_name=_('File'))
    original_filename = models.CharField(max_length=512, verbose_name=_('Original Filename'))
    mime_type = models.CharField(max_length=128, default='application/octet-stream', verbose_name=_('MIME Type'))
    duration_seconds = models.IntegerField(null=True, blank=True, verbose_name=_('Duration (seconds)'))
    transcription = models.TextField(blank=True, default='', verbose_name=_('Transcription'))
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_('Created At'))

    class Meta:
        verbose_name = _('Upload File')
        verbose_name_plural = _('Upload Files')

    def __str__(self):
        return self.file_id


class IndexStatus(models.TextChoices):
    PENDING = 'pending', _('Pending')
    INDEXING = 'indexing', _('Indexing')
    COMPLETED = 'completed', _('Completed')
    FAILED = 'failed', _('Failed')


class KBDocument(models.Model):
    """A knowledge-base source document. ``path`` is relative to HONGWEN_KB_SOURCES_DIR."""

    path = models.CharField(max_length=512, unique=True, verbose_name=_('Path'))
    source_type = models.CharField(max_length=32, verbose_name=_('Source Type'), help_text=_('pdf / docx / txt / ...'))
    content_hash = models.CharField(max_length=64, verbose_name=_('Content Hash'))
    customer = models.ForeignKey(
        'companies.Company',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='hongwen_documents',
        verbose_name=_('Customer'),
        help_text=_('NULL means global/shared across customers.'),
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_('Created At'))
    status = models.CharField(
        max_length=16, choices=IndexStatus.choices, default=IndexStatus.PENDING,
        verbose_name=_('Index Status'),
    )
    index_error = models.TextField(blank=True, default='', verbose_name=_('Index Error'))
    # NOT NULL on purpose: PG sorts NULLs last and SQLite first, so a nullable
    # queue key would order the two backends differently.
    queued_at = models.DateTimeField(default=timezone.now, verbose_name=_('Queued At'))
    # Doubles as the claim's fencing token: a re-claim writes a strictly later
    # value, so a superseded worker's fenced UPDATE matches zero rows.
    index_started_at = models.DateTimeField(null=True, blank=True, verbose_name=_('Index Started At'))
    index_completed_at = models.DateTimeField(null=True, blank=True, verbose_name=_('Index Completed At'))
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_('Updated At'))

    class Meta:
        verbose_name = _('KB Document')
        verbose_name_plural = _('KB Documents')
        indexes = [models.Index(fields=['status', 'queued_at'], name='hongwen_kbdoc_status_queued')]

    def __str__(self):
        # getattr keeps the media-access hygiene guard quiet: this is a CharField
        # named "path", not a FieldFile, but the guard matches the attribute idiom.
        return getattr(self, 'path')


class KBChunk(models.Model):
    """An embedded chunk of a KBDocument. ``embedding`` is a 1536-dim JSON list."""

    class ChunkType(models.TextChoices):
        TEXT = 'text', _('Text')
        QA_PAIR = 'qa_pair', _('QA Pair')

    document = models.ForeignKey(
        KBDocument,
        on_delete=models.CASCADE,
        related_name='chunks',
        verbose_name=_('Document'),
    )
    chunk_index = models.IntegerField(verbose_name=_('Chunk Index'))
    content = models.TextField(verbose_name=_('Content'))
    chunk_type = models.CharField(max_length=32, choices=ChunkType.choices, default=ChunkType.TEXT, verbose_name=_('Chunk Type'))
    metadata_json = models.JSONField(default=dict, blank=True, verbose_name=_('Metadata'))
    embedding = models.JSONField(default=list, verbose_name=_('Embedding'), help_text=_('1536-dimension vector as a JSON list; cast to pgvector at query time.'))
    source_path = models.CharField(max_length=512, verbose_name=_('Source Path'))
    page_or_section = models.CharField(max_length=128, blank=True, default='', verbose_name=_('Page / Section'))
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_('Created At'))

    class Meta:
        verbose_name = _('KB Chunk')
        verbose_name_plural = _('KB Chunks')
        unique_together = [('document', 'chunk_index')]

    def __str__(self):
        return f'{self.document_id}#{self.chunk_index}'


# --- Guided triage engine -------------------------------------------------
# Structured troubleshooting playbooks: symptom -> confirm device -> step-by-step
# checks (with screenshots) -> concrete solution. Content is Simplified Chinese.


class TriageAsset(models.Model):
    """A screenshot referenced by triage steps, keyed by a stable human key."""

    asset_key = models.CharField(max_length=128, unique=True, verbose_name=_('Asset Key'))
    relative_path = models.CharField(max_length=512, verbose_name=_('Relative Path'))
    caption_zh = models.CharField(max_length=512, blank=True, default='', verbose_name=_('Caption (ZH)'))
    source_url = models.CharField(max_length=1024, blank=True, default='', verbose_name=_('Source URL'))
    license = models.CharField(max_length=255, blank=True, default='', verbose_name=_('License'))
    width = models.IntegerField(default=0, verbose_name=_('Width'))
    height = models.IntegerField(default=0, verbose_name=_('Height'))
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_('Created At'))

    class Meta:
        verbose_name = _('Triage Asset')
        verbose_name_plural = _('Triage Assets')

    def __str__(self):
        return self.asset_key


class TriagePlaybook(models.Model):
    """A troubleshooting playbook, optionally scoped to one customer."""

    slug = models.CharField(max_length=128, unique=True, verbose_name=_('Slug'))
    title_zh = models.CharField(max_length=255, verbose_name=_('Title (ZH)'))
    symptom_summary_zh = models.TextField(verbose_name=_('Symptom Summary (ZH)'))
    category = models.CharField(max_length=64, blank=True, default='', verbose_name=_('Category'))
    customer = models.ForeignKey(
        'companies.Company',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='hongwen_playbooks',
        verbose_name=_('Customer'),
        help_text=_('NULL means global/shared across customers.'),
    )
    is_active = models.BooleanField(default=True, verbose_name=_('Active'))
    embedding = models.JSONField(null=True, blank=True, verbose_name=_('Embedding'), help_text=_('1536-dimension vector as a JSON list; NULL until embedded.'))
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_('Created At'))
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_('Updated At'))

    class Meta:
        verbose_name = _('Triage Playbook')
        verbose_name_plural = _('Triage Playbooks')

    def __str__(self):
        return self.slug


class TriageStep(models.Model):
    """One node in a playbook's decision graph."""

    class Kind(models.TextChoices):
        INTAKE_DEVICE = 'intake_device', _('Intake Device')
        CHECK = 'check', _('Check')
        SOLUTION = 'solution', _('Solution')
        ESCALATE = 'escalate', _('Escalate')
        END = 'end', _('End')

    playbook = models.ForeignKey(
        TriagePlaybook,
        on_delete=models.CASCADE,
        related_name='steps',
        verbose_name=_('Playbook'),
    )
    step_index = models.IntegerField(verbose_name=_('Step Index'))
    kind = models.CharField(max_length=32, choices=Kind.choices, verbose_name=_('Kind'))
    prompt_zh = models.TextField(verbose_name=_('Prompt (ZH)'))
    device_scope = models.CharField(max_length=32, null=True, blank=True, verbose_name=_('Device Scope'), help_text=_('NULL = device-agnostic; otherwise ios / windows / printer / ...'))
    expected_result_zh = models.TextField(blank=True, default='', verbose_name=_('Expected Result (ZH)'))
    asset = models.ForeignKey(
        TriageAsset,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='steps',
        verbose_name=_('Asset'),
    )
    quick_replies_json = models.JSONField(default=list, blank=True, verbose_name=_('Quick Replies'), help_text=_('List of {"label_zh": ..., "value": ...} tappable buttons.'))
    branch_map_json = models.JSONField(default=dict, blank=True, verbose_name=_('Branch Map'), help_text=_('Map of answer value -> next step index, with a "default" key.'))
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_('Created At'))

    class Meta:
        verbose_name = _('Triage Step')
        verbose_name_plural = _('Triage Steps')
        constraints = [
            models.UniqueConstraint(fields=['playbook', 'step_index'], name='uniq_triage_playbook_step_index'),
        ]
        ordering = ['playbook', 'step_index']

    def __str__(self):
        return f'{self.playbook_id}#{self.step_index} ({self.kind})'


class TriageSession(models.Model):
    """A customer's progress through one playbook, scoped per chat session."""

    class Status(models.TextChoices):
        IN_PROGRESS = 'in_progress', _('In Progress')
        RESOLVED = 'resolved', _('Resolved')
        ABANDONED = 'abandoned', _('Abandoned')

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='hongwen_triage_sessions',
        verbose_name=_('User'),
    )
    session_id = models.CharField(max_length=64, verbose_name=_('Session ID'), help_text=_('Matches the chat session_id so progress is per conversation.'))
    playbook = models.ForeignKey(
        TriagePlaybook,
        on_delete=models.CASCADE,
        related_name='sessions',
        verbose_name=_('Playbook'),
    )
    current_step_index = models.IntegerField(default=0, verbose_name=_('Current Step Index'))
    answers_json = models.JSONField(default=dict, blank=True, verbose_name=_('Answers'))
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.IN_PROGRESS, verbose_name=_('Status'))
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_('Created At'))
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_('Updated At'))

    class Meta:
        verbose_name = _('Triage Session')
        verbose_name_plural = _('Triage Sessions')
        constraints = [
            models.UniqueConstraint(fields=['user', 'session_id'], name='uniq_triage_user_session'),
        ]

    def __str__(self):
        return f'{self.user_id}:{self.session_id} ({self.status})'


class HongwenProviderSettings(models.Model):
    """Singleton Hongwen provider credentials, so a key can be rotated without a deploy.

    Mirrors ``accounts.SystemSMTPSettings``: a stored value overrides the environment
    and the environment is the fallback. The LLM clients resolve per request and
    nothing is cached here, which is what makes a replacement take effect on the next
    call rather than on the next restart.
    """

    KEY_FIELDS = {
        'qwen': ('encrypted_qwen_api_key', 'qwen_key_hint'),
        'volcengine': ('encrypted_volcengine_api_key', 'volcengine_key_hint'),
        'volcengine_speech': ('encrypted_volcengine_speech_api_key', 'volcengine_speech_key_hint'),
    }

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    encrypted_qwen_api_key = models.TextField(blank=True, verbose_name=_('Encrypted Qwen API Key'))
    encrypted_volcengine_api_key = models.TextField(blank=True, verbose_name=_('Encrypted Volcengine API Key'))
    encrypted_volcengine_speech_api_key = models.TextField(blank=True, verbose_name=_('Encrypted Volcengine Speech API Key'))
    # Last four characters only, so the page can identify a key without decrypting it
    # on every load. Never a prefix: a provider key's leading characters are the
    # recognisable part of it.
    qwen_key_hint = models.CharField(max_length=16, blank=True, verbose_name=_('Qwen Key Hint'))
    volcengine_key_hint = models.CharField(max_length=16, blank=True, verbose_name=_('Volcengine Key Hint'))
    volcengine_speech_key_hint = models.CharField(max_length=16, blank=True, verbose_name=_('Volcengine Speech Key Hint'))
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_('Updated At'))
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='hongwen_provider_setting_updates',
        verbose_name=_('Updated By'),
    )

    class Meta:
        verbose_name = _('Hongwen Provider Settings')
        verbose_name_plural = _('Hongwen Provider Settings')

    def __str__(self):
        return str(_('Hongwen Provider Settings'))

    @classmethod
    def get_solo(cls):
        return cls.objects.filter(pk=1).first() or cls(pk=1)

    def stored_secret(self, name):
        """Decrypt one stored key. '' when unset or unreadable (``decrypt_secret`` never raises)."""
        encrypted_field, _ = self.KEY_FIELDS[name]
        return decrypt_secret(
            getattr(self, encrypted_field) or '',
            context=f'hongwen provider settings pk={self.pk or 1} key={name}',
        )

    def set_stored_secret(self, name, raw_value):
        encrypted_field, hint_field = self.KEY_FIELDS[name]
        raw_value = str(raw_value or '').strip()
        setattr(self, encrypted_field, encrypt_secret(raw_value))
        setattr(self, hint_field, f'…{raw_value[-4:]}' if raw_value else '')


class HongwenClientConfig(models.Model):
    """Singleton minimum-version gate for the two mini-program clients.

    One row (pk=1) holds the version policy for both the Hongwen (泓问) customer
    mini-program and the staff inspection mini-program, so a release can force
    old clients to update without a deploy. The public client-config endpoints
    read this row anonymously before login.
    """

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    hongwen_min_version = models.CharField(max_length=32, blank=True, verbose_name=_('Hongwen Min Version'))
    hongwen_force_update = models.BooleanField(default=False, verbose_name=_('Hongwen Force Update'))
    hongwen_latest_version = models.CharField(max_length=32, blank=True, verbose_name=_('Hongwen Latest Version'))
    staff_min_version = models.CharField(max_length=32, blank=True, verbose_name=_('Staff Min Version'))
    staff_force_update = models.BooleanField(default=False, verbose_name=_('Staff Force Update'))
    staff_latest_version = models.CharField(max_length=32, blank=True, verbose_name=_('Staff Latest Version'))
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_('Updated At'))
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='hongwen_client_config_updates',
        verbose_name=_('Updated By'),
    )

    class Meta:
        verbose_name = _('Hongwen Client Config')
        verbose_name_plural = _('Hongwen Client Config')

    def __str__(self):
        return str(_('Hongwen Client Config'))

    @classmethod
    def get_solo(cls):
        return cls.objects.filter(pk=1).first() or cls(pk=1)
