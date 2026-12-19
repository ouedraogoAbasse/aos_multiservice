import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import api, { openPdf } from '../lib/api.js';
import { formatPrix, numeroPad } from '../lib/utils.js';
import { useAuth } from '../context/AuthContext.jsx';
import { Spinner } from '../components/guards.jsx';
import './CheckoutPage.css';

/** Page où Faso Arzeka renvoie le client. Le statut n'est JAMAIS lu dans l'URL : il est vérifié par le serveur. */
export default function PaymentReturnPage() {
  const [params] = useSearchParams();
  const id = params.get('commande');
  const nav = useNavigate();
  const { refresh } = useAuth();
  const [res, setRes] = useState(null);
  const [erreur, setErreur] = useState('');
  const [busy, setBusy] = useState(false);
  const essais = useRef(0);

  useEffect(() => {
    if (!id) { nav('/mon-compte', { replace: true }); return undefined; }
    let stop = false; let timer;
    const verifier = async () => {
      try {
        const r = await api.post(`/commandes/${id}/verifier-paiement`);
        if (stop) return;
        setRes(r); setErreur('');
        if (r.etat === 'valide') refresh();
        else if (r.etat === 'en_attente' && essais.current++ < 8) timer = setTimeout(verifier, 4000); // le paiement peut mettre quelques secondes
      } catch (e) { if (!stop) setErreur(e.message); }
    };
    verifier();
    return () => { stop = true; clearTimeout(timer); };
  }, [id]);

  const reessayer = async () => {
    setBusy(true);
    try { const r = await api.post(`/commandes/${id}/payer`); if (r.payment_url) window.location.assign(r.payment_url); else window.location.reload(); }
    catch (e) { setErreur(e.message); setBusy(false); }
  };
  const annuler = async () => {
    if (!window.confirm('Annuler cette commande non payée ?')) return;
    setBusy(true);
    try { await api.post(`/commandes/${id}/annuler`); nav('/mon-compte'); } catch (e) { setErreur(e.message); setBusy(false); }
  };

  if (erreur && !res) return <div className="checkout"><div className="container my-5"><div className="state-card"><div className="alert alert-danger">{erreur}</div><Link to={`/commandes/${id}`} className="btn btn-primary">Voir ma commande</Link></div></div></div>;
  if (!res) return <Spinner />;
  const c = res.commande;
  const ok = res.etat === 'valide';
  return (
    <div className="checkout"><div className="container my-5"><div className="state-card">
      {ok ? (
        <>
          <div className="state-icon success-icon"><i className="bi bi-check-circle-fill"></i></div>
          <h1 className="mb-3" style={{ color: '#10b981' }}>Paiement confirmé !</h1>
          <div className="alert alert-success border-0 d-inline-block mb-3"><strong>Commande #{numeroPad(c.id)}</strong></div>
          <p className="fs-5">Nous avons bien reçu votre paiement de <strong style={{ color: '#1a56c4' }}>{formatPrix(c.total)}</strong>.</p>
          <p className="text-muted">Le vendeur prépare votre commande. Un e-mail de confirmation vous a été envoyé.</p>
        </>
      ) : (
        <>
          <div className="state-icon"><i className={`bi ${essais.current >= 8 ? 'bi-exclamation-circle' : 'bi-hourglass-split'}`}></i></div>
          <h1 className="mb-3">Paiement non confirmé</h1>
          <p className="text-muted mb-1">Commande #{numeroPad(c.id)} — {formatPrix(c.total)}</p>
          <p className="text-muted">{essais.current < 8 ? 'Vérification en cours auprès de Faso Arzeka…' : "Nous n'avons pas (encore) reçu la confirmation de votre paiement. S'il a été débité, il sera pris en compte automatiquement sous peu."}</p>
        </>
      )}
      {erreur && <div className="alert alert-danger">{erreur}</div>}
      <div className="d-flex gap-2 justify-content-center flex-wrap mt-4">
        {ok && <button className="btn btn-success" onClick={() => openPdf(`/commandes/${c.id}/recu`)}><i className="bi bi-printer-fill me-2"></i>Télécharger le reçu (PDF)</button>}
        {!ok && <button className="btn btn-primary" disabled={busy} onClick={reessayer}><i className="bi bi-credit-card me-2"></i>Réessayer le paiement</button>}
        {!ok && <button className="btn btn-outline-danger" disabled={busy} onClick={annuler}>Annuler la commande</button>}
        <Link to={`/commandes/${c.id}`} className="btn btn-outline-primary">Voir ma commande</Link>
        <Link to="/produits" className="btn btn-outline-secondary">Continuer mes achats</Link>
      </div>
    </div></div></div>
  );
}
