#!/usr/bin/env python3
"""Importe les règlements Hôpital Abdou Aziz Sy (Tivaouane) → Avalon Pharma.

Source : relevé débits / mouvements 2025 → 16/09/2026.

Règles d’interprétation :
  - Inclus : virements / paiements listés + RAN (reports) une seule fois.
  - Exclu  : 23/12/2025 pièce 47 (6 043 000 F) → facturation, pas un règlement.
  - Exclu  : 13/08/2026 pièce 33 (4 333 400 F) → total année 2026, pas un règlement.
  - Exclu  : RAN 2026 (240 000) et pièce 39 du 01/01/2026 (445 000) → déjà
    comptés en 2025 (virement 13/02 et 07/03) ; éviter double encaissement Avalon.

Totaux script (encaissements Avalon) :
  2025 : 5 512 000 F (RAN 1 315 000 + 4 197 000)
  2026 : 3 648 400 F (sans RAN/doublons)
  Cumul : 9 160 400 F
  (Le relevé annonce 9 109 400 F — écart 51 000 F signalé en fin de run.)

Répartition : FIFO sur factures ouvertes (émise / partielle), comme l’encaissement UI.
Idempotent via références stables `TIV-YYYYMMDD-PIECE`.

Usage — console Bash PythonAnywhere (DMS07) :

  cd ~/AvalonPharmaInterne
  unset DATABASE_URL MYSQL_USER MYSQL_PASSWORD MYSQL_HOST MYSQL_DATABASE
  ~/.virtualenvs/avalon-interne/bin/python sql/seed_paiements_hopital_tivaouane.py
  ~/.virtualenvs/avalon-interne/bin/python sql/seed_paiements_hopital_tivaouane.py --apply
"""
from __future__ import annotations

import argparse
import re
import sys
import unicodedata
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Totaux du relevé (pour contrôle)
RELEVE_TOTAL_2025 = Decimal("4776000")
RELEVE_TOTAL_2026 = Decimal("4333400")
RELEVE_CUMUL = Decimal("9109400")
RELEVE_SOLDE_DU_2026_09_16 = Decimal("7734200")

# (date, pièce, libellé, montant, inclus?)
# pièce = identifiant stable (RAN / n° pièce hopital)
PAIEMENTS = [
    # --- 2025 ---
    (date(2025, 1, 1), "RAN", "Report règlements antérieurs non lettrés", Decimal("1315000"), True),
    (date(2025, 2, 13), "18", "Virement Avalon Pharma", Decimal("240000"), True),
    (date(2025, 3, 7), "39", "Virement Avalon Pharma", Decimal("445000"), True),
    (date(2025, 6, 4), "8", "Virement Avalon Pharma", Decimal("596000"), True),
    (date(2025, 6, 24), "74", "Virement Avalon Pharma", Decimal("500000"), True),
    (date(2025, 9, 26), "68", "Paiement / Médicaments et produits", Decimal("356000"), True),
    (date(2025, 10, 7), "6", "Virement Avalon Pharma", Decimal("175000"), True),
    (date(2025, 11, 19), "31", "Paiement médicaments", Decimal("300000"), True),
    (date(2025, 11, 24), "42", "Achats et produits", Decimal("1175000"), True),
    (date(2025, 11, 28), "28", "Achat / Paiement médicaments", Decimal("410000"), True),
    # Exclu : facturation globale, pas un débit de règlement
    (date(2025, 12, 23), "47", "Achat / Paiement (facturation — EXCLU)", Decimal("6043000"), False),
    # --- 2026 ---
    # Exclu : doublon du virement 13/02/2025
    (date(2026, 1, 1), "RAN", "Report opérations antérieures (doublon 2025 — EXCLU)", Decimal("240000"), False),
    (date(2026, 1, 1), "38", "Vrt Avalon Pharma", Decimal("490000"), True),
    # Exclu : doublon du virement 07/03/2025 pièce 39
    (date(2026, 1, 1), "39", "Virement Avalon Pharma (doublon 2025 — EXCLU)", Decimal("445000"), False),
    (date(2026, 1, 1), "44", "Virement Avalon Pharma", Decimal("825000"), True),
    (date(2026, 6, 30), "58", "Vrt Avalon Pharma", Decimal("1347000"), True),
    (date(2026, 7, 8), "18", "Virement Avalon Pharma", Decimal("986400"), True),
    # Exclu : ligne = total 2026, pas un règlement unitaire
    (date(2026, 8, 13), "33", "Paiement produit service (TOTAL 2026 — EXCLU)", Decimal("4333400"), False),
]


def money(v) -> Decimal:
    return Decimal(str(v)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def ref_paiement(d: date, piece: str) -> str:
    piece_s = re.sub(r"[^A-Za-z0-9]+", "", str(piece)).upper() or "X"
    return f"TIV-{d.strftime('%Y%m%d')}-{piece_s}"


def find_client(Client):
    aliases = {
        "hopital tivaouane",
        "hopital mame abdou aziz sy dabakh de tivaouane",
        "hopital abdou aziz sy de tivaouane",
        "hopital abdou aziz sy",
        "mame abdou aziz sy dabakh",
    }
    for c in Client.query.all():
        rs = _norm(c.raison_sociale or "")
        if rs in aliases:
            return c
    for c in Client.query.all():
        rs = _norm(c.raison_sociale or "")
        if "tivaouane" in rs and "clinique" not in rs:
            return c
    return None


def allocate_fifo(factures, montant: Decimal):
    """Retourne [(facture, part)] et le reliquat non affecté."""
    restant = money(montant)
    out = []
    for f in factures:
        if restant <= 0:
            break
        reste = money(f.reste_a_payer or 0)
        if reste <= 0:
            continue
        part = min(reste, restant)
        out.append((f, part))
        restant = money(restant - part)
        # MAJ locale pour enchaîner plusieurs paiements dans le même run
        f.reste_a_payer = money(reste - part)
    return out, restant


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed paiements Hôpital Tivaouane")
    parser.add_argument("--apply", action="store_true", help="Écrire en base (sinon dry-run)")
    args = parser.parse_args()
    dry = not args.apply

    from app import create_app
    from app.blueprints.clients.routes import (
        _recompute_client_solde,
        recalculer_facture_apres_paiements,
    )
    from app.extensions import db
    from app.models.client import Client
    from app.models.facture import Facture
    from app.models.paiement_client import PaiementClient
    from app.models.user import User

    app = create_app()
    with app.app_context():
        client = find_client(Client)
        if not client:
            print("ERREUR: client Hôpital Tivaouane introuvable.")
            return 1

        user = User.query.order_by(User.id.asc()).first()
        if not user:
            print("ERREUR: aucun utilisateur pour created_by.")
            return 1

        print(f"Client #{client.id} — {client.raison_sociale}")
        print(f"Mode: {'APPLY' if args.apply else 'DRY-RUN'}")
        print(f"User created_by=#{user.id}")
        print()

        inclus = [p for p in PAIEMENTS if p[4]]
        exclus = [p for p in PAIEMENTS if not p[4]]

        total_inclus = money(sum(p[3] for p in inclus))
        total_2025 = money(sum(p[3] for p in inclus if p[0].year == 2025))
        total_2026 = money(sum(p[3] for p in inclus if p[0].year == 2026))

        print("=== Lignes EXCLUES (non importées) ===")
        for d, piece, lib, mt, _ in exclus:
            print(f"  - {d.isoformat()} pièce {piece}: {mt:,.0f} F — {lib}")
        print()
        print("=== Lignes À IMPORTER ===")
        for d, piece, lib, mt, _ in inclus:
            print(f"  + {d.isoformat()} pièce {piece}: {mt:,.0f} F — {lib}")
        print()
        print(f"Total 2025 importé : {total_2025:,.0f} F  (relevé annonce {RELEVE_TOTAL_2025:,.0f})")
        print(f"Total 2026 importé : {total_2026:,.0f} F  (relevé annonce {RELEVE_TOTAL_2026:,.0f})")
        print(f"Cumul importé      : {total_inclus:,.0f} F  (relevé annonce {RELEVE_CUMUL:,.0f})")
        ecart_cumul = money(total_inclus - RELEVE_CUMUL)
        if ecart_cumul:
            print(f"Écart vs cumul relevé : {ecart_cumul:,.0f} F")
        print()

        # Snapshot factures avant
        factures = (
            Facture.query.filter(
                Facture.client_id == client.id,
                Facture.statut != "annulee",
                Facture.statut != "brouillon",
            )
            .order_by(Facture.date_emission.asc(), Facture.id.asc())
            .all()
        )
        ca = money(sum(Decimal(f.total_ttc or 0) for f in factures))
        deja_paye = money(
            sum(
                Decimal(p.montant or 0)
                for p in PaiementClient.query.filter_by(client_id=client.id).all()
            )
        )
        reste_avant = money(sum(Decimal(f.reste_a_payer or 0) for f in factures))
        print(f"Factures actives : {len(factures)}")
        print(f"CA TTC (hors annulées/brouillons) : {ca:,.0f} F")
        print(f"Déjà encaissé en base             : {deja_paye:,.0f} F")
        print(f"Reste à payer avant               : {reste_avant:,.0f} F")
        print()

        # Working copy of open invoices (refresh reste from DB via recalcul)
        for f in factures:
            recalculer_facture_apres_paiements(f)
        ouvertes = [
            f
            for f in factures
            if f.statut in ("emise", "partiellement_payee") and money(f.reste_a_payer or 0) > 0
        ]
        ouvertes.sort(key=lambda f: (f.date_emission or date.min, f.id or 0))

        created = 0
        skipped = 0
        partial_orphan = Decimal("0.00")
        details_new = []

        for d, piece, lib, mt, _ in inclus:
            ref = ref_paiement(d, piece)
            exist = PaiementClient.query.filter_by(reference=ref).first()
            if exist:
                print(f"  = skip {ref} (déjà présent, {exist.montant} F)")
                skipped += 1
                continue

            allocations, reliquat = allocate_fifo(ouvertes, money(mt))
            if not allocations:
                print(f"  ! {ref} {mt:,.0f} F — aucune facture ouverte pour affectation")
                partial_orphan = money(partial_orphan + mt)
                continue
            if reliquat > 0:
                print(
                    f"  ! {ref} : {reliquat:,.0f} F non affectés "
                    f"(solde ouvert insuffisant pour {mt:,.0f} F)"
                )
                partial_orphan = money(partial_orphan + reliquat)

            for facture, part in allocations:
                row = PaiementClient(
                    client_id=client.id,
                    facture_id=facture.id,
                    reference=ref,
                    montant=part,
                    mode_paiement="virement",
                    date_paiement=d,
                    justificatif=None,
                    created_by=user.id,
                )
                if dry:
                    details_new.append((ref, d, facture.numero, part, lib))
                else:
                    db.session.add(row)
                    details_new.append((ref, d, facture.numero, part, lib))
                created += 1

            # Recalcul local après chaque encaissement (dans le run)
            touched = {f.id for f, _ in allocations}
            for f in factures:
                if f.id in touched:
                    # En dry-run on a déjà baissé reste_a_payer localement
                    if not dry:
                        db.session.flush()
                        recalculer_facture_apres_paiements(f)
                    elif money(f.reste_a_payer or 0) <= 0:
                        f.statut = "payee"
                    else:
                        f.statut = "partiellement_payee"

            ouvertes = [
                f
                for f in factures
                if f.statut in ("emise", "partiellement_payee")
                and money(f.reste_a_payer or 0) > 0
            ]
            ouvertes.sort(key=lambda f: (f.date_emission or date.min, f.id or 0))

        print()
        print(f"Lignes paiement créées (détail facture) : {created}")
        print(f"Encaissements déjà présents (skip)      : {skipped}")
        if partial_orphan:
            print(f"Montant non affecté / orphelin          : {partial_orphan:,.0f} F")

        if details_new:
            print()
            print("=== Affectations ===")
            for ref, d, num, part, lib in details_new:
                print(f"  {ref} → {num}: {part:,.0f} F")

        if not dry:
            # Recalcul final toutes factures + solde client
            for f in Facture.query.filter_by(client_id=client.id).all():
                recalculer_facture_apres_paiements(f)
            _recompute_client_solde(client.id)
            db.session.commit()
            print()
            print("Commit OK.")
        else:
            db.session.rollback()
            print()
            print("Dry-run : rien écrit. Relancer avec --apply pour enregistrer.")

        # État final (relecture DB si apply, sinon estimation)
        if not dry:
            for f in factures:
                db.session.refresh(f)
            client = Client.query.get(client.id)
            reste_apres = money(
                sum(
                    Decimal(f.reste_a_payer or 0)
                    for f in Facture.query.filter(
                        Facture.client_id == client.id,
                        Facture.statut.in_(["emise", "partiellement_payee"]),
                    ).all()
                )
            )
            paye_apres = money(
                sum(
                    Decimal(p.montant or 0)
                    for p in PaiementClient.query.filter_by(client_id=client.id).all()
                )
            )
        else:
            reste_apres = money(sum(Decimal(f.reste_a_payer or 0) for f in factures if f.statut in ("emise", "partiellement_payee")))
            paye_apres = money(deja_paye + total_inclus - partial_orphan)

        print()
        print("=== Bilan ===")
        print(f"Total encaissé (base)     : {paye_apres:,.0f} F")
        print(f"Reste dû (ouvert)         : {reste_apres:,.0f} F")
        print(f"Solde client encours      : {money(client.solde_encours or 0):,.0f} F")
        print(f"Relevé solde au 16/09/2026: {RELEVE_SOLDE_DU_2026_09_16:,.0f} F")
        ecart_solde = money(reste_apres - RELEVE_SOLDE_DU_2026_09_16)
        if ecart_solde:
            print(
                f"Écart solde vs relevé     : {ecart_solde:,.0f} F "
                f"(factures manquantes/en trop ou écart relevé 51 kF)"
            )
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
