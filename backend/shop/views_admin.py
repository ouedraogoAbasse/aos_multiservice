"""Espace vendeur / super administrateur."""
import os
import secrets

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password

from . import db
from .helpers import (charger_pdf, STATUTS_COMMANDE, image_url, is_8digits, is_email, valider_numeros, with_image)
from .api import api
from .http import HttpError, body, files, public, s, throttle, to_int
from .serializers import (LivreurSerializer, LoginSerializer, ProduitSerializer, VendeurSerializer, valider)
from .views_public import envoyer_message, get_messages, marquer_lus

SQL_STATS_ADMIN = """SELECT a.id AS admin_id, a.nom AS admin_nom, a.email, a.boutique, a.telephone, a.commission, a.actif, a.role,
    a.numero_orange_money, a.numero_moov_money, a.numero_coris_money,
    (SELECT COUNT(*) FROM produits p WHERE p.admin_id = a.id) AS nb_produits,
    (SELECT COUNT(DISTINCT ca.commande_id) FROM commandes_admins ca WHERE ca.admin_id = a.id) AS nb_commandes,
    (SELECT COALESCE(SUM(ca.total),0) FROM commandes_admins ca WHERE ca.admin_id = a.id AND ca.statut != 'annulee') AS chiffre_affaires,
    (SELECT COALESCE(SUM(ca.commission_admin),0) FROM commandes_admins ca WHERE ca.admin_id = a.id AND ca.statut != 'annulee') AS total_commissions
  FROM admins a"""


def messages_non_lus_admin(request):
    if request.is_super:
        return db.scalar("SELECT COUNT(*) FROM messages WHERE expediteur_type = 'client' AND lu = 0")
    return db.scalar("SELECT COUNT(*) FROM messages m JOIN conversations c ON m.conversation_id = c.id "
                     "WHERE c.admin_id = ? AND m.expediteur_type = 'client' AND m.lu = 0", [request.admin_row["id"]])


# ---------------- Authentification ----------------

@api("POST", body=LoginSerializer)
def auth_login(request):
    throttle(request, "admin-login")
    d = valider(LoginSerializer, request)
    email, mdp = d["email"], d["mot_de_passe"]
    a = db.query_one("SELECT * FROM admins WHERE email = ?", [email])
    if not a or not check_password(mdp, a["mot_de_passe"]):
        raise HttpError(401, "Email ou mot de passe incorrect.")
    if a["role"] != "super_admin" and a["actif"] == 0:
        raise HttpError(403, "Votre compte vendeur est désactivé.")
    request.session.cycle_key()
    request.session["admin_id"] = a["id"]
    return {"success": True, "admin": public(a)}


@api("POST")
def auth_logout(request):
    request.session.pop("admin_id", None)
    return {"success": True}


@api("GET", csrf_cookie=True)
def auth_me(request):
    if not request.admin_row:
        return {"admin": None, "est_super_admin": False, "messages_non_lus": 0, "notifications_non_lues": 0}
    return {"admin": public(request.admin_row), "est_super_admin": request.is_super,
            "messages_non_lus": int(messages_non_lus_admin(request)),
            "notifications_non_lues": int(db.scalar("SELECT COUNT(*) FROM notifications WHERE admin_id = ? AND lu = 0", [request.admin_row["id"]]))}


# ---------------- Dashboard ----------------

@api("GET", auth="admin")
def dashboard(request):
    sup, me = request.is_super, request.admin_row
    i = me["id"]
    sc = db.scalar
    data = {
        "admin": public(me), "est_super_admin": sup,
        "nb_utilisateurs": sc("SELECT COUNT(*) FROM utilisateurs"),
        "nb_produits": sc("SELECT COUNT(*) FROM produits") if sup else sc("SELECT COUNT(*) FROM produits WHERE admin_id = ?", [i]),
        "nb_commandes": sc("SELECT COUNT(*) FROM commandes") if sup else sc("SELECT COUNT(DISTINCT commande_id) FROM commandes_admins WHERE admin_id = ?", [i]),
        "chiffre_affaires": sc("SELECT COALESCE(SUM(total),0) FROM commandes WHERE statut != 'annulee'") if sup
        else sc("SELECT COALESCE(SUM(total),0) FROM commandes_admins WHERE admin_id = ? AND statut != 'annulee'", [i]),
        "dernieres_commandes": db.query(
            "SELECT c.*, u.nom AS client_nom, u.email AS client_email, COUNT(dc.id) AS nb_articles FROM commandes c "
            "JOIN utilisateurs u ON c.utilisateur_id = u.id LEFT JOIN details_commande dc ON c.id = dc.commande_id "
            "GROUP BY c.id ORDER BY c.date_commande DESC, c.id DESC LIMIT 10") if sup else db.query(
            "SELECT c.id AS commande_id, c.id, c.date_commande, c.statut_paiement, c.total AS total_commande, SUM(ca.total) AS total, SUM(ca.commission_admin) AS commission_admin, "
            "MIN(ca.statut) AS statut, u.nom AS client_nom, u.email AS client_email FROM commandes_admins ca "
            "JOIN commandes c ON ca.commande_id = c.id JOIN utilisateurs u ON c.utilisateur_id = u.id WHERE ca.admin_id = ? "
            "GROUP BY c.id, c.date_commande, c.total, u.nom, u.email ORDER BY c.date_commande DESC, c.id DESC LIMIT 10", [i]),
        "messages_non_lus": int(messages_non_lus_admin(request)),
        "notifications": db.query("SELECT * FROM notifications WHERE admin_id = ? AND lu = 0 ORDER BY importance DESC, date_creation DESC LIMIT 5", [i]),
    }
    if not sup:
        data["commissions"] = sc("SELECT COALESCE(SUM(commission_admin),0) FROM commandes_admins WHERE admin_id = ? AND statut != 'annulee'", [i])
        data["taux_commission"] = me["commission"]
    else:
        data["tous_admins"] = [public(a) for a in db.query("SELECT * FROM admins ORDER BY nom")]
        data["stats_admins"] = db.query(f"{SQL_STATS_ADMIN} WHERE a.role = 'vendeur' ORDER BY a.nom")
    return data


# ---------------- Notifications ----------------

@api("GET", auth="admin")
def notifications(request):
    sql = "SELECT * FROM notifications WHERE admin_id = ?"
    if request.GET.get("non_lues"):
        sql += " AND lu = 0"
    sql += " ORDER BY importance DESC, date_creation DESC"
    if request.GET.get("limite"):
        sql += f" LIMIT {to_int(request.GET['limite'], 50)}"
    i = request.admin_row["id"]
    return {"notifications": db.query(sql, [i]), "nb_non_lues": db.scalar("SELECT COUNT(*) FROM notifications WHERE admin_id = ? AND lu = 0", [i])}


@api("GET", auth="admin")
def notifications_check(request):
    """Polling du toast : 'nouvelles' = non lues arrivées depuis le dernier appel de cet admin (mémorisé en session)."""
    i = request.admin_row["id"]
    since = request.session.get("notif_check")
    total = db.scalar("SELECT COUNT(*) FROM notifications WHERE admin_id = ? AND lu = 0", [i])
    derniere = db.query_one("SELECT * FROM notifications WHERE admin_id = ? AND lu = 0 AND date_creation > datetime(CURRENT_TIMESTAMP, '-1 minute') "
                            "ORDER BY date_creation DESC LIMIT 1", [i])
    nouvelles = db.scalar("SELECT COUNT(*) FROM notifications WHERE admin_id = ? AND lu = 0 AND date_creation > ?", [i, since]) if since else 0
    request.session["notif_check"] = db.scalar("SELECT CURRENT_TIMESTAMP", default="")
    return {"total": total, "nouvelles": nouvelles, "derniere": derniere}


@api("POST", auth="admin")
def notifications_lire_toutes(request):
    db.execute("UPDATE notifications SET lu = 1, date_lecture = CURRENT_TIMESTAMP WHERE admin_id = ? AND lu = 0", [request.admin_row["id"]])
    return {"success": True}


@api("POST", auth="admin")
def notification_lire(request, pk):
    db.execute("UPDATE notifications SET lu = 1, date_lecture = CURRENT_TIMESTAMP WHERE id = ? AND admin_id = ?", [pk, request.admin_row["id"]])
    return {"success": True}


@api("DELETE", auth="admin")
def notification_supprimer(request, pk):
    db.execute("DELETE FROM notifications WHERE id = ? AND admin_id = ?", [pk, request.admin_row["id"]])
    return {"success": True}


# ---------------- Produits ----------------

EXT = {"jpg", "jpeg", "png", "gif", "webp"}


def _supprimer_image(nom):
    if not nom:
        return
    try:
        f = settings.UPLOADS_DIR / os.path.basename(nom)
        if f.exists():
            f.unlink()
    except OSError:
        pass


def _sauver_image(request):
    f = files(request).get("image")
    if not f:
        return None
    ext = os.path.splitext(f.name)[1].lstrip(".").lower()
    if ext not in EXT or not (f.content_type or "").startswith("image/"):
        raise HttpError(400, "Format d'image non autorisé (jpg, png, gif, webp).")
    if f.size > 5 * 1024 * 1024:
        raise HttpError(400, "L'image est trop volumineuse (max 5 Mo).")
    nom = f"{secrets.token_hex(7)}.{ext}"
    with open(settings.UPLOADS_DIR / nom, "wb") as out:
        for chunk in f.chunks():
            out.write(chunk)
    return nom


def _peut_modifier(request, pid):
    p = db.query_one("SELECT * FROM produits WHERE id = ?", [pid])
    if not p:
        raise HttpError(404, "Produit introuvable.")
    if not request.is_super and p["admin_id"] != request.admin_row["id"]:
        raise HttpError(403, "Vous n'avez pas les permissions pour modifier ce produit.")
    return p


def _lire_produit(request):
    d = valider(ProduitSerializer, request)
    return {k: d[k] for k in ("nom", "description", "prix", "stock", "categorie_id", "marque", "promo", "pourcentage_promo")}


@api("GET", auth="admin")
def categories(request):
    return db.query("SELECT * FROM categories ORDER BY nom")


@api("GET", "POST", auth="admin", body=ProduitSerializer)
def produits(request):
    if request.method == "POST":
        img = None
        try:
            d = _lire_produit(request)
            img = _sauver_image(request)
            db.execute("INSERT INTO produits (admin_id, nom, description, prix, stock, categorie_id, marque, image, promo, pourcentage_promo) VALUES (?,?,?,?,?,?,?,?,?,?)",
                       [request.admin_row["id"], d["nom"], d["description"], d["prix"], d["stock"], d["categorie_id"], d["marque"], img, d["promo"], d["pourcentage_promo"]])
        except Exception:
            _supprimer_image(img)
            raise
        return {"success": True, "message": "Produit ajouté avec succès !"}, 201
    if request.is_super:
        rows = db.query("SELECT p.*, c.nom AS categorie_nom, a.nom AS vendeur_nom, a.boutique AS vendeur_boutique FROM produits p "
                        "LEFT JOIN categories c ON p.categorie_id = c.id LEFT JOIN admins a ON p.admin_id = a.id ORDER BY p.id DESC")
    else:
        rows = db.query("SELECT p.*, c.nom AS categorie_nom FROM produits p LEFT JOIN categories c ON p.categorie_id = c.id WHERE p.admin_id = ? ORDER BY p.id DESC", [request.admin_row["id"]])
    return {"produits": [with_image(p) for p in rows], "categories": db.query("SELECT * FROM categories ORDER BY nom"), "nb_produits": len(rows)}


@api("GET", "PUT", "DELETE", auth="admin", body=ProduitSerializer)
def produit(request, pk):
    p = _peut_modifier(request, pk)
    if request.method == "GET":
        return with_image(p)
    if request.method == "DELETE":
        db.execute("DELETE FROM produits WHERE id = ?", [p["id"]])
        _supprimer_image(p["image"])
        return {"success": True, "message": "Produit supprimé avec succès !"}
    img = None
    try:
        d = _lire_produit(request)
        img = _sauver_image(request)
        db.execute("UPDATE produits SET nom=?, description=?, prix=?, stock=?, categorie_id=?, marque=?, image=?, promo=?, pourcentage_promo=? WHERE id=?",
                   [d["nom"], d["description"], d["prix"], d["stock"], d["categorie_id"], d["marque"], img or p["image"], d["promo"], d["pourcentage_promo"], p["id"]])
    except Exception:
        _supprimer_image(img)
        raise
    if img and p["image"]:
        _supprimer_image(p["image"])
    return {"success": True, "message": "Produit modifié avec succès !"}


# ---------------- Commandes ----------------

def _charger_commande(request, cid):
    sql = ("SELECT c.*, u.nom AS client_nom, u.email AS client_email, u.telephone AS client_tel, u.telephone FROM commandes c "
           "JOIN utilisateurs u ON c.utilisateur_id = u.id")
    if request.is_super:
        c = db.query_one(f"{sql} WHERE c.id = ?", [cid])
    else:
        c = db.query_one(f"{sql} WHERE c.id = ? AND EXISTS (SELECT 1 FROM commandes_admins ca WHERE ca.commande_id = c.id AND ca.admin_id = ?)", [cid, request.admin_row["id"]])
    if not c:
        raise HttpError(404, "Commande introuvable ou accès non autorisé.")
    return c


@api("GET", auth="admin")
def commandes(request):
    g = request.GET
    search, statut, dd, df = s(g.get("search")), s(g.get("statut")), s(g.get("date_debut")), s(g.get("date_fin"))
    where, params = [], []
    sc = db.scalar
    if request.is_super:
        if search:
            where.append("(u.nom LIKE ? OR u.email LIKE ? OR c.id = ?)"); params += [f"%{search}%", f"%{search}%", to_int(search, -1)]
        if statut:
            where.append("c.statut = ?"); params.append(statut)
        if dd:
            where.append("date(c.date_commande) >= ?"); params.append(dd)
        if df:
            where.append("date(c.date_commande) <= ?"); params.append(df)
        rows = db.query("SELECT c.*, u.nom AS client_nom, u.email AS client_email, l.nom AS livreur_nom FROM commandes c "
                        "JOIN utilisateurs u ON c.utilisateur_id = u.id LEFT JOIN livreurs l ON c.livreur_id = l.id "
                        f"{'WHERE ' + ' AND '.join(where) if where else ''} ORDER BY c.date_commande DESC, c.id DESC", params)
        stats = {"total_commandes": sc("SELECT COUNT(*) FROM commandes"),
                 "ca_total": sc("SELECT COALESCE(SUM(total),0) FROM commandes WHERE statut != 'annulee'"),
                 "en_attente": sc("SELECT COUNT(*) FROM commandes WHERE statut = 'en_attente'"),
                 "livrees": sc("SELECT COUNT(*) FROM commandes WHERE statut = 'livree'"),
                 "aujourdhui": sc("SELECT COUNT(*) FROM commandes WHERE date(date_commande) = date(CURRENT_TIMESTAMP)")}
    else:
        i = request.admin_row["id"]
        where.append("ca.admin_id = ?"); params.append(i)
        if search:
            where.append("(u.nom LIKE ? OR u.email LIKE ? OR ca.commande_id = ?)"); params += [f"%{search}%", f"%{search}%", to_int(search, -1)]
        if statut:
            where.append("ca.statut = ?"); params.append(statut)
        if dd:
            where.append("date(c.date_commande) >= ?"); params.append(dd)
        if df:
            where.append("date(c.date_commande) <= ?"); params.append(df)
        rows = db.query("SELECT ca.commande_id, ca.commande_id AS id, ca.admin_id, SUM(ca.commission_admin) AS commission_admin, MIN(ca.statut) AS statut, "
                        "MIN(ca.date_creation) AS date_creation, c.total, SUM(ca.total) AS total_vendeur, c.date_commande, c.adresse_livraison, c.code_postal, c.ville, "
                        "c.mode_paiement, c.statut_paiement, u.nom AS client_nom, u.email AS client_email, l.nom AS livreur_nom "
                        "FROM commandes_admins ca JOIN commandes c ON ca.commande_id = c.id JOIN utilisateurs u ON c.utilisateur_id = u.id "
                        f"LEFT JOIN livreurs l ON c.livreur_id = l.id WHERE {' AND '.join(where)} "
                        "GROUP BY ca.commande_id, ca.admin_id, c.total, c.date_commande, c.adresse_livraison, c.code_postal, c.ville, c.mode_paiement, c.statut_paiement, u.nom, u.email, l.nom "
                        "ORDER BY c.date_commande DESC, ca.commande_id DESC", params)
        stats = {"total_commandes": sc("SELECT COUNT(DISTINCT commande_id) FROM commandes_admins WHERE admin_id = ?", [i]),
                 "ca_total": sc("SELECT COALESCE(SUM(total),0) FROM commandes_admins WHERE admin_id = ? AND statut != 'annulee'", [i]),
                 "en_attente": sc("SELECT COUNT(DISTINCT commande_id) FROM commandes_admins WHERE admin_id = ? AND statut = 'en_attente'", [i]),
                 "livrees": sc("SELECT COUNT(DISTINCT commande_id) FROM commandes_admins WHERE admin_id = ? AND statut = 'livree'", [i]),
                 "aujourdhui": sc("SELECT COUNT(DISTINCT commande_id) FROM commandes_admins WHERE admin_id = ? AND date(date_creation) = date(CURRENT_TIMESTAMP)", [i]),
                 "commissions": sc("SELECT COALESCE(SUM(commission_admin),0) FROM commandes_admins WHERE admin_id = ? AND statut != 'annulee'", [i])}
    return {"commandes": rows, "stats": stats}


@api("GET", "DELETE", auth="admin")
def commande(request, pk):
    if request.method == "DELETE":
        if not request.is_super:
            raise HttpError(403, "Accès réservé au super administrateur.", code="FORBIDDEN")
        with db.atomic():
            db.execute("DELETE FROM details_commande WHERE commande_id = ?", [pk])
            db.execute("DELETE FROM commandes_admins WHERE commande_id = ?", [pk])
            db.execute("DELETE FROM commandes WHERE id = ?", [pk])
        return {"success": True, "message": "Commande supprimée avec succès !"}
    c = _charger_commande(request, pk)
    base = ("SELECT dc.*, p.nom AS produit_nom, p.image AS produit_image, p.admin_id, a.nom AS vendeur_nom FROM details_commande dc "
            "JOIN produits p ON dc.produit_id = p.id LEFT JOIN admins a ON p.admin_id = a.id WHERE dc.commande_id = ?")
    rows = db.query(base, [pk]) if request.is_super else db.query(f"{base} AND p.admin_id = ?", [pk, request.admin_row["id"]])
    details = [{**d, "image_url": image_url(d["produit_image"])} for d in rows]
    subtotal = sum(d["quantite"] * d["prix_unitaire"] for d in details)
    return {"commande": c, "details": details, "est_super_admin": request.is_super, "subtotal": subtotal,
            "commission_vendeur": 0 if request.is_super else subtotal * 0.10,
            "livreurs_actifs": db.query("SELECT * FROM livreurs WHERE actif = 1 ORDER BY nom"),
            "livreur_assigne": db.query_one("SELECT * FROM livreurs WHERE id = ?", [c["livreur_id"]]) if c["livreur_id"] else None}


@api("PUT", auth="admin")
def commande_statut(request, pk):
    statut = s(body(request).get("statut"))
    if statut not in STATUTS_COMMANDE:
        raise HttpError(400, "Statut invalide.")
    _charger_commande(request, pk)
    with db.atomic():
        if request.is_super:
            db.execute("UPDATE commandes SET statut = ? WHERE id = ?", [statut, pk])
            db.execute("UPDATE commandes_admins SET statut = ? WHERE commande_id = ?", [statut, pk])
        else:
            db.execute("UPDATE commandes_admins SET statut = ? WHERE commande_id = ? AND admin_id = ?", [statut, pk, request.admin_row["id"]])
    return {"success": True, "message": "Statut de la commande mis à jour avec succès !"}


@api("PUT", auth="super")
def commande_livreur(request, pk):
    lid = to_int(body(request).get("livreur_id"))
    if not lid:
        db.execute("UPDATE commandes SET livreur_id = NULL, date_assignation_livreur = NULL WHERE id = ?", [pk])
        return {"success": True, "message": "Livreur retiré de la commande."}
    if not db.query_one("SELECT id FROM livreurs WHERE id = ?", [lid]):
        raise HttpError(404, "Livreur introuvable.")
    db.execute("UPDATE commandes SET livreur_id = ?, date_assignation_livreur = CURRENT_TIMESTAMP WHERE id = ?", [lid, pk])
    return {"success": True, "message": "Livreur assigné avec succès !"}


@api("GET", auth="admin")
def commande_recu(request, pk):
    c = _charger_commande(request, pk)
    base = ("SELECT dc.*, p.nom, p.marque, p.image, p.admin_id, a.nom AS vendeur_nom, a.email AS vendeur_email, a.telephone AS vendeur_tel, a.boutique AS vendeur_boutique "
            "FROM details_commande dc JOIN produits p ON dc.produit_id = p.id LEFT JOIN admins a ON p.admin_id = a.id WHERE dc.commande_id = ?")
    rows = db.query(f"{base} ORDER BY a.id, p.nom", [pk]) if request.is_super else db.query(f"{base} AND p.admin_id = ? ORDER BY p.nom", [pk, request.admin_row["id"]])
    if not rows:
        raise HttpError(404, "Aucun produit trouvé pour cette commande.")
    return charger_pdf()(c, rows, "super_admin" if request.is_super else "vendeur", request.admin_row["nom"], request.admin_row["id"])


# ---------------- Vendeurs (super admin) ----------------

def _lire_vendeur(request, creation):
    d = valider(VendeurSerializer, request, creation=creation)
    n = {"orange": d["numero_orange_money"] or None, "moov": d["numero_moov_money"] or None, "coris": d["numero_coris_money"] or None}
    return {"nom": d["nom"], "email": d["email"], "boutique": d["boutique"], "telephone": d["telephone"],
            "commission": d["commission"], "mdp": d["mot_de_passe"], "n": n}


@api("GET", "POST", auth="super", body=VendeurSerializer)
def vendeurs(request):
    if request.method == "POST":
        v = _lire_vendeur(request, True)
        if db.query_one("SELECT id FROM admins WHERE email = ?", [v["email"]]):
            raise HttpError(409, "Cet email est déjà utilisé.")
        db.execute("INSERT INTO admins (nom, email, mot_de_passe, role, boutique, telephone, commission, numero_orange_money, numero_moov_money, numero_coris_money) "
                   "VALUES (?,?,?, 'vendeur', ?,?,?,?,?,?)", [v["nom"], v["email"], make_password(v["mdp"]), v["boutique"], v["telephone"], v["commission"], v["n"]["orange"], v["n"]["moov"], v["n"]["coris"]])
        return {"success": True, "message": f"Vendeur ajouté avec succès ! Email: {v['email']}"}, 201
    return db.query(f"{SQL_STATS_ADMIN} WHERE a.role = 'vendeur' ORDER BY a.nom")


@api("GET", "PUT", "DELETE", auth="super", body=VendeurSerializer)
def vendeur(request, pk):
    if request.method == "GET":
        a = db.query_one("SELECT * FROM admins WHERE id = ? AND role = 'vendeur'", [pk])
        if not a:
            raise HttpError(404, "Vendeur introuvable.")
        return public(a)
    if request.method == "DELETE":
        n = db.scalar("SELECT COUNT(*) FROM produits WHERE admin_id = ?", [pk])
        if n > 0:
            raise HttpError(400, f"Impossible de supprimer ce vendeur car il a {n} produit(s) associé(s). Désactivez-le plutôt.")
        db.execute("DELETE FROM admins WHERE id = ? AND role = 'vendeur'", [pk])
        return {"success": True, "message": "Vendeur supprimé avec succès !"}
    v = _lire_vendeur(request, False)
    if db.query_one("SELECT id FROM admins WHERE email = ? AND id != ?", [v["email"], pk]):
        raise HttpError(409, "Cet email est déjà utilisé.")
    sets = "nom=?, email=?, boutique=?, telephone=?, commission=?, numero_orange_money=?, numero_moov_money=?, numero_coris_money=?"
    vals = [v["nom"], v["email"], v["boutique"], v["telephone"], v["commission"], v["n"]["orange"], v["n"]["moov"], v["n"]["coris"]]
    if v["mdp"]:
        db.execute(f"UPDATE admins SET {sets}, mot_de_passe=? WHERE id=? AND role='vendeur'", vals + [make_password(v["mdp"]), pk])
    else:
        db.execute(f"UPDATE admins SET {sets} WHERE id=? AND role='vendeur'", vals + [pk])
    return {"success": True, "message": "Vendeur modifié avec succès !"}


@api("POST", auth="super")
def vendeur_toggle(request, pk):
    db.execute("UPDATE admins SET actif = 1 - actif WHERE id = ? AND role = 'vendeur'", [pk])
    return {"success": True, "message": "Statut du vendeur modifié avec succès !"}


# ---------------- Utilisateurs ----------------

@api("GET", auth="admin")
def utilisateurs(request):
    search, statut = s(request.GET.get("search")), s(request.GET.get("statut"))
    where, params = [], []
    if search:
        where.append("(u.nom LIKE ? OR u.email LIKE ?)"); params += [f"%{search}%", f"%{search}%"]
    if statut:
        where.append("u.statut = ?"); params.append(statut)
    rows = db.query("SELECT u.id, u.nom, u.prenom, u.email, u.telephone, u.adresse, u.ville, u.code_postal, u.statut, u.date_inscription, "
                    "COUNT(DISTINCT c.id) AS nb_commandes, COALESCE(SUM(c.total),0) AS total_achats FROM utilisateurs u LEFT JOIN commandes c ON u.id = c.utilisateur_id "
                    f"{'WHERE ' + ' AND '.join(where) if where else ''} GROUP BY u.id ORDER BY u.date_inscription DESC, u.id DESC", params)
    sc = db.scalar
    return {"utilisateurs": rows, "stats": {
        "total": sc("SELECT COUNT(*) FROM utilisateurs"), "actifs": sc("SELECT COUNT(*) FROM utilisateurs WHERE statut = 'actif'"),
        "bloques": sc("SELECT COUNT(*) FROM utilisateurs WHERE statut = 'bloqué'"),
        "nouveaux_aujourdhui": sc("SELECT COUNT(*) FROM utilisateurs WHERE date(date_inscription) = date(CURRENT_TIMESTAMP)")}}


@api("GET", "DELETE", auth="admin")
def utilisateur(request, pk):
    if request.method == "DELETE":
        if db.scalar("SELECT COUNT(*) FROM commandes WHERE utilisateur_id = ?", [pk]):
            raise HttpError(400, "Impossible de supprimer cet utilisateur car il a des commandes en cours.")
        db.execute("DELETE FROM panier WHERE utilisateur_id = ?", [pk])
        db.execute("DELETE FROM utilisateurs WHERE id = ?", [pk])
        return {"success": True, "message": "Utilisateur supprimé avec succès !"}
    u = db.query_one("SELECT * FROM utilisateurs WHERE id = ?", [pk])
    if not u:
        raise HttpError(404, "Utilisateur introuvable.")
    cmds = db.query("SELECT * FROM commandes WHERE utilisateur_id = ? ORDER BY date_commande DESC, id DESC", [pk])
    total = db.scalar("SELECT COALESCE(SUM(total),0) FROM commandes WHERE utilisateur_id = ? AND statut != 'annulee'", [pk])
    return {"utilisateur": public(u), "commandes": cmds, "nb_commandes": len(cmds), "total_achats": total,
            "articles_panier": db.scalar("SELECT COUNT(*) FROM panier WHERE utilisateur_id = ?", [pk]),
            "moyenne_commande": total / len(cmds) if cmds else 0}


@api("POST", auth="admin")
def utilisateur_statut(request, pk):
    action = body(request).get("action")
    if action not in ("bloquer", "debloquer"):
        raise HttpError(400, "Action invalide.")
    bloquer = action == "bloquer"
    db.execute("UPDATE utilisateurs SET statut = ? WHERE id = ?", ["bloqué" if bloquer else "actif", pk])
    return {"success": True, "message": "Utilisateur bloqué avec succès !" if bloquer else "Utilisateur débloqué avec succès !"}


# ---------------- Livreurs ----------------

def _lire_livreur(request):
    d = valider(LivreurSerializer, request)
    return [d["nom"], d["telephone"], d["zone_livraison"], d["vehicule"]]


@api("GET", "POST", auth="super", body=LivreurSerializer)
def livreurs(request):
    if request.method == "POST":
        db.execute("INSERT INTO livreurs (nom, telephone, zone_livraison, vehicule) VALUES (?,?,?,?)", _lire_livreur(request))
        return {"success": True, "message": "Livreur ajouté avec succès !"}, 201
    return db.query("SELECT * FROM livreurs ORDER BY date_ajout DESC, id DESC")


@api("PUT", "DELETE", auth="super", body=LivreurSerializer)
def livreur(request, pk):
    if request.method == "DELETE":
        db.execute("UPDATE commandes SET livreur_id = NULL, date_assignation_livreur = NULL WHERE livreur_id = ?", [pk])
        db.execute("DELETE FROM livreurs WHERE id = ?", [pk])
        return {"success": True, "message": "Livreur supprimé avec succès !"}
    db.execute("UPDATE livreurs SET nom=?, telephone=?, zone_livraison=?, vehicule=? WHERE id=?", _lire_livreur(request) + [pk])
    return {"success": True, "message": "Livreur modifié avec succès !"}


@api("POST", auth="super")
def livreur_toggle(request, pk):
    db.execute("UPDATE livreurs SET actif = 1 - actif WHERE id = ?", [pk])
    return {"success": True, "message": "Statut du livreur modifié avec succès !"}


# ---------------- Profil, commissions, numéros ----------------

@api("GET", auth="admin")
def profil(request):
    i = request.admin_row["id"]
    stats = db.query_one(f"{SQL_STATS_ADMIN} WHERE a.id = ?", [i])
    mens = db.query("SELECT strftime('%Y-%m', date_creation) AS mois, COUNT(*) AS nb_commandes, SUM(total) AS ca, SUM(commission_admin) AS commissions "
                    "FROM commandes_admins WHERE admin_id = ? GROUP BY strftime('%Y-%m', date_creation) ORDER BY mois DESC LIMIT 12", [i])
    top = [with_image(p) for p in db.query("SELECT p.id, p.nom, p.image, p.prix, COUNT(ca.id) AS nb_ventes, SUM(ca.quantite) AS quantite_totale, SUM(ca.total) AS ca_total "
                                            "FROM commandes_admins ca JOIN produits p ON ca.produit_id = p.id WHERE ca.admin_id = ? GROUP BY p.id, p.nom, p.image, p.prix ORDER BY nb_ventes DESC LIMIT 5", [i])]
    stats_mois = db.query_one("SELECT COUNT(*) AS nb_commandes, COALESCE(SUM(total),0) AS ca, COALESCE(SUM(commission_admin),0) AS commissions FROM commandes_admins "
                              "WHERE admin_id = ? AND strftime('%Y-%m', date_creation) = strftime('%Y-%m', 'now')", [i])
    rep = db.query("SELECT statut, COUNT(*) AS nb, SUM(total) AS montant FROM commandes_admins WHERE admin_id = ? GROUP BY statut", [i])
    faible = [with_image(p) for p in db.query("SELECT * FROM produits WHERE admin_id = ? AND stock < 5 AND stock > 0 ORDER BY stock ASC LIMIT 10", [i])]
    dern = db.query("SELECT c.id AS commande_id, c.id, c.date_commande, c.total AS total_commande, SUM(ca.total) AS total, MIN(ca.statut) AS statut, u.nom AS client_nom, u.email AS client_email "
                    "FROM commandes_admins ca JOIN commandes c ON ca.commande_id = c.id JOIN utilisateurs u ON c.utilisateur_id = u.id WHERE ca.admin_id = ? "
                    "GROUP BY c.id, c.date_commande, c.total, u.nom, u.email ORDER BY c.date_commande DESC, c.id DESC LIMIT 5", [i])
    t_ca = t_cmd = 0
    if len(mens) >= 2:
        a, b = mens[0], mens[1]
        if b["ca"] and b["ca"] > 0:
            t_ca = (a["ca"] - b["ca"]) / b["ca"] * 100
        if b["nb_commandes"] > 0:
            t_cmd = (a["nb_commandes"] - b["nb_commandes"]) / b["nb_commandes"] * 100
    return {"admin": public(request.admin_row), "stats": stats, "stats_mensuelles": mens, "top_produits": top, "stats_mois": stats_mois,
            "repartition_statuts": rep, "stock_faible": faible, "dernieres_commandes": dern, "tendance_ca": t_ca, "tendance_commandes": t_cmd}


@api("GET", auth="vendeur")
def commissions(request):
    i = request.admin_row["id"]
    mens = db.query("SELECT strftime('%Y-%m', date_creation) AS mois, COUNT(*) AS nb_commandes, SUM(total) AS ca_total, SUM(commission_admin) AS commission_total "
                    "FROM commandes_admins WHERE admin_id = ? AND statut != 'annulee' GROUP BY strftime('%Y-%m', date_creation) ORDER BY mois DESC LIMIT 12", [i])
    toutes = db.query("SELECT ca.commande_id, ca.date_creation, ca.total, ca.commission_admin, ca.statut, u.nom AS client_nom, u.email AS client_email "
                      "FROM commandes_admins ca LEFT JOIN commandes c ON ca.commande_id = c.id LEFT JOIN utilisateurs u ON c.utilisateur_id = u.id WHERE ca.admin_id = ? ORDER BY ca.date_creation DESC, ca.id DESC", [i])
    par = db.query("SELECT statut, COUNT(*) AS nb, SUM(commission_admin) AS total_commission FROM commandes_admins WHERE admin_id = ? GROUP BY statut", [i])
    return {"stats_mensuelles": mens, "toutes_commissions": toutes,
            "total_commissions": db.scalar("SELECT COALESCE(SUM(commission_admin),0) FROM commandes_admins WHERE admin_id = ? AND statut != 'annulee'", [i]),
            "total_ca": db.scalar("SELECT COALESCE(SUM(total),0) FROM commandes_admins WHERE admin_id = ? AND statut != 'annulee'", [i]),
            "stats_par_statut": {r["statut"]: {k: v for k, v in r.items() if k != "statut"} for r in par}}


@api("GET", "PUT", auth="admin")
def mes_numeros(request):
    a = request.admin_row
    if request.method == "PUT":
        n = valider_numeros(body(request))
        if "error" in n:
            raise HttpError(400, n["error"])
        db.execute("UPDATE admins SET numero_orange_money=?, numero_moov_money=?, numero_coris_money=? WHERE id=?", [n["orange"], n["moov"], n["coris"], a["id"]])
        return {"success": True, "message": "Vos numéros de paiement ont été mis à jour avec succès !"}
    return {k: a[k] for k in ("numero_orange_money", "numero_moov_money", "numero_coris_money")}


# ---------------- Messagerie (vendeur / super admin) ----------------

MODELES = [
    {"id": 1, "titre": "Salutation", "texte": "Bonjour, merci pour votre intérêt pour nos produits. Comment puis-je vous aider ?"},
    {"id": 2, "titre": "Produit disponible", "texte": "Bonjour, oui ce produit est actuellement disponible en stock. Vous pouvez passer commande directement sur le site."},
    {"id": 3, "titre": "Produit indisponible", "texte": "Bonjour, ce produit est momentanément en rupture de stock. Je vous informerai dès son retour."},
    {"id": 4, "titre": "Modes de paiement", "texte": "Le paiement se fait en ligne et en toute sécurité via Faso Arzeka (Mobile Money et cartes) au moment de la commande."},
    {"id": 5, "titre": "Livraison", "texte": "La livraison est assurée par nos livreurs partenaires. Elle est gratuite pour les petites commandes et à 1 000 FCFA au-delà de 4 000 FCFA d'achat."},
    {"id": 6, "titre": "Remerciement", "texte": "Merci pour votre confiance ! N'hésitez pas à nous recontacter pour toute autre question."},
]


@api("GET", auth="admin")
def modeles(request):
    return MODELES


def _acces_conv(request, cid):
    c = db.query_one("SELECT c.*, u.nom AS client_nom, u.email AS client_email, u.telephone AS client_telephone, u.prenom AS client_prenom, u.adresse AS client_adresse, "
                     "p.prix AS produit_prix, p.nom AS produit_nom, p.image AS produit_image FROM conversations c LEFT JOIN utilisateurs u ON c.utilisateur_id = u.id "
                     "LEFT JOIN produits p ON c.produit_id = p.id WHERE c.id = ?", [cid])
    if not c:
        raise HttpError(404, "Conversation introuvable")
    if not request.is_super and c["admin_id"] != request.admin_row["id"]:
        raise HttpError(403, "Accès non autorisé")
    return c


@api("GET", auth="admin")
def conversations(request):
    st = request.GET.get("statut")
    statut = st if st in ("ouvert", "ferme", "tous") else ("tous" if request.is_super else "ouvert")
    where, params = [], []
    if not request.is_super:
        where.append("c.admin_id = ?"); params.append(request.admin_row["id"])
    if statut != "tous":
        where.append("c.statut = ?"); params.append(statut)
    rows = db.query("SELECT c.*, u.nom AS client_nom, u.email AS client_email, p.nom AS produit_nom, p.image AS produit_image, a.nom AS vendeur_nom, a.boutique AS vendeur_boutique, "
                    "(SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id AND m.expediteur_type = 'client' AND m.lu = 0) AS messages_non_lus, "
                    "(SELECT m.message FROM messages m WHERE m.conversation_id = c.id ORDER BY m.date_envoi DESC, m.id DESC LIMIT 1) AS dernier_message "
                    "FROM conversations c LEFT JOIN utilisateurs u ON c.utilisateur_id = u.id LEFT JOIN produits p ON c.produit_id = p.id LEFT JOIN admins a ON c.admin_id = a.id "
                    f"{'WHERE ' + ' AND '.join(where) if where else ''} ORDER BY c.derniere_activite DESC, c.id DESC", params)
    return {"conversations": rows, "messages_non_lus": sum(int(r["messages_non_lus"]) for r in rows)}


@api("GET", auth="admin")
def conversation(request, pk):
    c = _acces_conv(request, pk)
    marquer_lus(c["id"], "vendeur")
    return {"conversation": c, "messages": get_messages(c["id"])}


@api("POST", auth="admin")
def conversation_envoyer(request, pk):
    c = _acces_conv(request, pk)
    m = s(body(request).get("message"))
    if not m:
        raise HttpError(400, "Le message ne peut pas être vide.")
    envoyer_message(c["id"], "vendeur", request.admin_row["id"], m)
    return {"success": True, "messages": get_messages(c["id"])}


@api("POST", auth="admin")
def conversation_fermer(request, pk):
    c = _acces_conv(request, pk)
    db.execute("UPDATE conversations SET statut = 'ferme' WHERE id = ?", [c["id"]])
    return {"success": True}


@api("POST", auth="admin")
def conversation_rouvrir(request, pk):
    c = _acces_conv(request, pk)
    db.execute("UPDATE conversations SET statut = 'ouvert' WHERE id = ?", [c["id"]])
    return {"success": True}
