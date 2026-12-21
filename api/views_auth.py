"""
WeChat mini-program authentication endpoints.

Flow (see docs/ARCHITECTURAL_DECISION_RECORDS.md):
- Login: later launches exchange a wx.login code for JWTs via the stored openid.
  An unbound openid returns {'bound': False} so the client shows the login screen.
- Email: email + password (+ TOTP when enabled) authenticates a staff User, links
  the openid, and issues JWTs.
- Phone: a WeChat getPhoneNumber code yields an attested phone number, which must
  match exactly one active staff User; that user is logged in passwordless.
- Bind: first launch identifies a field engineer by Chinese name / phone / WeChat
  id / invite code, then username/password binds the openid.
- Two-factor: any path that minted a challenge ({'two_factor_required': True})
  completes via /auth/wechat/2fa/ with a fresh wx.login code and a TOTP or backup
  token.

Every endpoint here is unauthenticated (AllowAny) except profile completion;
every other API requires JWT.
"""
import requests
from django.conf import settings
from django.contrib.auth import authenticate
from django.db.models import Q
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.models import User, WeChatIdentity
from accounts.services.two_factor import verify_totp
from accounts.wechat import WeChatAuthError, code2session
from utils import wechat_token
from utils.phone import normalise_phone

from .serializers import UserSerializer

GET_PHONE_URL = 'https://api.weixin.qq.com/wxa/business/getuserphonenumber'


class WeChatPhoneError(Exception):
    """WeChat refused the getPhoneNumber code or the token endpoint was unavailable."""


def _tokens_for(user):
    """Mint a SimpleJWT access/refresh pair for a user."""
    refresh = RefreshToken.for_user(user)
    return {'access': str(refresh.access_token), 'refresh': str(refresh)}


def _two_factor_payload(user):
    return {
        'two_factor_required': True,
        'username': user.username,
        'english_name': user.get_full_name() or user.username,
    }


def _complete_login(openid, unionid, user, token=''):
    """Bind the openid, gate on 2FA, and issue tokens.

    Returns ``(payload, status)``. The openid is linked before the 2FA gate so
    that a successful challenge can be submitted with a fresh wx.login code;
    every later silent login still sees ``two_factor_required`` until a token
    is verified.
    """
    if not user.is_active:
        return {'error': 'Account is disabled.'}, 403

    appid = settings.WECHAT_MINI_APPID
    existing = WeChatIdentity.objects.filter(appid=appid, openid=openid).first()
    if existing is not None and existing.user_id != user.id:
        return {'error': 'This WeChat account is already bound to another user.'}, 409

    WeChatIdentity.objects.update_or_create(
        appid=appid,
        openid=openid,
        defaults={'user': user, 'unionid': unionid},
    )

    if user.two_factor_enabled:
        if not token:
            return {**_two_factor_payload(user), 'bound': True}, 200
        if not verify_totp(user, token):
            return {
                'error': 'Invalid two-factor authentication code.',
                **_two_factor_payload(user),
            }, 401

    return {
        'bound': True,
        'user': UserSerializer(user).data,
        **_tokens_for(user),
    }, 200


def resolve_field_engineers(*, chinese_name='', phone='', wechat_id='', invite_code='',
                            email='', query=''):
    """Return active Users matching any provided field-engineer identifier.

    Supports lookup by Chinese name, phone number, WeChat id, invite code or
    email. ``query`` is a convenience that tries the same fields at once.
    """
    filters = Q()
    if chinese_name:
        filters |= Q(chinese_name__iexact=chinese_name)
    if phone:
        filters |= Q(phone_number=phone)
    if wechat_id:
        filters |= Q(wechat_id__iexact=wechat_id)
    if invite_code:
        filters |= Q(invite_code__iexact=invite_code)
    if email:
        filters |= Q(email__iexact=email)
    if query:
        filters |= (
            Q(chinese_name__iexact=query)
            | Q(phone_number=query)
            | Q(wechat_id__iexact=query)
            | Q(invite_code__iexact=query)
            | Q(email__iexact=query)
        )
    if not filters:
        return User.objects.none()
    return User.objects.filter(is_active=True).filter(filters)


class WeChatLookupView(APIView):
    """Resolve a field engineer to matching account(s) for login confirmation.

    Unauthenticated. The mini program bind screen calls this after the engineer
    supplies a Chinese name, phone number, WeChat id, invite code or email,
    then shows the English name to confirm before the password step. Returns
    all active matches so the client can disambiguate.
    """

    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        chinese_name = (request.data.get('chinese_name') or '').strip()
        phone = (request.data.get('phone') or request.data.get('phone_number') or '').strip()
        wechat_id = (request.data.get('wechat_id') or '').strip()
        invite_code = (request.data.get('invite_code') or '').strip()
        email = (request.data.get('email') or '').strip()
        query = (request.data.get('query') or '').strip()
        if not (chinese_name or phone or wechat_id or invite_code or email or query):
            return Response({'error': 'A lookup identifier is required.'}, status=400)

        users = resolve_field_engineers(
            chinese_name=chinese_name, phone=phone, wechat_id=wechat_id,
            invite_code=invite_code, email=email, query=query,
        )
        matches = [
            {
                'username': u.username,
                'english_name': u.get_full_name() or u.username,
                'chinese_name': u.chinese_name,
                'phone_number': u.phone_number,
                'email': u.email,
                'has_invite_code': bool(u.invite_code),
            }
            for u in users
        ]
        return Response({'found': bool(matches), 'matches': matches}, status=200)


class WeChatProfileCompleteView(APIView):
    """One-time self-service profile completion for a freshly bound engineer.

    A field engineer created from an invite code has no contact details yet, so
    the mini program collects Chinese name / phone / WeChat id on first login.
    Only blank fields are written: admin-maintained values are never overwritten
    by the client, which makes the call safely repeatable.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        user = request.user
        chinese_name = (request.data.get('chinese_name') or '').strip()
        phone_code = (request.data.get('phone_code') or '').strip()
        wechat_id = (request.data.get('wechat_id') or '').strip()
        if not (chinese_name or phone_code or wechat_id):
            return Response({'error': 'Nothing to update.'}, status=400)

        attested_phone = ''
        if phone_code:
            try:
                attested_phone = _fetch_phone_number(phone_code)
            except WeChatPhoneError as exc:
                return Response({'error': str(exc)}, status=400)

        updated = []
        if chinese_name and not user.chinese_name:
            user.chinese_name = chinese_name
            updated.append('chinese_name')
        if attested_phone and user.phone_number != attested_phone:
            # Attested by WeChat, so it wins over any value already on file.
            user.phone_number = attested_phone
            updated.append('phone_number')
        if wechat_id and not user.wechat_id:
            user.wechat_id = wechat_id
            updated.append('wechat_id')
        if updated:
            user.save(update_fields=updated + ['updated_at'])
        return Response(
            {'updated': updated, 'user': UserSerializer(user).data},
            status=200,
        )


class WeChatBindView(APIView):
    """Bind a WeChat openid to an existing staff account, then issue tokens."""

    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        code = request.data.get('code')
        username = request.data.get('username')
        password = request.data.get('password')
        token = request.data.get('token') or ''
        if not (code and username and password):
            return Response(
                {'error': 'code, username and password are required.'}, status=400
            )

        user = authenticate(request, username=username, password=password)
        if user is None:
            return Response({'error': 'Invalid credentials.'}, status=401)

        try:
            session = code2session(code)
        except WeChatAuthError as exc:
            return Response({'error': str(exc)}, status=400)

        payload, status_code = _complete_login(
            session['openid'], session.get('unionid', ''), user, token=token,
        )
        return Response(payload, status=status_code)


class WeChatInviteBindView(APIView):
    """Passwordless first-login binding via a single-use invite code."""

    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        code = request.data.get('code')
        invite_code = (request.data.get('invite_code') or '').strip()
        if not (code and invite_code):
            return Response({'error': 'code and invite_code are required.'}, status=400)

        matches = list(User.objects.filter(invite_code__iexact=invite_code, is_active=True))
        if not matches:
            return Response({'error': 'This invite code is no longer valid.'}, status=404)
        if len(matches) > 1:
            return Response({'error': 'This invite code matches several accounts.'}, status=409)
        user = matches[0]

        try:
            session = code2session(code)
        except WeChatAuthError as exc:
            return Response({'error': str(exc)}, status=400)

        payload, status_code = _complete_login(
            session['openid'], session.get('unionid', ''), user,
        )
        if status_code == 200 and payload.get('access'):
            # Single-use: consume only once tokens were actually issued.
            user.invite_code = None
            user.save(update_fields=['invite_code', 'updated_at'])
        return Response(payload, status=status_code)


class WeChatEmailLoginView(APIView):
    """Email + password (+ TOTP when enabled) login for the staff mini program."""

    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        code = request.data.get('code')
        email = (request.data.get('email') or '').strip()
        password = request.data.get('password') or ''
        token = request.data.get('token') or ''
        if not (code and email and password):
            return Response(
                {'error': 'code, email and password are required.'}, status=400
            )

        candidates = list(User.objects.filter(email__iexact=email, is_active=True))
        if not candidates:
            return Response({'error': 'Invalid credentials.'}, status=401)
        if len(candidates) > 1:
            return Response(
                {'error': 'This email is shared by several accounts; use the invite code.'},
                status=409,
            )
        user = candidates[0]
        if authenticate(request, username=user.username, password=password) is None:
            return Response({'error': 'Invalid credentials.'}, status=401)

        try:
            session = code2session(code)
        except WeChatAuthError as exc:
            return Response({'error': str(exc)}, status=400)

        payload, status_code = _complete_login(
            session['openid'], session.get('unionid', ''), user, token=token,
        )
        return Response(payload, status=status_code)


def _staff_access_token():
    try:
        token = wechat_token.get_access_token(
            appid=settings.WECHAT_MINI_APPID,
            secret=settings.WECHAT_MINI_APPSECRET,
        )
    except wechat_token.WeChatTokenUnavailable as exc:
        raise WeChatPhoneError(str(exc)) from exc
    if not token:
        raise WeChatPhoneError('WeChat credentials are not configured.')
    return token


def _fetch_phone_number(phone_code):
    """Exchange a getPhoneNumber code for the attested phone number."""
    try:
        response = requests.post(
            GET_PHONE_URL,
            params={'access_token': _staff_access_token()},
            json={'code': phone_code},
            timeout=10,
        )
        payload = response.json()
    except requests.RequestException as exc:
        raise WeChatPhoneError('Unable to reach the WeChat phone service.') from exc
    except ValueError as exc:
        raise WeChatPhoneError('WeChat phone service returned an invalid reply.') from exc

    phone = (payload.get('phone_info') or {}).get('phoneNumber')
    if not phone:
        raise WeChatPhoneError(
            f"WeChat phone lookup failed ({payload.get('errcode')}): {payload.get('errmsg', '')}"
        )
    return phone


class WeChatPhoneLoginView(APIView):
    """Passwordless login by WeChat-attested phone number (getPhoneNumber)."""

    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        code = request.data.get('code')
        phone_code = request.data.get('phone_code')
        if not (code and phone_code):
            return Response(
                {'error': 'code and phone_code are required.'}, status=400
            )

        try:
            session = code2session(code)
        except WeChatAuthError as exc:
            return Response({'error': str(exc)}, status=400)

        try:
            phone = _fetch_phone_number(phone_code)
        except WeChatPhoneError as exc:
            return Response({'error': str(exc)}, status=400)

        digits = normalise_phone(phone)
        if not digits:
            return Response({'error': 'Unable to read the WeChat phone number.'}, status=400)

        matches = [
            user for user in User.objects.filter(is_active=True).exclude(phone_number='')
            if normalise_phone(user.phone_number) == digits
        ]
        if not matches:
            return Response(
                {'error': 'No account is registered with this phone number.'}, status=404,
            )
        if len(matches) > 1:
            return Response(
                {'error': 'Several accounts share this phone number; please use email login.'},
                status=409,
            )

        payload, status_code = _complete_login(
            session['openid'], session.get('unionid', ''), matches[0],
        )
        return Response(payload, status=status_code)


class WeChatTwoFactorView(APIView):
    """Complete a 2FA challenge: fresh wx.login code + TOTP/backup token."""

    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        code = request.data.get('code')
        token = (request.data.get('token') or '').strip()
        if not (code and token):
            return Response({'error': 'code and token are required.'}, status=400)

        try:
            session = code2session(code)
        except WeChatAuthError as exc:
            return Response({'error': str(exc)}, status=400)

        identity = (
            WeChatIdentity.objects.filter(
                appid=settings.WECHAT_MINI_APPID, openid=session['openid'],
            )
            .select_related('user')
            .first()
        )
        if identity is None or identity.user is None or not identity.user.is_active:
            return Response({'bound': False}, status=200)

        user = identity.user
        if not verify_totp(user, token):
            return Response(
                {'error': 'Invalid two-factor authentication code.'}, status=401,
            )
        return Response(
            {
                'bound': True,
                'user': UserSerializer(user).data,
                **_tokens_for(user),
            },
            status=200,
        )


class WeChatLoginView(APIView):
    """Seamless login: exchange a wx.login code for tokens via the stored openid."""

    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        code = request.data.get('code')
        if not code:
            return Response({'error': 'code is required.'}, status=400)

        try:
            session = code2session(code)
        except WeChatAuthError as exc:
            return Response({'error': str(exc)}, status=400)

        appid = settings.WECHAT_MINI_APPID
        identity = (
            WeChatIdentity.objects.filter(appid=appid, openid=session['openid'])
            .select_related('user')
            .first()
        )
        if identity is None or identity.user is None or not identity.user.is_active:
            return Response({'bound': False}, status=200)

        unionid = session.get('unionid', '')
        if unionid and identity.unionid != unionid:
            identity.unionid = unionid
            identity.save(update_fields=['unionid', 'updated_at'])

        user = identity.user
        if user.two_factor_enabled:
            return Response({**_two_factor_payload(user), 'bound': True}, status=200)

        return Response(
            {
                'bound': True,
                'user': UserSerializer(user).data,
                **_tokens_for(user),
            },
            status=200,
        )
