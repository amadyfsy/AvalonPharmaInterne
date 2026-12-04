#!/usr/bin/env python3
"""Relevé complet Hôpital Abdou Aziz Sy (Tivaouane) — rien n’est ignoré.

Chaque ligne du relevé (2025 → 16/09/2026) est enregistrée dans
`releves_clients_lignes`, avec un traitement explicite :

  applique  → encaissement Avalon (PaiementClient), répartition FIFO
  lie       → report / doublon de pièce déjà encaissée (pas de 2e débit)
  controle  → total de période ou facturation (pas un encaissement)

Ainsi l’historique hopital est exhaustif, sans fausser le solde Avalon.

Usage — PythonAnywhere (DMS07) :

  cd ~/AvalonPharmaInterne && git pull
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

SOURCE = "hopital-tivaouane-2025-2026"
RELEVE_TOTAL_2025 = Decimal("4776000")
RELEVE_TOTAL_2026 = Decimal("4333400")
RELEVE_CUMUL = Decimal("9109400")
RELEVE_SOLDE_DU = Decimal("7734200")

# Toutes les lignes du relevé — aucune omise.
# traitement: applique | lie | controle
# lie_code: code_ligne de la pièce d’origine si report/doublon
LIGNES = [
    # ——— 2025 ———
    {
        "date": date(2025, 1, 1),
        "piece": "RAN",
        "libelle": "Report des règlements antérieurs non lettrés",
        "montant": Decimal("1315000"),
        "nature": "ran",
        "traitement": "applique",
        "motif": "RAN 2025 : ouverture de compte Avalon (règlements 2024 non encore saisis).",
    },
    {
        "date": date(2025, 2, 13),
        "piece": "18",
        "libelle": "Virement Avalon Pharma",
        "montant": Decimal("240000"),
        "nature": "paiement",
        "traitement": "applique",
        "motif": "Virement hopital — pièce 18.",
    },
    {
        "date": date(2025, 3, 7),
        "piece": "39",
        "libelle": "Virement Avalon Pharma",
        "montant": Decimal("445000"),
        "nature": "paiement",
        "traitement": "applique",
        "motif": "Virement hopital — pièce 39.",
    },
    {
        "date": date(2025, 6, 4),
        "piece": "8",
        "libelle": "Virement Avalon Pharma",
        "montant": Decimal("596000"),
        "nature": "paiement",
        "traitement": "applique",
        "motif": "Virement hopital — pièce 8.",
    },
    {
        "date": date(2025, 6, 24),
        "piece": "74",
        "libelle": "Virement Avalon Pharma",
        "montant": Decimal("500000"),
        "nature": "paiement",
        "traitement": "applique",
        "motif": "Virement hopital — pièce 74.",
    },
    {
        "date": date(2025, 9, 26),
        "piece": "68",
        "libelle": "Paiement / Médicaments et produits",
        "montant": Decimal("356000"),
        "nature": "paiement",
        "traitement": "applique",
        "motif": "Paiement hopital — pièce 68.",
    },
    {
        "date": date(2025, 10, 7),
        "piece": "6",
        "libelle": "Virement Avalon Pharma",
        "montant": Decimal("175000"),
        "nature": "paiement",
        "traitement": "applique",
        "motif": "Virement hopital — pièce 6.",
    },
    {
        "date": date(2025, 11, 19),
        "piece": "31",
        "libelle": "Paiement médicaments",
        "montant": Decimal("300000"),
        "nature": "paiement",
        "traitement": "applique",
        "motif": "Paiement hopital — pièce 31.",
    },
    {
        "date": date(2025, 11, 24),
        "piece": "42",
        "libelle": "Achats et produits",
        "montant": Decimal("1175000"),
        "nature": "paiement",
        "traitement": "applique",
        "motif": "Paiement hopital — pièce 42.",
    },
    {
        "date": date(2025, 11, 28),
        "piece": "28",
        "libelle": "Achat / Paiement médicaments",
        "montant": Decimal("410000"),
        "nature": "paiement",
        "traitement": "applique",
        "motif": "Paiement hopital — pièce 28.",
    },
    {
        "date": date(2025, 12, 23),
        "piece": "47",
        "libelle": "Achat / Paiement (mouvement global / facturation)",
        "montant": Decimal("6043000"),
        "nature": "facturation",
        "traitement": "controle",
        "motif": (
            "Crédit hopital (factures d’achats), pas un débit de règlement. "
            "Conservé pour contrôle vs CA Avalon — ne doit pas réduire la créance."
        ),
    },
    {
        "date": date(2025, 12, 31),
        "piece": "TOTAL2025",
        "libelle": "Cumul des règlements (Débits) 2025 — annoncé",
        "montant": RELEVE_TOTAL_2025,
        "nature": "total",
        "traitement": "controle",
        "motif": "Total annoncé par l’hopital pour 2025 (contrôle d’équilibre).",
    },
    # ——— 2026 ———
    {
        "date": date(2026, 1, 1),
        "piece": "RAN",
        "libelle": "Report des règlements / opérations antérieures",
        "montant": Decimal("240000"),
        "nature": "ran",
        "traitement": "lie",
        "lie_code": "TIV-20250213-18",
        "motif": (
            "RAN 2026 = report du virement 13/02/2025 pièce 18 (240 000 F). "
            "Déjà encaissé en 2025 — lié, pas re-débité."
        ),
    },
    {
        "date": date(2026, 1, 1),
        "piece": "38",
        "libelle": "Vrt Avalon Pharma",
        "montant": Decimal("490000"),
        "nature": "paiement",
        "traitement": "applique",
        "motif": "Virement hopital — pièce 38.",
    },
    {
        "date": date(2026, 1, 1),
        "piece": "39",
        "libelle": "Virement Avalon Pharma",
        "montant": Decimal("445000"),
        "nature": "paiement",
        "traitement": "lie",
        "lie_code": "TIV-20250307-39",
        "motif": (
            "Même pièce 39 / 445 000 F déjà encaissée le 07/03/2025. "
            "Report hopital 2026 — lié, pas re-débité."
        ),
    },
    {
        "date": date(2026, 1, 1),
        "piece": "44",
        "libelle": "Virement Avalon Pharma",
        "montant": Decimal("825000"),
        "nature": "paiement",
        "traitement": "applique",
        "motif": "Virement hopital — pièce 44.",
    },
    {
        "date": date(2026, 6, 30),
        "piece": "58",
        "libelle": "Vrt Avalon Pharma",
        "montant": Decimal("1347000"),
        "nature": "paiement",
        "traitement": "applique",
        "motif": "Virement hopital — pièce 58.",
    },
    {
        "date": date(2026, 7, 8),
        "piece": "18",
        "libelle": "Virement Avalon Pharma",
        "montant": Decimal("986400"),
        "nature": "paiement",
        "traitement": "applique",
        "motif": "Virement hopital — pièce 18 (2026).",
    },
    {
        "date": date(2026, 8, 13),
        "piece": "33",
        "libelle": "Paiement produit service (cumul période)",
        "montant": Decimal("4333400"),
        "nature": "total",
        "traitement": "controle",
        "motif": (
            "Égal au cumul des règlements 2026 (RAN inclus côté hopital). "
            "Ligne de total / synthèse — pas un 2e encaissement."
        ),
    },
    {
        "date": date(2026, 9, 16),
        "piece": "TOTAL2026",
        "libelle": "Cumul des règlements (Débits) 2026 — annoncé",
        "montant": RELEVE_TOTAL_2026,
        "nature": "total",
        "traitement": "controle",
        "motif": "Total annoncé par l’hopital pour 2026 jusqu’au 16/09.",
    },
    {
        "date": date(2026, 9, 16),
        "piece": "CUMUL",
        "libelle": "Cumul des paiements 2025+2026 — annoncé",
        "montant": RELEVE_CUMUL,
        "nature": "total",
        "traitement": "controle",
        "motif": "9 109 400 F annoncés ; solde restant dû annoncé 7 734 200 F.",
    },
]


def money(v) -> Decimal:
    return Decimal(str(v)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def code_ligne(d: date, piece: str) -> str:
    piece_s = re.sub(r"[^A-Za-z0-9]+", "", str(piece)).upper() or "X"
    return f"TIV-{d.strftime('%Y%m%d')}-{piece_s}"


def find_client(Client):
    aliases = {
        "hopital tivaouane",
        "hopital mame abdou aziz sy dabakh de tivaouane",
        "hopital abdou aziz sy de tivaouane",
        "hopital abdou aziz sy",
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


def ensure_releve_table(db) -> None:
    from app.models.releve_client import ReleveClientLigne

    ReleveClientLigne.__table__.create(bind=db.engine, checkfirst=True)


def allocate_fifo(factures, montant: Decimal):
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
        f.reste_a_payer = money(reste - part)
    return out, restant


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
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
    from app.models.releve_client import ReleveClientLigne
    from app.models.user import User

    app = create_app()
    with app.app_context():
        ensure_releve_table(db)
        client = find_client(Client)
        if not client:
            print("ERREUR: client Hôpital Tivaouane introuvable.")
            return 1
        user = User.query.order_by(User.id.asc()).first()
        if not user:
            print("ERREUR: aucun utilisateur.")
            return 1

        print(f"Client #{client.id} — {client.raison_sociale}")
        print(f"Mode: {'APPLY' if args.apply else 'DRY-RUN'}")
        print(f"Lignes relevé : {len(LIGNES)} (toutes conservées)")
        print()

        # Préparer factures
        factures = (
            Facture.query.filter(
                Facture.client_id == client.id,
                Facture.statut.notin_(["annulee", "brouillon"]),
            )
            .order_by(Facture.date_emission.asc(), Facture.id.asc())
            .all()
        )
        for f in factures:
            recalculer_facture_apres_paiements(f)

        ouvertes = [
            f
            for f in factures
            if f.statut in ("emise", "partiellement_payee") and money(f.reste_a_payer or 0) > 0
        ]
        ouvertes.sort(key=lambda f: (f.date_emission or date.min, f.id or 0))

        ca = money(sum(Decimal(f.total_ttc or 0) for f in factures))
        print(f"Factures actives : {len(factures)} | CA TTC : {ca:,.0f} F")
        print(
            f"Reste ouvert avant : "
            f"{money(sum(Decimal(f.reste_a_payer or 0) for f in ouvertes)):,.0f} F"
        )
        print()

        total_applique = Decimal("0.00")
        total_lie = Decimal("0.00")
        total_controle = Decimal("0.00")
        nb_pay_rows = 0
        orphan = Decimal("0.00")
        refs_appliquees: dict[str, str] = {}  # code_ligne -> paiement_reference

        print("=== Traitement de chaque ligne (aucune ignorée) ===")
        for raw in LIGNES:
            d = raw["date"]
            piece = raw["piece"]
            code = code_ligne(d, piece)
            mt = money(raw["montant"])
            traitement = raw["traitement"]
            nature = raw["nature"]
            libelle = raw["libelle"]
            motif = raw.get("motif") or ""
            lie_code = raw.get("lie_code")

            # Upsert archive relevé
            row = ReleveClientLigne.query.filter_by(code_ligne=code).first()
            if row is None:
                row = ReleveClientLigne(
                    client_id=client.id,
                    source=SOURCE,
                    date_piece=d,
                    piece=str(piece),
                    libelle=libelle,
                    montant=mt,
                    nature=nature,
                    traitement=traitement,
                    motif=motif,
                    code_ligne=code,
                    lie_code_ligne=lie_code,
                )
                if not dry:
                    db.session.add(row)
                action_arch = "archive+"
            else:
                row.libelle = libelle
                row.montant = mt
                row.nature = nature
                row.traitement = traitement
                row.motif = motif
                row.lie_code_ligne = lie_code
                action_arch = "archive="

            pay_ref = code  # même code pour traçabilité paiement ↔ relevé

            if traitement == "controle":
                total_controle = money(total_controle + mt)
                print(f"  [controle] {code} {mt:,.0f} F — {libelle}")
                print(f"             {motif}")
                continue

            if traitement == "lie":
                total_lie = money(total_lie + mt)
                # Pointer vers la référence d’encaissement d’origine
                origin_ref = lie_code or ""
                if not dry:
                    row.paiement_reference = origin_ref
                print(f"  [lie]      {code} {mt:,.0f} F → {origin_ref}")
                print(f"             {motif}")
                continue

            # traitement == applique
            total_applique = money(total_applique + mt)
            existing = PaiementClient.query.filter_by(reference=pay_ref).first()
            if existing:
                if not dry:
                    row.paiement_reference = pay_ref
                refs_appliquees[code] = pay_ref
                print(f"  [applique] {code} {mt:,.0f} F — déjà en base, skip écriture")
                continue

            allocations, reliquat = allocate_fifo(ouvertes, mt)
            if not allocations:
                print(f"  [applique] {code} {mt:,.0f} F — AUCUNE facture ouverte !")
                orphan = money(orphan + mt)
                continue
            if reliquat > 0:
                print(f"  [applique] {code} : reliquat non affecté {reliquat:,.0f} F")
                orphan = money(orphan + reliquat)

            for facture, part in allocations:
                if not dry:
                    db.session.add(
                        PaiementClient(
                            client_id=client.id,
                            facture_id=facture.id,
                            reference=pay_ref,
                            montant=part,
                            mode_paiement="virement",
                            date_paiement=d,
                            justificatif=None,
                            created_by=user.id,
                        )
                    )
                nb_pay_rows += 1
                print(f"  [applique] {code} → {facture.numero}: {part:,.0f} F")

            if not dry:
                db.session.flush()
                row.paiement_reference = pay_ref
                touched = {f.id for f, _ in allocations}
                for f in factures:
                    if f.id in touched:
                        recalculer_facture_apres_paiements(f)
            else:
                for f, _ in allocations:
                    if money(f.reste_a_payer or 0) <= 0:
                        f.statut = "payee"
                    else:
                        f.statut = "partiellement_payee"

            refs_appliquees[code] = pay_ref
            ouvertes = [
                f
                for f in factures
                if f.statut in ("emise", "partiellement_payee")
                and money(f.reste_a_payer or 0) > 0
            ]
            ouvertes.sort(key=lambda f: (f.date_emission or date.min, f.id or 0))

        # Contrôles d’équilibre
        print()
        print("=== Contrôles ===")
        # Somme des débits 2026 côté hopital (lignes nature ran/paiement de 2026)
        debits_2026_hopital = money(
            sum(
                r["montant"]
                for r in LIGNES
                if r["date"].year == 2026 and r["nature"] in ("ran", "paiement")
            )
        )
        print(f"Débits 2026 hopital (détail)     : {debits_2026_hopital:,.0f} F")
        print(f"Total annoncé 2026 / pièce 33    : {RELEVE_TOTAL_2026:,.0f} F")
        if debits_2026_hopital == RELEVE_TOTAL_2026:
            print("  ✓ détail 2026 = total annoncé")
        else:
            print(f"  ✗ écart détail/total 2026 : {money(debits_2026_hopital - RELEVE_TOTAL_2026):,.0f} F")

        debits_2025_hopital = money(
            sum(
                r["montant"]
                for r in LIGNES
                if r["date"].year == 2025 and r["nature"] in ("ran", "paiement")
            )
        )
        print(f"Débits 2025 hopital (détail)     : {debits_2025_hopital:,.0f} F")
        print(f"Total annoncé 2025               : {RELEVE_TOTAL_2025:,.0f} F")
        ecart_2025 = money(debits_2025_hopital - RELEVE_TOTAL_2025)
        if ecart_2025:
            print(
                f"  ⚠ écart {ecart_2025:,.0f} F entre somme des pièces 2025 et total annoncé "
                f"(toutes les pièces restent archivées ; Avalon encaissse le détail)."
            )
        else:
            print("  ✓ détail 2025 = total annoncé")

        print()
        print(f"Encaissements Avalon (applique)  : {total_applique:,.0f} F")
        print(f"Reports liés (lie, sans 2e débit): {total_lie:,.0f} F")
        print(f"Lignes contrôle (totaux/factu.)  : {total_controle:,.0f} F (non encaissés)")
        print(f"Écritures PaiementClient créées  : {nb_pay_rows}")
        if orphan:
            print(f"⚠ Montant non affectable         : {orphan:,.0f} F")

        # Facturation 2025 vs CA
        factu = next(r for r in LIGNES if r["piece"] == "47")
        print(
            f"Contrôle facturation pièce 47    : {money(factu['montant']):,.0f} F "
            f"vs CA client {ca:,.0f} F"
        )

        if not dry:
            for f in Facture.query.filter_by(client_id=client.id).all():
                recalculer_facture_apres_paiements(f)
            _recompute_client_solde(client.id)
            db.session.commit()
            print()
            print("Commit OK — relevé complet + encaissements.")
        else:
            db.session.rollback()
            print()
            print("Dry-run : rien écrit. Relancer avec --apply.")

        if not dry:
            client = Client.query.get(client.id)
            reste = money(
                sum(
                    Decimal(f.reste_a_payer or 0)
                    for f in Facture.query.filter(
                        Facture.client_id == client.id,
                        Facture.statut.in_(["emise", "partiellement_payee"]),
                    ).all()
                )
            )
            paye = money(
                sum(
                    Decimal(p.montant or 0)
                    for p in PaiementClient.query.filter_by(client_id=client.id).all()
                )
            )
            n_releve = ReleveClientLigne.query.filter_by(client_id=client.id, source=SOURCE).count()
        else:
            reste = money(
                sum(
                    Decimal(f.reste_a_payer or 0)
                    for f in factures
                    if f.statut in ("emise", "partiellement_payee")
                )
            )
            paye = total_applique
            n_releve = len(LIGNES)

        print()
        print("=== Bilan Avalon ===")
        print(f"Lignes relevé en archive : {n_releve}")
        print(f"Total encaissé           : {paye:,.0f} F")
        print(f"Reste dû ouvert          : {reste:,.0f} F")
        print(f"Solde client             : {money(getattr(client, 'solde_encours', 0) or 0):,.0f} F")
        print(f"Solde relevé au 16/09/26 : {RELEVE_SOLDE_DU:,.0f} F")
        print(f"Écart solde              : {money(reste - RELEVE_SOLDE_DU):,.0f} F")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
