"""Helpers bon de livraison — quantités affichées nettes d’avoirs."""

from __future__ import annotations

from typing import Any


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
