from jose import JWTError, jwt
import os
from dotenv import load_dotenv
from datetime import datetime, timedelta, timezone

load_dotenv()


def get_jwt_secret_key() -> str:
    key = os.getenv("JWT_SECRET_KEY")
    if not key or key.strip() == "" or key.strip().lower() == "none":
        raise RuntimeError(
            "CRITICAL SECURITY CONFIGURATION ERROR: JWT_SECRET_KEY environment variable is missing, empty, or set to 'None'. "
            "Set a strong secret key in environment variables."
        )
    return key.strip()


def get_jwt_algorithm() -> str:
    alg = os.getenv("JWT_ALGORITHM", "HS256")
    if not alg or alg.strip() == "" or alg.strip().lower() in ("none", "null"):
        return "HS256"
    return alg.strip()


TOKEN_EXPIRE_DAYS = int(os.getenv("TOKEN_EXPIRE_DAYS", 7))


def generate_token(user_id: str):
    secret_key = get_jwt_secret_key()
    algorithm = get_jwt_algorithm()
    expire = datetime.now(timezone.utc) + timedelta(days=TOKEN_EXPIRE_DAYS)
    payload = {
        "sub": user_id,
        "exp": expire,
        "iat": datetime.now(timezone.utc),
    }
    return jwt.encode(
        payload,
        secret_key,
        algorithm=algorithm,
    )


def extract_id_from_token(token: str) -> str | None:
    try:
        secret_key = get_jwt_secret_key()
        algorithm = get_jwt_algorithm()
        decoded = jwt.decode(
            token, secret_key, algorithms=[algorithm]
        )
        return decoded.get("sub")
    except (JWTError, RuntimeError):
        return None
