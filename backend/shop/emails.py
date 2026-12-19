"""E-mail de confirmation de commande (envoyé quand le paiement est validé). Un échec est journalisé, jamais bloquant."""
import logging
from datetime import datetime
from html import escape

from django.conf import settings
from django.core.mail import EmailMultiAlternatives

from . import db
from .helpers import fmt_fcfa, pad

log = logging.getLogger("aos")


def log_email(message):
    try:
        with open(settings.LOGS_DIR / "email_errors.log", "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {message}\n")
    except OSError:
        pass


def construire_html(commande, articles):
    e = escape
    lignes = "".join(
        f"""<div class="product-item"><div class="product-name">{e(a['nom'])}{' - ' + e(a['marque']) if a.get('marque') else ''}</div>
        <div class="product-details">Quantité : {a['quantite']} × {fmt_fcfa(a['prix_unitaire'])} FCFA = <strong>{fmt_fcfa(a['quantite'] * a['prix_unitaire'])} FCFA</strong></div></div>"""
        for a in articles)
    adresse = ", ".join(x for x in (commande.get("adresse_livraison"), commande.get("ville"), commande.get("code_postal"), commande.get("pays")) if x)
    return f"""<!DOCTYPE html><html lang="fr"><head><meta charset="UTF-8"><style>
body{{font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;line-height:1.6;color:#333;margin:0;background:#f8fafc}}
.container{{max-width:600px;margin:20px auto;background:#fff;border-radius:10px;overflow:hidden;box-shadow:0 4px 6px rgba(0,0,0,.1)}}
.header{{background:linear-gradient(135deg,#1a56c4,#0d2a6e);color:#fff;padding:36px 30px;text-align:center}}.header h1{{margin:0;font-size:26px}}
.content{{padding:30px}}.order-number{{background:#dcfce7;color:#166534;padding:12px 20px;border-radius:8px;display:inline-block;font-weight:bold;margin:16px 0}}
.amount{{font-size:30px;color:#1a56c4;font-weight:bold}}.products{{background:#f8fafc;padding:20px;border-radius:8px;margin:24px 0}}
.product-item{{border-bottom:1px solid #e2e8f0;padding:10px 0}}.product-item:last-child{{border-bottom:none}}.product-name{{font-weight:600}}
.product-details{{font-size:14px;color:#64748b}}.address-box{{background:#f1f5f9;padding:15px;border-radius:8px}}
.footer{{text-align:center;padding:24px;background:#f8fafc;color:#64748b;font-size:13px;border-top:1px solid #e2e8f0}}</style></head><body>
<div class="container"><div class="header"><h1>Paiement confirmé ✓</h1><p>Merci pour votre commande !</p></div><div class="content">
<div class="order-number">Commande #{pad(commande['id'])}</div>
<p>Nous avons bien reçu votre paiement via <strong>Faso Arzeka</strong>.</p>
<p>Montant payé :<br><span class="amount">{fmt_fcfa(commande['total'])} FCFA</span></p>
<div class="products"><h3>Vos articles</h3>{lignes}</div>
<div class="address-box"><strong>Adresse de livraison</strong><br>{e(adresse)}</div>
<p>Le vendeur prépare maintenant votre commande ; vous pouvez suivre son statut depuis votre compte.</p></div>
<div class="footer">{e(settings.EMAIL_FROM_NAME)}<br>Burkina Faso</div></div></body></html>"""


def envoyer_email_confirmation(commande_id):
    cmd = db.query_one("SELECT c.*, u.email AS client_email FROM commandes c JOIN utilisateurs u ON c.utilisateur_id = u.id WHERE c.id = ?", [commande_id])
    if not cmd or not cmd["client_email"]:
        return {"success": False, "message": "pas d'adresse e-mail"}
    articles = db.query("SELECT dc.quantite, dc.prix_unitaire, p.nom, p.marque FROM details_commande dc JOIN produits p ON dc.produit_id = p.id WHERE dc.commande_id = ?", [commande_id])
    try:
        msg = EmailMultiAlternatives(f"Confirmation de paiement - Commande #{pad(commande_id)}",
                                     f"Votre paiement pour la commande #{pad(commande_id)} ({fmt_fcfa(cmd['total'])} FCFA) est confirmé. Merci !",
                                     to=[cmd["client_email"]])
        msg.attach_alternative(construire_html(cmd, articles), "text/html")
        msg.send()
        return {"success": True, "message": "e-mail envoyé"}
    except Exception as ex:  # noqa: BLE001
        log_email(f"Échec envoi commande {commande_id} à {cmd['client_email']} : {ex}")
        return {"success": False, "message": "e-mail non envoyé"}
