from django.conf import settings
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.urls import include, path, re_path
from django.views.static import serve

from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from shop.api import api


@api("GET")
def health(request):
    return {"ok": True}


def api_not_found(request, rest=""):
    return JsonResponse({"error": "Route introuvable."}, status=404)


def spa(request, rest=""):
    """Sert l'application React (index.html) pour toutes les routes non-API (react-router)."""
    index = settings.CLIENT_DIST / "index.html"
    if not index.exists():
        return HttpResponse("Front React non compilé : exécutez « npm run build » dans client/ (voir README).", status=404, content_type="text/plain; charset=utf-8")
    return FileResponse(open(index, "rb"), content_type="text/html; charset=utf-8")


urlpatterns = [
    path("api/health", health),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="docs"),
    path("api/", include("shop.urls")),
    re_path(r"^api/(?P<rest>.*)$", api_not_found),
    re_path(r"^uploads/(?P<path>.*)$", serve, {"document_root": settings.UPLOADS_DIR}),
    re_path(r"^(?P<rest>.*)$", spa),
]
