"""Landnest Firebase Cloud Messaging helper."""
import logging
import firebase_admin
from firebase_admin import credentials, messaging
from django.conf import settings
from users.models import User

logger = logging.getLogger(__name__)


def get_firebase_app():
    try:
        return firebase_admin.get_app()
    except ValueError:
        return firebase_admin.initialize_app(credentials.Certificate(str(settings.FIREBASE_CRED_PATH)))


def send_fcm_notification(fcm_token, title, body, target="Dashboard", data=None):
    """Send to a Landnest User device; return Firebase message ID or None."""
    if not fcm_token:
        logger.info('Skipping push: no FCM token')
        return None
    try:
        payload = {'url': str(target)}
        if data:
            payload.update({str(k): str(v) for k, v in data.items() if v is not None})
        message = messaging.Message(
            token=fcm_token,
            notification=messaging.Notification(title=str(title), body=str(body)),
            data=payload,
            android=messaging.AndroidConfig(
                priority="high",
                notification=messaging.AndroidNotification(
                    channel_id="landnest_property_v1",
                    sound="landnest_update",
                ),
            ),
            apns=messaging.APNSConfig(
                payload=messaging.APNSPayload(
                    aps=messaging.Aps(sound="landnest_update.wav")
                )
            ),
        )
        result = messaging.send(message, app=get_firebase_app())
        logger.info('FCM sent: %s', result)
        return result
    except messaging.UnregisteredError:
        User.objects.filter(fcm_token=fcm_token).update(fcm_token=None)
        logger.warning('Cleared unregistered FCM token from Landnest users')
        return None
    except Exception:
        logger.exception('Failed to send FCM notification')
        return None

