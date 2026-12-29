from email.utils import parseaddr
from email import policy
from email.parser import Parser
import re

from app.config import settings


class UnsafeAddress(ValueError):
    """A message is outside the configured demo boundary."""


def mailbox(value: str) -> str:
    if not value or '\r' in value or '\n' in value:
        raise UnsafeAddress('Missing or invalid address')
    header = Parser(policy=policy.default).parsestr('To: ' + value + '\n\n')['To']
    if header.defects or len(header.addresses) != 1:
        raise UnsafeAddress('Expected one valid mailbox')
    address = header.addresses[0].addr_spec.lower()
    if not re.fullmatch(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\.[a-z]{2,}", address):
        raise UnsafeAddress('Invalid mailbox')
    return address


def allowed_address(value: str) -> str:
    address = mailbox(value)
    if settings.demo_allowlist_enabled:
        allowed = {mailbox(item.strip()) for item in settings.demo_allowed_senders.split(',') if item.strip()}
        if address not in allowed:
            raise UnsafeAddress('Address is not demo-allowlisted')
    return address


def reply_recipient(headers: dict[str, str]) -> str:
    allowed_address(headers.get('from', ''))
    return allowed_address(headers.get('reply-to', headers.get('from', '')))


def skip_reason(message: dict, headers: dict[str, str], own_address: str) -> str | None:
    """Return why the bot must not answer this message, or None when it may."""
    if "SENT" in message.get("labelIds", []):
        return "sent by us"
    if parseaddr(headers.get("from", ""))[1].lower() == own_address.lower():
        return "from our own address"
    auto_submitted = headers.get("auto-submitted", "no").strip().lower()
    if auto_submitted != "no":
        return "auto-submitted mail"
    if headers.get("precedence", "").strip().lower() in {"bulk", "list", "junk"}:
        return "bulk or list mail"
    return None
