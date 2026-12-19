"""
Intégration Faso Arzeka (bibliothèque `fasoarzeka`).

Flux :
  1. `initier_paiement(commande, client)` -> URL de la page de paiement Arzeka (le front redirige le navigateur).
  2. Le client paie, Arzeka le renvoie vers  SITE_URL/paiement/retour?commande=<id>&paymentRequestId=...
     et appelle (en parallèle) le webhook  SITE_URL/api/paiement/webhook?order=<mappedOrderId>.
  3. Dans les deux cas on ne se fie JAMAIS aux paramètres reçus : on interroge Arzeka (`check_payment`)
     et seul le statut COMPLETED valide la commande.
"""
import logging
import threading
import time

from django.conf import settings

from . import db
from .helpers import pad

log = logging.getLogger("aos")

try:  # la bibliothèque est dans requirements.txt
    from fasoarzeka import (
        ArzekaAPIError,
        ArzekaAuthenticationError,
        ArzekaConnectionError,
        ArzekaPayment,
        ArzekaPaymentError,
        ArzekaValidationError,
        PaymentStatus,
        install_translations,
    )
    try:
        install_translations("fr")
    except Exception:  # noqa: BLE001
        pass
    DISPONIBLE = True
except ImportError:  # pragma: no cover
    DISPONIBLE = False

MODE = "faso_arzeka"
_lock = threading.Lock()
_client = None


class PaiementIndisponible(Exception):
    """Configuration manquante ou passerelle injoignable — le message est affichable au client."""


def configure():
    c = settings.ARZEKA
    return bool(DISPONIBLE and c["USERNAME"] and c["PASSWORD"] and c["MERCHANT_ID"] and c["HASH_SECRET"])


def get_client():
    """Client partagé et authentifié (la bibliothèque ré-authentifie seule à l'expiration du jeton)."""
    global _client
    if not DISPONIBLE:
        raise PaiementIndisponible("La bibliothèque fasoarzeka n'est pas installée.")
    if not configure():
        raise PaiementIndisponible("Le paiement en ligne n'est pas configuré (identifiants Faso Arzeka manquants).")
    with _lock:
        if _client is None:
            c = settings.ARZEKA
            cl = ArzekaPayment(base_url=c["BASE_URL"], timeout=c["TIMEOUT"])
            cl.authenticate(c["USERNAME"], c["PASSWORD"])
            _client = cl
        return _client


def reset_client():
    global _client
    with _lock:
        _client = None


def nouvelle_reference(commande_id):
    """mappedOrderId unique (≤ 50 caractères) : AOS<id sur 6 chiffres>-<horodatage>."""
    return f"AOS{pad(commande_id)}-{int(time.time())}"


def _erreur_lisible(e):
    if DISPONIBLE and isinstance(e, ArzekaValidationError):
        return f"Données de paiement invalides : {e}"
    if DISPONIBLE and isinstance(e, ArzekaConnectionError):
        return "Impossible de joindre le service de paiement. Réessayez dans un instant."
    if DISPONIBLE and isinstance(e, ArzekaAuthenticationError):
        return "Le service de paiement a refusé l'authentification (identifiants Arzeka incorrects)."
    return f"Le service de paiement a renvoyé une erreur : {e}"


def initier_paiement(commande, client):
    """
    Démarre un paiement pour `commande` (dict) et enregistre la référence.
    Retourne l'URL de paiement. Lève PaiementIndisponible avec un message affichable.
    """
    cl = get_client()
    c = settings.ARZEKA
    ref = nouvelle_reference(commande["id"])
    mobile = (commande.get("numero_paiement") or client.get("telephone") or "").strip()
    try:
        response, _sent = cl.initiate_payment(
            amount=int(round(float(commande["total"]))),
            merchant_id=c["MERCHANT_ID"],
            additional_info={
                "firstname": client["prenom"] or "Client",
                "lastname": client["nom"] or "AOS",
                "mobile": mobile,
            },
            mapped_order_id=ref,
            hash_secret=c["HASH_SECRET"],
            link_for_update_status=f"{settings.SITE_URL}/api/paiement/webhook?order={ref}",
            link_back_to_calling_website=f"{settings.SITE_URL}/paiement/retour?commande={commande['id']}",
        )
    except ArzekaAuthenticationError as e:
        reset_client()
        raise PaiementIndisponible(_erreur_lisible(e)) from e
    except (ArzekaPaymentError, Exception) as e:  # noqa: BLE001
        log.warning("Arzeka initiate_payment a échoué pour la commande %s : %s", commande["id"], e)
        raise PaiementIndisponible(_erreur_lisible(e)) from e
    url = (response or {}).get("url")
    if not url:
        raise PaiementIndisponible("Le service de paiement n'a pas renvoyé de lien de paiement.")
    db.execute("UPDATE commandes SET reference_paiement = ?, mode_paiement = ?, statut_paiement = 'en_attente' WHERE id = ?",
               [ref, MODE, commande["id"]])
    return url


def statut_arzeka(reference):
    """Interroge Arzeka. Retourne 'COMPLETED' / 'PENDING' / ... ou None si la référence est inconnue."""
    cl = get_client()
    try:
        data = cl.check_payment(reference)
    except ArzekaAPIError as e:
        if getattr(e, "status_code", None) == 404:
            return None
        raise PaiementIndisponible(_erreur_lisible(e)) from e
    except Exception as e:  # noqa: BLE001
        raise PaiementIndisponible(_erreur_lisible(e)) from e
    return str((data or {}).get("status", "")).upper()


def est_complete(statut):
    return statut == "COMPLETED"


def verifier_commande(commande):
    """
    Vérifie auprès d'Arzeka l'état de paiement d'une commande et met la base à jour.
    Idempotent. Retourne ('valide'|'en_attente'|'echoue'|'inconnu', statut_arzeka).
    """
    if commande["statut_paiement"] == "valide":
        return "valide", "COMPLETED"
    ref = commande.get("reference_paiement")
    if not ref:
        return "en_attente", None
    st = statut_arzeka(ref)
    if st is None:
        return "inconnu", None
    if est_complete(st):
        confirmer_paiement(commande["id"])
        return "valide", st
    return "en_attente", st


def confirmer_paiement(commande_id):
    """Marque la commande payée (une seule fois) puis notifie vendeur(s)/super admins et envoie l'e-mail."""
    from .emails import envoyer_email_confirmation
    from .notifications import notifier_vendeur_et_super_admins

    r = db.execute(
        "UPDATE commandes SET statut_paiement = 'valide', date_paiement = CURRENT_TIMESTAMP "
        "WHERE id = ? AND COALESCE(statut_paiement,'') != 'valide' AND statut != 'annulee'", [commande_id])
    if not r.affected:
        return False
    cmd = db.query_one("SELECT c.*, u.prenom, u.nom AS client_nom, u.email AS client_email FROM commandes c "
                       "JOIN utilisateurs u ON c.utilisateur_id = u.id WHERE c.id = ?", [commande_id])
    notifier_vendeur_et_super_admins(
        cmd["admin_id"], "commande", f"Nouvelle commande payée #{pad(commande_id)}",
        f"{cmd['prenom']} {cmd['client_nom']} a payé {round(cmd['total'])} FCFA via Faso Arzeka.",
        f"/admin/commandes/{commande_id}", "high")
    for s_ in db.query("SELECT p.nom, p.stock FROM details_commande dc JOIN produits p ON dc.produit_id = p.id "
                       "WHERE dc.commande_id = ? AND p.stock < 5", [commande_id]):
        notifier_vendeur_et_super_admins(cmd["admin_id"], "stock", "Stock faible",
                                         f"{s_['nom']} : il ne reste que {s_['stock']} en stock.", "/admin/produits", "medium")
    try:
        envoyer_email_confirmation(commande_id)
    except Exception:  # noqa: BLE001
        log.exception("e-mail de confirmation")
    return True


def annuler_commande_impayee(commande_id):
    """Annule une commande non payée et remet le stock (échec d'initiation, abandon du client)."""
    with db.atomic():
        cmd = db.query_one("SELECT * FROM commandes WHERE id = ?", [commande_id])
        if not cmd or cmd["statut"] == "annulee" or cmd["statut_paiement"] == "valide":
            return False
        for d in db.query("SELECT produit_id, quantite FROM details_commande WHERE commande_id = ?", [commande_id]):
            db.execute("UPDATE produits SET stock = stock + ? WHERE id = ?", [d["quantite"], d["produit_id"]])
        db.execute("UPDATE commandes SET statut = 'annulee', statut_paiement = 'echoue' WHERE id = ?", [commande_id])
        db.execute("UPDATE commandes_admins SET statut = 'annulee' WHERE commande_id = ?", [commande_id])
    return True
