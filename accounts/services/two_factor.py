"""TOTP / backup-token verification shared by the web and API login flows."""
from django_otp.plugins.otp_static.models import StaticDevice
from django_otp.plugins.otp_totp.models import TOTPDevice


def verify_totp(user, token):
    """Return 'totp', 'backup' or None for a submitted 2FA token."""
    token = (token or '').strip()
    if not token:
        return None
    for device in TOTPDevice.objects.filter(user=user, confirmed=True):
        if device.verify_token(token):
            return 'totp'
    for device in StaticDevice.objects.filter(user=user):
        if device.verify_token(token):
            return 'backup'
    return None
