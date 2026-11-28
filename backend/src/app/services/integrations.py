"""Stored non-broker integrations."""

from app.api.deps import AppState
from app.db.models import IntegrationCredential
from app.security.secrets import decrypt
from app.services.gmail_otp import GmailOtpReader

GMAIL = "gmail"
# IMAP FROM search is a substring match on the sender address.
ANGEL_OTP_SENDER_HINT = "donotreply@angelone.in"


async def gmail_address(state: AppState) -> str | None:
    async with state.session_factory() as db:
        row = await db.get(IntegrationCredential, GMAIL)
    return decrypt(row.username_encrypted) if row else None


async def gmail_reader(state: AppState) -> GmailOtpReader | None:
    async with state.session_factory() as db:
        row = await db.get(IntegrationCredential, GMAIL)
    if row is None:
        return None
    return GmailOtpReader(decrypt(row.username_encrypted), decrypt(row.secret_encrypted))
