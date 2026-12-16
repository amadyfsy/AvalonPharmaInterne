#!/usr/bin/env python3
"""Grand livre Hôpital / CHR Saint-Louis (LT-CL Mamadou Diouf) → Avalon Pharma.

Source : Grand Livre compte 4011151 AVALON PHARMA
  - 2025 : 02/01/2025 → 31/12/2025
  - 2026 : 02/01/2026 → (extrait au 16/12/2026)

Rien n’est ignoré : chaque ligne est archivée dans `releves_clients_lignes`.

  applique  → encaissement Avalon (PaiementClient), FIFO sur factures
  controle  → factures hopital / totaux / soldes (pas un 2e encaissement)

Totaux grand livre :
  Débits 2025 (période) : 30 232 400 F  (+ RAN antérieur 4 360 850 F)
  Débits 2026 (période) : 44 718 250 F
  Solde créditeur hopital au 15/10/2026 : 2 782 150 F (dû à Avalon)

Usage — PythonAnywhere (DMS07) :

  cd ~/AvalonPharmaInterne && git pull
  unset DATABASE_URL MYSQL_USER MYSQL_PASSWORD MYSQL_HOST MYSQL_DATABASE
  ~/.virtualenvs/avalon-interne/bin/python sql/seed_paiements_chr_saint_louis.py
  ~/.virtualenvs/avalon-interne/bin/python sql/seed_paiements_chr_saint_louis.py --apply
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

SOURCE = "chr-saint-louis-gl-2025-2026"
PREFIX = "STL"

# Totaux du grand livre (contrôle)
RAN_AVANT_2025_DEBIT = Decimal("4360850")
RAN_AVANT_2025_CREDIT = Decimal("16249000")
RAN_AVANT_2025_SOLDE = Decimal("11888150")  # dû (absolu du solde créditeur)

DEBIT_2025 = Decimal("30232400")
CREDIT_2025 = Decimal("38534650")
SOLDE_FIN_2025 = Decimal("20190400")  # dû

DEBIT_2026 = Decimal("44718250")
CREDIT_2026 = Decimal("27310000")
SOLDE_FIN_2026 = Decimal("2782150")  # dû au 15/10/2026

# mode: virement | cheque
LIGNES = [
    # ——— Ouverture / RAN avant 2025 ———
    {
        "date": date(2025, 1, 1),
        "piece": "RAN2025",
        "libelle": "Cumuls antérieurs au 02/01/2025 — débits (règlements)",
        "montant": RAN_AVANT_2025_DEBIT,
        "nature": "ran",
        "traitement": "applique",
        "mode": "virement",
        "motif": "RAN débits avant 2025 (grand livre). Encaissements antérieurs non encore saisis Avalon.",
    },
    {
        "date": date(2025, 1, 1),
        "piece": "RAN2025CR",
        "libelle": "Cumuls antérieurs au 02/01/2025 — crédits (facturation)",
        "montant": RAN_AVANT_2025_CREDIT,
        "nature": "facturation",
        "traitement": "controle",
        "motif": f"RAN crédits avant 2025. Solde dû annoncé {RAN_AVANT_2025_SOLDE:,.0f} F.",
    },
    # ——— Débits 2025 (paiements) ———
    {
        "date": date(2025, 1, 21),
        "piece": "CHQ1818488",
        "libelle": "CHQ N°1818488",
        "montant": Decimal("2500000"),
        "nature": "paiement",
        "traitement": "applique",
        "mode": "cheque",
        "motif": "Grand livre 2025 — chèque.",
    },
    {
        "date": date(2025, 3, 20),
        "piece": "CHQ1818553",
        "libelle": "CHQ N°1818553",
        "montant": Decimal("1916000"),
        "nature": "paiement",
        "traitement": "applique",
        "mode": "cheque",
        "motif": "Grand livre 2025 — chèque.",
    },
    {
        "date": date(2025, 3, 25),
        "piece": "FACT20250302",
        "libelle": "FACT N° 2025/03/02",
        "montant": Decimal("130000"),
        "nature": "facturation",
        "traitement": "controle",
        "motif": "Crédit hopital (facture) — contrôle vs factures Avalon.",
    },
    {
        "date": date(2025, 3, 27),
        "piece": "CHQ1818571",
        "libelle": "CHQ N°1818571",
        "montant": Decimal("3010000"),
        "nature": "paiement",
        "traitement": "applique",
        "mode": "cheque",
        "motif": "Grand livre 2025 — chèque.",
    },
    {
        "date": date(2025, 4, 7),
        "piece": "FACT20250401",
        "libelle": "FACT N°2025/04/01",
        "montant": Decimal("700000"),
        "nature": "facturation",
        "traitement": "controle",
        "motif": "Crédit hopital (facture).",
    },
    {
        "date": date(2025, 4, 25),
        "piece": "CHQ1818604",
        "libelle": "CHQ N°1818604",
        "montant": Decimal("508000"),
        "nature": "paiement",
        "traitement": "applique",
        "mode": "cheque",
        "motif": "Grand livre 2025 — chèque.",
    },
    {
        "date": date(2025, 5, 12),
        "piece": "FACT202505012",
        "libelle": "FACT N°2025/05/012",
        "montant": Decimal("7350000"),
        "nature": "facturation",
        "traitement": "controle",
        "motif": "Crédit hopital (facture).",
    },
    {
        "date": date(2025, 5, 14),
        "piece": "CHQ1818641",
        "libelle": "CHQ N°1818641",
        "montant": Decimal("2000000"),
        "nature": "paiement",
        "traitement": "applique",
        "mode": "cheque",
        "motif": "Grand livre 2025 — chèque.",
    },
    {
        "date": date(2025, 6, 4),
        "piece": "VIR20250604",
        "libelle": "VIREMENT/AVALON",
        "montant": Decimal("3000000"),
        "nature": "paiement",
        "traitement": "applique",
        "mode": "virement",
        "motif": "Grand livre 2025 — virement.",
    },
    {
        "date": date(2025, 6, 27),
        "piece": "FACT202506017",
        "libelle": "FACT N°2025/06/017",
        "montant": Decimal("2249400"),
        "nature": "facturation",
        "traitement": "controle",
        "motif": "Crédit hopital (facture).",
    },
    {
        "date": date(2025, 6, 27),
        "piece": "FACT202506018",
        "libelle": "FACT N°2025/06/018",
        "montant": Decimal("1119000"),
        "nature": "facturation",
        "traitement": "controle",
        "motif": "Crédit hopital (facture).",
    },
    {
        "date": date(2025, 7, 16),
        "piece": "VIR2806",
        "libelle": "VIREMENT/AVALON (pièce 2806)",
        "montant": Decimal("1500000"),
        "nature": "paiement",
        "traitement": "applique",
        "mode": "virement",
        "motif": "Grand livre 2025 — virement pièce 2806.",
    },
    {
        "date": date(2025, 7, 23),
        "piece": "CHQ1818096",
        "libelle": "CHQ N°1818096",
        "montant": Decimal("1500000"),
        "nature": "paiement",
        "traitement": "applique",
        "mode": "cheque",
        "motif": "Grand livre 2025 — chèque.",
    },
    {
        "date": date(2025, 9, 19),
        "piece": "FACT20250902",
        "libelle": "FACT N°2025/09/02",
        "montant": Decimal("7080000"),
        "nature": "facturation",
        "traitement": "controle",
        "motif": "Crédit hopital (facture).",
    },
    {
        "date": date(2025, 10, 1),
        "piece": "VIR20251001A",
        "libelle": "VIREMENT/AVALON",
        "montant": Decimal("1119000"),
        "nature": "paiement",
        "traitement": "applique",
        "mode": "virement",
        "motif": "Grand livre 2025 — virement (1/2).",
    },
    {
        "date": date(2025, 10, 1),
        "piece": "VIR20251001B",
        "libelle": "VIREMENT/AVALON",
        "montant": Decimal("1350000"),
        "nature": "paiement",
        "traitement": "applique",
        "mode": "virement",
        "motif": "Grand livre 2025 — virement (2/2).",
    },
    {
        "date": date(2025, 10, 31),
        "piece": "FACT20251101",
        "libelle": "FACT N°2025/11/01",
        "montant": Decimal("15706250"),
        "nature": "facturation",
        "traitement": "controle",
        "motif": "Crédit hopital (facture).",
    },
    {
        "date": date(2025, 11, 17),
        "piece": "FACT20251105",
        "libelle": "FACT N°2025/11/05",
        "montant": Decimal("4200000"),
        "nature": "facturation",
        "traitement": "controle",
        "motif": "Crédit hopital (facture).",
    },
    {
        "date": date(2025, 12, 3),
        "piece": "VIR20251203",
        "libelle": "VIREMENT/AVALON",
        "montant": Decimal("2249400"),
        "nature": "paiement",
        "traitement": "applique",
        "mode": "virement",
        "motif": "Grand livre 2025 — virement.",
    },
    {
        "date": date(2025, 12, 5),
        "piece": "VIR20251205",
        "libelle": "VIREMENT/AVALON",
        "montant": Decimal("7080000"),
        "nature": "paiement",
        "traitement": "applique",
        "mode": "virement",
        "motif": "Grand livre 2025 — virement.",
    },
    {
        "date": date(2025, 12, 23),
        "piece": "VIR20251223",
        "libelle": "VIREMENT/AVALON",
        "montant": Decimal("2500000"),
        "nature": "paiement",
        "traitement": "applique",
        "mode": "virement",
        "motif": "Grand livre 2025 — virement.",
    },
    {
        "date": date(2025, 12, 31),
        "piece": "TOTAL2025D",
        "libelle": "Total période 2025 — débits",
        "montant": DEBIT_2025,
        "nature": "total",
        "traitement": "controle",
        "motif": "Contrôle total débits 2025 (hors RAN).",
    },
    {
        "date": date(2025, 12, 31),
        "piece": "TOTAL2025C",
        "libelle": "Total période 2025 — crédits",
        "montant": CREDIT_2025,
        "nature": "total",
        "traitement": "controle",
        "motif": f"Contrôle total crédits 2025. Solde fin 2025 dû {SOLDE_FIN_2025:,.0f} F.",
    },
    # ——— 2026 ———
    {
        "date": date(2026, 1, 1),
        "piece": "RAN2026",
        "libelle": "Cumuls antérieurs au 02/01/2026 (report solde)",
        "montant": SOLDE_FIN_2025,
        "nature": "ran",
        "traitement": "controle",
        "motif": (
            "Report du solde fin 2025 (−20 190 400 F côté hopital). "
            "Déjà couvert par RAN + paiements 2025 Avalon — pas de 2e encaissement."
        ),
    },
    {
        "date": date(2026, 1, 30),
        "piece": "VIR20260130",
        "libelle": "VIREMENT/AVALON",
        "montant": Decimal("1700000"),
        "nature": "paiement",
        "traitement": "applique",
        "mode": "virement",
        "motif": "Grand livre 2026 — virement.",
    },
    {
        "date": date(2026, 2, 5),
        "piece": "CHQ1819030",
        "libelle": "CHQ N°1819030/LAMINE FARBA SY",
        "montant": Decimal("2000000"),
        "nature": "paiement",
        "traitement": "applique",
        "mode": "cheque",
        "motif": "Grand livre 2026 — chèque.",
    },
    {
        "date": date(2026, 2, 28),
        "piece": "VIR20260228",
        "libelle": "VIREMENT/AVALON",
        "montant": Decimal("4000000"),
        "nature": "paiement",
        "traitement": "applique",
        "mode": "virement",
        "motif": "Grand livre 2026 — virement.",
    },
    {
        "date": date(2026, 3, 16),
        "piece": "VIR28122112",
        "libelle": "VIREMENT/AVALON (pièce 28122112)",
        "montant": Decimal("3000000"),
        "nature": "paiement",
        "traitement": "applique",
        "mode": "virement",
        "motif": "Grand livre 2026 — virement.",
    },
    {
        "date": date(2026, 4, 16),
        "piece": "VIR20260416",
        "libelle": "VIREMENT/AVALON",
        "montant": Decimal("4000000"),
        "nature": "paiement",
        "traitement": "applique",
        "mode": "virement",
        "motif": "Grand livre 2026 — virement.",
    },
    {
        "date": date(2026, 4, 16),
        "piece": "FACT260401",
        "libelle": "FACT N° 26/04/01 / AVALON PHARMA",
        "montant": Decimal("270000"),
        "nature": "facturation",
        "traitement": "controle",
        "motif": "Crédit hopital (facture).",
    },
    {
        "date": date(2026, 4, 22),
        "piece": "CHQ2171378",
        "libelle": "CHQ N°2171378/AVALON PHARMA",
        "montant": Decimal("2706250"),
        "nature": "paiement",
        "traitement": "applique",
        "mode": "cheque",
        "motif": "Grand livre 2026 — chèque.",
    },
    {
        "date": date(2026, 6, 8),
        "piece": "FACT20260603",
        "libelle": "FACT N° 2026/06/03 / AVALON PHARMA",
        "montant": Decimal("1298000"),
        "nature": "facturation",
        "traitement": "controle",
        "motif": "Crédit hopital (facture).",
    },
    {
        "date": date(2026, 6, 8),
        "piece": "FACT20260604",
        "libelle": "FACT N° 2026/06/04 / AVALON PHARMA",
        "montant": Decimal("164000"),
        "nature": "facturation",
        "traitement": "controle",
        "motif": "Crédit hopital (facture).",
    },
    {
        "date": date(2026, 7, 9),
        "piece": "CHQ1819229",
        "libelle": "CHQ N°1819229/AVALON",
        "montant": Decimal("2114000"),
        "nature": "paiement",
        "traitement": "applique",
        "mode": "cheque",
        "motif": "Grand livre 2026 — chèque.",
    },
    {
        "date": date(2026, 7, 13),
        "piece": "FACT260608",
        "libelle": "FACT N° 26/06/08 / AVALON PHARMA",
        "montant": Decimal("13710000"),
        "nature": "facturation",
        "traitement": "controle",
        "motif": "Crédit hopital (facture).",
    },
    {
        "date": date(2026, 7, 13),
        "piece": "FACT260609",
        "libelle": "FACT N° 26/06/09 / AVALON PHARMA",
        "montant": Decimal("288000"),
        "nature": "facturation",
        "traitement": "controle",
        "motif": "Crédit hopital (facture).",
    },
    {
        "date": date(2026, 7, 24),
        "piece": "VIR20260724",
        "libelle": "VIREMENT/AVALON PHARMA",
        "montant": Decimal("5000000"),
        "nature": "paiement",
        "traitement": "applique",
        "mode": "virement",
        "motif": "Grand livre 2026 — virement.",
    },
    {
        "date": date(2026, 7, 31),
        "piece": "TVA26052812",
        "libelle": "FACT N° 2026/06/03/Avalon Pharma (TVA — débit)",
        "montant": Decimal("198000"),
        "nature": "paiement",
        "traitement": "applique",
        "mode": "virement",
        "motif": (
            "Écriture TVA en débit sur le compte fournisseur (réduit la dette). "
            "Traitée comme encaissement/ajustement Avalon."
        ),
    },
    {
        "date": date(2026, 8, 10),
        "piece": "CHQ1819277",
        "libelle": "CHQ N°1819277/AVALON PHARMA",
        "montant": Decimal("3000000"),
        "nature": "paiement",
        "traitement": "applique",
        "mode": "cheque",
        "motif": "Grand livre 2026 — chèque.",
    },
    {
        "date": date(2026, 8, 28),
        "piece": "FACT07102026",
        "libelle": "FACT N° 07/10/2026 / AVALON PHARMA",
        "montant": Decimal("290000"),
        "nature": "facturation",
        "traitement": "controle",
        "motif": "Crédit hopital (facture).",
    },
    {
        "date": date(2026, 9, 2),
        "piece": "CHQ1819302",
        "libelle": "CHQ N°1819302/AVALON PHARMA",
        "montant": Decimal("5710000"),
        "nature": "paiement",
        "traitement": "applique",
        "mode": "cheque",
        "motif": "Grand livre 2026 — chèque.",
    },
    {
        "date": date(2026, 9, 15),
        "piece": "FACT20260714",
        "libelle": "FACT N° 2026/07/14 AVALON PHARMA",
        "montant": Decimal("6090000"),
        "nature": "facturation",
        "traitement": "controle",
        "motif": "Crédit hopital (facture).",
    },
    {
        "date": date(2026, 9, 16),
        "piece": "VIR20260916",
        "libelle": "VIREMENT /AVALON",
        "montant": Decimal("6090000"),
        "nature": "paiement",
        "traitement": "applique",
        "mode": "virement",
        "motif": "Grand livre 2026 — virement (règlement facture 2026/07/14).",
    },
    {
        "date": date(2026, 9, 30),
        "piece": "FACT260613",
        "libelle": "FACT N° 26/06/13 / AVALON PHARMA",
        "montant": Decimal("5200000"),
        "nature": "facturation",
        "traitement": "controle",
        "motif": "Crédit hopital (facture).",
    },
    {
        "date": date(2026, 10, 7),
        "piece": "VIR20261007",
        "libelle": "VIREMENT/AVALON",
        "montant": Decimal("3000000"),
        "nature": "paiement",
        "traitement": "applique",
        "mode": "virement",
        "motif": "Grand livre 2026 — virement.",
    },
    {
        "date": date(2026, 10, 15),
        "piece": "CHQ2171390",
        "libelle": "CHQ N°2171390/AVALON",
        "montant": Decimal("2200000"),
        "nature": "paiement",
        "traitement": "applique",
        "mode": "cheque",
        "motif": "Grand livre 2026 — chèque.",
    },
    {
        "date": date(2026, 10, 15),
        "piece": "TOTAL2026D",
        "libelle": "Total période 2026 — débits",
        "montant": DEBIT_2026,
        "nature": "total",
        "traitement": "controle",
        "motif": "Contrôle total débits 2026.",
    },
    {
        "date": date(2026, 10, 15),
        "piece": "TOTAL2026C",
        "libelle": "Total période 2026 — crédits",
        "montant": CREDIT_2026,
        "nature": "total",
        "traitement": "controle",
        "motif": f"Contrôle total crédits 2026. Solde dû annoncé {SOLDE_FIN_2026:,.0f} F.",
    },
    {
        "date": date(2026, 10, 15),
        "piece": "SOLDE",
        "libelle": "Solde compte créditeur 4011151 (dû Avalon)",
        "montant": SOLDE_FIN_2026,
        "nature": "total",
        "traitement": "controle",
        "motif": "Solde restant dû hopital → Avalon selon grand livre.",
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
    return f"{PREFIX}-{d.strftime('%Y%m%d')}-{piece_s}"


def find_client(Client):
    aliases = {
        "chr saint louis",
        "chr de saint louis",
        "centre hospitalier regional de saint louis",
        "hopital lt cl mamadou diouf",
        "hopital mamadou diouf",
        "hopital saint louis",
    }
    for c in Client.query.all():
        rs = _norm(c.raison_sociale or "")
        if rs in aliases:
            return c
    for c in Client.query.all():
        rs = _norm(c.raison_sociale or "")
        if "saint" in rs and "louis" in rs and "inspection" not in rs and "scolaire" not in rs:
            return c
    for c in Client.query.all():
        rs = _norm(c.raison_sociale or "")
        if "mamadou" in rs and "diouf" in rs:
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
            print("ERREUR: client CHR Saint-Louis / Mamadou Diouf introuvable.")
            return 1
        user = User.query.order_by(User.id.asc()).first()
        if not user:
            print("ERREUR: aucun utilisateur.")
            return 1

        print(f"Client #{client.id} — {client.raison_sociale}")
        print(f"Mode: {'APPLY' if args.apply else 'DRY-RUN'}")
        print(f"Lignes grand livre : {len(LIGNES)} (toutes archivées)")
        print()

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
        total_controle = Decimal("0.00")
        nb_pay_rows = 0
        orphan = Decimal("0.00")

        print("=== Traitement (aucune ligne ignorée) ===")
        for raw in LIGNES:
            d = raw["date"]
            piece = raw["piece"]
            code = code_ligne(d, piece)
            mt = money(raw["montant"])
            traitement = raw["traitement"]
            nature = raw["nature"]
            libelle = raw["libelle"]
            motif = raw.get("motif") or ""
            mode = raw.get("mode") or "virement"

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
                )
                if not dry:
                    db.session.add(row)
            else:
                row.libelle = libelle
                row.montant = mt
                row.nature = nature
                row.traitement = traitement
                row.motif = motif

            pay_ref = code

            if traitement == "controle":
                total_controle = money(total_controle + mt)
                print(f"  [controle] {code} {mt:,.0f} F — {libelle}")
                continue

            # applique
            total_applique = money(total_applique + mt)
            existing = PaiementClient.query.filter_by(reference=pay_ref).first()
            if existing:
                if not dry:
                    row.paiement_reference = pay_ref
                print(f"  [applique] {code} {mt:,.0f} F — déjà en base")
                continue

            allocations, reliquat = allocate_fifo(ouvertes, mt)
            if not allocations:
                print(f"  [applique] {code} {mt:,.0f} F — AUCUNE facture ouverte")
                orphan = money(orphan + mt)
                continue
            if reliquat > 0:
                print(f"  [applique] {code} : reliquat {reliquat:,.0f} F")
                orphan = money(orphan + reliquat)

            for facture, part in allocations:
                if not dry:
                    db.session.add(
                        PaiementClient(
                            client_id=client.id,
                            facture_id=facture.id,
                            reference=pay_ref,
                            montant=part,
                            mode_paiement=mode if mode in ("virement", "cheque", "espece") else "virement",
                            date_paiement=d,
                            justificatif=None,
                            created_by=user.id,
                        )
                    )
                nb_pay_rows += 1
                print(f"  [applique] {code} → {facture.numero}: {part:,.0f} F ({mode})")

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

            ouvertes = [
                f
                for f in factures
                if f.statut in ("emise", "partiellement_payee")
                and money(f.reste_a_payer or 0) > 0
            ]
            ouvertes.sort(key=lambda f: (f.date_emission or date.min, f.id or 0))

        # Contrôles
        print()
        print("=== Contrôles grand livre ===")
        debits_2025 = money(
            sum(
                r["montant"]
                for r in LIGNES
                if r["date"].year == 2025 and r["nature"] == "paiement" and r["traitement"] == "applique"
            )
        )
        debits_2026 = money(
            sum(
                r["montant"]
                for r in LIGNES
                if r["date"].year == 2026 and r["nature"] == "paiement" and r["traitement"] == "applique"
            )
        )
        print(f"Paiements 2025 (hors RAN) : {debits_2025:,.0f} F  (GL {DEBIT_2025:,.0f})")
        print(f"Paiements 2026            : {debits_2026:,.0f} F  (GL {DEBIT_2026:,.0f})")
        print(f"RAN avant 2025            : {RAN_AVANT_2025_DEBIT:,.0f} F")
        print(f"Total appliqué prévu      : {total_applique:,.0f} F")
        if debits_2025 == DEBIT_2025:
            print("  ✓ débits 2025 = total période GL")
        else:
            print(f"  ⚠ écart 2025 : {money(debits_2025 - DEBIT_2025):,.0f} F")
        if debits_2026 == DEBIT_2026:
            print("  ✓ débits 2026 = total période GL")
        else:
            print(f"  ⚠ écart 2026 : {money(debits_2026 - DEBIT_2026):,.0f} F")

        print()
        print(f"Encaissements Avalon      : {total_applique:,.0f} F")
        print(f"Lignes contrôle archivées : {total_controle:,.0f} F")
        print(f"Écritures PaiementClient  : {nb_pay_rows}")
        if orphan:
            print(f"⚠ Non affectable          : {orphan:,.0f} F (factures Avalon insuffisantes)")

        if not dry:
            for f in Facture.query.filter_by(client_id=client.id).all():
                recalculer_facture_apres_paiements(f)
            _recompute_client_solde(client.id)
            db.session.commit()
            print()
            print("Commit OK.")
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
        print(f"Lignes relevé archivées  : {n_releve}")
        print(f"Total encaissé           : {paye:,.0f} F")
        print(f"Reste dû ouvert          : {reste:,.0f} F")
        print(f"Solde client             : {money(getattr(client, 'solde_encours', 0) or 0):,.0f} F")
        print(f"Solde GL au 15/10/2026   : {SOLDE_FIN_2026:,.0f} F")
        print(f"Écart solde              : {money(reste - SOLDE_FIN_2026):,.0f} F")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
