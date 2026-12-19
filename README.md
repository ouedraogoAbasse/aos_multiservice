# AOS Multi-Service International — Django + React + Faso Arzeka

Boutique en ligne multi-vendeurs (client, vendeurs, super administrateur) :

- **Backend** : Django + **Django REST Framework** (`backend/`) : API REST JSON (vues DRF, sérialiseurs, permissions, gestionnaire d'erreurs commun), sessions + CSRF, documentation **Swagger** automatique, base **SQLite incluse dans le projet** (fichier `data/aos.db`) — aucune base de données à louer.
- **Frontend** : React 18 + Vite (`client/`) : il **consomme l'API REST** du backend (`fetch` vers `/api/...`, voir `client/src/lib/api.js`).
- **Paiement** : [Faso Arzeka](https://pypi.org/project/fasoarzeka/) (Orange Money, Moov Money, Coris Money, cartes…) via la bibliothèque Python `fasoarzeka`.

Toutes les fonctionnalités du projet PHP d'origine sont conservées (catalogue, panier multi-vendeurs, commandes, reçus PDF, messagerie client↔vendeur, notifications, commissions, livreurs, gestion des vendeurs/utilisateurs…). Le contrat de l'API est décrit dans `docs/API.md`.

## Comment fonctionne le paiement

1. Le client remplit l'adresse + son numéro Mobile Money puis clique **Payer maintenant**.
2. Django crée la commande (stock réservé), appelle `initiate_payment()` et renvoie l'URL de paiement Faso Arzeka ; le navigateur y est redirigé.
3. Après le paiement, Arzeka renvoie le client vers `/paiement/retour?commande=<id>` **et** appelle le webhook `/api/paiement/webhook?order=<référence>`.
4. Dans les deux cas le serveur **interroge Arzeka (`check_payment`)** : seul le statut `COMPLETED` valide la commande (idempotent). On ne fait jamais confiance aux paramètres de l'URL.
5. À la validation : statut de paiement « Payée », notification au vendeur et aux super admins, alertes de stock faible, e-mail de confirmation au client.
6. Si l'initiation échoue, la commande est annulée, le stock et le panier sont restaurés. Une commande non payée peut être relancée (« Réessayer le paiement ») ou annulée.

## Architecture de l'API REST (Django REST Framework)

```
React (client/)  ──HTTP JSON /api/...──▶  Django REST Framework (backend/shop/)  ──▶  SQLite (data/aos.db)
                                                   └──▶ API Faso Arzeka (paiement)
```
- `backend/shop/api.py` : authentification par session (client / vendeur-admin) + protection CSRF, classes de permissions (`IsClient`, `IsAdminUser`, `IsSuperAdmin`, `IsVendeur`), gestionnaire d'erreurs, décorateur `@api(...)`.
- `backend/shop/serializers.py` : sérialiseurs DRF de validation (inscription, connexion, commande, produit, vendeur, livreur…).
- `backend/shop/views_public.py` / `views_admin.py` : les points d'accès REST (catalogue, panier, commandes, paiement, messagerie, espace vendeur/admin).
- `backend/shop/urls.py` : toutes les routes `/api/...` ; `docs/API.md` en donne le contrat.
- **Documentation interactive Swagger : http://localhost:8000/api/docs/** (schéma OpenAPI : `/api/schema/`).

## Démarrage en local (Windows / Mac / Linux)

Prérequis : **Python 3.12 ou 3.13** (évitez les versions très récentes/alpha : certaines bibliothèques comme Pillow n'y sont pas encore disponibles) et **Node.js 18+ (LTS)**. Cochez « Add python.exe to PATH » à l'installation de Python.

```powershell
# 1) à la racine du projet (dossier aos), créer l'environnement Python
python -m venv .venv
.\.venv\Scripts\Activate.ps1          # Mac/Linux : source .venv/bin/activate
python -m pip install -r requirements.txt
npm --prefix client install

# 2) configuration
copy .env.example .env                  # Mac/Linux : cp .env.example .env   (puis éditez .env)

# 3) base de données + compte super admin
python backend/manage.py migrate
python backend/manage.py init_aos

# 4) lancer (2 terminaux ; dans le 1er, l'environnement .venv doit être activé)
python backend/manage.py runserver 8000      # terminal 1 : API Django
npm --prefix client run dev                  # terminal 2 : site React → http://localhost:5173
```

- Ne tapez jamais `pip` seul : utilisez toujours `python -m pip`.
- Site : http://localhost:5173 — espace vendeur/admin : http://localhost:5173/admin/connexion — API/Swagger : http://localhost:8000/api/docs/
- Super admin : `SUPER_ADMIN_EMAIL` / `SUPER_ADMIN_PASSWORD` du `.env` (créé au premier lancement, **changez le mot de passe**). Si vous modifiez ces valeurs après coup, supprimez le dossier `data/` puis relancez `migrate` et `init_aos`.
- En local, Arzeka ne peut pas appeler votre webhook (localhost), mais le retour navigateur + `verifier-paiement` valident quand même la commande.
- Les reçus PDF utilisent `reportlab` (qui dépend de Pillow) : si cette bibliothèque ne se charge pas, le reste du site fonctionne et seul le PDF affiche un message d'erreur explicite.

## Variables d'environnement

| Variable | Rôle |
|---|---|
| `SECRET_KEY` | clé secrète Django (obligatoire en production) |
| `DEBUG` | `true` en développement uniquement |
| `DATA_DIR` | dossier de la base SQLite et des images (`/var/data` sur Render) |
| `SITE_URL` | URL publique du site (sert aux liens de retour/webhook Arzeka). Sur Render : automatique (`RENDER_EXTERNAL_URL`) |
| `SUPER_ADMIN_EMAIL`, `SUPER_ADMIN_PASSWORD` | compte super admin créé si la base est vide |
| `ARZEKA_BASE_URL` | `https://pgw-test.fasoarzeka.bf/` (test) ou `https://pgw.fasoarzeka.bf/` (production) |
| `ARZEKA_USERNAME`, `ARZEKA_PASSWORD`, `ARZEKA_MERCHANT_ID`, `ARZEKA_HASH_SECRET` | identifiants fournis par Faso Arzeka — **uniquement ici, jamais dans le code** |
| `SMTP_USER`, `SMTP_PASS`, `SMTP_HOST`, `SMTP_PORT` | e-mails de confirmation (facultatif) |
| `COOKIE_SECURE` | `true` en HTTPS |

## Déploiement sur Render

1. Poussez le projet sur GitHub, puis sur Render : **New → Blueprint** (il lit `render.yaml`).
2. Renseignez les variables « à saisir » : `SUPER_ADMIN_EMAIL`, `SUPER_ADMIN_PASSWORD`, `ARZEKA_USERNAME`, `ARZEKA_PASSWORD`, `ARZEKA_MERCHANT_ID`, `ARZEKA_HASH_SECRET` (+ SMTP si besoin).
3. La base SQLite et les images sont stockées sur le **disque persistant** `/var/data`. Ce disque exige un plan payant (≈ 7 $/mois, plan *Starter*). Sur le plan gratuit, il n'y a pas de disque : la base serait effacée à chaque redéploiement.
4. Tout est automatique : build (`build.sh`), migrations, création du super admin, `gunicorn`.
5. Passez à `ARZEKA_BASE_URL=https://pgw.fasoarzeka.bf/` quand vous passez en production Arzeka.

## Sécurité — à faire

- Le zip PHP d'origine contenait des **mots de passe réels** (base de données et SMTP) dans `includes/config.php` / `email.php` : ils n'ont été repris nulle part ici. **Changez-les** (considérez-les comme compromis).
- Les anciens mots de passe PHP ne sont pas importés (nouvelle base) : les comptes sont à recréer.
- Ne publiez jamais `.env`.

## Tests

`python backend/manage.py test shop` : 9 tests de bout en bout (CSRF, droits, panier multi-vendeurs, commande, paiement Arzeka simulé : webhook, idempotence, échec d'initiation, annulation, reçus PDF, messagerie, promos).
"# aos_multiservice" 
