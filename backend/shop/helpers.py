import re

from .db import query_one

EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def is_email(v):
    return bool(EMAIL_RE.match(v or ""))


def is_8digits(v):
    return bool(re.fullmatch(r"[0-9]{8}", v or ""))


def calculer_frais_livraison(sous_total):
    """Gratuit sous 4000 FCFA, sinon 1000 FCFA (règle d'origine)."""
    return 0 if sous_total < 4000 else 1000


def prix_final(p):
    return round(p["prix"] * (1 - p["pourcentage_promo"] / 100.0), 2) if p.get("promo") else p["prix"]


SQL_PRIX_FINAL = "(CASE WHEN p.promo = 1 THEN p.prix * (1 - p.pourcentage_promo / 100.0) ELSE p.prix END)"

STATUTS_COMMANDE = ["en_attente", "en_preparation", "confirmee", "expediee", "livree", "annulee"]
STATUT_LABELS = {
    "en_attente": "En attente", "en_preparation": "En préparation", "confirmee": "Confirmée",
    "expediee": "Expédiée", "livree": "Livrée", "annulee": "Annulée",
}
MODE_LABELS = {"faso_arzeka": "Faso Arzeka", "orange_money": "Orange Money", "moov_money": "Moov Money", "coris_money": "Coris Money"}
STATUT_PAIEMENT_LABELS = {"en_attente": "En attente de paiement", "valide": "Payée", "echoue": "Échec du paiement"}


def image_url(image):
    if not image:
        return None
    return "/" + image.lstrip("/") if "/" in image else f"/uploads/{image}"


def with_image(row, key="image"):
    return {**row, "image_url": image_url(row.get(key))}


def fmt_fcfa(n):
    return f"{round(float(n or 0)):,}".replace(",", " ")


def pad(n):
    return str(n).zfill(6)


def valider_numeros(b):
    """Numéros Mobile Money des vendeurs : désormais facultatifs, mais 8 chiffres s'ils sont renseignés."""
    from .http import s
    o, m, c = s(b.get("numero_orange_money")), s(b.get("numero_moov_money")), s(b.get("numero_coris_money"))
    if any(x and not is_8digits(x) for x in (o, m, c)):
        return {"error": "Les numéros de téléphone doivent contenir exactement 8 chiffres (ex: 70123456)."}
    return {"orange": o or None, "moov": m or None, "coris": c or None}


def charger_pdf():
    """Import tardif de reportlab (dépend de Pillow) : le site fonctionne même si cette bibliothèque est indisponible."""
    from .http import HttpError
    try:
        from .pdf import generer_recu
    except ImportError as e:
        raise HttpError(503, "Génération du PDF indisponible : reportlab/Pillow ne se chargent pas sur cette version de Python "
                             "(utilisez Python 3.12 ou 3.13 puis relancez « python -m pip install -r requirements.txt »). " + str(e)[:80])
    return generer_recu
