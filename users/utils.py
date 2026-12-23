
import requests
import logging

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

logger = logging.getLogger(__name__)


def send_sms_otp(mobile_no, otp):

    required_settings = [
        "SMSJUST_USERNAME",
        "SMSJUST_PASSWORD",
        "SMSJUST_SENDER_ID",
        "SMSJUST_DLT_ENTITY_ID",
        "SMSJUST_DLT_TEMPLATE_ID",
        "SMSJUST_API_URL",
    ]

    for setting_name in required_settings:
        if not getattr(settings, setting_name, None):
            raise ImproperlyConfigured(
                f"{setting_name} is missing in settings."
            )

    message = (
        f"Dear Customer, Your OTP is {otp}. "
        "Do not share it with anyone - Property Pincoder LLP"
    )

    params = {
        "username": settings.SMSJUST_USERNAME,
        "pass": settings.SMSJUST_PASSWORD,
        "senderid": settings.SMSJUST_SENDER_ID,
        "dest_mobileno": mobile_no,
        "message": message,
        "dltentityid": settings.SMSJUST_DLT_ENTITY_ID,
        "dlttempid": settings.SMSJUST_DLT_TEMPLATE_ID,
        "response": "Y",
    }

    response = requests.get(
        settings.SMSJUST_API_URL,
        params=params,
        timeout=(5, 15)
    )

    response.raise_for_status()

    return response.text
