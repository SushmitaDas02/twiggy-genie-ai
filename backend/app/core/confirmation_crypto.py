from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings


class ConfirmationEncryptionError(RuntimeError):
    pass


def encrypt_confirmation_id(confirmation_id: str) -> str:
    key = get_settings().checkout_confirmation_encryption_key.strip()
    if not key:
        raise ConfirmationEncryptionError(
            "CHECKOUT_CONFIRMATION_ENCRYPTION_KEY is not configured"
        )
    try:
        fernet = Fernet(key.encode("utf-8"))
    except (TypeError, ValueError) as error:
        raise ConfirmationEncryptionError(
            "CHECKOUT_CONFIRMATION_ENCRYPTION_KEY is invalid"
        ) from error
    return fernet.encrypt(confirmation_id.encode("utf-8")).decode("ascii")


def decrypt_confirmation_id(encrypted_confirmation_id: str) -> str:
    key = get_settings().checkout_confirmation_encryption_key.strip()
    if not key:
        raise ConfirmationEncryptionError(
            "CHECKOUT_CONFIRMATION_ENCRYPTION_KEY is not configured"
        )
    try:
        fernet = Fernet(key.encode("utf-8"))
        plaintext = fernet.decrypt(encrypted_confirmation_id.encode("ascii"))
        return plaintext.decode("utf-8")
    except (InvalidToken, UnicodeDecodeError, UnicodeEncodeError, TypeError, ValueError) as error:
        raise ConfirmationEncryptionError(
            "Encrypted confirmation ID is invalid"
        ) from error
