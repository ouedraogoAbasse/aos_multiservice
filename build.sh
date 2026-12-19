#!/usr/bin/env bash
# Build Render : dépendances Python, front React, base de données.
set -o errexit
pip install -r requirements.txt
(cd client && npm install --no-audit --no-fund && npm run build)
cd backend
python manage.py collectstatic --noinput
python manage.py migrate --noinput
python manage.py init_aos
