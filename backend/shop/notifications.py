import logging

from . import db

log = logging.getLogger("aos")


def creer_notification(admin_id, type_, titre, message, lien=None, importance="medium"):
    try:
        db.execute(
            "INSERT INTO notifications (admin_id, type, titre, message, lien, importance) VALUES (?,?,?,?,?,?)",
            [admin_id, type_, titre, message, lien, importance],
        )
    except Exception:  # noqa: BLE001
        log.exception("creer_notification")


def notifier_vendeur_et_super_admins(admin_id, type_, titre, message, lien=None, importance="medium"):
    ids = {r["id"] for r in db.query("SELECT id FROM admins WHERE role = 'super_admin'")}
    if admin_id:
        ids.add(admin_id)
    for i in ids:
        creer_notification(i, type_, titre, message, lien, importance)
