"""Helpers bon de livraison — quantités affichées nettes d’avoirs."""

from __future__ import annotations

from typing import Any

from ..extensions import db


def ids_bl_reglement() -> set[int]:
    """Identifiants des BL de régularisation d’avoir (hors BL d’origine de facture)."""
    from ..models.avoir import Avoir

    rows = (
        db.session.query(Avoir.bl_reglement_id)
        .filter(Avoir.bl_reglement_id.isnot(None))
        .all()
    )
    return {int(i) for (i,) in rows if i}


def est_bl_reglement(bl: Any) -> bool:
    bid = getattr(bl, "id", None)
    if not bid:
        return False
    from ..models.avoir import Avoir

    return Avoir.query.filter_by(bl_reglement_id=int(bid)).first() is not None


def avoir_pour_bl_reglement(bl: Any):
    bid = getattr(bl, "id", None)
    if not bid:
        return None
    from ..models.avoir import Avoir

    return Avoir.query.filter_by(bl_reglement_id=int(bid)).first()


def query_bl_principal(facture_id: int):
    """BL d’origine d’une facture (exclut les BL de régularisation d’avoir)."""
    from ..models.bon_livraison import BonLivraison

    q = BonLivraison.query.filter(BonLivraison.facture_id == int(facture_id))
    reglement_ids = ids_bl_reglement()
    if reglement_ids:
        q = q.filter(~BonLivraison.id.in_(list(reglement_ids)))
    return q.order_by(BonLivraison.id.asc())


def bl_principal_pour_facture(facture_id: int):
    if not facture_id:
        return None
    return query_bl_principal(int(facture_id)).first()


def bl_quantite_document(ligne, qtes: dict[int, int] | None = None) -> int:
    """Quantité affichée sur BL / PDF (nette d’avoirs si une map est fournie)."""
    if qtes is not None and getattr(ligne, "id", None) is not None:
        return int(qtes.get(int(ligne.id), 0) or 0)
    return int(getattr(ligne, "quantite_commandee", None) or 0)


def quantites_affichees_bl(bl: Any) -> dict[int, int]:
    """
    ligne.id → quantité à imprimer sur le BL.

    Si le BL est lié à une facture, on déduit les quantités d’avoir
    (facture d’origine − avoirs). Les montants de la facture ne sont pas touchés.
    """
    lignes = list(getattr(bl, "lignes", None) or [])
    out = {
        int(l.id): int(getattr(l, "quantite_commandee", 0) or 0)
        for l in lignes
        if getattr(l, "id", None) is not None
    }
    if est_bl_reglement(bl):
        return out

    facture_id = getattr(bl, "facture_id", None)
    if not facture_id or not lignes:
        return out

    from ..models.facture import LigneFacture
    from .avoir_service import quantite_nette_livraison, quantites_avoir_par_produit

    avoirs = quantites_avoir_par_produit(int(facture_id))
    if not avoirs:
        return out

    q_fact: dict[int, int] = {}
    for lf in LigneFacture.query.filter_by(facture_id=int(facture_id)).all():
        pid = int(lf.produit_id)
        q_fact[pid] = q_fact.get(pid, 0) + int(lf.quantite or 0)

    for l in lignes:
        if getattr(l, "id", None) is None:
            continue
        pid = int(l.produit_id)
        if pid in q_fact:
            out[int(l.id)] = quantite_nette_livraison(q_fact[pid], pid, avoirs)
    return out
