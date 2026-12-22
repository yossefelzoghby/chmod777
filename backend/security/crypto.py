import base64, hashlib, hmac, secrets, struct
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, InvalidHashError
from cryptography.fernet import Fernet

PH = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4)
DUMMY_HASH = PH.hash(secrets.token_urlsafe(32))


def verify_password(encoded, password):
    try:
        return PH.verify(encoded or DUMMY_HASH, password) and encoded is not None
    except (VerificationError, InvalidHashError):
        return False


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def totp(secret, step):
    raw = base64.b32decode(secret, casefold=True)
    mac = hmac.new(raw, struct.pack('>Q', step), hashlib.sha1).digest()
    offset = mac[-1] & 15
    return f'{(struct.unpack(">I", mac[offset:offset+4])[0] & 0x7fffffff) % 1000000:06d}'


def verify_totp(user, code, key, epoch):
    if not code or not user.mfa_encrypted or not key:
        return False
    secret = Fernet(key.encode()).decrypt(user.mfa_encrypted.encode()).decode()
    for step in (epoch // 30, epoch // 30 - 1, epoch // 30 + 1):
        if step > user.mfa_last_step and hmac.compare_digest(totp(secret, step), code):
            user.mfa_last_step = step
            return True
    return False
