"""Reçus PDF (client et admin/vendeur) générés avec reportlab."""
from datetime import datetime
from io import BytesIO
from pathlib import Path

from django.http import HttpResponse
from reportlab.lib.colors import HexColor, white
from reportlab.pdfgen import canvas

from .helpers import MODE_LABELS, STATUT_LABELS, STATUT_PAIEMENT_LABELS, fmt_fcfa, pad

LOGO = Path(__file__).parent / "assets" / "logo.jpg"
COL = {"en_attente": "#fbbf24", "en_preparation": "#3b82f6", "confirmee": "#10b981", "expediee": "#3b82f6", "livree": "#22c55e", "annulee": "#ef4444"}
W_PAGE, H_PAGE, L, W = 595, 842, 40, 515


def date_fr(s):
    try:
        return datetime.strptime(str(s)[:19], "%Y-%m-%d %H:%M:%S").strftime("%d/%m/%Y %H:%M")
    except ValueError:
        return str(s or "")


class _Doc:
    """Petit utilitaire : on raisonne en y vers le bas (comme pdfkit), converti pour reportlab."""

    def __init__(self):
        self.buf = BytesIO()
        self.c = canvas.Canvas(self.buf, pagesize=(W_PAGE, H_PAGE))
        self.y = 0

    def fy(self, y, h=0):
        return H_PAGE - y - h

    def rect(self, x, y, w, h, fill=None, stroke=None, r=0):
        c = self.c
        c.saveState()
        if fill:
            c.setFillColor(HexColor(fill))
        if stroke:
            c.setStrokeColor(HexColor(stroke))
            c.setLineWidth(0.5)
        args = (x, self.fy(y, h), w, h)
        (c.roundRect(*args, r, fill=bool(fill), stroke=bool(stroke)) if r else c.rect(*args, fill=bool(fill), stroke=bool(stroke)))
        c.restoreState()

    def text(self, t, x, y, size=9, bold=False, color="#1f2937", w=None, align="left", maxw=None):
        c = self.c
        font = "Helvetica-Bold" if bold else "Helvetica"
        t = str(t if t is not None else "")
        if maxw:
            while t and c.stringWidth(t, font, size) > maxw:
                t = t[:-1]
        c.setFont(font, size)
        c.setFillColor(HexColor(color))
        base = self.fy(y) - size * 0.8
        if w is not None and align == "center":
            c.drawCentredString(x + w / 2, base, t)
        elif w is not None and align == "right":
            c.drawRightString(x + w, base, t)
        else:
            c.drawString(x, base, t)

    def line(self, y, color="#d1d5db"):
        self.c.saveState()
        self.c.setStrokeColor(HexColor(color))
        self.c.setLineWidth(0.5)
        self.c.line(L, self.fy(y), L + W, self.fy(y))
        self.c.restoreState()


def generer_recu(commande, details, role, admin_nom="", admin_id=None):
    d = _Doc()
    pages = []

    d.rect(0, 0, W_PAGE, 110, fill="#f9fafb")
    if LOGO.exists():
        try:
            d.c.drawImage(str(LOGO), L, d.fy(22, 62), width=62, height=62, preserveAspectRatio=True, mask="auto")
        except Exception:  # noqa: BLE001
            pass
    d.text("AOS MULTI-SERVICE International", 115, 26, 17, True)
    d.text("Burkina Faso", 115, 50, 9, color="#6b7280")
    d.text("Email: contact@aos-multiservice.bf", 115, 63, 9, color="#6b7280")
    d.text("Tél: +226 64 55 38 70", 115, 75, 9, color="#6b7280")
    if role != "client":
        sup = role == "super_admin"
        d.rect(440, 24, 115, 16, fill="#dc2626" if sup else "#fbbf24", r=3)
        d.text("SUPER ADMINISTRATEUR" if sup else "VENDEUR", 440, 29, 8, True, "#ffffff" if sup else "#92400e", w=115, align="center")
        d.text(admin_nom, 440, 45, 8, color="#4b5563", w=115, align="center")
    d.line(112)
    d.text("REÇU DE COMMANDE", L, 130, 20, True, w=W, align="center")
    d.text(f"Commande #{pad(commande['id'])}", L, 156, 10, color="#6b7280", w=W, align="center")

    def box(label, value, x, y, w):
        d.rect(x, y, w, 40, fill="#f9fafb", stroke="#e5e7eb")
        d.text(label, x + 6, y + 6, 7, color="#6b7280")
        d.text(value, x + 6, y + 18, 10, True, maxw=w - 12)

    y = 185
    box("CLIENT", commande.get("client_nom"), L, y, 250)
    box("DATE", date_fr(commande["date_commande"]), L + 265, y, 250)
    y += 48
    box("TÉLÉPHONE", commande.get("telephone") or "N/A", L, y, 250)
    box("EMAIL", commande.get("client_email"), L + 265, y, 250)
    y += 48
    box("ADRESSE DE LIVRAISON", f"{commande.get('adresse_livraison') or ''}, {commande.get('ville') or ''} {commande.get('code_postal') or ''}", L, y, W)
    y += 52

    d.text("STATUT:", L, y + 3, 10, True, "#4b5563")
    st = STATUT_LABELS.get(commande["statut"], commande["statut"])
    sw = d.c.stringWidth(st, "Helvetica", 9) + 20
    d.rect(L + 60, y, sw, 16, fill=COL.get(commande["statut"], "#6b7280"), r=4)
    d.text(st, L + 60, y + 4, 9, False, "#ffffff", w=sw, align="center")
    y += 26
    if commande.get("mode_paiement"):
        d.text("PAIEMENT:", L, y, 10, True, "#4b5563")
        pay = f"{MODE_LABELS.get(commande['mode_paiement'], commande['mode_paiement'])} — {STATUT_PAIEMENT_LABELS.get(commande.get('statut_paiement'), '')}"
        d.text(pay, L + 70, y + 1, 9)
        y += 22
    d.text("DÉTAILS DE LA COMMANDE", L, y, 12, True)
    y += 22

    groupes = {}
    for x in details:
        k = x.get("admin_id") or 0
        g = groupes.setdefault(k, {"nom": x.get("vendeur_nom") or "AOS Multi-Service", "boutique": x.get("vendeur_boutique"),
                                    "tel": x.get("vendeur_tel"), "email": x.get("vendeur_email"), "lignes": []})
        g["lignes"].append(x)

    def need(h):
        nonlocal y
        if y + h > 760:
            pages.append(True)
            d.c.showPage()
            y = 50

    cols = [(255, "left"), (40, "center"), (100, "right"), (120, "right")]

    def row(cells, bold=False, fill=None):
        nonlocal y
        need(20)
        if fill:
            d.rect(L, y, W, 18, fill=fill)
        x = L
        for i, cell in enumerate(cells):
            cw, al = cols[i]
            d.text(cell, x + 4, y + 5, 8.5, bold, w=cw - 8, align=al, maxw=cw - 8)
            x += cw
        d.rect(L, y, W, 18, stroke="#e5e7eb")
        y += 18

    sous_total = 0
    for k, g in groupes.items():
        mine = role == "vendeur" and k == admin_id
        need(70)
        d.rect(L, y, W, 36, fill="#ecfdf5" if mine else "#fefce8", stroke="#10b981" if mine else "#fbbf24", r=4)
        d.rect(L + 8, y + 8, 50, 12, fill="#10b981" if mine else "#fbbf24")
        d.text("VENDEUR", L + 8, y + 11, 7, True, "#ffffff", w=50, align="center")
        d.text(g["nom"], L + 68, y + 8, 9, True)
        sub = "  |  ".join(x for x in (g["boutique"], f"Tel: {g['tel']}" if g["tel"] else None, g["email"]) if x)
        d.text(sub, L + 68, y + 21, 7, color="#6b7280", maxw=W - 80)
        y += 44
        row(["Produit", "Qté", "Prix Unit.", "Total"], True, "#f9fafb")
        tv = 0
        for x in g["lignes"]:
            t = x["prix_unitaire"] * x["quantite"]
            tv += t
            row([f"{x['nom']}{' - ' + x['marque'] if x.get('marque') else ''}"[:55], x["quantite"], f"{fmt_fcfa(x['prix_unitaire'])} F", f"{fmt_fcfa(t)} F"])
        sous_total += tv
        need(24)
        d.rect(L, y, W, 18, fill="#ecfdf5" if mine else "#fefce8")
        col = "#10b981" if mine else "#92400e"
        d.text("Sous-total vendeur:", L, y + 5, 9, True, col, w=395, align="right")
        d.text(f"{fmt_fcfa(tv)} FCFA", L + 395, y + 5, 9, True, col, w=120, align="right")
        y += 30

    need(110)
    d.line(y, "#e5e7eb")
    y += 12
    if role == "vendeur":
        d.rect(L, y, W, 26, fill="#10b981")
        d.text("VOTRE PART", L, y + 8, 11, True, "#ffffff", w=395, align="right")
        d.text(f"{fmt_fcfa(sous_total)} FCFA", L + 395, y + 8, 11, True, "#ffffff", w=120, align="right")
        y += 40
        d.rect(L, y, W, 52, fill="#ecfdf5", stroke="#10b981", r=4)
        d.text("IMPORTANT VENDEUR", L + 8, y + 7, 8, True, "#059669")
        for i, t in enumerate(["- Ce reçu affiche uniquement VOS produits de cette commande",
                               "- Contactez le client pour organiser la livraison de vos articles",
                               "- Le montant indiqué représente votre part de la vente"]):
            d.text(t, L + 8, y + 19 + i * 10, 7.5, color="#374151")
    else:
        frais = max(0, (commande["total"] or 0) - sous_total)
        d.text("Sous-total articles:", L, y, 9, False, "#4b5563", w=395, align="right")
        d.text(f"{fmt_fcfa(sous_total)} FCFA", L + 395, y, 9, True, w=120, align="right")
        y += 16
        d.text("Frais de livraison:", L, y, 9, False, "#4b5563", w=395, align="right")
        d.text(f"{fmt_fcfa(frais)} FCFA" if frais else "GRATUIT", L + 395, y, 9, True, "#1f2937" if frais else "#10b981", w=120, align="right")
        y += 22
        d.rect(L, y, W, 26, fill="#4f46e5")
        d.text("TOTAL", L, y + 8, 11, True, "#ffffff", w=395, align="right")
        d.text(f"{fmt_fcfa(commande['total'])} FCFA", L + 395, y + 8, 11, True, "#ffffff", w=120, align="right")

    d.c.showPage()
    d.c.save()
    pdf = _add_footers(d.buf.getvalue())
    r = HttpResponse(pdf, content_type="application/pdf")
    r["Content-Disposition"] = f'inline; filename="Recu_Commande_{pad(commande["id"])}.pdf"'
    return r


def _add_footers(raw):
    """Ajoute « Page i/n » + mention en pied de chaque page (pypdf si dispo, sinon PDF inchangé)."""
    try:
        from pypdf import PdfReader, PdfWriter
    except ImportError:
        return raw
    reader, writer = PdfReader(BytesIO(raw)), PdfWriter()
    n = len(reader.pages)
    for i, page in enumerate(reader.pages):
        buf = BytesIO()
        c = canvas.Canvas(buf, pagesize=(W_PAGE, H_PAGE))
        c.setFont("Helvetica", 7)
        c.setFillColor(HexColor("#9ca3af"))
        c.drawCentredString(W_PAGE / 2, 52, "Document administratif confidentiel")
        c.drawCentredString(W_PAGE / 2, 42, f"AOS Multi-Service International - Ouagadougou, Burkina Faso  |  Page {i + 1}/{n}")
        c.save()
        page.merge_page(PdfReader(BytesIO(buf.getvalue())).pages[0])
        writer.add_page(page)
    out = BytesIO()
    writer.write(out)
    return out.getvalue()
