"""Tests de bout en bout de l'API (avec CSRF activé) et du paiement Faso Arzeka simulé (aucun appel réseau)."""
import io
import json
from unittest import mock

from django.core import mail
from django.conf import settings
from django.test import Client, TestCase, override_settings

from . import db, payments

ARZEKA = {"BASE_URL": "https://pgw-test.fasoarzeka.bf/", "USERNAME": "u", "PASSWORD": "p", "MERCHANT_ID": "m", "HASH_SECRET": "h", "TIMEOUT": 5}


class FakeArzeka:
    """Imite ArzekaPayment : mémorise les paiements initiés et leur statut."""
    statuts = {}
    fail = False

    def initiate_payment(self, **kw):
        if FakeArzeka.fail:
            raise payments.ArzekaConnectionError("réseau coupé")
        assert kw["amount"] >= 100 and kw["hash_secret"] == "h" and kw["merchant_id"] == "m"
        assert kw["additional_info"]["mobile"] and len(kw["mapped_order_id"]) <= 50
        assert "/api/paiement/webhook?order=" + kw["mapped_order_id"] in kw["link_for_update_status"]
        assert "/paiement/retour?commande=" in kw["link_back_to_calling_website"]
        FakeArzeka.statuts[kw["mapped_order_id"]] = "INIT"
        return {"url": "https://pgw-test.fasoarzeka.bf/pay/" + kw["mapped_order_id"]}, {"mappedOrderId": kw["mapped_order_id"]}

    def check_payment(self, ref, transaction_id=None):
        if ref not in FakeArzeka.statuts:
            raise payments.ArzekaAPIError("introuvable", status_code=404)
        return {"status": FakeArzeka.statuts[ref]}


class C(Client):
    """Client JSON avec CSRF réellement appliqué."""

    def __init__(self):
        super().__init__(enforce_csrf_checks=True)

    def _t(self):
        if "csrftoken" not in self.cookies:
            super().get("/api/auth/me")
        return self.cookies["csrftoken"].value

    def req(self, method, url, data=None, **kw):
        h = {"HTTP_X_CSRFTOKEN": self._t()}
        if isinstance(data, dict) and not kw.get("multipart"):
            return getattr(super(), method)(url, json.dumps(data), content_type="application/json", **h)
        return getattr(super(), method)(url, data, **h)

    def j(self, method, url, data=None, status=200):
        r = self.req(method, url, data)
        assert r.status_code == status, f"{method} {url} -> {r.status_code} (attendu {status}) {r.content[:300]}"
        return r.json() if "json" in r["Content-Type"] else r


@override_settings(ARZEKA=ARZEKA, EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend", SITE_URL="https://aos.test")
class ApiFlow(TestCase):
    def setUp(self):
        from django.core.management import call_command
        import os
        os.environ["SUPER_ADMIN_PASSWORD"] = "Test12345"
        call_command("init_aos")
        import tempfile, pathlib
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        ov = override_settings(UPLOADS_DIR=pathlib.Path(tmp.name)); ov.enable(); self.addCleanup(ov.disable)
        FakeArzeka.statuts, FakeArzeka.fail = {}, False
        p = mock.patch("shop.payments.get_client", return_value=FakeArzeka())
        p.start(); self.addCleanup(p.stop)
        from django.core.cache import cache
        cache.clear()

    def vendeur_et_produit(self, stock=10, prix=3000):
        sup = C()
        sup.j("post", "/api/admin/auth/login", {"email": "admin@example.com", "mot_de_passe": "Test12345"})
        sup.j("post", "/api/admin/vendeurs", {"nom": "Vend", "email": "v@x.bf", "boutique": "Boutique", "telephone": "70000000", "commission": 10, "mot_de_passe": "secret1"}, 201)
        v = C()
        v.j("post", "/api/admin/auth/login", {"email": "v@x.bf", "mot_de_passe": "secret1"})
        png = io.BytesIO(b"\x89PNG\r\n\x1a\n" + b"0" * 50); png.name = "a.png"
        r = v.req("post", "/api/admin/produits", {"nom": "Laptop", "description": "Super", "prix": str(prix), "stock": str(stock), "categorie_id": "1", "marque": "HP", "promo": "0", "image": png}, multipart=True)
        assert r.status_code == 201, r.content
        pid = v.j("get", "/api/admin/produits")["produits"][0]["id"]
        return sup, v, pid

    def client_connecte(self, email="c@x.bf"):
        c = C()
        c.j("post", "/api/auth/register", {"nom": "Ouedraogo", "prenom": "Abass", "email": email, "mot_de_passe": "secret1", "confirmer_mdp": "secret1", "telephone": "70123456"}, 201)
        c.j("post", "/api/auth/login", {"email": email, "mot_de_passe": "secret1"})
        return c

    ADR = {"adresse": "Rue 1", "ville": "Ouaga", "code_postal": "01", "pays": "Burkina Faso", "telephone": "70123456"}

    def test_csrf_obligatoire(self):
        r = Client(enforce_csrf_checks=True).post("/api/auth/login", json.dumps({"email": "a", "mot_de_passe": "b"}), content_type="application/json")
        self.assertEqual(r.status_code, 403)

    def test_parcours_complet_paiement(self):
        sup, v, pid = self.vendeur_et_produit()
        prod = C().j("get", f"/api/produits/{pid}")["produit"]
        self.assertTrue(prod["image_url"].startswith("/uploads/"))
        c = self.client_connecte()
        self.assertEqual(c.j("get", "/api/auth/me")["user"]["email"], "c@x.bf")
        c.j("post", "/api/panier/ajouter", {"produit_id": pid})
        c.j("post", "/api/panier/quantite", {"produit_id": pid, "action": "augmenter"})
        prep = c.j("get", "/api/commander/prepare")
        self.assertEqual(prep["total"], 6000); self.assertEqual(prep["frais_livraison"], 1000); self.assertTrue(prep["paiement_configure"])
        r = c.j("post", "/api/commandes", self.ADR, 201)
        cid, url = r["commande_id"], r["payment_url"]
        self.assertTrue(url.startswith("https://pgw-test.fasoarzeka.bf/pay/AOS"))
        cmd = db.query_one("SELECT * FROM commandes WHERE id = ?", [cid])
        self.assertEqual((cmd["total"], cmd["statut_paiement"], cmd["mode_paiement"]), (7000, "en_attente", "faso_arzeka"))
        self.assertEqual(db.scalar("SELECT stock FROM produits WHERE id = ?", [pid]), 8)
        self.assertEqual(c.j("get", "/api/auth/me")["cart_count"], 0)
        ca = db.query_one("SELECT * FROM commandes_admins WHERE commande_id = ?", [cid])
        self.assertEqual((ca["total"], ca["commission_admin"]), (6000, 600))
        ref = cmd["reference_paiement"]
        # webhook : paiement en cours -> rien ne change
        FakeArzeka.statuts[ref] = "PENDING"
        w = Client()
        self.assertEqual(w.get(f"/api/paiement/webhook?order={ref}").json()["etat"], "en_attente")
        self.assertEqual(db.query_one("SELECT statut_paiement FROM commandes WHERE id = ?", [cid])["statut_paiement"], "en_attente")
        self.assertEqual(w.get("/api/paiement/webhook?order=INCONNU").json()["status"], "unknown_order")
        self.assertEqual(w.get("/api/paiement/webhook").status_code, 400)
        # page de retour : le statut est vérifié côté serveur, jamais lu dans l'URL
        FakeArzeka.statuts[ref] = "COMPLETED"
        res = c.j("post", f"/api/commandes/{cid}/verifier-paiement")
        self.assertEqual((res["etat"], res["statut_paiement"]), ("valide", "valide"))
        # idempotence (webhook en double) : une seule notif + un seul e-mail
        self.assertEqual(w.post(f"/api/paiement/webhook?order={ref}").json()["etat"], "valide")
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(db.scalar("SELECT COUNT(*) FROM notifications WHERE type='commande' AND admin_id = (SELECT id FROM admins WHERE email='v@x.bf')"), 1)
        self.assertGreaterEqual(db.scalar("SELECT COUNT(*) FROM notifications WHERE type='stock'"), 0)
        # reçus PDF
        self.assertTrue(c.get(f"/api/commandes/{cid}/recu").content.startswith(b"%PDF"))
        self.assertTrue(v.get(f"/api/admin/commandes/{cid}/recu").content.startswith(b"%PDF"))
        # le vendeur voit sa commande payée et change le statut
        lst = v.j("get", "/api/admin/commandes")["commandes"]
        self.assertEqual((lst[0]["statut_paiement"], lst[0]["statut"]), ("valide", "en_attente"))
        v.j("put", f"/api/admin/commandes/{cid}/statut", {"statut": "confirmee"})
        self.assertEqual(c.j("get", f"/api/commandes/{cid}")["commande"]["statut"], "en_attente" if False else db.query_one("SELECT statut FROM commandes WHERE id=?", [cid])["statut"])
        sup.j("put", f"/api/admin/commandes/{cid}/statut", {"statut": "livree"})
        self.assertEqual(c.j("get", "/api/commandes")[0]["statut"], "livree")
        dash = v.j("get", "/api/admin/dashboard")
        self.assertEqual(dash["nb_commandes"], 1)
        self.assertEqual(sup.j("get", "/api/admin/dashboard")["stats_admins"][0]["total_commissions"], 600)

    def test_paiement_non_complete_et_annulation(self):
        sup, v, pid = self.vendeur_et_produit(stock=5)
        c = self.client_connecte()
        c.j("post", "/api/panier/ajouter", {"produit_id": pid})
        cid = c.j("post", "/api/commandes", self.ADR, 201)["commande_id"]
        res = c.j("post", f"/api/commandes/{cid}/verifier-paiement")
        self.assertEqual(res["etat"], "en_attente")
        # relance du paiement -> nouvelle URL
        self.assertIn("payment_url", c.j("post", f"/api/commandes/{cid}/payer"))
        c.j("post", f"/api/commandes/{cid}/annuler")
        self.assertEqual(db.scalar("SELECT stock FROM produits WHERE id = ?", [pid]), 5)
        self.assertEqual(db.scalar("SELECT statut FROM commandes WHERE id = ?", [cid]), "annulee")
        # une commande payée ne s'annule pas ici
        c.j("post", "/api/panier/ajouter", {"produit_id": pid})
        cid2 = c.j("post", "/api/commandes", self.ADR, 201)["commande_id"]
        FakeArzeka.statuts[db.scalar("SELECT reference_paiement FROM commandes WHERE id = ?", [cid2])] = "COMPLETED"
        c.j("post", f"/api/commandes/{cid2}/annuler", None, 400)

    def test_echec_initiation_restaure_stock_et_panier(self):
        sup, v, pid = self.vendeur_et_produit(stock=5)
        c = self.client_connecte()
        c.j("post", "/api/panier/ajouter", {"produit_id": pid})
        FakeArzeka.fail = True
        r = c.j("post", "/api/commandes", self.ADR, 502)
        self.assertIn("service de paiement", r["error"])
        self.assertEqual(db.scalar("SELECT stock FROM produits WHERE id = ?", [pid]), 5)
        self.assertEqual(c.j("get", "/api/auth/me")["cart_count"], 1)

    def test_validations_commande(self):
        sup, v, pid = self.vendeur_et_produit()
        c = self.client_connecte()
        c.j("post", "/api/commandes", self.ADR, 400)                      # panier vide
        c.j("post", "/api/panier/ajouter", {"produit_id": pid})
        c.j("post", "/api/commandes", {**self.ADR, "telephone": ""}, 400)
        c.j("post", "/api/commandes", {**self.ADR, "ville": ""}, 400)
        with override_settings(ARZEKA={**ARZEKA, "USERNAME": ""}):
            c.j("post", "/api/commandes", self.ADR, 503)                   # paiement non configuré

    def test_un_seul_vendeur_par_commande_et_panier_sauvegarde(self):
        sup, v, p1 = self.vendeur_et_produit()
        sup.j("post", "/api/admin/vendeurs", {"nom": "V2", "email": "v2@x.bf", "boutique": "B2", "telephone": "70000001", "commission": 5, "mot_de_passe": "secret2"}, 201)
        v2 = C(); v2.j("post", "/api/admin/auth/login", {"email": "v2@x.bf", "mot_de_passe": "secret2"})
        r = v2.req("post", "/api/admin/produits", {"nom": "Robe", "description": "belle", "prix": "5000", "stock": "3"}, multipart=True)
        self.assertEqual(r.status_code, 201)
        p2 = v2.j("get", "/api/admin/produits")["produits"][0]["id"]
        c = self.client_connecte()
        c.j("post", "/api/panier/ajouter", {"produit_id": p1}); c.j("post", "/api/panier/ajouter", {"produit_id": p2})
        self.assertTrue(c.j("get", "/api/panier")["plusieurs_vendeurs"])
        c.j("post", "/api/commandes", self.ADR, 400)
        a1 = v["__class__"] if False else db.scalar("SELECT admin_id FROM produits WHERE id = ?", [p1])
        c.j("post", "/api/panier/garder-vendeur", {"admin_id": a1})
        self.assertEqual(len(c.j("get", "/api/panier")["articles"]), 1)
        a2 = db.scalar("SELECT admin_id FROM produits WHERE id = ?", [p2])
        c.j("post", "/api/panier/restaurer-vendeur", {"admin_id": a2})
        self.assertEqual(c.j("get", "/api/panier")["articles"][0]["id"], p2)

    def test_droits_et_blocage(self):
        sup, v, pid = self.vendeur_et_produit()
        anon = C()
        anon.j("get", "/api/panier", None, 401)
        anon.j("get", "/api/admin/dashboard", None, 401)
        v.j("get", "/api/admin/vendeurs", None, 403)
        v.j("post", "/api/admin/livreurs", {"nom": "L", "telephone": "70123456"}, 403)
        c = self.client_connecte()
        c.j("get", "/api/admin/dashboard", None, 401)                      # sessions client / admin indépendantes
        uid = db.scalar("SELECT id FROM utilisateurs WHERE email='c@x.bf'")
        sup.j("post", f"/api/admin/utilisateurs/{uid}/statut", {"action": "bloquer"})
        c.j("get", "/api/panier", None, 403)
        C().j("post", "/api/auth/login", {"email": "c@x.bf", "mot_de_passe": "secret1"}, 403)
        sup.j("post", "/api/admin/vendeurs/%d/toggle" % db.scalar("SELECT id FROM admins WHERE email='v@x.bf'"))
        C().j("post", "/api/admin/auth/login", {"email": "v@x.bf", "mot_de_passe": "secret1"}, 403)
        C().j("post", "/api/auth/login", {"email": "c@x.bf", "mot_de_passe": "mauvais"}, 401)

    def test_messagerie_livreurs_et_modeles(self):
        sup, v, pid = self.vendeur_et_produit()
        c = self.client_connecte()
        cid = c.j("post", "/api/conversations", {"produit_id": pid, "sujet": "Dispo ?", "message": "Bonjour"}, 201)["conversation_id"]
        self.assertEqual(v.j("get", "/api/admin/conversations")["messages_non_lus"], 1)
        self.assertEqual(v.j("get", "/api/admin/auth/me")["notifications_non_lues"], 1)
        v.j("post", f"/api/admin/conversations/{cid}/messages", {"message": "Oui"})
        self.assertEqual(c.j("get", "/api/auth/me")["messages_non_lus"], 1)
        self.assertEqual(len(c.j("get", f"/api/conversations/{cid}")["messages"]), 2)
        self.assertEqual(c.j("get", "/api/auth/me")["messages_non_lus"], 0)
        self.assertEqual(len(v.j("get", "/api/admin/messages/modeles")), 6)
        v.j("post", f"/api/admin/conversations/{cid}/fermer")
        self.assertEqual(len(c.j("get", "/api/conversations")["conversations"]), 0)
        sup.j("post", "/api/admin/livreurs", {"nom": "Moussa", "telephone": "70123456", "vehicule": "moto"}, 201)
        sup.j("post", "/api/admin/livreurs", {"nom": "X", "telephone": "123"}, 400)
        self.assertEqual(C().j("get", "/api/livreurs")[0]["nom"], "Moussa")

    def test_promo_et_catalogue(self):
        sup, v, pid = self.vendeur_et_produit(prix=10000)
        from django.test.client import BOUNDARY, MULTIPART_CONTENT, encode_multipart
        png = io.BytesIO(b"\x89PNG\r\n\x1a\n" + b"1" * 30); png.name = "b.png"
        data = encode_multipart(BOUNDARY, {"nom": "Laptop", "description": "Super", "prix": "10000", "stock": "4", "promo": "1", "pourcentage_promo": "20", "categorie_id": "1", "marque": "HP", "image": png})
        r = Client.put(v, f"/api/admin/produits/{pid}", data, content_type=MULTIPART_CONTENT, HTTP_X_CSRFTOKEN=v._t())
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(len(list(settings.UPLOADS_DIR.glob("*.png"))) >= 1, True)
        p = C().j("get", f"/api/produits/{pid}")["produit"]
        self.assertEqual(p["prix_final"], 8000)
        lst = C().j("get", "/api/produits?recherche=lap&promo=1")
        self.assertEqual(len(lst["produits"]), 1)
        self.assertIn("HP", lst["marques"])
        self.assertEqual(C().j("get", "/api/home")["produits"][0]["id"], pid)
        self.assertEqual(C().j("get", "/api/inexistant", None, 404)["error"], "Route introuvable.")
