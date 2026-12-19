"""
Sérialiseurs DRF : validation des données entrantes (et documentation OpenAPI des corps de requête).
Les messages d'erreur sont ceux affichés par le front React.
"""
from rest_framework import serializers

from .helpers import is_8digits, is_email


def _txt(**kw):
    return serializers.CharField(required=False, allow_blank=True, allow_null=True, default="", trim_whitespace=True, **kw)


class RegisterSerializer(serializers.Serializer):
    nom = _txt()
    prenom = _txt()
    email = _txt()
    mot_de_passe = serializers.CharField(required=False, allow_blank=True, default="", trim_whitespace=False)
    confirmer_mdp = serializers.CharField(required=False, allow_blank=True, default="", trim_whitespace=False)
    telephone = _txt()
    adresse = _txt()
    ville = _txt()
    code_postal = _txt()

    def validate(self, d):
        if not d["nom"] or not d["prenom"] or not d["email"] or not d["mot_de_passe"]:
            raise serializers.ValidationError("Tous les champs obligatoires doivent être remplis.")
        if not is_email(d["email"]):
            raise serializers.ValidationError("L'adresse email n'est pas valide.")
        if len(d["mot_de_passe"]) < 6:
            raise serializers.ValidationError("Le mot de passe doit contenir au moins 6 caractères.")
        if d["mot_de_passe"] != d["confirmer_mdp"]:
            raise serializers.ValidationError("Les mots de passe ne correspondent pas.")
        return d


class LoginSerializer(serializers.Serializer):
    email = _txt()
    mot_de_passe = serializers.CharField(required=False, allow_blank=True, default="", trim_whitespace=False)

    def validate(self, d):
        if not d["email"] or not d["mot_de_passe"]:
            raise serializers.ValidationError("Veuillez remplir tous les champs.")
        return d


class ProfilClientSerializer(serializers.Serializer):
    nom = _txt()
    prenom = _txt()
    telephone = _txt()
    adresse = _txt()
    ville = _txt()
    code_postal = _txt()

    def validate(self, d):
        if not d["nom"] or not d["prenom"]:
            raise serializers.ValidationError("Nom et prénom obligatoires.")
        return d


class VendeurInscriptionSerializer(serializers.Serializer):
    nom = _txt()
    email = _txt()
    boutique = _txt()
    telephone = _txt()
    password = serializers.CharField(required=False, allow_blank=True, default="", trim_whitespace=False)
    confirm_password = serializers.CharField(required=False, allow_blank=True, default="", trim_whitespace=False)
    numero_orange_money = _txt()
    numero_moov_money = _txt()
    numero_coris_money = _txt()

    def validate(self, d):
        if not d["nom"] or not d["email"] or not d["boutique"] or not d["telephone"] or not d["password"]:
            raise serializers.ValidationError("Tous les champs obligatoires doivent être remplis.")
        if not is_email(d["email"]):
            raise serializers.ValidationError("Adresse email invalide.")
        if d["password"] != d["confirm_password"]:
            raise serializers.ValidationError("Les mots de passe ne correspondent pas.")
        if len(d["password"]) < 6:
            raise serializers.ValidationError("Le mot de passe doit contenir au moins 6 caractères.")
        _numeros(d)
        return d


def _numeros(d):
    for k in ("numero_orange_money", "numero_moov_money", "numero_coris_money"):
        if d.get(k) and not is_8digits(d[k]):
            raise serializers.ValidationError("Les numéros de téléphone doivent contenir exactement 8 chiffres (ex: 70123456).")


class CheckoutSerializer(serializers.Serializer):
    """Corps de POST /commandes : adresse de livraison + numéro Mobile Money du payeur."""
    adresse = _txt()
    ville = _txt()
    code_postal = _txt()
    pays = _txt()
    telephone = _txt()

    def validate(self, d):
        if not d["adresse"] or not d["ville"] or not d["code_postal"] or not d["pays"]:
            raise serializers.ValidationError("Veuillez remplir tous les champs d'adresse de livraison.")
        if not d["telephone"]:
            raise serializers.ValidationError("Veuillez saisir votre numéro de téléphone Mobile Money pour le paiement.")
        return d


class ProduitSerializer(serializers.Serializer):
    """Création / modification d'un produit (JSON ou multipart ; l'image est lue à part)."""
    nom = _txt()
    description = _txt()
    prix = serializers.FloatField(required=False, default=0)
    stock = serializers.IntegerField(required=False, default=0, min_value=0)
    categorie_id = serializers.IntegerField(required=False, allow_null=True, default=None)
    marque = _txt()
    promo = serializers.BooleanField(required=False, default=False)
    pourcentage_promo = serializers.IntegerField(required=False, default=0, min_value=0, max_value=100)
    image = serializers.FileField(required=False, write_only=True)   # type/taille vérifiés à l'enregistrement

    def validate(self, d):
        if not d["nom"] or not d["description"] or (d["prix"] or 0) <= 0:
            raise serializers.ValidationError("Veuillez remplir tous les champs obligatoires.")
        d["promo"] = 1 if d["promo"] else 0
        d["pourcentage_promo"] = d["pourcentage_promo"] if d["promo"] else 0
        d["categorie_id"] = d["categorie_id"] or None
        d["marque"] = d["marque"] or None
        return d


class VendeurSerializer(serializers.Serializer):
    nom = _txt()
    email = _txt()
    boutique = _txt()
    telephone = _txt()
    commission = serializers.FloatField(required=False, default=0)
    mot_de_passe = serializers.CharField(required=False, allow_blank=True, default="", trim_whitespace=True)
    numero_orange_money = _txt()
    numero_moov_money = _txt()
    numero_coris_money = _txt()

    def validate(self, d):
        if not d["nom"] or not d["email"] or not d["boutique"]:
            raise serializers.ValidationError("Veuillez remplir tous les champs obligatoires.")
        if not is_email(d["email"]):
            raise serializers.ValidationError("Adresse email invalide.")
        if self.context.get("creation") and not d["mot_de_passe"]:
            raise serializers.ValidationError("Le mot de passe est obligatoire pour un nouveau vendeur.")
        _numeros(d)
        return d


class LivreurSerializer(serializers.Serializer):
    nom = _txt()
    telephone = _txt()
    zone_livraison = _txt()
    vehicule = serializers.ChoiceField(choices=["moto", "voiture", "tricycle", "velo"], required=False, default="moto")

    def to_internal_value(self, data):
        data = dict(data)
        if data.get("vehicule") not in ("moto", "voiture", "tricycle", "velo"):
            data["vehicule"] = "moto"       # valeur inconnue -> moto (comportement d'origine)
        return super().to_internal_value(data)

    def validate(self, d):
        if not d["nom"] or not d["telephone"]:
            raise serializers.ValidationError("Le nom et le téléphone sont obligatoires.")
        if not is_8digits(d["telephone"]):
            raise serializers.ValidationError("Le numéro de téléphone doit contenir exactement 8 chiffres (ex: 70123456).")
        return d


def valider(serializer_class, request, **context):
    """Valide request.data ; en cas d'erreur DRF renvoie {"error": premier message} (400)."""
    from .http import body
    ser = serializer_class(data=body(request), context=context)
    ser.is_valid(raise_exception=True)
    return ser.validated_data
