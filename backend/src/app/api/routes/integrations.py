"""Gmail (IMAP + App Password) used to read broker OTP emails."""

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import delete

from app.api.deps import get_state
from app.db.models import IntegrationCredential
from app.security.secrets import encrypt
from app.services.gmail_otp import GmailOtpReader
from app.services.integrations import ANGEL_OTP_SENDER_HINT, GMAIL, gmail_address, gmail_reader

router = APIRouter(prefix="/api/integrations", tags=["integrations"])


class GmailSaveRequest(BaseModel):
    address: str = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+$")
    app_password: str = Field(min_length=16, max_length=32)


class MailOut(BaseModel):
    sender: str
    subject: str
    received_at: str


class GmailStatusOut(BaseModel):
    configured: bool
    address: str | None = None
    ok: bool | None = None
    angel_emails: list[MailOut] = Field(default_factory=list)


async def _test(reader: GmailOtpReader, address: str) -> GmailStatusOut:
    mails = await reader.recent_from(ANGEL_OTP_SENDER_HINT)
    return GmailStatusOut(
        configured=True,
        address=address,
        ok=True,
        angel_emails=[
            MailOut(sender=m.sender, subject=m.subject, received_at=m.received_at.isoformat())
            for m in mails
        ],
    )


@router.get("/gmail")
async def gmail_status() -> GmailStatusOut:
    address = await gmail_address(get_state())
    return GmailStatusOut(configured=address is not None, address=address)


@router.put("/gmail")
async def save_gmail(req: GmailSaveRequest) -> GmailStatusOut:
    """Verify the App Password works, then store it encrypted."""
    reader = GmailOtpReader(req.address, req.app_password)
    result = await _test(reader, req.address)
    state = get_state()
    async with state.session_factory() as db:
        await db.merge(
            IntegrationCredential(
                name=GMAIL,
                username_encrypted=encrypt(req.address.strip()),
                secret_encrypted=encrypt(req.app_password.replace(" ", "")),
            )
        )
        await db.commit()
    return result


@router.post("/gmail/test")
async def test_gmail() -> GmailStatusOut:
    state = get_state()
    reader = await gmail_reader(state)
    address = await gmail_address(state)
    if reader is None or address is None:
        return GmailStatusOut(configured=False)
    return await _test(reader, address)


@router.delete("/gmail", status_code=204)
async def delete_gmail() -> None:
    state = get_state()
    async with state.session_factory() as db:
        await db.execute(delete(IntegrationCredential).where(IntegrationCredential.name == GMAIL))
        await db.commit()
