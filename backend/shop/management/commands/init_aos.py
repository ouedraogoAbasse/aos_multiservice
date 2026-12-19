"""Initialisation idempotente : catégories par défaut + super administrateur (depuis les variables d'environnement)."""
import os

from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand

from shop import db

CATEGORIES = [("Ordinateurs portables", "informatique"), ("Accessoires informatiques", "informatique"), ("Téléphones & tablettes", "informatique"),
              ("Vêtements homme", "vetement"), ("Vêtements femme", "vetement"), ("Chaussures", "vetement")]


class Command(BaseCommand):
    help = "Crée les catégories par défaut et le super administrateur si la base est vide."

    def handle(self, *args, **opts):
        if not db.scalar("SELECT COUNT(*) FROM categories"):
            for nom, type_ in CATEGORIES:
                db.execute("INSERT INTO categories (nom, type) VALUES (?, ?)", [nom, type_])
            self.stdout.write("Catégories par défaut créées.")
        if not db.scalar("SELECT COUNT(*) FROM admins"):
            email = os.environ.get("SUPER_ADMIN_EMAIL") or "admin@example.com"
            pwd = os.environ.get("SUPER_ADMIN_PASSWORD") or "ChangezMoi123!"
            db.execute("INSERT INTO admins (nom, email, mot_de_passe, role, boutique, commission) VALUES (?,?,?, 'super_admin', 'AOS Multi-Service', 0)",
                       [os.environ.get("SUPER_ADMIN_NAME") or "Administrateur", email, make_password(pwd)])
            self.stdout.write(f"Super admin créé : {email}")
            if not os.environ.get("SUPER_ADMIN_PASSWORD"):
                self.stderr.write("ATTENTION : SUPER_ADMIN_PASSWORD non défini, mot de passe par défaut utilisé — changez-le.")
