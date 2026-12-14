from datetime import datetime, timedelta
from typing import Optional, Dict
import bcrypt
from jose import jwt, JWTError
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session
from app.config import settings
from app.database.session import get_db

security_scheme = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain_password: str, hashed_password: Optional[str]) -> bool:
    if not hashed_password:
        return False
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))
    except ValueError:
        return False


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    to_encode = data.copy()
    expire = datetime.utcnow() + (expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES))
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def get_current_user(credentials: Optional[HTTPAuthorizationCredentials] = Depends(security_scheme)) -> Dict:
    """Decodes the bearer token and returns the caller's identity and role."""
    if not credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        payload = jwt.decode(credentials.credentials, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Your session has expired. Please sign in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    email = payload.get("sub")
    role = payload.get("role")
    if email is None or role is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token claims",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return {
        "email": email,
        "role": str(role).upper(),
        "name": payload.get("name"),
        "user_id": payload.get("uid") or email,
        "candidate_id": payload.get("candidate_id"),
        "profile_id": payload.get("profile_id"),
    }


def require_hr(current_user: Dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """Enforces that the caller is an active member of a company workspace.

    The user row is re-read on every request so that a deactivated member or changed role takes
    effect immediately, and every HR query can be scoped to current_user["company_id"].
    """
    if current_user.get("role") != "HR":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access restricted to HR personnel only.")
    from app.database.models import Company, User
    user = db.query(User).filter(User.user_id == current_user.get("user_id")).first()
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Your session is no longer valid. Please sign in again.",
                            headers={"WWW-Authenticate": "Bearer"})
    company = db.query(Company).filter(Company.company_id == user.company_id).first()
    return {**current_user, "email": user.email, "name": user.name, "user_id": user.user_id,
            "company_id": user.company_id, "company_name": company.name if company else None,
            "company_role": user.role, "is_platform_admin": bool(user.is_platform_admin)}


def require_company_admin(current_user: Dict = Depends(require_hr)):
    if current_user.get("company_role") != "COMPANY_ADMIN":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only company admins can do this.")
    return current_user


def require_platform_admin(current_user: Dict = Depends(require_hr)):
    if not current_user.get("is_platform_admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="This setting applies to every company and can only be changed by a platform administrator.")
    return current_user


def require_candidate(current_user: Dict = Depends(get_current_user)):
    """Enforces that the authenticated user is a candidate linked to a candidate record."""
    if current_user.get("role") != "CANDIDATE":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access restricted to candidate portal.")
    if not current_user.get("profile_id") and not current_user.get("candidate_id"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="No candidate profile associated with this account.")
    return current_user
