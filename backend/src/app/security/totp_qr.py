"""Extract a TOTP setup key from a 2FA QR code image."""

import base64
import binascii

import pyotp

from app.brokers.errors import BrokerConfigurationError


def totp_secret_from_qr(image: bytes | str, *, broker: str = "") -> str:
    """Decode an otpauth:// QR image (raw bytes or base64/data-URL) to its secret."""
    if isinstance(image, str):
        payload = image.split(",", 1)[1] if image.startswith("data:") else image
        try:
            image = base64.b64decode(payload, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise BrokerConfigurationError("QR image is not valid base64.", broker=broker) from exc
    try:
        import cv2
        import numpy as np
    except ImportError as exc:  # pragma: no cover - depends on optional extra
        raise BrokerConfigurationError(
            "QR decoding needs OpenCV. Run: pip install -e '.[autologin]'", broker=broker
        ) from exc

    pixels = cv2.imdecode(np.frombuffer(image, dtype=np.uint8), cv2.IMREAD_COLOR)
    if pixels is None:
        raise BrokerConfigurationError("Could not read the QR image.", broker=broker)
    text, _, _ = cv2.QRCodeDetector().detectAndDecode(pixels)
    if not text.lower().startswith("otpauth://"):
        raise BrokerConfigurationError("No 2FA (otpauth) QR code found in image.", broker=broker)
    otp = pyotp.parse_uri(text)
    if not isinstance(otp, pyotp.TOTP):
        raise BrokerConfigurationError("QR code is not a TOTP code.", broker=broker)
    return str(otp.secret)
