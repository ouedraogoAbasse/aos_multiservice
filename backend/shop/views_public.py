"""Authentification client, catalogue, panier, commandes, paiement, messagerie client."""
from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.response import Response

from . import db, payments
from .helpers import (charger_pdf, SQL_PRIX_FINAL, calculer_frais_livraison, image_url, is_8digits, is_email, pad, prix_final,
                      valider_numeros, with_image)
from .api import api
from .http import HttpError, body, public, s, throttle, to_int
from .serializers import (CheckoutSerializer, LoginSerializer, ProfilClientSerializer, RegisterSerializer,
                          VendeurInscriptionSerializer, valider)
from .notifications import creer_notification

# ============================ Authentification client ============================


@api("POST", body=RegisterSerializer)
def register(request):
    """Inscription d'un client."""
    d = valider(RegisterSerializer, request)
    nom, prenom, email, mdp = d["nom"], d["prenom"], d["email"], d["mot_de_passe"]
    b = d
    if db.query_one("SELECT id FROM utilisateurs WHERE email = ?", [email]):
        raise HttpError(409, "Cette adresse email est déjà utilisée.")
    db.execute("INSERT INTO utilisateurs (nom, prenom, email, mot_de_passe, telephone, adresse, ville, code_postal) VALUES (?,?,?,?,?,?,?,?)",
               [nom, prenom, email, make_password(mdp), b["telephone"], b["adresse"], b["ville"], b["code_postal"]])
    return {"success": True, "message": "Votre compte a été créé avec succès ! Redirection vers la connexion..."}, 201


@api("POST", body=LoginSerializer)
def login(request):
    throttle(request, "login")
    d = valider(LoginSerializer, request)
    email, mdp = d["email"], d["mot_de_passe"]
    u = db.query_one("SELECT * FROM utilisateurs WHERE email = ?", [email])
    if not u or not check_password(mdp, u["mot_de_passe"]):
        raise HttpError(401, "Email ou mot de passe incorrect.")
    if u["statut"] == "bloqué":
        raise HttpError(403, "Votre compte est bloqué. Contactez le support.")
    request.session.cycle_key()
    request.session["user_id"] = u["id"]
    return {"success": True, "user": public(u)}


@api("POST")
def logout(request):
    request.session.pop("user_id", None)
    return {"success": True}


@api("GET", csrf_cookie=True)
def me(request):
    u = request.user_row
    if not u or u["statut"] == "bloqué":
        return {"user": None, "cart_count": 0, "messages_non_lus": 0}
    cart = db.scalar("SELECT COALESCE(SUM(quantite),0) FROM panier WHERE utilisateur_id = ?", [u["id"]])
    nl = db.scalar("SELECT COUNT(*) FROM messages m JOIN conversations c ON m.conversation_id = c.id "
                   "WHERE c.utilisateur_id = ? AND m.expediteur_type = 'vendeur' AND m.lu = 0", [u["id"]])
    return {"user": public(u), "cart_count": int(cart), "messages_non_lus": int(nl)}


@api("PUT", auth="user", body=ProfilClientSerializer)
def profil(request):
    """Mise à jour du profil du client connecté."""
    d = valider(ProfilClientSerializer, request)
    db.execute("UPDATE utilisateurs SET nom=?, prenom=?, telephone=?, adresse=?, ville=?, code_postal=? WHERE id=?",
               [d["nom"], d["prenom"], d["telephone"], d["adresse"], d["ville"], d["code_postal"], request.user_row["id"]])
    return {"success": True, "message": "Profil mis à jour.", "user": public(db.query_one("SELECT * FROM utilisateurs WHERE id=?", [request.user_row["id"]]))}


@api("POST", body=VendeurInscriptionSerializer)
def vendeur_register(request):
    """Inscription d'un vendeur (les numéros Mobile Money sont facultatifs)."""
    d = valider(VendeurInscriptionSerializer, request)
    nom, email, boutique, tel, pwd = d["nom"], d["email"], d["boutique"], d["telephone"], d["password"]
    n = {"orange": d["numero_orange_money"] or None, "moov": d["numero_moov_money"] or None, "coris": d["numero_coris_money"] or None}
    if db.query_one("SELECT id FROM admins WHERE email = ?", [email]):
        raise HttpError(409, "Cette adresse email est déjà utilisée.")
    db.execute("INSERT INTO admins (nom, email, boutique, telephone, numero_orange_money, numero_moov_money, numero_coris_money, mot_de_passe, role) "
               "VALUES (?,?,?,?,?,?,?,?, 'vendeur')", [nom, email, boutique, tel, n["orange"], n["moov"], n["coris"], make_password(pwd)])
    return {"success": True, "message": "Inscription réussie ! Vous pouvez maintenant vous connecter à l'espace vendeur."}, 201


# ============================ Catalogue ============================


def decorate(p):
    return {**p, "prix_final": prix_final(p), "image_url": image_url(p.get("image"))}


@api("GET")
def home(request):
    produits = db.query("SELECT p.*, c.nom AS categorie_nom FROM produits p LEFT JOIN categories c ON p.categorie_id = c.id "
                        "WHERE p.stock > 0 ORDER BY p.date_ajout DESC, p.id DESC LIMIT 8")
    return {"produits": [decorate(p) for p in produits], "categories": db.query("SELECT * FROM categories")}


@api("GET")
def categories(request):
    return db.query("SELECT * FROM categories ORDER BY nom")


@api("GET")
def produits(request):
    g = request.GET
    sql = ("SELECT p.*, c.nom AS categorie_nom, c.type AS categorie_type FROM produits p "
           "LEFT JOIN categories c ON p.categorie_id = c.id WHERE 1=1")
    params = []
    if g.get("type"):
        sql += " AND c.type = ?"; params.append(g["type"])
    if g.get("categorie"):
        sql += " AND p.categorie_id = ?"; params.append(to_int(g["categorie"]))
    if g.get("marque"):
        sql += " AND p.marque = ?"; params.append(g["marque"])
    if g.get("promo"):
        sql += " AND p.promo = 1"
    if g.get("nouveau"):
        sql += " AND p.nouveau = 1"
    if g.get("recherche"):
        sql += " AND (p.nom LIKE ? OR p.description LIKE ? OR p.marque LIKE ?)"
        r = f"%{g['recherche']}%"
        params += [r, r, r]
    sql += " ORDER BY p.date_ajout DESC, p.id DESC"
    rows = db.query(sql, params)
    marques = [m["marque"] for m in db.query("SELECT DISTINCT marque FROM produits ORDER BY marque") if m["marque"]]
    return {"produits": [decorate(p) for p in rows], "categories": db.query("SELECT * FROM categories ORDER BY nom"), "marques": marques}


@api("GET")
def produit_detail(request, pk):
    p = db.query_one("SELECT p.*, a.nom AS vendeur_nom, a.email AS vendeur_email, a.telephone AS vendeur_tel, a.boutique AS vendeur_boutique "
                     "FROM produits p LEFT JOIN admins a ON p.admin_id = a.id WHERE p.id = ?", [pk])
    if not p:
        raise HttpError(404, "Produit introuvable.")
    return {"produit": decorate(p), "similaires": []}


@api("GET")
def livreurs_publics(request):
    return db.query("SELECT nom, zone_livraison, vehicule FROM livreurs WHERE actif = 1 ORDER BY nom")


# ============================ Panier ============================


def charger_panier(uid):
    articles = [with_image(a) for a in db.query(
        f"SELECT p.*, pan.quantite, pan.id AS panier_id, a.id AS admin_id, a.nom AS vendeur_nom, a.boutique, {SQL_PRIX_FINAL} AS prix_final "
        "FROM panier pan JOIN produits p ON pan.produit_id = p.id LEFT JOIN admins a ON p.admin_id = a.id WHERE pan.utilisateur_id = ?", [uid])]
    groupes = {}
    for a in articles:
        k = a["admin_id"] or 0
        g = groupes.setdefault(k, {"vendeur": {"id": k, "nom": a["vendeur_nom"] or "Vendeur inconnu", "boutique": a["boutique"] or ""}, "produits": [], "total": 0})
        g["produits"].append(a)
        g["total"] += a["prix_final"] * a["quantite"]
    total = sum(a["prix_final"] * a["quantite"] for a in articles)
    frais = calculer_frais_livraison(total)
    return {"articles": articles, "groupes": list(groupes.values()), "plusieurs_vendeurs": len(groupes) > 1,
            "total": total, "frais_livraison": frais, "total_final": total + frais}


@api("GET", auth="user")
def panier(request):
    return charger_panier(request.user_row["id"])


@api("POST", auth="user")
def panier_ajouter(request):
    pid, uid = to_int(body(request).get("produit_id")), request.user_row["id"]
    p = db.query_one("SELECT * FROM produits WHERE id = ? AND stock > 0", [pid])
    if not p:
        raise HttpError(400, "Ce produit n'est pas disponible.")
    item = db.query_one("SELECT * FROM panier WHERE utilisateur_id = ? AND produit_id = ?", [uid, pid])
    if item:
        if item["quantite"] >= p["stock"]:
            raise HttpError(400, "Stock insuffisant pour ce produit.")
        db.execute("UPDATE panier SET quantite = quantite + 1 WHERE utilisateur_id = ? AND produit_id = ?", [uid, pid])
        return {"success": True, "message": "La quantité a été mise à jour dans votre panier."}
    db.execute("INSERT INTO panier (utilisateur_id, produit_id, quantite) VALUES (?, ?, 1)", [uid, pid])
    return {"success": True, "message": "Le produit a été ajouté à votre panier."}


@api("POST", auth="user")
def panier_quantite(request):
    b, uid = body(request), request.user_row["id"]
    pid = to_int(b.get("produit_id"))
    if b.get("action") == "augmenter":
        db.execute("UPDATE panier SET quantite = quantite + 1 WHERE utilisateur_id = ? AND produit_id = ? "
                   "AND quantite < (SELECT stock FROM produits WHERE id = panier.produit_id)", [uid, pid])
    elif b.get("action") == "diminuer":
        db.execute("UPDATE panier SET quantite = quantite - 1 WHERE utilisateur_id = ? AND produit_id = ? AND quantite > 1", [uid, pid])
    else:
        raise HttpError(400, "Action invalide.")
    return {"success": True}


@api("DELETE", auth="user")
def panier_retirer_vendeur(request, admin_id):
    db.execute("DELETE FROM panier WHERE utilisateur_id = ? AND produit_id IN (SELECT id FROM produits WHERE admin_id = ?)", [request.user_row["id"], admin_id])
    return {"success": True, "message": "Tous les produits de ce vendeur ont été retirés"}


@api("DELETE", auth="user")
def panier_retirer(request, produit_id):
    db.execute("DELETE FROM panier WHERE utilisateur_id = ? AND produit_id = ?", [request.user_row["id"], produit_id])
    return {"success": True, "message": "Produit retiré du panier"}


@api("POST", auth="user")
def panier_garder_vendeur(request):
    admin_id, uid = to_int(body(request).get("admin_id")), request.user_row["id"]
    with db.atomic():
        db.execute("INSERT INTO panier_sauvegarde (utilisateur_id, produit_id, admin_id, quantite) "
                   "SELECT pan.utilisateur_id, pan.produit_id, p.admin_id, pan.quantite FROM panier pan JOIN produits p ON pan.produit_id = p.id "
                   "WHERE pan.utilisateur_id = ? AND p.admin_id != ? "
                   "ON CONFLICT(utilisateur_id, produit_id) DO UPDATE SET quantite = excluded.quantite, date_sauvegarde = CURRENT_TIMESTAMP", [uid, admin_id])
        db.execute("DELETE FROM panier WHERE utilisateur_id = ? AND produit_id IN (SELECT id FROM produits WHERE admin_id != ?)", [uid, admin_id])
    return {"success": True, "message": "Panier mis à jour ! Les autres vendeurs ont été sauvegardés pour plus tard."}


@api("POST", auth="user")
def panier_restaurer_vendeur(request):
    admin_id, uid = to_int(body(request).get("admin_id")), request.user_row["id"]
    sauv = db.query("SELECT * FROM panier_sauvegarde WHERE utilisateur_id = ? AND admin_id = ?", [uid, admin_id])
    if not sauv:
        raise HttpError(404, "Aucun produit sauvegardé pour ce vendeur.")
    with db.atomic():
        db.execute("DELETE FROM panier WHERE utilisateur_id = ?", [uid])
        for x in sauv:
            db.execute("INSERT INTO panier (utilisateur_id, produit_id, quantite) VALUES (?,?,?) "
                       "ON CONFLICT(utilisateur_id, produit_id) DO UPDATE SET quantite = excluded.quantite", [uid, x["produit_id"], x["quantite"]])
    return {"success": True, "message": "Panier restauré avec les produits du vendeur !"}


# ============================ Commandes & paiement Faso Arzeka ============================


def _vendeurs_sauvegardes(uid):
    return db.query(
        "SELECT a.id, a.nom, a.boutique, COUNT(*) AS nb_produits, "
        "SUM((CASE WHEN p.promo = 1 THEN p.prix * (1 - p.pourcentage_promo / 100.0) ELSE p.prix END) * ps.quantite) AS total "
        "FROM panier_sauvegarde ps JOIN produits p ON ps.produit_id = p.id LEFT JOIN admins a ON ps.admin_id = a.id "
        "WHERE ps.utilisateur_id = ? GROUP BY a.id, a.nom, a.boutique", [uid])


@api("GET", auth="user")
def commander_prepare(request):
    p = charger_panier(request.user_row["id"])
    principal = p["groupes"][0]["vendeur"] if (not p["plusieurs_vendeurs"] and p["groupes"]) else None
    return {**p, "panier_vide": not p["articles"], "vendeur_principal": principal,
            "vendeurs_sauvegardes": _vendeurs_sauvegardes(request.user_row["id"]), "utilisateur": public(request.user_row),
            "paiement_configure": payments.configure(), "paiement_mode": payments.MODE}


def _creer_commande(uid, panier, vendeur, adresse, ville, cp, pays, tel):
    with db.atomic():
        cid = db.execute(
            "INSERT INTO commandes (utilisateur_id, admin_id, total, adresse_livraison, ville, code_postal, pays, mode_paiement, numero_paiement, statut_paiement) "
            "VALUES (?,?,?,?,?,?,?,?,?, 'en_attente')",
            [uid, vendeur["id"] or None, panier["total_final"], adresse, ville, cp, pays, payments.MODE, tel]).insert_id
        for a in panier["articles"]:
            # décrément atomique : échoue (0 ligne) si le stock a changé entre-temps
            r = db.execute("UPDATE produits SET stock = stock - ? WHERE id = ? AND stock >= ?", [a["quantite"], a["id"], a["quantite"]])
            if not r.affected:
                raise HttpError(400, f"Erreur lors de la commande : Stock insuffisant pour {a['nom']}")
            db.execute("INSERT INTO details_commande (commande_id, produit_id, quantite, prix_unitaire) VALUES (?,?,?,?)", [cid, a["id"], a["quantite"], a["prix_final"]])
        db.execute("DELETE FROM panier WHERE utilisateur_id = ?", [uid])
        db.execute("DELETE FROM panier_sauvegarde WHERE utilisateur_id = ? AND admin_id = ?", [uid, vendeur["id"]])
        if vendeur["id"]:
            taux = float(db.scalar("SELECT commission FROM admins WHERE id = ?", [vendeur["id"]]) or 0)
            for a in panier["articles"]:
                t = a["prix_final"] * a["quantite"]
                db.execute("INSERT INTO commandes_admins (commande_id, admin_id, produit_id, quantite, total, commission_admin, statut) VALUES (?,?,?,?,?,?, 'en_attente')",
                           [cid, vendeur["id"], a["id"], a["quantite"], t, round(t * taux) / 100])
    return cid


@api("GET", "POST", auth="user", body=CheckoutSerializer)
def commandes(request):
    uid = request.user_row["id"]
    if request.method == "GET":
        return db.query("SELECT c.*, COUNT(dc.id) AS nb_articles, l.nom AS livreur_nom, l.telephone AS livreur_telephone FROM commandes c "
                        "LEFT JOIN details_commande dc ON c.id = dc.commande_id LEFT JOIN livreurs l ON c.livreur_id = l.id "
                        "WHERE c.utilisateur_id = ? GROUP BY c.id ORDER BY c.date_commande DESC, c.id DESC", [uid])
    d = valider(CheckoutSerializer, request)
    if not payments.configure():
        raise HttpError(503, "Le paiement en ligne n'est pas encore configuré sur ce site. Veuillez réessayer plus tard.")
    panier = charger_panier(uid)
    if not panier["articles"]:
        raise HttpError(400, "Votre panier est vide.")
    if panier["plusieurs_vendeurs"]:
        raise HttpError(400, "Impossible de passer commande : votre panier contient des produits de plusieurs vendeurs différents. Veuillez commander séparément pour chaque vendeur.")
    adresse, ville, cp, pays, tel = d["adresse"], d["ville"], d["code_postal"], d["pays"], d["telephone"]
    if panier["total_final"] < 100:
        raise HttpError(400, "Le montant minimum pour un paiement en ligne est de 100 FCFA.")
    vendeur = panier["groupes"][0]["vendeur"]
    cid = _creer_commande(uid, panier, vendeur, adresse, ville, cp, pays, tel)
    commande = db.query_one("SELECT * FROM commandes WHERE id = ?", [cid])
    try:
        url = payments.initier_paiement(commande, request.user_row)
    except payments.PaiementIndisponible as e:
        payments.annuler_commande_impayee(cid)       # remet le stock ; le panier a été vidé -> on le restaure
        for a in panier["articles"]:
            db.execute("INSERT INTO panier (utilisateur_id, produit_id, quantite) VALUES (?,?,?) ON CONFLICT(utilisateur_id, produit_id) DO UPDATE SET quantite = excluded.quantite",
                       [uid, a["id"], a["quantite"]])
        raise HttpError(502, str(e))
    return {"success": True, "commande_id": cid, "payment_url": url, "total": panier["total"],
            "total_final": panier["total_final"], "frais_livraison": panier["frais_livraison"]}, 201


def _commande_client(cid, uid):
    c = db.query_one("SELECT c.*, a.nom AS vendeur_nom, a.boutique, a.email AS vendeur_email, a.telephone AS vendeur_telephone, "
                     "l.nom AS livreur_nom, l.telephone AS livreur_telephone, l.vehicule AS livreur_vehicule "
                     "FROM commandes c LEFT JOIN admins a ON c.admin_id = a.id LEFT JOIN livreurs l ON c.livreur_id = l.id "
                     "WHERE c.id = ? AND c.utilisateur_id = ?", [cid, uid])
    if not c:
        raise HttpError(404, "Commande introuvable.")
    return c


@api("GET", auth="user")
def commande_detail(request, pk):
    c = _commande_client(pk, request.user_row["id"])
    details = [with_image(d) for d in db.query("SELECT dc.*, p.nom, p.marque, p.image FROM details_commande dc JOIN produits p ON dc.produit_id = p.id WHERE dc.commande_id = ?", [pk])]
    return {"commande": c, "details": details, "utilisateur": public(request.user_row)}


@api("GET", auth="user")
def commande_recu(request, pk):
    c = db.query_one("SELECT c.*, u.nom AS client_nom, u.email AS client_email, u.telephone FROM commandes c JOIN utilisateurs u ON c.utilisateur_id = u.id "
                     "WHERE c.id = ? AND c.utilisateur_id = ?", [pk, request.user_row["id"]])
    if not c:
        raise HttpError(404, "Commande introuvable.")
    details = db.query("SELECT dc.*, p.nom, p.marque, p.image, p.admin_id, a.nom AS vendeur_nom, a.email AS vendeur_email, a.telephone AS vendeur_tel, a.boutique AS vendeur_boutique "
                       "FROM details_commande dc JOIN produits p ON dc.produit_id = p.id LEFT JOIN admins a ON p.admin_id = a.id WHERE dc.commande_id = ? ORDER BY a.id, p.nom", [pk])
    return charger_pdf()(c, details, "client")


@api("POST", auth="user")
def commande_verifier_paiement(request, pk):
    """Appelé par la page de retour : interroge Arzeka et met la commande à jour."""
    c = _commande_client(pk, request.user_row["id"])
    try:
        etat, st = payments.verifier_commande(c)
    except payments.PaiementIndisponible as e:
        raise HttpError(502, str(e))
    c = _commande_client(pk, request.user_row["id"])
    return {"success": True, "etat": etat, "statut_arzeka": st, "statut_paiement": c["statut_paiement"], "commande": c}


@api("POST", auth="user")
def commande_payer(request, pk):
    """Relance un paiement pour une commande non payée (lien expiré, paiement abandonné)."""
    c = _commande_client(pk, request.user_row["id"])
    if c["statut_paiement"] == "valide":
        raise HttpError(400, "Cette commande est déjà payée.")
    if c["statut"] == "annulee":
        raise HttpError(400, "Cette commande est annulée.")
    try:
        etat, _ = payments.verifier_commande(c) if c.get("reference_paiement") else ("en_attente", None)
        if etat == "valide":
            return {"success": True, "deja_paye": True, "message": "Votre paiement a bien été reçu."}
        return {"success": True, "payment_url": payments.initier_paiement(c, request.user_row)}
    except payments.PaiementIndisponible as e:
        raise HttpError(502, str(e))


@api("POST", auth="user")
def commande_annuler(request, pk):
    """Annule une commande NON payée (remet le stock)."""
    c = _commande_client(pk, request.user_row["id"])
    if c["statut_paiement"] == "valide":
        raise HttpError(400, "Une commande payée ne peut pas être annulée ici. Contactez le vendeur.")
    if c.get("reference_paiement"):
        try:
            etat, _ = payments.verifier_commande(c)
            if etat == "valide":
                raise HttpError(400, "Votre paiement vient d'être confirmé : la commande ne peut plus être annulée ici.")
        except payments.PaiementIndisponible:
            pass
    payments.annuler_commande_impayee(pk)
    return {"success": True, "message": "Commande annulée."}


@extend_schema(responses=OpenApiTypes.OBJECT)
@api_view(["GET", "POST"])
@authentication_classes([])
@permission_classes([])
def paiement_webhook(request):
    """
    Webhook Faso Arzeka (GET ou POST) avec ?order=<mappedOrderId>, sans session ni CSRF (appel serveur à serveur).
    On NE FAIT PAS confiance à l'appel : le statut est revérifié auprès d'Arzeka (check_payment). Idempotent.
    """
    ref = request.query_params.get("order") or request.data.get("order")
    if not ref or len(ref) > 50:
        return Response({"status": "ignored"}, status=400)
    c = db.query_one("SELECT * FROM commandes WHERE reference_paiement = ?", [ref])
    if not c:
        return Response({"status": "unknown_order"})
    try:
        etat, _ = payments.verifier_commande(c)
    except payments.PaiementIndisponible:
        return Response({"status": "received", "verified": False})
    return Response({"status": "received", "etat": etat})


# ============================ Messagerie (client) ============================


def envoyer_message(conv_id, type_, exp_id, message):
    m = s(message)
    if not m:
        return False
    db.execute("INSERT INTO messages (conversation_id, expediteur_type, expediteur_id, message) VALUES (?,?,?,?)", [conv_id, type_, exp_id, m])
    db.execute("UPDATE conversations SET derniere_activite = CURRENT_TIMESTAMP WHERE id = ?", [conv_id])
    return True


def get_messages(conv_id):
    return db.query(
        "SELECT m.*, CASE WHEN m.expediteur_type = 'client' THEN u.nom WHEN m.expediteur_type = 'vendeur' THEN a.nom END AS expediteur_nom "
        "FROM messages m LEFT JOIN utilisateurs u ON m.expediteur_type = 'client' AND m.expediteur_id = u.id "
        "LEFT JOIN admins a ON m.expediteur_type = 'vendeur' AND m.expediteur_id = a.id WHERE m.conversation_id = ? ORDER BY m.date_envoi ASC, m.id ASC", [conv_id])


def marquer_lus(conv_id, lecteur):
    db.execute("UPDATE messages SET lu = 1, date_lecture = CURRENT_TIMESTAMP WHERE conversation_id = ? AND expediteur_type = ? AND lu = 0",
               [conv_id, "vendeur" if lecteur == "client" else "client"])


def _notifier_vendeur(conv, user, texte):
    creer_notification(conv["admin_id"], "message", "Nouveau message", f"{user['prenom']} {user['nom']} : {texte[:100]}", f"/admin/messagerie/{conv['id']}", "medium")


@api("GET", "POST", auth="user")
def conversations(request):
    uid = request.user_row["id"]
    if request.method == "GET":
        statut = request.GET.get("statut") if request.GET.get("statut") in ("ouvert", "ferme", "tous") else "ouvert"
        sql = ("SELECT c.id, c.sujet, c.produit_id, c.admin_id, c.statut, c.derniere_activite, a.nom AS vendeur_nom, a.email AS vendeur_email, "
               "a.telephone AS vendeur_telephone, a.boutique AS vendeur_boutique, p.nom AS produit_nom, p.image AS produit_image, "
               "(SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id AND m.expediteur_type = 'vendeur' AND m.lu = 0) AS messages_non_lus, "
               "(SELECT m.message FROM messages m WHERE m.conversation_id = c.id ORDER BY m.date_envoi DESC, m.id DESC LIMIT 1) AS dernier_message "
               "FROM conversations c LEFT JOIN admins a ON c.admin_id = a.id LEFT JOIN produits p ON c.produit_id = p.id WHERE c.utilisateur_id = ?")
        params = [uid]
        if statut != "tous":
            sql += " AND c.statut = ?"; params.append(statut)
        rows = db.query(sql + " ORDER BY c.derniere_activite DESC, c.id DESC", params)
        return {"conversations": rows, "nb_non_lus": sum(int(r["messages_non_lus"]) for r in rows)}
    b = body(request)
    pid, sujet, message = to_int(b.get("produit_id")), s(b.get("sujet")), s(b.get("message"))
    produit = db.query_one("SELECT id, admin_id FROM produits WHERE id = ?", [pid])
    if not produit:
        raise HttpError(404, "Produit introuvable")
    admin_id = to_int(b.get("admin_id")) or produit["admin_id"]
    if not admin_id:
        raise HttpError(400, "Aucun vendeur associé à ce produit.")
    if not sujet or not message:
        raise HttpError(400, "Veuillez remplir tous les champs.")
    conv = db.query_one("SELECT id, admin_id FROM conversations WHERE utilisateur_id = ? AND admin_id = ? AND statut = 'ouvert' AND produit_id = ? LIMIT 1", [uid, admin_id, pid])
    if not conv:
        cid = db.execute("INSERT INTO conversations (utilisateur_id, admin_id, produit_id, sujet) VALUES (?,?,?,?)", [uid, admin_id, pid, sujet]).insert_id
        conv = {"id": cid, "admin_id": admin_id}
    envoyer_message(conv["id"], "client", uid, message)
    _notifier_vendeur(conv, request.user_row, message)
    return {"success": True, "conversation_id": conv["id"]}, 201


def _conversation_client(cid, uid):
    c = db.query_one("SELECT c.*, a.nom AS vendeur_nom, a.email AS vendeur_email, a.boutique AS boutique_nom, a.telephone AS vendeur_telephone, "
                     "p.nom AS produit_nom, p.image AS produit_image FROM conversations c LEFT JOIN admins a ON c.admin_id = a.id "
                     "LEFT JOIN produits p ON c.produit_id = p.id WHERE c.id = ?", [cid])
    if not c:
        raise HttpError(404, "Conversation introuvable")
    if c["utilisateur_id"] != uid:
        raise HttpError(403, "Accès non autorisé")
    return c


@api("GET", auth="user")
def conversation_detail(request, pk):
    c = _conversation_client(pk, request.user_row["id"])
    marquer_lus(c["id"], "client")
    return {"conversation": c, "messages": get_messages(c["id"])}


@api("POST", auth="user")
def conversation_envoyer(request, pk):
    c = _conversation_client(pk, request.user_row["id"])
    m = s(body(request).get("message"))
    if not m:
        raise HttpError(400, "Le message ne peut pas être vide.")
    envoyer_message(c["id"], "client", request.user_row["id"], m)
    _notifier_vendeur(c, request.user_row, m)
    return {"success": True, "messages": get_messages(c["id"])}
