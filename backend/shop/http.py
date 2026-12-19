"""Utilitaires communs : erreur HTTP applicative, lecture du corps, conversions, anti brute-force."""
import logging

from django.core.cache import cache

log = logging.getLogger("aos")


class HttpError(Exception):
    """Erreur renvoyée au client sous la forme {"error": message, ...extra} avec le statut HTTP donné."""

    def __init__(self, status, message, **extra):
        super().__init__(message)
        self.status, self.message, self.extra = status, message, extra


def body(request):
    """Corps de la requête DRF sous forme de dict simple (JSON, formulaire ou multipart)."""
    data = request.data
    if hasattr(data, "dict"):        # QueryDict (formulaire / multipart)
        return data.dict()
    return data if isinstance(data, dict) else {}


def files(request):
    return request.FILES


def to_int(v, default=0):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        try:
            return int(float(str(v).strip()))
        except (TypeError, ValueError):
            return default


def s(v):
    return "" if v is None else str(v).strip()


def client_ip(request):
    fwd = request.META.get("HTTP_X_FORWARDED_FOR")
    return (fwd.split(",")[0].strip() if fwd else request.META.get("REMOTE_ADDR")) or "?"


def throttle(request, key, limit=20, window=15 * 60):
    """Anti brute-force : `limit` tentatives par `window` secondes et par IP."""
    k = f"throttle:{key}:{client_ip(request)}"
    n = cache.get(k, 0)
    if n >= limit:
        raise HttpError(429, "Trop de tentatives, réessayez dans quelques minutes.")
    cache.set(k, n + 1, window)


def public(row):
    if row is None:
        return None
    return {k: v for k, v in row.items() if k != "mot_de_passe"}
