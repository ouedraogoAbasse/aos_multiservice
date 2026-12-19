"""
Couche Django REST Framework :
  - IdentityAuthentication : charge le client (session `user_id`) et/ou le vendeur-admin (session `admin_id`)
    et applique la protection CSRF aux requêtes d'écriture ;
  - permissions : IsClient, IsAdminUser, IsSuperAdmin, IsVendeur ;
  - exception_handler : toutes les erreurs au format {"error": "...", "code": "..."} attendu par le front React ;
  - @api(...) : déclare une vue DRF (méthodes HTTP, permission) en une ligne.
"""
import logging
from functools import wraps

from django.conf import settings
from django.http.response import HttpResponseBase
from django.middleware.csrf import CsrfViewMiddleware, get_token
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import exceptions
from rest_framework.authentication import BaseAuthentication
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import BasePermission
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

from . import db
from .http import HttpError

log = logging.getLogger("aos")


class Identity:
    """Objet `request.user` : porte le client et/ou l'administrateur de la session."""
    is_authenticated = True

    def __init__(self, user_row, admin_row):
        self.user_row, self.admin_row = user_row, admin_row


class _CSRFCheck(CsrfViewMiddleware):
    def _reject(self, request, reason):
        return reason


class IdentityAuthentication(BaseAuthentication):
    """Authentification par session Django + CSRF (comme SessionAuthentication de DRF)."""

    def authenticate(self, request):
        django_request = request._request
        if request.method not in ("GET", "HEAD", "OPTIONS", "TRACE"):
            check = _CSRFCheck(lambda r: None)
            check.process_request(django_request)
            reason = check.process_view(django_request, None, (), {})
            if reason:
                raise exceptions.PermissionDenied(f"CSRF : {reason}")
        user_row = admin_row = None
        uid = request.session.get("user_id")
        if uid:
            user_row = db.query_one("SELECT * FROM utilisateurs WHERE id = ?", [uid])
        aid = request.session.get("admin_id")
        if aid:
            admin_row = db.query_one("SELECT * FROM admins WHERE id = ?", [aid])
        # attributs lus par les vues
        request.user_row, request.admin_row = user_row, admin_row
        request.is_super = bool(admin_row) and admin_row["role"] == "super_admin"
        return Identity(user_row, admin_row), None

    def authenticate_header(self, request):
        return "Session"          # fait renvoyer 401 (et non 403) quand l'authentification manque


class IsClient(BasePermission):
    def has_permission(self, request, view):
        u = request.user_row
        if not u:
            raise HttpError(401, "Veuillez vous connecter.", code="AUTH_REQUIRED")
        if u["statut"] == "bloqué":
            raise HttpError(403, "Votre compte est bloqué.", code="BLOCKED")
        return True


class IsAdminUser(BasePermission):
    def has_permission(self, request, view):
        if not request.admin_row:
            raise HttpError(401, "Veuillez vous connecter.", code="AUTH_REQUIRED")
        return True


class IsSuperAdmin(IsAdminUser):
    def has_permission(self, request, view):
        super().has_permission(request, view)
        if not request.is_super:
            raise HttpError(403, "Accès réservé au super administrateur.", code="FORBIDDEN")
        return True


class IsVendeur(IsAdminUser):
    def has_permission(self, request, view):
        super().has_permission(request, view)
        if request.is_super:
            raise HttpError(403, "Page réservée aux vendeurs.", code="FORBIDDEN")
        return True


PERMISSIONS = {None: [], "user": [IsClient], "admin": [IsAdminUser], "super": [IsSuperAdmin], "vendeur": [IsVendeur]}


def _first_message(detail):
    if isinstance(detail, dict):
        for v in detail.values():
            return _first_message(v)
    if isinstance(detail, (list, tuple)):
        return _first_message(detail[0]) if detail else ""
    return str(detail)


def exception_handler(exc, context):
    """Format d'erreur unique : {"error": message, "code"?: ...}."""
    if isinstance(exc, HttpError):
        return Response({"error": exc.message, **exc.extra}, status=exc.status)
    response = drf_exception_handler(exc, context)
    if response is None:
        log.exception("Erreur non gérée")
        return Response({"error": str(exc) if settings.DEBUG else "Erreur interne du serveur."}, status=500)
    data = response.data
    msg = _first_message(data.get("detail") if isinstance(data, dict) and "detail" in data else data)
    response.data = {"error": msg}
    if isinstance(exc, exceptions.MethodNotAllowed):
        response.data["error"] = "Méthode non autorisée."
    return response


def api(*methods, auth=None, csrf_cookie=False, body=None):
    """
    Déclare une vue REST.  auth : None | 'user' | 'admin' | 'super' | 'vendeur' ; body : sérialiseur du corps (documentation OpenAPI).
    La vue reçoit un `Request` DRF (request.data, request.query_params, request.session, request.user_row, request.admin_row…)
    et renvoie un dict/list (200), un tuple (données, statut) ou une réponse HTTP (ex. PDF).
    """

    def deco(fn):
        @wraps(fn)
        def inner(request, *args, **kwargs):
            if csrf_cookie:
                get_token(request._request)      # pose le cookie csrftoken lu par le front
            result = fn(request, *args, **kwargs)
            if isinstance(result, HttpResponseBase):
                return result
            status = 200
            if isinstance(result, tuple):
                result, status = result
            return Response(result, status=status)

        view = permission_classes(PERMISSIONS[auth])(inner)
        view = authentication_classes([IdentityAuthentication])(view)
        view = api_view(list(methods) or ["GET"])(view)
        return extend_schema(request=body, responses=OpenApiTypes.OBJECT)(view)

    return deco
