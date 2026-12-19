"""
Schéma de la base (tables identiques à la version PHP/Node pour garder le même contrat d'API).
Les identifiants de liaison sont de simples entiers (comme dans le schéma d'origine) : la logique
d'intégrité est portée par les vues. Les booléens sont des 0/1.
"""
from django.db import models
from django.db.models.functions import Now


class Utilisateur(models.Model):
    nom = models.TextField()
    prenom = models.TextField()
    email = models.EmailField(unique=True)
    mot_de_passe = models.TextField()
    telephone = models.TextField(null=True, blank=True)
    adresse = models.TextField(null=True, blank=True)
    ville = models.TextField(null=True, blank=True)
    code_postal = models.TextField(null=True, blank=True)
    pays = models.TextField(null=True, blank=True)
    statut = models.TextField(db_default="actif")          # 'actif' | 'bloqué'
    est_admin = models.IntegerField(db_default=0)
    date_inscription = models.DateTimeField(db_default=Now())

    class Meta:
        db_table = "utilisateurs"


class Admin(models.Model):
    nom = models.TextField()
    email = models.EmailField(unique=True)
    mot_de_passe = models.TextField()
    role = models.TextField(db_default="vendeur")          # 'super_admin' | 'vendeur'
    boutique = models.TextField(null=True, blank=True)
    telephone = models.TextField(null=True, blank=True)
    commission = models.FloatField(db_default=10)          # taux en %
    actif = models.IntegerField(db_default=1)
    # Numéros Mobile Money (facultatifs : les paiements passent désormais par Faso Arzeka)
    numero_orange_money = models.TextField(null=True, blank=True)
    numero_moov_money = models.TextField(null=True, blank=True)
    numero_coris_money = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(db_default=Now())

    class Meta:
        db_table = "admins"


class Categorie(models.Model):
    nom = models.TextField()
    type = models.TextField(null=True, blank=True)      # 'informatique' | 'vetement'

    class Meta:
        db_table = "categories"


class Produit(models.Model):
    admin_id = models.IntegerField(null=True, blank=True, db_index=True)
    nom = models.TextField()
    description = models.TextField(null=True, blank=True)
    prix = models.FloatField()
    stock = models.IntegerField(db_default=0)
    categorie_id = models.IntegerField(null=True, blank=True, db_index=True)
    marque = models.TextField(null=True, blank=True)
    image = models.TextField(null=True, blank=True)
    promo = models.IntegerField(db_default=0)
    pourcentage_promo = models.IntegerField(db_default=0)
    nouveau = models.IntegerField(db_default=0)
    date_ajout = models.DateTimeField(db_default=Now())

    class Meta:
        db_table = "produits"


class Panier(models.Model):
    utilisateur_id = models.IntegerField()
    produit_id = models.IntegerField()
    quantite = models.IntegerField(db_default=1)

    class Meta:
        db_table = "panier"
        constraints = [models.UniqueConstraint(fields=["utilisateur_id", "produit_id"], name="uniq_panier_user_produit")]


class PanierSauvegarde(models.Model):
    utilisateur_id = models.IntegerField()
    produit_id = models.IntegerField()
    admin_id = models.IntegerField(null=True, blank=True)
    quantite = models.IntegerField(db_default=1)
    date_sauvegarde = models.DateTimeField(db_default=Now())

    class Meta:
        db_table = "panier_sauvegarde"
        constraints = [models.UniqueConstraint(fields=["utilisateur_id", "produit_id"], name="uniq_sauv_user_produit")]


class Livreur(models.Model):
    nom = models.TextField()
    telephone = models.TextField()
    zone_livraison = models.TextField(null=True, blank=True)
    vehicule = models.TextField(db_default="moto", null=True)
    actif = models.IntegerField(db_default=1)
    date_ajout = models.DateTimeField(db_default=Now())

    class Meta:
        db_table = "livreurs"


class Commande(models.Model):
    utilisateur_id = models.IntegerField(db_index=True)
    admin_id = models.IntegerField(null=True, blank=True, db_index=True)
    total = models.FloatField()
    adresse_livraison = models.TextField(null=True, blank=True)
    ville = models.TextField(null=True, blank=True)
    code_postal = models.TextField(null=True, blank=True)
    pays = models.TextField(null=True, blank=True)
    mode_paiement = models.TextField(null=True, blank=True)       # 'faso_arzeka'
    numero_paiement = models.TextField(null=True, blank=True)     # téléphone du payeur
    statut_paiement = models.TextField(db_default="en_attente", null=True)   # en_attente | valide | echoue
    statut = models.TextField(db_default="en_attente")               # en_attente | en_preparation | confirmee | expediee | livree | annulee
    date_commande = models.DateTimeField(db_default=Now())
    livreur_id = models.IntegerField(null=True, blank=True)
    date_assignation_livreur = models.DateTimeField(null=True, blank=True)
    # --- Faso Arzeka
    reference_paiement = models.CharField(max_length=50, null=True, blank=True, unique=True)  # mappedOrderId
    date_paiement = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "commandes"


class DetailCommande(models.Model):
    commande_id = models.IntegerField(db_index=True)
    produit_id = models.IntegerField()
    quantite = models.IntegerField()
    prix_unitaire = models.FloatField()

    class Meta:
        db_table = "details_commande"


class CommandeAdmin(models.Model):
    """Une ligne par produit commandé et par vendeur (alimente commissions / statistiques)."""
    commande_id = models.IntegerField(db_index=True)
    admin_id = models.IntegerField(db_index=True)
    produit_id = models.IntegerField(null=True, blank=True)
    quantite = models.IntegerField(db_default=1)
    total = models.FloatField(db_default=0)
    commission_admin = models.FloatField(db_default=0)
    statut = models.TextField(db_default="en_attente")
    date_creation = models.DateTimeField(db_default=Now())

    class Meta:
        db_table = "commandes_admins"


class Conversation(models.Model):
    utilisateur_id = models.IntegerField(db_index=True)
    admin_id = models.IntegerField(db_index=True)
    produit_id = models.IntegerField(null=True, blank=True)
    sujet = models.TextField(db_default="", blank=True)
    statut = models.TextField(db_default="ouvert")
    date_creation = models.DateTimeField(db_default=Now())
    derniere_activite = models.DateTimeField(db_default=Now())

    class Meta:
        db_table = "conversations"


class Message(models.Model):
    conversation_id = models.IntegerField(db_index=True)
    expediteur_type = models.TextField()      # 'client' | 'vendeur'
    expediteur_id = models.IntegerField()
    message = models.TextField()
    lu = models.IntegerField(db_default=0)
    date_envoi = models.DateTimeField(db_default=Now())
    date_lecture = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "messages"


class Notification(models.Model):
    admin_id = models.IntegerField(db_index=True)
    type = models.TextField(db_default="system")  # commande | produit | stock | system | message
    titre = models.TextField()
    message = models.TextField(null=True, blank=True)
    lien = models.TextField(null=True, blank=True)
    importance = models.TextField(db_default="medium")
    lu = models.IntegerField(db_default=0)
    date_creation = models.DateTimeField(db_default=Now())
    date_lecture = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "notifications"
