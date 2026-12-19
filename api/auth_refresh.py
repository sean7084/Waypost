"""Token refresh that answers 401 (not 500) when the token subject was deleted."""

from django.contrib.auth import get_user_model
from rest_framework_simplejwt.exceptions import InvalidToken
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.views import TokenRefreshView


class WaypostTokenRefreshSerializer(TokenRefreshSerializer):
    """Stock refresh, but a missing user is 401 rather than an unhandled DoesNotExist -> 500.

    The stock validate() does User.objects.get(pk=claim) which raises DoesNotExist when a
    merged-away account still holds a refresh token; the mini program needs a 401 to clear
    the session and bounce to the login page.
    """

    def validate(self, attrs):
        refresh = self.token_class(attrs["refresh"])
        user_id = refresh.payload.get(api_settings.USER_ID_CLAIM)
        if user_id is not None and not get_user_model().objects.filter(
                **{api_settings.USER_ID_FIELD: user_id}).exists():
            raise InvalidToken(self.error_messages["no_active_account"])
        return super().validate(attrs)


class WaypostTokenRefreshView(TokenRefreshView):
    serializer_class = WaypostTokenRefreshSerializer
