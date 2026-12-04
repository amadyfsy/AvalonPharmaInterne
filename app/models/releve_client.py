"""Relevé de pièces client (archive comptable externe → Avalon)."""

from datetime import datetime

from ..extensions import db


class ReleveClientLigne(db.Model):
    """Chaque ligne d’un relevé hopital/client est conservée, même si non encaissée.

    evite les trous d’historique tout en empêchant les doubles comptages :
    - applique → crée des PaiementClient
    - lie → pointe vers une pièce déjà encaissée (RAN / report)
    - controle → total de période ou facturation (pas un encaissement Avalon)
    """

    __tablename__ = "releves_clients_lignes"

    id = db.Column(db.Integer, primary_key=True)
    client_id = db.Column(db.Integer, db.ForeignKey("clients.id"), nullable=False, index=True)
    source = db.Column(db.String(80), nullable=False, default="releve", index=True)
    date_piece = db.Column(db.Date, nullable=False, index=True)
    piece = db.Column(db.String(40), nullable=False)
    libelle = db.Column(db.String(255), nullable=False)
    montant = db.Column(db.Numeric(12, 2), nullable=False)
    # ran | paiement | facturation | total
    nature = db.Column(db.String(30), nullable=False, index=True)
    # applique | lie | controle
    traitement = db.Column(db.String(30), nullable=False, index=True)
    motif = db.Column(db.String(500), nullable=True)
    code_ligne = db.Column(db.String(80), nullable=False, unique=True, index=True)
    paiement_reference = db.Column(db.String(50), nullable=True, index=True)
    lie_code_ligne = db.Column(db.String(80), nullable=True, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    client = db.relationship("Client", backref=db.backref("releves_lignes", lazy="dynamic"))
