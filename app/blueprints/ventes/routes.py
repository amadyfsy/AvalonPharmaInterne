import datetime as dt
import re
import unicodedata
from datetime import datetime

from sqlalchemy import extract, func, or_
from ...extensions import db
from ...models.avoir import Avoir, LigneAvoir
from ...models.bon_livraison import BonLivraison, LigneBL
from ...models.client import Client
from ...models.depense import CategorieDepense, Depense
from ...models.facture import Facture, LigneFacture
from ...models.paiement_client import PaiementClient
from ...models.produit import Lot, Produit
from ...models.proforma import LigneProforma, Proforma
from ...models.parametres_documents import ParametresDocuments
from ...models.stock import MouvementStock, Stock
from ...utils.categorie_depense_registry import CODE_VENTE_LIEE, get_categorie_by_code
from ...utils.decorators import permission_required, user_has_permission
from ...utils.depense_justificatif import remove_justificatif_file, upload_depense_justificatif
from ...utils.depense_reference import prochaine_reference_depense
from ...utils.document_numero import (
    download_name_document,
    prochain_numero_document,
)
from ...utils.bl_from_facture import (
    _ecrire_lignes_bl,
    adresse_livraison_depuis_client,
    aligner_bl_sur_facture,
    assurer_bl_pour_facture,
    bl_est_desaligne,
)
from ...utils.nombre_lettres import format_montant_espace
from ...utils.parametres_pdf import (
    get_cachet_filepath,
    get_logo_filepath,
    get_parametres_documents,
    has_cachet,
    logo_data_uri,
    merge_browser_print_logo,
    pdf_company_context,
)
from ...utils.ventes_totaux import document_affiche_tva, montant_document_lettres
from ...utils.bl_helpers import (
    avoir_pour_bl_reglement,
    bl_principal_pour_facture,
    ids_bl_reglement,
    quantites_affichees_bl,
    query_bl_principal,
)
from ...utils.pdf_merge import merge_pdf_bytes
from ...utils.pdf_documents_reportlab import (
    build_avoir_pdf_bytesio,
    build_bl_pdf_bytesio,
    build_facture_pdf_bytesio,
    build_proforma_pdf_bytesio,
)
from ...utils.pdf_generator import generate_pdf
from ...utils.factures_tableau_export import (
    build_facture_sections_by_month,
    build_facture_tableau_rows,
    compute_totaux,
    export_filename as factures_export_filename,
    generate_factures_tableau_excel,
    titre_general_export,
    titre_periode_mois,
)
from flask_login import current_user, login_required
from sqlalchemy.orm import joinedload

from flask import (
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)

from . import ventes_bp


def _adresse_livraison_client(client: Client, override: str | None) -> str:
    return adresse_livraison_depuis_client(client, override)


def _categorie_depense_vente() -> CategorieDepense:
    cat = get_categorie_by_code(CODE_VENTE_LIEE)
    if cat:
        return cat
    cat = CategorieDepense.query.filter_by(nom='Dépenses liées aux ventes').first()
    if cat:
        if not (getattr(cat, 'code_systeme', None) or '').strip():
            cat.code_systeme = CODE_VENTE_LIEE
            db.session.flush()
        return cat
    cat = CategorieDepense(
        nom='Dépenses liées aux ventes',
        type_depense='variable',
        description='Transport, manutention et autres coûts associés à une vente.',
        icone='bi-cart-check',
        code_systeme=CODE_VENTE_LIEE,
    )
    db.session.add(cat)
    db.session.flush()
    return cat


def _creer_depense_liee_facture(
    *,
    facture: Facture,
    categorie: CategorieDepense,
    libelle_base: str,
    montant_ht: float,
    mode_paiement: str,
    justificatif_file,
    date_depense=None,
) -> Depense:
    d = date_depense or facture.date_emission or dt.date.today()
    reference = prochaine_reference_depense(d)
    justificatif = upload_depense_justificatif(
        justificatif_file, categorie.nom, reference
    )
    type_depense = getattr(categorie.type_depense, "value", categorie.type_depense) or "variable"
    dep = Depense(
        reference=reference,
        categorie_id=categorie.id,
        type_depense=type_depense,
        libelle=f"{libelle_base} (vente {facture.numero})",
        montant_ht=montant_ht,
        tva=0,
        montant_ttc=montant_ht,
        date_depense=d,
        mode_paiement=mode_paiement,
        fournisseur_id=None,
        justificatif=justificatif,
        statut="en_attente",
        created_by=current_user.id,
    )
    db.session.add(dep)
    db.session.flush()
    return dep


def _enregistrer_depenses_liees_depuis_form(facture: Facture, date_depense) -> int:
    """Crée les dépenses liées saisies dans le formulaire vente / conversion proforma."""
    dep_descriptions = request.form.getlist("depense_description[]")
    dep_montants = request.form.getlist("depense_montant[]")
    dep_modes = request.form.getlist("depense_mode[]")
    dep_cat_ids = request.form.getlist("depense_categorie_id[]")
    dep_justifs = request.files.getlist("depense_justificatif[]")
    n_dep = max(
        len(dep_descriptions),
        len(dep_montants),
        len(dep_cat_ids),
        len(dep_modes),
        len(dep_justifs),
        0,
    )
    created = 0
    cat_dep_default = _categorie_depense_vente()
    for i in range(n_dep):
        desc = (dep_descriptions[i] if i < len(dep_descriptions) else "").strip()
        libelle = desc
        cat_id = None
        try:
            cat_id = int(dep_cat_ids[i]) if i < len(dep_cat_ids) and dep_cat_ids[i] else None
        except Exception:
            cat_id = None
        cat_dep = (
            CategorieDepense.query.get(cat_id) if cat_id is not None else cat_dep_default
        ) or cat_dep_default
        cat_name = (cat_dep.nom or "").strip() if cat_dep else ""
        if not libelle and cat_name:
            libelle = cat_name
        if not libelle:
            continue
        try:
            montant_ht = float((dep_montants[i] if i < len(dep_montants) else "0") or 0)
        except Exception:
            montant_ht = 0.0
        if montant_ht <= 0:
            continue
        mode = (dep_modes[i] if i < len(dep_modes) else "espece") or "espece"
        if mode not in ("espece", "cheque", "virement", "carte"):
            mode = "espece"
        justif_file = dep_justifs[i] if i < len(dep_justifs) else None
        if justif_file and not getattr(justif_file, "filename", None):
            justif_file = None
        if not cat_dep:
            continue
        _creer_depense_liee_facture(
            facture=facture,
            categorie=cat_dep,
            libelle_base=libelle,
            montant_ht=montant_ht,
            mode_paiement=mode,
            justificatif_file=justif_file,
            date_depense=date_depense,
        )
        created += 1
    return created


def _libelle_base_depense_vente(libelle: str, facture_numero: str) -> str:
    suffix = f" (vente {facture_numero})"
    txt = (libelle or "").strip()
    if txt.endswith(suffix):
        return txt[: -len(suffix)].strip()
    return txt


def _depense_liee_a_facture(depense: Depense, facture: Facture) -> bool:
    marker = f"(vente {facture.numero})"
    return marker in (depense.libelle or "")


def _get_depense_liee_facture(facture_id: int, depense_id: int) -> tuple[Facture, Depense]:
    from flask import abort

    facture = Facture.query.filter_by(id=facture_id).first_or_404()
    depense = (
        Depense.query.options(joinedload(Depense.categorie))
        .filter_by(id=depense_id)
        .first_or_404()
    )
    if not _depense_liee_a_facture(depense, facture):
        abort(404)
    return facture, depense


def _parse_depense_vente_form(facture: Facture, *, justificatif_required: bool):
    """Champs communs ajout / modification d'une dépense liée à une facture."""
    try:
        cat_id = int(request.form.get("categorie_id") or 0)
    except (TypeError, ValueError):
        cat_id = 0
    categorie = CategorieDepense.query.get(cat_id)
    if not categorie:
        raise ValueError("Catégorie de dépense invalide.")

    description = (request.form.get("description") or "").strip()
    libelle_base = description or (categorie.nom or "Dépense")
    try:
        montant_ht = float(request.form.get("montant_ht") or 0)
    except (TypeError, ValueError):
        montant_ht = 0.0
    if montant_ht <= 0:
        raise ValueError("Montant HT invalide.")

    mode = (request.form.get("mode_paiement") or "espece").strip()
    if mode not in ("espece", "cheque", "virement", "carte"):
        mode = "espece"

    date_raw = request.form.get("date_depense")
    if date_raw:
        try:
            date_depense = datetime.strptime(date_raw, "%Y-%m-%d").date()
        except ValueError as exc:
            raise ValueError("Date de dépense invalide.") from exc
    else:
        date_depense = facture.date_emission or dt.date.today()

    justificatif = request.files.get("justificatif")
    has_new_file = bool(justificatif and justificatif.filename)
    if justificatif_required and not has_new_file:
        raise ValueError("Justificatif obligatoire (PDF, PNG ou JPEG).")

    return {
        "categorie": categorie,
        "libelle_base": libelle_base,
        "montant_ht": montant_ht,
        "mode_paiement": mode,
        "date_depense": date_depense,
        "justificatif": justificatif if has_new_file else None,
    }


@ventes_bp.route('/')
@login_required
@permission_required('ventes', 'read')
def index():
    facture_id = request.args.get('facture_id', type=int)
    bl_id = request.args.get('bl_id', type=int)
    proforma_id = request.args.get('proforma_id', type=int)
    derniere_facture = Facture.query.get(facture_id) if facture_id else None
    dernier_bl = BonLivraison.query.get(bl_id) if bl_id else None
    dernier_proforma = Proforma.query.get(proforma_id) if proforma_id else None
    derniere_facture_a_avoir = bool(
        derniere_facture
        and Avoir.query.filter_by(facture_id=derniere_facture.id).first()
    )

    # Factures impayées (reste > 0, statuts ouverts)
    fq_imp = Facture.query.filter(
        Facture.statut.in_(["emise", "partiellement_payee"]),
        Facture.reste_a_payer > 0,
    )
    total_factures_impaye = (
        db.session.query(func.coalesce(func.sum(Facture.reste_a_payer), 0))
        .filter(
            Facture.statut.in_(["emise", "partiellement_payee"]),
            Facture.reste_a_payer > 0,
        )
        .scalar()
        or 0
    )
    nb_factures_impayees = fq_imp.count()

    # BL à livrer (pas encore livré entièrement / pas retourné)
    bl_a_livrer_list = (
        BonLivraison.query.filter(
            BonLivraison.statut.in_(["prepare", "partiellement_livre"])
        )
        .order_by(BonLivraison.date_livraison.asc(), BonLivraison.created_at.asc())
        .all()
    )
    nb_bl_a_livrer = len(bl_a_livrer_list)
    _seen_bl_cli = set()
    noms_clients_bl_livrer = []
    _ids_bl = list({bl.client_id for bl in bl_a_livrer_list})
    _map_bl = {
        c.id: c
        for c in Client.query.filter(Client.id.in_(_ids_bl)).all()
    } if _ids_bl else {}
    for bl in bl_a_livrer_list:
        if bl.client_id in _seen_bl_cli:
            continue
        _seen_bl_cli.add(bl.client_id)
        cl = _map_bl.get(bl.client_id)
        if cl and cl.raison_sociale:
            noms_clients_bl_livrer.append(cl.raison_sociale.strip())

    # Proformas non converties : montant total & nombre
    pf_ouverts_filter = Proforma.query.filter(
        ~Proforma.statut.in_(["converti", "refuse"]),
    )
    total_proformas_montant = (
        db.session.query(func.coalesce(func.sum(Proforma.total_ttc), 0))
        .filter(~Proforma.statut.in_(["converti", "refuse"]))
        .scalar()
        or 0
    )
    nb_proformas_ouverts = pf_ouverts_filter.count()

    # Proformas à suivre (envoyées / acceptées) — défilement noms clients
    pf_suivi_list = (
        Proforma.query.filter(Proforma.statut.in_(["envoye", "accepte"]))
        .order_by(Proforma.date_emission.asc(), Proforma.created_at.asc())
        .all()
    )
    nb_proformas_suivi = len(pf_suivi_list)
    _seen_pf_cli = set()
    noms_clients_proforma_suivi = []
    _ids_pf = list({pf.client_id for pf in pf_suivi_list})
    _map_pf = {
        c.id: c
        for c in Client.query.filter(Client.id.in_(_ids_pf)).all()
    } if _ids_pf else {}
    for pf in pf_suivi_list:
        if pf.client_id in _seen_pf_cli:
            continue
        _seen_pf_cli.add(pf.client_id)
        cl = _map_pf.get(pf.client_id)
        if cl and cl.raison_sociale:
            noms_clients_proforma_suivi.append(cl.raison_sociale.strip())

    hub_stats = {
        "total_factures_impaye": float(total_factures_impaye),
        "nb_factures_impayees": nb_factures_impayees,
        "nb_bl_a_livrer": nb_bl_a_livrer,
        "noms_clients_bl_livrer": noms_clients_bl_livrer,
        "total_proformas_montant": float(total_proformas_montant),
        "nb_proformas_ouverts": nb_proformas_ouverts,
        "nb_proformas_suivi": nb_proformas_suivi,
        "noms_clients_proforma_suivi": noms_clients_proforma_suivi,
        "clients_actifs": Client.query.filter_by(est_actif=True).count(),
    }
    return render_template(
        'ventes/index.html',
        derniere_facture=derniere_facture,
        dernier_bl=dernier_bl,
        dernier_proforma=dernier_proforma,
        derniere_facture_a_avoir=derniere_facture_a_avoir,
        hub_stats=hub_stats,
        has_cachet=has_cachet(),
    )


def _produits_catalogue_vente():
    """Produits actifs avec stock pour le catalogue de la nouvelle vente."""
    produits_actifs = (
        Produit.query.filter_by(est_actif=True).order_by(Produit.designation).all()
    )
    catalogue = []
    for p in produits_actifs:
        st = Stock.query.filter_by(produit_id=p.id).first()
        dispo = int(st.quantite_disponible) if st else 0
        catalogue.append(
            {
                'obj': p,
                'stock_dispo': dispo,
                'prix_vente': float(p.prix_vente_ht or 0),
            }
        )
    return catalogue


@ventes_bp.route('/nouvelle', methods=['GET', 'POST'])
@login_required
@permission_required('ventes', 'create')
def nouvelle_vente():
    """
    Point d’entrée des ventes : vente directe → facture (émise) + BL générés ;
    case « Proforma » → uniquement proforma (conversion facture + BL plus tard).
    """
    clients = []
    produits = Produit.query.filter_by(est_actif=True).all()
    depense_categories = CategorieDepense.query.order_by(CategorieDepense.nom).all()
    default_depense_cat = get_categorie_by_code(CODE_VENTE_LIEE) or (
        depense_categories[0] if depense_categories else None
    )
    today = dt.date.today()
    default_echeance = today + dt.timedelta(days=30)
    default_validite = today + dt.timedelta(days=30)

    if request.method == 'POST':
        proforma_only = request.form.get('proforma_seulement') == '1'
        try:
            client_id = int(request.form.get('client_id'))
            date_emission = datetime.strptime(request.form.get('date_emission'), '%Y-%m-%d').date()
            remise_globale = float(request.form.get('remise_globale', 0) or 0)

            produit_ids = request.form.getlist('produit_id[]')
            quantites = request.form.getlist('quantite[]')
            prix_unitaires = request.form.getlist('prix_unitaire_ht[]')

            if not produit_ids or not any(produit_ids):
                flash('Veuillez ajouter au moins un produit.', 'danger')
                return redirect(request.url)

            client = Client.query.get(client_id)
            if not client:
                flash('Client introuvable.', 'danger')
                return redirect(request.url)

            total_ht_global = 0.0
            tva_montant_global = 0.0
            lignes_calc = []

            for i in range(len(produit_ids)):
                if not produit_ids[i]:
                    continue
                pid = int(produit_ids[i])
                qte = int(quantites[i])
                pu = float(prix_unitaires[i])
                prod = Produit.query.get(pid)
                if not prod:
                    flash(f'Produit introuvable (id={pid}).', 'danger')
                    return redirect(request.url)
                montant_ligne_ht = pu * qte
                tva_ligne = montant_ligne_ht * (float(prod.tva) / 100)
                total_ht_global += montant_ligne_ht
                tva_montant_global += tva_ligne
                lignes_calc.append(
                    {
                        'produit_id': pid,
                        'quantite': qte,
                        'prix_unitaire_ht': pu,
                        'remise': 0,
                        'montant_ht': montant_ligne_ht,
                    }
                )

            total_ht_remise = total_ht_global * (1 - remise_globale / 100)
            tva_montant_remise = tva_montant_global * (1 - remise_globale / 100)
            total_ttc = total_ht_remise + tva_montant_remise

            if proforma_only:
                date_validite = datetime.strptime(
                    request.form.get('date_validite'), '%Y-%m-%d'
                ).date()
                notes = request.form.get('notes', '')
                conditions = (request.form.get('conditions_commerciales') or '').strip() or None
                annee = date_emission.year
                numero = _prochain_numero_proforma(annee)

                proforma = Proforma(
                    numero=numero,
                    client_id=client_id,
                    date_emission=date_emission,
                    date_validite=date_validite,
                    remise_globale=remise_globale,
                    total_ht=total_ht_remise,
                    tva_montant=tva_montant_remise,
                    total_ttc=total_ttc,
                    statut='envoye',
                    notes=notes,
                    conditions_commerciales=conditions,
                    commercial_id=current_user.id,
                )
                db.session.add(proforma)
                db.session.flush()

                for row in lignes_calc:
                    db.session.add(
                        LigneProforma(
                            proforma_id=proforma.id,
                            produit_id=row['produit_id'],
                            quantite=row['quantite'],
                            prix_unitaire_ht=row['prix_unitaire_ht'],
                            remise=row['remise'],
                            montant_ht=row['montant_ht'],
                        )
                    )

                db.session.commit()
                flash(
                    f'Proforma {numero} enregistrée. Les dépenses liées seront demandées à la validation (conversion facture + BL).',
                    'success',
                )
                return redirect(url_for('ventes.proforma_detail', id=proforma.id))

            # Vente directe : facture émise + BL lié
            date_echeance = datetime.strptime(
                request.form.get('date_echeance'), '%Y-%m-%d'
            ).date()
            dl_str = request.form.get('date_livraison') or request.form.get(
                'date_emission'
            )
            date_livraison = datetime.strptime(dl_str, '%Y-%m-%d').date()
            adresse_liv = _adresse_livraison_client(
                client, request.form.get('adresse_livraison')
            )
            livreur = (request.form.get('livreur') or '').strip() or None
            bl_notes = (request.form.get('notes_bl') or '').strip() or None
            conditions = (request.form.get('conditions_commerciales') or '').strip() or None

            numero_fact = _prochain_numero_facture(date_emission)

            facture = Facture(
                numero=numero_fact,
                proforma_id=None,
                client_id=client_id,
                date_emission=date_emission,
                date_echeance=date_echeance,
                remise_globale=remise_globale,
                total_ht=total_ht_remise,
                tva_montant=tva_montant_remise,
                total_ttc=total_ttc,
                reste_a_payer=total_ttc,
                statut='emise',
                commercial_id=current_user.id,
                conditions_commerciales=conditions,
            )
            db.session.add(facture)
            db.session.flush()

            for row in lignes_calc:
                db.session.add(
                    LigneFacture(
                        facture_id=facture.id,
                        produit_id=row['produit_id'],
                        quantite=row['quantite'],
                        prix_unitaire_ht=row['prix_unitaire_ht'],
                        remise=row['remise'],
                        montant_ht=row['montant_ht'],
                    )
                )
            db.session.flush()
            bl = assurer_bl_pour_facture(
                facture,
                statut="prepare",
                date_livraison=date_livraison,
                adresse_override=adresse_liv,
                livreur=livreur,
                notes=bl_notes,
            )

            # Dépenses d'accompagnement (transport, etc.) : enregistrées en base, non imprimées sur la facture.
            _enregistrer_depenses_liees_depuis_form(facture, date_emission)

            db.session.commit()
            flash(
                f'Vente enregistrée : facture et BL n° {numero_fact} créés.',
                'success',
            )
            return redirect(url_for('ventes.facture_detail', id=facture.id))

        except Exception as e:
            db.session.rollback()
            flash(f'Erreur lors de la vente : {str(e)}', 'danger')

    return render_template(
        'ventes/form_vente.html',
        clients=clients,
        produits=produits,
        produits_data=_produits_catalogue_vente(),
        depense_categories=depense_categories,
        default_depense_cat_id=default_depense_cat.id if default_depense_cat else None,
        title='Nouvelle vente',
        today=today.isoformat(),
        default_echeance=default_echeance.isoformat(),
        default_validite=default_validite.isoformat(),
        prefill_proforma=request.args.get('mode') == 'proforma',
    )

PROFORMAS_PAR_PAGE = 20

_STATUTS_PROFORMA = (
    'brouillon',
    'envoye',
    'accepte',
    'refuse',
    'converti',
)


_STATUTS_PROFORMA_FILTRE = ('ouverts', 'tous') + _STATUTS_PROFORMA


@ventes_bp.route('/proformas')
@login_required
@permission_required('ventes', 'read')
def proformas():
    q = (request.args.get('q') or '').strip()
    if 'statut' in request.args:
        statut = (request.args.get('statut') or '').strip()
    else:
        statut = 'ouverts'
    annee = request.args.get('annee', type=int)
    mois = request.args.get('mois', type=int)
    page = request.args.get('page', 1, type=int)
    if page < 1:
        page = 1
    if statut not in _STATUTS_PROFORMA_FILTRE:
        statut = 'ouverts'
    if mois is not None and (mois < 1 or mois > 12):
        mois = None

    annees_dispo = [
        int(y)
        for (y,) in db.session.query(extract('year', Proforma.date_emission))
        .filter(Proforma.date_emission.isnot(None))
        .distinct()
        .order_by(extract('year', Proforma.date_emission).desc())
        .all()
        if y is not None
    ]
    if annee and annee not in annees_dispo:
        annee = None

    query = Proforma.query.options(joinedload(Proforma.client))
    if q:
        pattern = f'%{q}%'
        query = query.join(Client, Proforma.client_id == Client.id).filter(
            or_(
                Proforma.numero.ilike(pattern),
                Client.raison_sociale.ilike(pattern),
            )
        )
    if statut == 'ouverts':
        query = query.filter(Proforma.statut != 'converti')
    elif statut != 'tous':
        query = query.filter(Proforma.statut == statut)
    if annee:
        query = query.filter(extract('year', Proforma.date_emission) == annee)
    if mois:
        query = query.filter(extract('month', Proforma.date_emission) == mois)

    pagination = (
        query.order_by(
            Proforma.date_emission.desc(),
            Proforma.created_at.desc(),
            Proforma.id.desc(),
        )
        .paginate(page=page, per_page=PROFORMAS_PAR_PAGE, error_out=False)
    )

    filtres_url = {}
    if q:
        filtres_url['q'] = q
    if statut and statut != 'ouverts':
        filtres_url['statut'] = statut
    if annee:
        filtres_url['annee'] = annee
    if mois:
        filtres_url['mois'] = mois

    has_filtres = bool(q or statut != 'ouverts' or annee or mois)

    ctx = dict(
        proformas=pagination.items,
        pagination=pagination,
        q=q,
        statut_filtre=statut,
        annee_filtre=annee,
        mois_filtre=mois,
        annees_dispo=annees_dispo,
        mois_dispo=_MOIS_FILTRE,
        filtres_url=filtres_url,
        has_filtres=has_filtres,
        statuts_proforma=_STATUTS_PROFORMA,
        format_fcfa=format_montant_espace,
        has_cachet=has_cachet(),
    )
    if request.args.get("partial") == "rows":
        from flask import make_response

        html = render_template("ventes/_proformas_rows.html", **ctx)
        resp = make_response(html)
        resp.headers["X-Has-Next"] = "1" if pagination.has_next else "0"
        return resp
    return render_template('ventes/proformas_index.html', **ctx)


@ventes_bp.route('/proformas/<int:id>')
@login_required
@permission_required('ventes', 'read')
def proforma_detail(id):
    proforma = (
        Proforma.query.options(
            joinedload(Proforma.client),
            joinedload(Proforma.lignes).joinedload(LigneProforma.produit),
            joinedload(Proforma.factures),
        )
        .filter_by(id=id)
        .first_or_404()
    )
    facture_issue = (proforma.factures[0] if getattr(proforma, "factures", None) else None)
    return render_template(
        'ventes/proforma_detail.html',
        proforma=proforma,
        facture_issue=facture_issue,
        format_fcfa=format_montant_espace,
        affiche_tva=document_affiche_tva(proforma),
        has_cachet=has_cachet(),
    )

FACTURES_PAR_PAGE = 20
BL_PAR_PAGE = 20

_STATUTS_BL = (
    'prepare',
    'livre',
    'partiellement_livre',
    'retourne',
)

_STATUTS_FACTURE = (
    'brouillon',
    'emise',
    'partiellement_payee',
    'payee',
    'annulee',
)


_MOIS_FILTRE = (
    (1, "Janvier"),
    (2, "Février"),
    (3, "Mars"),
    (4, "Avril"),
    (5, "Mai"),
    (6, "Juin"),
    (7, "Juillet"),
    (8, "Août"),
    (9, "Septembre"),
    (10, "Octobre"),
    (11, "Novembre"),
    (12, "Décembre"),
)


@ventes_bp.route('/factures')
@login_required
@permission_required('ventes', 'read')
def factures():
    q = (request.args.get('q') or '').strip()
    statut = (request.args.get('statut') or '').strip()
    annee = request.args.get('annee', type=int)
    mois = request.args.get('mois', type=int)
    page = request.args.get('page', 1, type=int)
    if page < 1:
        page = 1
    if statut and statut not in _STATUTS_FACTURE:
        statut = ''
    if mois is not None and (mois < 1 or mois > 12):
        mois = None

    is_partial = request.args.get("partial") == "1"

    annees_dispo = []
    if not is_partial:
        annees_dispo = [
            int(y)
            for (y,) in db.session.query(extract('year', Facture.date_emission))
            .filter(Facture.date_emission.isnot(None))
            .distinct()
            .order_by(extract('year', Facture.date_emission).desc())
            .all()
            if y is not None
        ]
        if annee and annee not in annees_dispo:
            annee = None

    query = Facture.query.options(joinedload(Facture.client))
    if q:
        pattern = f'%{q}%'
        query = query.outerjoin(Client, Facture.client_id == Client.id).filter(
            or_(
                Facture.numero.ilike(pattern),
                Facture.bc.ilike(pattern),
                Client.raison_sociale.ilike(pattern),
            )
        )
    if statut:
        query = query.filter(Facture.statut == statut)
    if annee:
        query = query.filter(extract('year', Facture.date_emission) == annee)
    if mois:
        query = query.filter(extract('month', Facture.date_emission) == mois)

    pagination = (
        query.order_by(
            Facture.numero.desc(),
            Facture.id.desc(),
        )
        .paginate(page=page, per_page=FACTURES_PAR_PAGE, error_out=False)
    )

    filtres_url = {}
    if q:
        filtres_url['q'] = q
    if statut:
        filtres_url['statut'] = statut
    if annee:
        filtres_url['annee'] = annee
    if mois:
        filtres_url['mois'] = mois

    bl_par_facture = {}
    if pagination.items:
        facture_ids = [f.id for f in pagination.items]
        reglement_ids = ids_bl_reglement()
        for bl_row in BonLivraison.query.filter(BonLivraison.facture_id.in_(facture_ids)).all():
            if bl_row.id in reglement_ids:
                continue
            prev = bl_par_facture.get(bl_row.facture_id)
            if prev is None or bl_row.id < prev.id:
                bl_par_facture[bl_row.facture_id] = bl_row
    avoir_par_facture = {}
    if pagination.items:
        facture_ids = [f.id for f in pagination.items]
        for (fid,) in (
            db.session.query(Avoir.facture_id)
            .filter(Avoir.facture_id.in_(facture_ids))
            .distinct()
            .all()
        ):
            avoir_par_facture[fid] = True

    clients_export = []
    if not is_partial:
        clients_export = (
            Client.query.filter_by(est_actif=True)
            .order_by(Client.raison_sociale.asc())
            .all()
        )

    ctx = dict(
        factures=pagination.items,
        pagination=pagination,
        q=q,
        statut_filtre=statut,
        annee_filtre=annee,
        mois_filtre=mois,
        annees_dispo=annees_dispo,
        mois_dispo=_MOIS_FILTRE,
        filtres_url=filtres_url,
        statuts_facture=_STATUTS_FACTURE,
        bl_par_facture=bl_par_facture,
        avoir_par_facture=avoir_par_facture,
        clients_export=clients_export,
        format_fcfa=format_montant_espace,
        has_cachet=has_cachet(),
    )
    partial = request.args.get("partial") or ""
    if partial == "rows":
        from flask import make_response

        html = render_template("ventes/_factures_rows.html", **ctx)
        resp = make_response(html)
        resp.headers["X-Has-Next"] = "1" if pagination.has_next else "0"
        return resp
    if partial == "1":
        return render_template("ventes/_factures_results.html", **ctx)
    return render_template("ventes/factures_index.html", **ctx)


def _slug_export(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-")
    return text[:40] or "client"


def _filtre_label_export(annee, mois, client) -> str:
    parts = []
    if annee:
        parts.append(f"année {annee}")
    if mois:
        label = dict(_MOIS_FILTRE).get(mois, str(mois))
        parts.append(label)
    if client:
        parts.append(client.raison_sociale)
    if not parts:
        return f"Toutes les factures · export du {dt.date.today().strftime('%d/%m/%Y')}"
    return " · ".join(parts) + f" · export du {dt.date.today().strftime('%d/%m/%Y')}"


@ventes_bp.route('/factures/export-tableau')
@login_required
@permission_required('ventes', 'read')
def export_tableau_factures():
    """Télécharge le tableau des factures (Excel ou PDF), style feuille Excel Avalon."""
    annee = request.args.get('annee', type=int)
    mois = request.args.get('mois', type=int)
    client_id = request.args.get('client_id', type=int)
    fmt = (request.args.get('format') or 'xlsx').strip().lower()
    if fmt not in ('xlsx', 'pdf'):
        fmt = 'xlsx'
    if mois is not None and (mois < 1 or mois > 12):
        mois = None

    client = Client.query.get(client_id) if client_id else None

    query = Facture.query.options(
        joinedload(Facture.client),
        joinedload(Facture.lignes).joinedload(LigneFacture.produit),
    ).filter(Facture.statut != 'annulee')

    if annee:
        query = query.filter(extract('year', Facture.date_emission) == annee)
    if mois:
        query = query.filter(extract('month', Facture.date_emission) == mois)
    if client:
        query = query.filter(Facture.client_id == client.id)

    factures = query.order_by(
        Facture.date_emission.asc(),
        Facture.numero.asc(),
        Facture.id.asc(),
    ).all()

    filtre_label = _filtre_label_export(annee, mois, client)
    # Tous les mois (pas de filtre mois) → 1 onglet / section par mois
    split_by_month = mois is None
    client_slug = _slug_export(client.raison_sociale) if client else ""
    filename = factures_export_filename(annee, mois, client_slug, ext=fmt)

    doc_params = get_parametres_documents()
    company_name = (
        (getattr(doc_params, "raison_sociale", None) or "").strip()
        or current_app.config.get("COMPANY_NAME")
        or "Avalon Pharma"
    )
    logo_path = get_logo_filepath()

    titre_general = titre_general_export(
        company_name=company_name,
        annee=annee,
        mois=mois if not split_by_month else None,
    )
    titre_periode = titre_periode_mois(mois, annee) if mois else None

    if fmt == 'pdf':
        if split_by_month:
            sections, totaux_global = build_facture_sections_by_month(
                factures, annee=annee
            )
            rows = []
            totaux = None
        else:
            sections = None
            totaux_global = None
            rows = build_facture_tableau_rows(factures)
            totaux = compute_totaux(factures)
        html = render_template(
            'ventes/export_factures_tableau_pdf.html',
            rows=rows,
            sections=sections,
            totaux=totaux,
            totaux_global=totaux_global,
            split_by_month=split_by_month,
            titre_general=titre_general,
            titre_periode=titre_periode,
            filtre_label=filtre_label,
            format_fcfa=format_montant_espace,
            genere_le=datetime.now(),
            logo_data_uri=logo_data_uri(),
            company_name=company_name,
        )
        pdf_io = generate_pdf(html)
        return send_file(
            pdf_io,
            download_name=filename,
            as_attachment=True,
            mimetype='application/pdf',
        )

    sheet_title = "Factures"
    if mois:
        sheet_title = dict(_MOIS_FILTRE).get(mois, f"Mois {mois}")
    elif annee:
        sheet_title = str(annee)

    excel_io = generate_factures_tableau_excel(
        factures,
        sheet_title=sheet_title,
        filtre_label=filtre_label,
        logo_path=logo_path,
        company_name=company_name,
        split_by_month=split_by_month,
        annee=annee,
        mois=mois,
    )
    return send_file(
        excel_io,
        download_name=filename,
        as_attachment=True,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )

@ventes_bp.route('/bons-livraison')
@login_required
@permission_required('ventes', 'read')
def bons_livraison():
    q = (request.args.get('q') or '').strip()
    statut = (request.args.get('statut') or '').strip()
    page = request.args.get('page', 1, type=int)
    if page < 1:
        page = 1
    if statut and statut not in _STATUTS_BL:
        statut = ''

    query = BonLivraison.query.options(joinedload(BonLivraison.client))
    if q:
        pattern = f'%{q}%'
        query = query.join(Client, BonLivraison.client_id == Client.id).filter(
            or_(
                BonLivraison.numero.ilike(pattern),
                Client.raison_sociale.ilike(pattern),
            )
        )
    if statut:
        query = query.filter(BonLivraison.statut == statut)

    pagination = (
        query.order_by(
            BonLivraison.date_livraison.desc(),
            BonLivraison.created_at.desc(),
            BonLivraison.id.desc(),
        )
        .paginate(page=page, per_page=BL_PAR_PAGE, error_out=False)
    )

    filtres_url = {}
    if q:
        filtres_url['q'] = q
    if statut:
        filtres_url['statut'] = statut

    ctx = dict(
        bls=pagination.items,
        pagination=pagination,
        q=q,
        statut_filtre=statut,
        filtres_url=filtres_url,
        statuts_bl=_STATUTS_BL,
        has_cachet=has_cachet(),
    )
    if request.args.get("partial") == "rows":
        from flask import make_response

        html = render_template("ventes/_bl_rows.html", **ctx)
        resp = make_response(html)
        resp.headers["X-Has-Next"] = "1" if pagination.has_next else "0"
        return resp
    return render_template('ventes/bl_index.html', **ctx)


@ventes_bp.route('/bons-livraison/<int:id>')
@login_required
@permission_required('ventes', 'read')
def bl_detail(id):
    bl = (
        BonLivraison.query.options(
            joinedload(BonLivraison.client),
            joinedload(BonLivraison.lignes).joinedload(LigneBL.produit),
            joinedload(BonLivraison.lignes).joinedload(LigneBL.lot),
        )
        .filter_by(id=id)
        .first_or_404()
    )
    facture = Facture.query.get(bl.facture_id) if bl.facture_id else None
    avoir_reglement = avoir_pour_bl_reglement(bl)
    avoirs = (
        Avoir.query.filter_by(facture_id=facture.id).order_by(Avoir.id.desc()).all()
        if facture
        else []
    )
    return render_template(
        "ventes/bl_detail.html",
        bl=bl,
        facture=facture,
        avoirs=avoirs,
        avoir_reglement=avoir_reglement,
        bl_qtes=quantites_affichees_bl(bl),
        has_cachet=has_cachet(),
    )


@ventes_bp.route("/factures/<int:id>/avoir", methods=["GET", "POST"])
@login_required
@permission_required("ventes", "update")
def facture_nouvel_avoir(id):
    facture = (
        Facture.query.options(
            joinedload(Facture.client),
            joinedload(Facture.lignes).joinedload(LigneFacture.produit),
        )
        .filter_by(id=id)
        .first_or_404()
    )
    if facture.statut in ("brouillon", "annulee"):
        flash("Un avoir ne peut pas être émis sur cette facture.", "warning")
        return redirect(url_for("ventes.facture_detail", id=id))
    from ...utils.avoir_service import creer_avoir_depuis_facture, quantites_avoir_par_produit

    deja = quantites_avoir_par_produit(facture.id)
    lignes = []
    for lf in sorted(facture.lignes, key=lambda l: l.id):
        reste = int(lf.quantite or 0) - int(deja.get(int(lf.produit_id), 0))
        if reste <= 0:
            continue
        lignes.append({"ligne": lf, "reste": reste, "deja": int(deja.get(int(lf.produit_id), 0))})
    if request.method == "POST":
        qtes = {}
        for row in lignes:
            raw = request.form.get(f"qte_{row['ligne'].id}") or "0"
            try:
                qtes[row["ligne"].id] = int(raw)
            except ValueError:
                flash("Quantité invalide.", "danger")
                return redirect(url_for("ventes.facture_nouvel_avoir", id=id))
        try:
            avoir = creer_avoir_depuis_facture(
                facture,
                qtes,
                current_user.id,
                motif=request.form.get("motif"),
            )
            db.session.commit()
        except Exception as exc:
            db.session.rollback()
            flash(str(exc), "danger")
            return redirect(url_for("ventes.facture_nouvel_avoir", id=id))
        flash(
            f"Avoir {avoir.numero} enregistré. Les quantités sont reportées sur le bon de livraison s'il existe déjà.",
            "success",
        )
        return redirect(url_for("ventes.avoir_detail", id=avoir.id))
    return render_template(
        "ventes/form_avoir.html",
        facture=facture,
        lignes=lignes,
        format_fcfa=format_montant_espace,
    )


@ventes_bp.route("/avoirs/<int:id>")
@login_required
@permission_required("ventes", "read")
def avoir_detail(id):
    from werkzeug.exceptions import HTTPException

    try:
        avoir = (
            Avoir.query.options(
                joinedload(Avoir.client),
                joinedload(Avoir.facture),
                joinedload(Avoir.bon_livraison),
                joinedload(Avoir.bl_reglement),
                joinedload(Avoir.lignes).joinedload(LigneAvoir.produit),
            )
            .filter_by(id=id)
            .first_or_404()
        )
        peut_traiter = user_has_permission(current_user, "ventes", "update")
        return render_template(
            "ventes/avoir_detail.html",
            avoir=avoir,
            format_fcfa=format_montant_espace,
            has_cachet=has_cachet(),
            peut_traiter=peut_traiter,
        )
    except HTTPException:
        raise
    except Exception:
        current_app.logger.exception("Affichage avoir %s impossible", id)
        flash("Impossible d’afficher cet avoir. Réessayez ou contactez l’administrateur.", "danger")
        return redirect(url_for("ventes.avoirs"))


AVOIRS_PAR_PAGE = 20
_STATUTS_AVOIR = ("ouvert", "regle")


@ventes_bp.route("/avoirs")
@login_required
@permission_required("ventes", "read")
def avoirs():
    q = (request.args.get("q") or "").strip()
    statut = (request.args.get("statut") or "").strip()
    page = request.args.get("page", 1, type=int)
    if page < 1:
        page = 1
    if statut and statut not in _STATUTS_AVOIR:
        statut = ""

    query = Avoir.query.options(
        joinedload(Avoir.client),
        joinedload(Avoir.facture),
        joinedload(Avoir.bl_reglement),
    )
    if q:
        pattern = f"%{q}%"
        query = query.outerjoin(Client, Avoir.client_id == Client.id).outerjoin(
            Facture, Avoir.facture_id == Facture.id
        ).filter(
            or_(
                Avoir.numero.ilike(pattern),
                Client.raison_sociale.ilike(pattern),
                Facture.numero.ilike(pattern),
            )
        )
    if statut:
        query = query.filter(Avoir.statut == statut)

    pagination = (
        query.order_by(
            Avoir.date_emission.desc(),
            Avoir.id.desc(),
        )
        .paginate(page=page, per_page=AVOIRS_PAR_PAGE, error_out=False)
    )

    ctx = dict(
        avoirs=pagination.items,
        pagination=pagination,
        q=q,
        statut_filtre=statut,
        statuts_avoir=_STATUTS_AVOIR,
        format_fcfa=format_montant_espace,
        peut_traiter=user_has_permission(current_user, "ventes", "update"),
        has_cachet=has_cachet(),
    )
    if request.args.get("partial") == "rows":
        from flask import make_response

        html = render_template("ventes/_avoirs_rows.html", **ctx)
        resp = make_response(html)
        resp.headers["X-Has-Next"] = "1" if pagination.has_next else "0"
        return resp
    return render_template("ventes/avoirs_index.html", **ctx)


def _avoir_charge(id: int) -> Avoir:
    return (
        Avoir.query.options(
            joinedload(Avoir.client),
            joinedload(Avoir.facture),
            joinedload(Avoir.bon_livraison),
            joinedload(Avoir.bl_reglement),
            joinedload(Avoir.lignes).joinedload(LigneAvoir.produit),
        )
        .filter_by(id=id)
        .first_or_404()
    )


@ventes_bp.route("/avoirs/<int:id>/traiter", methods=["POST"])
@login_required
@permission_required("ventes", "update")
def avoir_traiter(id):
    from ...utils.avoir_service import creer_bl_reglement_avoir

    avoir = _avoir_charge(id)
    try:
        bl = creer_bl_reglement_avoir(avoir, current_user.id)
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        flash(str(exc), "danger")
        return redirect(url_for("ventes.avoir_detail", id=id))
    flash(
        f"Avoir {avoir.numero} traité : BL {bl.numero} créé pour livrer les quantités en avoir. "
        "Validez ce BL une fois la livraison faite — l’avoir sera alors marqué réglé.",
        "success",
    )
    return redirect(url_for("ventes.bl_detail", id=bl.id))


@ventes_bp.route("/avoirs/<int:id>/regler", methods=["POST"])
@login_required
@permission_required("ventes", "update")
def avoir_regler(id):
    from ...utils.avoir_service import regler_avoir

    avoir = _avoir_charge(id)
    try:
        regler_avoir(avoir, current_user.id)
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        flash(str(exc), "danger")
        if avoir.bl_reglement_id:
            return redirect(url_for("ventes.bl_detail", id=avoir.bl_reglement_id))
        return redirect(url_for("ventes.avoir_detail", id=id))
    flash(
        f"Avoir {avoir.numero} marqué comme réglé. La facture n’est pas modifiée.",
        "success",
    )
    return redirect(url_for("ventes.avoir_detail", id=id))


# --- API AJAX pour les Lignes Dynamiques ---

@ventes_bp.route('/api/produits/<int:id>')
@login_required
def get_produit_info(id):
    produit = Produit.query.get_or_404(id)
    # On pourrait aussi renvoyer le stock disponible ici, ou les lots
    return jsonify({
        'id': produit.id,
        'reference': produit.reference,
        'designation': produit.designation,
        'prix_vente_ht': float(produit.prix_vente_ht),
        'tva': float(produit.tva),
        'unite': produit.unite
    })

# --- CRUD Proforma ---

@ventes_bp.route('/proformas/nouveau', methods=['GET', 'POST'])
@login_required
@permission_required('ventes', 'create')
def nouveau_proforma():
    clients = []
    produits = Produit.query.filter_by(est_actif=True).all()
    
    if request.method == 'POST':
        try:
            client_id = int(request.form.get('client_id'))
            date_emission = datetime.strptime(request.form.get('date_emission'), '%Y-%m-%d').date()
            date_validite = datetime.strptime(request.form.get('date_validite'), '%Y-%m-%d').date()
            remise_globale = float(request.form.get('remise_globale', 0) or 0)
            notes = request.form.get('notes', '')
            conditions = (request.form.get('conditions_commerciales') or '').strip() or None
            
            # Récupérer les données des lignes (tableaux)
            produit_ids = request.form.getlist('produit_id[]')
            quantites = request.form.getlist('quantite[]')
            prix_unitaires = request.form.getlist('prix_unitaire_ht[]')
            
            if not produit_ids:
                flash("Veuillez ajouter au moins un produit.", "danger")
                return redirect(request.url)

            annee = date_emission.year
            numero = _prochain_numero_proforma(annee)

            total_ht_global = 0.0
            tva_montant_global = 0.0
            
            proforma = Proforma(
                numero=numero,
                client_id=client_id,
                date_emission=date_emission,
                date_validite=date_validite,
                remise_globale=remise_globale,
                total_ht=0, # sera mis à jour
                tva_montant=0, # sera mis à jour
                total_ttc=0, # sera mis à jour
                statut='brouillon',
                notes=notes,
                conditions_commerciales=conditions,
                commercial_id=current_user.id
            )
            db.session.add(proforma)
            db.session.flush() # pour avoir l'ID
            
            for i in range(len(produit_ids)):
                if not produit_ids[i]: continue
                pid = int(produit_ids[i])
                qte = int(quantites[i])
                pu = float(prix_unitaires[i])
                
                prod = Produit.query.get(pid)
                
                montant_ligne_ht = pu * qte
                tva_ligne = montant_ligne_ht * (float(prod.tva) / 100)
                
                total_ht_global += montant_ligne_ht
                tva_montant_global += tva_ligne
                
                ligne = LigneProforma(
                    proforma_id=proforma.id,
                    produit_id=pid,
                    quantite=qte,
                    prix_unitaire_ht=pu,
                    remise=0,
                    montant_ht=montant_ligne_ht
                )
                db.session.add(ligne)
            
            # Application remise globale sur HT
            total_ht_remise = total_ht_global * (1 - remise_globale/100)
            # Simplification: Ajustement proportionnel de la TVA si remise globale
            tva_montant_remise = tva_montant_global * (1 - remise_globale/100)
            
            proforma.total_ht = total_ht_remise
            proforma.tva_montant = tva_montant_remise
            proforma.total_ttc = total_ht_remise + tva_montant_remise
            
            db.session.commit()
            flash(f'Proforma {numero} créé avec succès.', 'success')
            return redirect(url_for('ventes.proforma_detail', id=proforma.id))
            
        except Exception as e:
            db.session.rollback()
            flash(f"Erreur lors de l'enregistrement: {str(e)}", "danger")

    return render_template(
        'ventes/form_proforma.html',
        clients=clients,
        produits=produits,
        proforma=None,
        title="Nouveau Proforma",
        form_action=url_for('ventes.nouveau_proforma'),
    )


def _parse_proforma_post():
    raw_client = request.form.get("client_id")
    if not raw_client:
        raise ValueError("Client requis.")
    client_id = int(raw_client)
    date_emission = datetime.strptime(request.form.get("date_emission"), "%Y-%m-%d").date()
    date_validite = datetime.strptime(request.form.get("date_validite"), "%Y-%m-%d").date()
    remise_globale = float(request.form.get("remise_globale", 0) or 0)
    notes = request.form.get("notes") or ""
    conditions = (request.form.get("conditions_commerciales") or "").strip() or None

    produit_ids = request.form.getlist("produit_id[]")
    quantites = request.form.getlist("quantite[]")
    prix_unitaires = request.form.getlist("prix_unitaire_ht[]")

    lignes = []
    total_ht_global = 0.0
    tva_montant_global = 0.0
    for i in range(len(produit_ids)):
        if not produit_ids[i]:
            continue
        pid = int(produit_ids[i])
        qte = int(quantites[i])
        pu = float(prix_unitaires[i])
        prod = Produit.query.get(pid)
        if not prod:
            raise ValueError(f"Produit {pid} introuvable.")
        montant_ligne_ht = pu * qte
        tva_ligne = montant_ligne_ht * (float(prod.tva) / 100)
        total_ht_global += montant_ligne_ht
        tva_montant_global += tva_ligne
        lignes.append(
            {
                "produit_id": pid,
                "quantite": qte,
                "prix_unitaire_ht": pu,
                "remise": 0,
                "montant_ht": montant_ligne_ht,
            }
        )
    if not lignes:
        raise ValueError("Ajoutez au moins une ligne produit valide.")
    return {
        "client_id": client_id,
        "date_emission": date_emission,
        "date_validite": date_validite,
        "remise_globale": remise_globale,
        "notes": notes,
        "conditions_commerciales": conditions,
        "lignes": lignes,
        "total_ht_global": total_ht_global,
        "tva_montant_global": tva_montant_global,
    }


def _apply_totals_to_proforma(proforma, data):
    rem = data["remise_globale"]
    total_ht_remise = data["total_ht_global"] * (1 - rem / 100)
    tva_montant_remise = data["tva_montant_global"] * (1 - rem / 100)
    proforma.client_id = data["client_id"]
    proforma.date_emission = data["date_emission"]
    proforma.date_validite = data["date_validite"]
    proforma.remise_globale = rem
    proforma.notes = data["notes"]
    proforma.conditions_commerciales = data.get("conditions_commerciales")
    proforma.total_ht = total_ht_remise
    proforma.tva_montant = tva_montant_remise
    proforma.total_ttc = total_ht_remise + tva_montant_remise


def _replace_lignes_proforma(proforma_id, lignes_specs):
    LigneProforma.query.filter_by(proforma_id=proforma_id).delete(synchronize_session=False)
    for spec in lignes_specs:
        db.session.add(
            LigneProforma(
                proforma_id=proforma_id,
                produit_id=spec["produit_id"],
                quantite=spec["quantite"],
                prix_unitaire_ht=spec["prix_unitaire_ht"],
                remise=spec["remise"],
                montant_ht=spec["montant_ht"],
            )
        )


def _proforma_est_convertie(proforma: Proforma) -> bool:
    if proforma.statut == "converti":
        return True
    return Facture.query.filter_by(proforma_id=proforma.id).first() is not None


@ventes_bp.route("/proformas/<int:id>/modifier", methods=["GET", "POST"])
@login_required
@permission_required("ventes", "create")
def modifier_proforma(id):
    proforma = (
        Proforma.query.options(joinedload(Proforma.lignes))
        .filter_by(id=id)
        .first_or_404()
    )
    if _proforma_est_convertie(proforma):
        flash("Cette proforma a déjà été convertie : elle ne peut plus être modifiée.", "warning")
        return redirect(url_for("ventes.proforma_detail", id=id))

    clients = []
    produits = Produit.query.filter_by(est_actif=True).order_by(Produit.designation).all()

    if request.method == "POST":
        try:
            data = _parse_proforma_post()
            _replace_lignes_proforma(proforma.id, data["lignes"])
            _apply_totals_to_proforma(proforma, data)
            db.session.commit()
            flash(f"Proforma {proforma.numero} mise à jour.", "success")
            return redirect(url_for("ventes.proforma_detail", id=proforma.id))
        except ValueError as e:
            db.session.rollback()
            flash(str(e), "danger")
        except Exception as e:
            db.session.rollback()
            flash(f"Erreur lors de l'enregistrement : {e}", "danger")

    return render_template(
        "ventes/form_proforma.html",
        clients=clients,
        produits=produits,
        proforma=proforma,
        title=f"Modifier la proforma {proforma.numero}",
        form_action=url_for("ventes.modifier_proforma", id=proforma.id),
        client_initial_id=proforma.client_id,
    )


@ventes_bp.route("/proformas/<int:id>/supprimer", methods=["POST"])
@login_required
@permission_required("ventes", "create")
def supprimer_proforma(id):
    proforma = Proforma.query.get_or_404(id)
    next_url = request.form.get("next") or request.referrer or url_for("ventes.proformas")
    if _proforma_est_convertie(proforma):
        flash("Impossible de supprimer une proforma déjà convertie en facture.", "warning")
        return redirect(url_for("ventes.proforma_detail", id=id))
    numero = proforma.numero
    try:
        db.session.delete(proforma)
        db.session.commit()
        flash(f"Proforma {numero} supprimée.", "info")
    except Exception as e:
        db.session.rollback()
        flash(f"Suppression impossible : {e}", "danger")
        return redirect(url_for("ventes.proforma_detail", id=id))
    return redirect(next_url)


@ventes_bp.route('/proformas/<int:id>/convertir', methods=['GET', 'POST'])
@login_required
@permission_required('ventes', 'update')
def convertir_proforma(id):
    proforma = (
        Proforma.query.options(
            joinedload(Proforma.client),
            joinedload(Proforma.lignes).joinedload(LigneProforma.produit),
        )
        .filter_by(id=id)
        .first_or_404()
    )
    if proforma.statut == 'converti' or Facture.query.filter_by(proforma_id=proforma.id).first():
        flash('Cette proforma a déjà été convertie en facture et bon de livraison.', 'warning')
        return redirect(url_for('ventes.proforma_detail', id=id))

    today = dt.date.today()
    depense_categories = CategorieDepense.query.order_by(CategorieDepense.nom).all()
    default_depense_cat = get_categorie_by_code(CODE_VENTE_LIEE) or (
        depense_categories[0] if depense_categories else None
    )

    if request.method == 'GET':
        return render_template(
            'ventes/convertir_proforma.html',
            proforma=proforma,
            today=today,
            default_echeance=today + dt.timedelta(days=30),
            depense_categories=depense_categories,
            default_depense_cat_id=default_depense_cat.id if default_depense_cat else None,
            format_fcfa=format_montant_espace,
            affiche_tva=document_affiche_tva(proforma),
        )

    try:
        client = proforma.client
        if not client:
            flash('Client de la proforma introuvable.', 'danger')
            return redirect(url_for('ventes.proformas'))

        raw_ech = (request.form.get('date_echeance') or '').strip()
        date_echeance = (
            datetime.strptime(raw_ech, '%Y-%m-%d').date()
            if raw_ech
            else today + dt.timedelta(days=30)
        )
        dl_str = request.form.get('date_livraison') or today.isoformat()
        date_livraison = datetime.strptime(dl_str, '%Y-%m-%d').date()
        adresse_liv = _adresse_livraison_client(client, request.form.get('adresse_livraison'))
        livreur = (request.form.get('livreur') or '').strip() or None
        bl_notes = (request.form.get('notes_bl') or '').strip() or (proforma.notes or '').strip() or None

        numero_fact = _prochain_numero_facture(today)

        facture = Facture(
            numero=numero_fact,
            proforma_id=proforma.id,
            client_id=proforma.client_id,
            date_emission=today,
            date_echeance=date_echeance,
            remise_globale=proforma.remise_globale,
            total_ht=proforma.total_ht,
            tva_montant=proforma.tva_montant,
            total_ttc=proforma.total_ttc,
            reste_a_payer=proforma.total_ttc,
            statut='emise',
            commercial_id=proforma.commercial_id,
            conditions_commerciales=proforma.conditions_commerciales,
        )
        db.session.add(facture)
        db.session.flush()

        for p_ligne in proforma.lignes:
            db.session.add(
                LigneFacture(
                    facture_id=facture.id,
                    produit_id=p_ligne.produit_id,
                    quantite=p_ligne.quantite,
                    prix_unitaire_ht=p_ligne.prix_unitaire_ht,
                    remise=p_ligne.remise,
                    montant_ht=p_ligne.montant_ht,
                )
            )
        db.session.flush()
        bl = assurer_bl_pour_facture(
            facture,
            statut="prepare",
            date_livraison=date_livraison,
            adresse_override=adresse_liv,
            livreur=livreur,
            notes=bl_notes,
        )
        nb_dep = _enregistrer_depenses_liees_depuis_form(facture, today)

        proforma.statut = 'converti'
        db.session.commit()
        extra = f' {nb_dep} dépense(s) liée(s) enregistrée(s).' if nb_dep else ''
        flash(
            f'Proforma validée : facture et BL n° {numero_fact} créés (statut préparé).{extra}',
            'success',
        )
        return redirect(url_for('ventes.facture_detail', id=facture.id))
    except Exception as e:
        db.session.rollback()
        flash(f'Erreur lors de la conversion : {str(e)}', 'danger')

    return redirect(url_for('ventes.convertir_proforma', id=id))

# --- CRUD Factures ---

FACTURE_EDITABLE_STATUTS = frozenset({"brouillon", "emise", "partiellement_payee"})


def _prochain_numero_proforma(annee: int) -> str:
    """PROF-AAAA-NNNN : prochain rang libre, pas le nombre de lignes de l'année."""
    prefix = f"PROF-{annee}-"
    rows = (
        db.session.query(Proforma.numero)
        .filter(Proforma.numero.like(f"{prefix}%"))
        .all()
    )
    max_seq = 0
    for (num,) in rows:
        if not num or not str(num).startswith(prefix):
            continue
        try:
            max_seq = max(max_seq, int(str(num)[len(prefix) :]))
        except ValueError:
            continue
    return f"{prefix}{max_seq + 1:04d}"


def _prochain_numero_facture(d_emission, exclude_facture_id=None):
    """
    Numéro YYYY/MM/NN (ex. 2026/06/02) : année/mois d'émission,
    NN = prochain rang libre du mois (partagé avec les BL).
    """
    return prochain_numero_document(d_emission, exclude_facture_id=exclude_facture_id)


def _clients_for_facture_form(facture=None):
    if facture is not None:
        return (
            Client.query.filter(db.or_(Client.est_actif == True, Client.id == facture.client_id))  # noqa: E712
            .order_by(Client.raison_sociale)
            .all()
        )
    return Client.query.filter_by(est_actif=True).order_by(Client.raison_sociale).all()


def _parse_facture_post():
    """Analyse le formulaire facture ; lève ValueError si invalide."""
    raw_client = request.form.get("client_id")
    if not raw_client:
        raise ValueError("Client requis.")
    client_id = int(raw_client)
    date_emission = datetime.strptime(request.form.get("date_emission"), "%Y-%m-%d").date()
    date_echeance = datetime.strptime(request.form.get("date_echeance"), "%Y-%m-%d").date()
    remise_globale = float(request.form.get("remise_globale", 0) or 0)
    bc = (request.form.get("bc") or "").strip() or None
    raw_date_bc = (request.form.get("date_bc") or "").strip()
    date_bc = datetime.strptime(raw_date_bc, "%Y-%m-%d").date() if raw_date_bc else None
    conditions = (request.form.get("conditions_commerciales") or "").strip() or None

    produit_ids = request.form.getlist("produit_id[]")
    quantites = request.form.getlist("quantite[]")
    prix_unitaires = request.form.getlist("prix_unitaire_ht[]")

    lignes = []
    total_ht_global = 0.0
    tva_montant_global = 0.0

    for i in range(len(produit_ids)):
        if not produit_ids[i]:
            continue
        pid = int(produit_ids[i])
        qte = int(quantites[i])
        pu = float(prix_unitaires[i])
        prod = Produit.query.get(pid)
        if not prod:
            raise ValueError(f"Produit {pid} introuvable.")
        montant_ligne_ht = pu * qte
        tva_ligne = montant_ligne_ht * (float(prod.tva) / 100)
        total_ht_global += montant_ligne_ht
        tva_montant_global += tva_ligne
        lignes.append(
            {
                "produit_id": pid,
                "quantite": qte,
                "prix_unitaire_ht": pu,
                "remise": 0,
                "montant_ht": montant_ligne_ht,
            }
        )

    if not lignes:
        raise ValueError("Ajoutez au moins une ligne produit valide.")

    return {
        "client_id": client_id,
        "date_emission": date_emission,
        "date_echeance": date_echeance,
        "remise_globale": remise_globale,
        "bc": bc,
        "date_bc": date_bc,
        "conditions_commerciales": conditions,
        "lignes": lignes,
        "total_ht_global": total_ht_global,
        "tva_montant_global": tva_montant_global,
    }


def _apply_totals_to_facture(facture, data):
    rem = data["remise_globale"]
    total_ht_remise = data["total_ht_global"] * (1 - rem / 100)
    tva_montant_remise = data["tva_montant_global"] * (1 - rem / 100)
    total_ttc = total_ht_remise + tva_montant_remise
    facture.client_id = data["client_id"]
    facture.date_emission = data["date_emission"]
    facture.date_echeance = data["date_echeance"]
    facture.remise_globale = rem
    facture.bc = data.get("bc")
    facture.date_bc = data.get("date_bc")
    facture.conditions_commerciales = data.get("conditions_commerciales")
    facture.total_ht = total_ht_remise
    facture.tva_montant = tva_montant_remise
    facture.total_ttc = total_ttc
    if facture.statut == "brouillon":
        facture.reste_a_payer = total_ttc
    else:
        from ...utils.avoir_service import ajuster_solde_facture

        ajuster_solde_facture(facture)


def _replace_lignes_facture(facture_id, lignes_specs):
    LigneFacture.query.filter_by(facture_id=facture_id).delete(synchronize_session=False)
    for spec in lignes_specs:
        db.session.add(
            LigneFacture(
                facture_id=facture_id,
                produit_id=spec["produit_id"],
                quantite=spec["quantite"],
                prix_unitaire_ht=spec["prix_unitaire_ht"],
                remise=spec["remise"],
                montant_ht=spec["montant_ht"],
            )
        )


def _bl_query_pour_facture(facture_id: int):
    return query_bl_principal(facture_id).options(
        joinedload(BonLivraison.lignes).joinedload(LigneBL.produit),
        joinedload(BonLivraison.client),
    )


def _peut_creer_bl_facture() -> bool:
    return (
        user_has_permission(current_user, "ventes", "create")
        or user_has_permission(current_user, "ventes", "update")
        or user_has_permission(current_user, "ventes", "bl")
    )


def _try_assurer_bl(facture: Facture, *, statut: str = "prepare") -> BonLivraison | None:
    try:
        bl = assurer_bl_pour_facture(facture, statut=statut)
        db.session.commit()
        return _bl_query_pour_facture(facture.id).first() or bl
    except Exception:
        db.session.rollback()
        current_app.logger.exception(
            "Création du BL impossible pour la facture %s", facture.numero
        )
        return None


def _sync_bl_depuis_facture(
    facture: Facture,
    bl: BonLivraison | None,
    *,
    adresse_override: str | None = None,
) -> bool:
    """Aligne le BL sur la facture (client inclus — délègue à ``aligner_bl_sur_facture``)."""
    aligner_bl_sur_facture(facture, bl, adresse_override=adresse_override)
    return True


def _bl_desaligne_depuis_facture(facture: Facture, bl: BonLivraison | None) -> bool:
    desaligne, _reasons = bl_est_desaligne(facture, bl)
    return desaligne


@ventes_bp.route("/factures/<int:id>")
@login_required
@permission_required("ventes", "read")
def facture_detail(id):
    facture = (
        Facture.query.options(
            joinedload(Facture.client),
            joinedload(Facture.lignes).joinedload(LigneFacture.produit),
        )
        .filter_by(id=id)
        .first_or_404()
    )
    bl = _bl_query_pour_facture(id).first()
    if bl and _bl_desaligne_depuis_facture(facture, bl):
        _sync_bl_depuis_facture(facture, bl)
        db.session.commit()
        bl = _bl_query_pour_facture(id).first()
        flash("Le bon de livraison a été realigné sur les quantités de la facture.", "info")
    elif bl is None:
        bl = _try_assurer_bl(facture, statut="prepare")
        if bl:
            flash("Un bon de livraison a été créé automatiquement pour cette facture.", "success")
        else:
            facture = (
                Facture.query.options(
                    joinedload(Facture.client),
                    joinedload(Facture.lignes).joinedload(LigneFacture.produit),
                )
                .filter_by(id=id)
                .first_or_404()
            )
            flash(
                "Cette facture n’a pas encore de bon de livraison. "
                "Utilisez le bouton « Créer le BL » ci-dessous.",
                "warning",
            )
    proforma = None
    if facture.proforma_id:
        proforma = Proforma.query.get(facture.proforma_id)
    depenses_liees = (
        Depense.query.options(joinedload(Depense.categorie))
        .filter(Depense.libelle.ilike(f"%(vente {facture.numero})%"))
        .order_by(Depense.date_depense.desc(), Depense.id.desc())
        .all()
    )
    depenses_liees_total = float(sum(float(d.montant_ttc or 0) for d in depenses_liees))
    depense_categories = CategorieDepense.query.order_by(CategorieDepense.nom).all()
    peut_ajouter_depense = user_has_permission(current_user, "depenses", "saisir")
    from ..clients.routes import MODE_PAIEMENT_LABELS, MODES_PAIEMENT_AUTORISES
    paiements = (
        PaiementClient.query.options(joinedload(PaiementClient.createur))
        .filter_by(facture_id=facture.id)
        .order_by(PaiementClient.date_paiement.desc(), PaiementClient.id.desc())
        .all()
    )
    avoirs = (
        Avoir.query.options(
            joinedload(Avoir.lignes).joinedload(LigneAvoir.produit),
            joinedload(Avoir.bl_reglement),
        )
        .filter_by(facture_id=facture.id)
        .order_by(Avoir.id.desc())
        .all()
    )
    return render_template(
        "ventes/facture_detail.html",
        facture=facture,
        bl=bl,
        avoirs=avoirs,
        proforma_src=proforma,
        depenses_liees=depenses_liees,
        depenses_liees_total=depenses_liees_total,
        depense_categories=depense_categories,
        peut_ajouter_depense=peut_ajouter_depense,
        paiements=paiements,
        mode_labels=MODE_PAIEMENT_LABELS,
        modes_autorises=MODES_PAIEMENT_AUTORISES,
        today=dt.date.today(),
        format_fcfa=format_montant_espace,
        affiche_tva=document_affiche_tva(facture),
        has_cachet=has_cachet(),
        peut_creer_bl=_peut_creer_bl_facture(),
    )


@ventes_bp.route("/factures/<int:id>/creer-bl", methods=["POST"])
@login_required
def facture_creer_bl(id):
    if not _peut_creer_bl_facture():
        abort(403)
    facture = Facture.query.filter_by(id=id).first_or_404()
    if facture.statut == "annulee":
        flash("Impossible de créer un BL pour une facture annulée.", "warning")
        return redirect(url_for("ventes.facture_detail", id=id))
    existing = bl_principal_pour_facture(id)
    if existing:
        flash(f"Cette facture a déjà le bon de livraison {existing.numero}.", "info")
        return redirect(url_for("ventes.bl_detail", id=existing.id))
    bl = _try_assurer_bl(facture, statut="prepare")
    if bl:
        flash(f"Bon de livraison {bl.numero} créé.", "success")
        return redirect(url_for("ventes.bl_detail", id=bl.id))
    flash("Impossible de créer le bon de livraison. Réessayez ou contactez l’administrateur.", "danger")
    return redirect(url_for("ventes.facture_detail", id=id))


@ventes_bp.route("/factures/<int:id>/depenses", methods=["POST"])
@login_required
@permission_required("depenses", "saisir")
def facture_ajouter_depense(id):
    facture = Facture.query.filter_by(id=id).first_or_404()
    if facture.statut == "annulee":
        flash("Impossible d'ajouter une dépense à une facture annulée.", "warning")
        return redirect(url_for("ventes.facture_detail", id=id))

    try:
        data = _parse_depense_vente_form(facture, justificatif_required=False)
        _creer_depense_liee_facture(
            facture=facture,
            categorie=data["categorie"],
            libelle_base=data["libelle_base"],
            montant_ht=data["montant_ht"],
            mode_paiement=data["mode_paiement"],
            justificatif_file=data["justificatif"],
            date_depense=data["date_depense"],
        )
        db.session.commit()
        flash("Dépense liée enregistrée (en attente de validation).", "success")
    except ValueError as e:
        flash(str(e), "danger")
    except Exception as e:
        db.session.rollback()
        flash(str(e), "danger")

    return redirect(url_for("ventes.facture_detail", id=id))


@ventes_bp.route("/factures/<int:id>/depenses/<int:depense_id>/modifier", methods=["POST"])
@login_required
@permission_required("depenses", "saisir")
def facture_modifier_depense(id, depense_id):
    facture, depense = _get_depense_liee_facture(id, depense_id)

    if facture.statut == "annulee":
        flash("Impossible de modifier une dépense sur une facture annulée.", "warning")
        return redirect(url_for("ventes.facture_detail", id=id))

    if depense.statut != "en_attente":
        flash("Seules les dépenses en attente de validation peuvent être modifiées.", "warning")
        return redirect(url_for("ventes.facture_detail", id=id))

    try:
        data = _parse_depense_vente_form(
            facture,
            justificatif_required=False,
        )
        categorie = data["categorie"]
        type_depense = getattr(categorie.type_depense, "value", categorie.type_depense) or "variable"

        depense.categorie_id = categorie.id
        depense.type_depense = type_depense
        depense.libelle = f"{data['libelle_base']} (vente {facture.numero})"
        depense.montant_ht = data["montant_ht"]
        depense.tva = 0
        depense.montant_ttc = data["montant_ht"]
        depense.date_depense = data["date_depense"]
        depense.mode_paiement = data["mode_paiement"]

        if data["justificatif"]:
            remove_justificatif_file(depense.justificatif)
            depense.justificatif = upload_depense_justificatif(
                data["justificatif"],
                categorie.nom,
                depense.reference,
            )

        db.session.commit()
        flash("Dépense liée mise à jour.", "success")
    except ValueError as e:
        flash(str(e), "danger")
    except Exception as e:
        db.session.rollback()
        flash(str(e), "danger")

    return redirect(url_for("ventes.facture_detail", id=id))


def _ctx_form_vente_edit_facture(facture):
    """Contexte wizard (même UI que nouvelle vente) pour modifier une facture."""
    today = dt.date.today()
    produits = Produit.query.filter_by(est_actif=True).order_by(Produit.designation).all()
    depense_categories = CategorieDepense.query.order_by(CategorieDepense.nom).all()
    default_depense_cat = get_categorie_by_code(CODE_VENTE_LIEE) or (
        depense_categories[0] if depense_categories else None
    )
    clients = [facture.client] if facture.client else []
    bl_lie = bl_principal_pour_facture(facture.id)
    prefill_lignes = []
    for ligne in sorted(facture.lignes or [], key=lambda x: x.id or 0):
        prod = ligne.produit
        if not prod:
            continue
        prefill_lignes.append(
            {
                "id": prod.id,
                "ref": prod.reference or "",
                "name": prod.designation or "",
                "price": float(ligne.prix_unitaire_ht or 0),
                "qty": int(ligne.quantite or 1),
            }
        )
    return {
        "clients": clients,
        "produits": produits,
        "produits_data": _produits_catalogue_vente(),
        "depense_categories": depense_categories,
        "default_depense_cat_id": default_depense_cat.id if default_depense_cat else None,
        "facture": facture,
        "edit_mode": True,
        "edit_requires_confirm": facture.statut != "brouillon",
        "title": f"Modifier la facture {facture.numero}",
        "form_action": url_for("ventes.modifier_facture", id=facture.id),
        "today": (facture.date_emission or today).isoformat(),
        "default_echeance": (
            facture.date_echeance or (today + dt.timedelta(days=30))
        ).isoformat(),
        "default_validite": (today + dt.timedelta(days=30)).isoformat(),
        "prefill_proforma": False,
        "prefill_lignes": prefill_lignes,
        "prefill_remise": float(facture.remise_globale or 0),
        "prefill_conditions": facture.conditions_commerciales or "",
        "prefill_bc": facture.bc or "",
        "prefill_date_bc": facture.date_bc.isoformat() if facture.date_bc else "",
        "prefill_livraison": {
            "date": (
                bl_lie.date_livraison.isoformat()
                if bl_lie and bl_lie.date_livraison
                else (facture.date_emission or today).isoformat()
            ),
            "livreur": (bl_lie.livreur if bl_lie else "") or "",
            "adresse": (bl_lie.adresse_livraison if bl_lie else "") or "",
            "notes": (bl_lie.notes if bl_lie else "") or "",
        },
        "client_initial_id": facture.client_id,
    }


@ventes_bp.route("/factures/<int:id>/modifier", methods=["GET", "POST"])
@login_required
@permission_required("ventes", "create")
def modifier_facture(id):
    facture = (
        Facture.query.options(
            joinedload(Facture.lignes).joinedload(LigneFacture.produit),
            joinedload(Facture.client),
        )
        .filter_by(id=id)
        .first_or_404()
    )
    if facture.statut not in FACTURE_EDITABLE_STATUTS:
        flash(
            "Cette facture ne peut pas être modifiée (statut payée, annulée ou autre).",
            "warning",
        )
        return redirect(url_for("ventes.facture_detail", id=id))

    if request.method == "POST":
        try:
            if facture.statut != "brouillon":
                if request.form.get("confirm_edit_facture_emise") != "1":
                    flash(
                        "Cochez la case de confirmation pour modifier une facture déjà émise.",
                        "warning",
                    )
                    return render_template(
                        "ventes/form_vente.html",
                        **_ctx_form_vente_edit_facture(facture),
                    )
            data = _parse_facture_post()
            old_client_id = facture.client_id
            old_em = facture.date_emission
            if facture.statut == "brouillon" and (
                data["date_emission"].year != old_em.year
                or data["date_emission"].month != old_em.month
            ):
                facture.numero = _prochain_numero_facture(
                    data["date_emission"], exclude_facture_id=facture.id
                )
            _replace_lignes_facture(facture.id, data["lignes"])
            _apply_totals_to_facture(facture, data)
            db.session.flush()
            # Expire pour relire lignes + client (si changé) lors du sync BL
            db.session.expire(facture, ["lignes", "client"])

            bl_lie = bl_principal_pour_facture(facture.id)
            created_bl = False
            adresse_form = (request.form.get("adresse_livraison") or "").strip() or None
            if bl_lie is None:
                bl_lie = assurer_bl_pour_facture(
                    facture,
                    statut="prepare",
                    adresse_override=adresse_form,
                )
                created_bl = True

            # Infos livraison (même UI que l'ajout)
            if bl_lie is not None:
                dl_raw = (request.form.get("date_livraison") or "").strip()
                if dl_raw:
                    try:
                        bl_lie.date_livraison = datetime.strptime(dl_raw, "%Y-%m-%d").date()
                    except ValueError:
                        pass
                if "livreur" in request.form:
                    bl_lie.livreur = (request.form.get("livreur") or "").strip() or None
                if "notes_bl" in request.form:
                    bl_lie.notes = (request.form.get("notes_bl") or "").strip() or None

            # Aligne lignes + client (+ adresse si client changé ou adresse saisie)
            synced = _sync_bl_depuis_facture(
                facture,
                bl_lie,
                adresse_override=adresse_form,
            )
            if created_bl:
                flash("Un bon de livraison a été créé pour cette facture.", "info")
            elif synced:
                if old_client_id != facture.client_id:
                    flash(
                        "Le bon de livraison a été aligné sur la facture "
                        "(client et lignes mis à jour).",
                        "info",
                    )
                else:
                    flash(
                        "Le bon de livraison lié a été aligné sur la facture (comme après un avoir).",
                        "info",
                    )
            if facture.statut != "brouillon":
                mp = float(facture.montant_paye or 0)
                tt = float(facture.total_ttc)
                if mp > tt + 0.01:
                    flash(
                        "Attention : les paiements enregistrés dépassent le nouveau total TTC. "
                        "Vérifiez les écritures et les montants payés.",
                        "warning",
                    )
            db.session.commit()
            flash(f"Facture {facture.numero} mise à jour.", "success")
            return redirect(url_for("ventes.facture_detail", id=facture.id))
        except ValueError as e:
            db.session.rollback()
            flash(str(e), "danger")
        except Exception as e:
            db.session.rollback()
            flash(f"Erreur lors de l'enregistrement : {e}", "danger")

    return render_template(
        "ventes/form_vente.html",
        **_ctx_form_vente_edit_facture(facture),
    )


@ventes_bp.route("/factures/<int:id>/emettre", methods=["POST"])
@login_required
@permission_required("ventes", "create")
def emettre_facture(id):
    facture = Facture.query.get_or_404(id)
    if facture.statut != "brouillon":
        flash("Cette facture n'est pas un brouillon.", "info")
        return redirect(url_for("ventes.facture_detail", id=id))
    try:
        facture.statut = "emise"
        assurer_bl_pour_facture(facture, statut="prepare")
        db.session.commit()
        flash(f"Facture {facture.numero} émise (bon de livraison créé).", "success")
    except Exception as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(url_for("ventes.facture_detail", id=id))


@ventes_bp.route("/factures/<int:id>/annuler", methods=["POST"])
@login_required
@permission_required("ventes", "create")
def annuler_facture(id):
    """Passe la facture au statut annulée — le document est conservé (pas de suppression)."""
    facture = Facture.query.filter_by(id=id).first_or_404()
    if facture.statut == "annulee":
        flash(f"La facture {facture.numero} est déjà annulée.", "info")
        return redirect(url_for("ventes.facture_detail", id=id))

    bl = bl_principal_pour_facture(id)
    try:
        facture.statut = "annulee"
        db.session.commit()
        msg = (
            f"Facture {facture.numero} annulée. Elle reste consultable "
            "(non supprimée) et n’entre plus dans le chiffre d’affaires."
        )
        if bl and bl.statut in ("livre", "partiellement_livre"):
            msg += (
                f" Attention : le BL {bl.numero} est déjà {bl.statut.replace('_', ' ')} "
                "— le stock n’a pas été rétabli automatiquement."
            )
        flash(msg, "success")
    except Exception as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(url_for("ventes.facture_detail", id=id))


@ventes_bp.route('/factures/nouveau', methods=['GET', 'POST'])
@login_required
@permission_required('ventes', 'create')
def nouveau_facture():
    clients = []
    produits = Produit.query.filter_by(est_actif=True).order_by(Produit.designation).all()

    if request.method == 'POST':
        try:
            data = _parse_facture_post()
            numero = _prochain_numero_facture(data["date_emission"])

            facture = Facture(
                numero=numero,
                client_id=data["client_id"],
                date_emission=data["date_emission"],
                date_echeance=data["date_echeance"],
                remise_globale=data["remise_globale"],
                total_ht=0,
                tva_montant=0,
                total_ttc=0,
                reste_a_payer=0,
                statut='brouillon',
                commercial_id=current_user.id
            )
            db.session.add(facture)
            db.session.flush()
            _replace_lignes_facture(facture.id, data["lignes"])
            _apply_totals_to_facture(facture, data)
            db.session.flush()
            assurer_bl_pour_facture(facture, statut="prepare")

            db.session.commit()
            flash(f'Facture {numero} créée avec son bon de livraison.', 'success')
            return redirect(url_for('ventes.facture_detail', id=facture.id))

        except ValueError as e:
            db.session.rollback()
            flash(str(e), "danger")
        except Exception as e:
            db.session.rollback()
            flash(f"Erreur lors de l'enregistrement de la facture: {str(e)}", "danger")

    return render_template(
        'ventes/form_facture.html',
        clients=clients,
        produits=produits,
        title="Nouvelle facture",
        form_action=url_for('ventes.nouveau_facture'),
    )

# --- CRUD Bons de Livraison ---

@ventes_bp.route('/bons-livraison/nouveau', methods=['GET', 'POST'])
@login_required
@permission_required('ventes', 'create')
def nouveau_bl():
    clients = []
    produits = Produit.query.filter_by(est_actif=True).all()
    
    if request.method == 'POST':
        try:
            client_id = int(request.form.get('client_id'))
            date_livraison = datetime.strptime(request.form.get('date_livraison'), '%Y-%m-%d').date()
            adresse_livraison = request.form.get('adresse_livraison', '')
            livreur = request.form.get('livreur', '')
            notes = request.form.get('notes', '')
            
            produit_ids = request.form.getlist('produit_id[]')
            quantites = request.form.getlist('quantite[]')
            
            if not produit_ids:
                flash("Veuillez ajouter au moins un produit.", "danger")
                return redirect(request.url)

            # BL seul : même nomenclature YYYY/MM/NN (séquence partagée)
            numero = prochain_numero_document(date_livraison)
            
            bl = BonLivraison(
                numero=numero,
                client_id=client_id,
                date_livraison=date_livraison,
                adresse_livraison=adresse_livraison,
                livreur=livreur,
                statut='prepare',
                notes=notes
            )
            db.session.add(bl)
            db.session.flush()
            
            for i in range(len(produit_ids)):
                if not produit_ids[i]: continue
                pid = int(produit_ids[i])
                qte = int(quantites[i])
                
                ligne = LigneBL(
                    bl_id=bl.id,
                    produit_id=pid,
                    quantite_commandee=qte,
                    quantite_livree=0 # 0 tant qu'il n'est pas "livré"
                )
                db.session.add(ligne)
            
            db.session.commit()
            flash(f'Bon de Livraison {numero} créé avec succès.', 'success')
            return redirect(url_for('ventes.bons_livraison'))
            
        except Exception as e:
            db.session.rollback()
            flash(f"Erreur lors de l'enregistrement du BL: {str(e)}", "danger")

    return render_template('ventes/form_bl.html', clients=clients, produits=produits, title="Nouveau Bon de Livraison")

@ventes_bp.route('/bons-livraison/<int:id>/valider', methods=['POST'])
@login_required
@permission_required('ventes', 'update')
def valider_bl(id):
    bl = BonLivraison.query.get_or_404(id)
    if bl.statut == 'livre':
        flash("Ce Bon de Livraison est déjà validé.", "warning")
        return redirect(url_for('ventes.bons_livraison'))
        
    try:
        # 1. Update BL status to delivered
        bl.statut = 'livre'
        touched_products = set()
        
        # 2. Process lines: sortie depuis lots (lot imposé ou allocation FEFO)
        for ligne in bl.lignes:
            reste = int(ligne.quantite_commandee or 0) - int(ligne.quantite_livree or 0)
            if reste <= 0:
                continue

            allocations = []
            if ligne.lot_id:
                lot = Lot.query.filter_by(id=ligne.lot_id, produit_id=ligne.produit_id).first()
                if not lot:
                    raise ValueError(f"Lot invalide sur ligne BL (produit {ligne.produit_id}).")
                if int(lot.quantite_disponible or 0) < reste:
                    raise ValueError(f"Stock insuffisant sur le lot {lot.numero_lot} (BL {bl.numero}).")
                allocations.append((lot, reste))
            else:
                lots = (
                    Lot.query.filter(
                        Lot.produit_id == ligne.produit_id,
                        Lot.quantite_disponible > 0,
                    )
                    .order_by(Lot.date_peremption.asc(), Lot.id.asc())
                    .all()
                )
                a_sortir = reste
                for lot in lots:
                    dispo = int(lot.quantite_disponible or 0)
                    if dispo <= 0:
                        continue
                    take = min(dispo, a_sortir)
                    if take > 0:
                        allocations.append((lot, take))
                        a_sortir -= take
                    if a_sortir <= 0:
                        break
                if a_sortir > 0:
                    raise ValueError(
                        f"Stock lot insuffisant pour le produit {ligne.produit_id} (reste à sortir: {a_sortir})."
                    )

            for lot, qte in allocations:
                lot.quantite_disponible = int(lot.quantite_disponible or 0) - int(qte)
                mvt = MouvementStock(
                    produit_id=ligne.produit_id,
                    lot_id=lot.id,
                    type_mouvement='sortie',
                    quantite=int(qte),
                    motif='Livraison Client',
                    reference_document=bl.numero,
                    utilisateur_id=current_user.id
                )
                db.session.add(mvt)

            ligne.quantite_livree = int(ligne.quantite_livree or 0) + reste
            touched_products.add(ligne.produit_id)

        for pid in touched_products:
            total = (
                db.session.query(func.coalesce(func.sum(Lot.quantite_disponible), 0))
                .filter(Lot.produit_id == pid)
                .scalar()
                or 0
            )
            stock = Stock.query.filter_by(produit_id=pid).first()
            if not stock:
                stock = Stock(produit_id=pid, quantite_disponible=0, quantite_reservee=0)
                db.session.add(stock)
            stock.quantite_disponible = int(total)
            stock.dernier_mouvement = datetime.utcnow()

        from ...utils.avoir_service import marquer_avoirs_regles_pour_bl

        avoirs_regles = marquer_avoirs_regles_pour_bl(bl, current_user.id)
        db.session.commit()
        msg = f'Le BL {bl.numero} a été marqué comme livré. Les sorties de stock ont été enregistrées.'
        if avoirs_regles:
            nums = ", ".join(a.numero for a in avoirs_regles)
            msg += f" Avoir(s) {nums} marqué(s) comme réglé(s)."
        flash(msg, 'success')
        avoir_reg = Avoir.query.filter_by(bl_reglement_id=bl.id).first()
        if avoir_reg:
            return redirect(url_for("ventes.avoir_detail", id=avoir_reg.id))
    except Exception as e:
        db.session.rollback()
        flash(f"Erreur lors de la livraison: {str(e)}", "danger")
        
    return redirect(url_for('ventes.bons_livraison'))

# --- PDF Generation ---


def _ctx_pdf_vente_ht(doc, total_ht_attr="total_ht"):
    ctx = pdf_company_context()
    dp = ctx["doc_params"]
    devise = (getattr(dp, "devise_libelle", None) or "francs").strip() or "francs"
    ctx["montant_lettres"] = montant_document_lettres(doc, devise, total_ht_attr)
    ctx["format_fcfa"] = format_montant_espace
    ctx["affiche_tva"] = document_affiche_tva(doc)
    return ctx


_MOIS_FR_LONG = [
    "janvier",
    "février",
    "mars",
    "avril",
    "mai",
    "juin",
    "juillet",
    "août",
    "septembre",
    "octobre",
    "novembre",
    "décembre",
]


def _avoirs_pour_facture(facture_id: int):
    """Avoirs liés à une facture, avec client / facture / lignes produit."""
    return (
        Avoir.query.options(
            joinedload(Avoir.client),
            joinedload(Avoir.facture),
            joinedload(Avoir.lignes).joinedload(LigneAvoir.produit),
        )
        .filter_by(facture_id=facture_id)
        .order_by(Avoir.date_emission.asc(), Avoir.id.asc())
        .all()
    )


def _date_lieu_fr(d, lieu: str) -> str:
    if not d:
        return ""
    m = _MOIS_FR_LONG[d.month - 1]
    m_cap = m[0].upper() + m[1:] if m else m
    return f"{(lieu or 'St Louis').strip()}, le {d.day} {m_cap} {d.year}"


def _arg_bool(name: str) -> bool:
    vals = request.args.getlist(name)
    raw = (vals[-1] if vals else "0") or "0"
    return raw.lower() in ("1", "true", "oui", "yes")


def _arg_bool_default(name: str, default: bool) -> bool:
    if name not in request.args:
        return default
    return _arg_bool(name)


@ventes_bp.route("/factures/<int:id>/imprimer")
@login_required
@permission_required("ventes", "read")
def facture_imprimer(id):
    """Aperçu navigateur + impression (window.print), style document papier."""
    avec_bl = _arg_bool("avec_bl")
    avec_cachet = _arg_bool("avec_cachet") and has_cachet()
    facture = (
        Facture.query.options(
            joinedload(Facture.client),
            joinedload(Facture.lignes).joinedload(LigneFacture.produit),
        )
        .filter_by(id=id)
        .first_or_404()
    )
    bl = None
    if avec_bl:
        principal = bl_principal_pour_facture(id)
        if principal:
            bl = (
                BonLivraison.query.options(
                    joinedload(BonLivraison.client),
                    joinedload(BonLivraison.lignes).joinedload(LigneBL.produit),
                    joinedload(BonLivraison.lignes).joinedload(LigneBL.lot),
                )
                .filter_by(id=principal.id)
                .first()
            )

    ctx = merge_browser_print_logo(_ctx_pdf_vente_ht(facture))
    dp = ctx["doc_params"]
    lieu = (getattr(dp, "lieu_signature", None) or "St Louis").strip()
    inclure_bl = bool(avec_bl and bl)
    # L’avoir est un document joint dès qu’il existe, comme le BL.
    avoirs = _avoirs_pour_facture(id)
    avoirs_print = []
    for av in avoirs:
        av_ctx = _ctx_pdf_vente_ht(av)
        avoirs_print.append(
            {
                "avoir": av,
                "montant_lettres": av_ctx["montant_lettres"],
                "affiche_tva": av_ctx["affiche_tva"],
                "date_signature_fr": _date_lieu_fr(av.date_emission, lieu),
            }
        )

    return render_template(
        "ventes/facture_impression.html",
        **ctx,
        facture=facture,
        bl=bl if inclure_bl else None,
        avec_bl=inclure_bl,
        avec_cachet=avec_cachet,
        avoirs_print=avoirs_print,
        bl_qtes=quantites_affichees_bl(bl) if inclure_bl and bl else {},
        date_signature_fr=_date_lieu_fr(facture.date_emission, lieu),
        date_signature_bl_fr=_date_lieu_fr(bl.date_livraison, lieu) if bl else "",
    )


@ventes_bp.route("/bons-livraison/<int:id>/imprimer")
@login_required
@permission_required("ventes", "read")
def bl_imprimer(id):
    """Aperçu navigateur + impression BL (même modèle visuel que facture/proforma)."""
    avec_cachet = _arg_bool("avec_cachet") and has_cachet()
    bl = (
        BonLivraison.query.options(
            joinedload(BonLivraison.client),
            joinedload(BonLivraison.lignes).joinedload(LigneBL.produit),
            joinedload(BonLivraison.lignes).joinedload(LigneBL.lot),
        )
        .filter_by(id=id)
        .first_or_404()
    )
    ctx = merge_browser_print_logo(pdf_company_context())
    ctx["format_fcfa"] = format_montant_espace
    dp = ctx["doc_params"]
    lieu = (getattr(dp, "lieu_signature", None) or "St Louis").strip()
    return render_template(
        "ventes/bl_impression.html",
        **ctx,
        bl=bl,
        bl_qtes=quantites_affichees_bl(bl),
        avec_cachet=avec_cachet,
        date_signature_bl_fr=_date_lieu_fr(bl.date_livraison, lieu),
    )


@ventes_bp.route("/proformas/<int:id>/imprimer")
@login_required
@permission_required("ventes", "read")
def proforma_imprimer(id):
    """Aperçu navigateur + impression proforma (même modèle visuel que facture)."""
    avec_cachet = _arg_bool("avec_cachet") and has_cachet()
    proforma = (
        Proforma.query.options(
            joinedload(Proforma.client),
            joinedload(Proforma.lignes).joinedload(LigneProforma.produit),
        )
        .filter_by(id=id)
        .first_or_404()
    )
    ctx = merge_browser_print_logo(_ctx_pdf_vente_ht(proforma))
    dp = ctx["doc_params"]
    lieu = (getattr(dp, "lieu_signature", None) or "St Louis").strip()

    return render_template(
        "ventes/proforma_impression.html",
        **ctx,
        proforma=proforma,
        avec_cachet=avec_cachet,
        date_signature_fr=_date_lieu_fr(proforma.date_emission, lieu),
    )


@ventes_bp.route('/proformas/<int:id>/pdf')
@login_required
@permission_required('ventes', 'read')
def proforma_pdf(id):
    avec_cachet = _arg_bool("avec_cachet")
    proforma = (
        Proforma.query.options(
            joinedload(Proforma.client),
            joinedload(Proforma.lignes).joinedload(LigneProforma.produit),
        )
        .filter_by(id=id)
        .first_or_404()
    )
    ctx = _ctx_pdf_vente_ht(proforma)
    ctx["proforma"] = proforma
    dp = ctx["doc_params"]
    lieu = (getattr(dp, "lieu_signature", None) or "St Louis").strip()
    logo_path = get_logo_filepath()
    cachet_path = get_cachet_filepath() if avec_cachet else None
    try:
        pdf_io = build_proforma_pdf_bytesio(
            proforma,
            dp,
            ctx["montant_lettres"],
            format_montant_espace,
            logo_path,
            _date_lieu_fr(proforma.date_emission, lieu),
            cachet_path=cachet_path,
            avec_cachet=bool(cachet_path),
        )
    except Exception as e:
        current_app.logger.warning("PDF proforma ReportLab → HTML : %s", e)
        try:
            html = render_template("ventes/pdf_proforma.html", **ctx)
            pdf_io = generate_pdf(html)
        except Exception as e2:
            flash(str(e2), "danger")
            return redirect(url_for("ventes.proformas"))
    return send_file(
        pdf_io,
        download_name=download_name_document(
            "Proforma",
            proforma.numero,
            proforma.client.raison_sociale if proforma.client else None,
        ),
        as_attachment=True,
        mimetype="application/pdf",
    )

@ventes_bp.route("/factures/<int:id>/pdf")
@login_required
@permission_required("ventes", "read")
def facture_pdf(id):
    """Téléchargement PDF — avec_bl=1 joint le BL ; les avoirs sont toujours joints s’ils existent."""
    avec_bl = _arg_bool("avec_bl")
    avec_cachet = _arg_bool("avec_cachet")
    facture = (
        Facture.query.options(
            joinedload(Facture.client),
            joinedload(Facture.lignes).joinedload(LigneFacture.produit),
        )
        .filter_by(id=id)
        .first_or_404()
    )
    bl = None
    if avec_bl:
        principal = bl_principal_pour_facture(id)
        if principal:
            bl = (
                BonLivraison.query.options(
                    joinedload(BonLivraison.client),
                    joinedload(BonLivraison.lignes).joinedload(LigneBL.produit),
                    joinedload(BonLivraison.lignes).joinedload(LigneBL.lot),
                )
                .filter_by(id=principal.id)
                .first()
            )
    # Toujours joindre les pages avoir : document autonome, comme le BL.
    try:
        avoirs = _avoirs_pour_facture(id)

        ctx = _ctx_pdf_vente_ht(facture)
        dp = ctx["doc_params"]
        lieu = (getattr(dp, "lieu_signature", None) or "St Louis").strip()
        logo_path = get_logo_filepath()
        cachet_path = get_cachet_filepath() if avec_cachet else None
        pdf_io = build_facture_pdf_bytesio(
            facture,
            dp,
            ctx["montant_lettres"],
            format_montant_espace,
            logo_path,
            _date_lieu_fr(facture.date_emission, lieu),
            cachet_path=cachet_path,
            avec_cachet=bool(cachet_path),
        )
        # Ordre du dossier : facture, puis BL, puis page(s) avoir.
        parts = [pdf_io]
        if bl:
            parts.append(
                build_bl_pdf_bytesio(
                    bl,
                    dp,
                    logo_path,
                    cachet_path=cachet_path,
                    avec_cachet=bool(cachet_path),
                )
            )
        for av in avoirs:
            av_ctx = _ctx_pdf_vente_ht(av)
            parts.append(
                build_avoir_pdf_bytesio(
                    av,
                    dp,
                    av_ctx["montant_lettres"],
                    format_montant_espace,
                    logo_path,
                    _date_lieu_fr(av.date_emission, lieu),
                    cachet_path=cachet_path,
                    avec_cachet=bool(cachet_path),
                )
            )
        if len(parts) > 1:
            pdf_io = merge_pdf_bytes(*parts)

        prefix_parts = ["Facture"]
        if bl:
            prefix_parts.append("BL")
        if avoirs:
            prefix_parts.append("Avoir" if len(avoirs) == 1 else "Avoirs")
        prefix = "+".join(prefix_parts)
        return send_file(
            pdf_io,
            download_name=download_name_document(
                prefix,
                facture.numero,
                facture.client.raison_sociale if facture.client else None,
            ),
            as_attachment=True,
            mimetype="application/pdf",
        )
    except Exception as e:
        from werkzeug.exceptions import HTTPException

        if isinstance(e, HTTPException):
            raise
        current_app.logger.exception("PDF facture ReportLab échoué : %s", e)
        flash(
            "Impossible de générer le PDF de la facture. Réessayez ou contactez l’administrateur.",
            "danger",
        )
        return redirect(url_for("ventes.facture_detail", id=id))


@ventes_bp.route("/avoirs/<int:id>/imprimer")
@login_required
@permission_required("ventes", "read")
def avoir_imprimer(id):
    """Aperçu navigateur + impression d’un avoir, même modèle que le BL."""
    from werkzeug.exceptions import HTTPException

    try:
        avec_cachet = _arg_bool("avec_cachet") and has_cachet()
        avoir = _avoir_charge(id)
        ctx = merge_browser_print_logo(_ctx_pdf_vente_ht(avoir))
        dp = ctx["doc_params"]
        lieu = (getattr(dp, "lieu_signature", None) or "St Louis").strip()
        avoirs_print = [
            {
                "avoir": avoir,
                "montant_lettres": ctx["montant_lettres"],
                "affiche_tva": ctx["affiche_tva"],
                "date_signature_fr": _date_lieu_fr(avoir.date_emission, lieu),
            }
        ]
        return render_template(
            "ventes/avoir_impression.html",
            **ctx,
            avoir=avoir,
            avoirs_print=avoirs_print,
            avec_cachet=avec_cachet,
        )
    except HTTPException:
        raise
    except Exception:
        current_app.logger.exception("Aperçu avoir %s impossible", id)
        flash("Impossible d’afficher l’avoir. Réessayez ou contactez l’administrateur.", "danger")
        return redirect(url_for("ventes.avoir_detail", id=id))


@ventes_bp.route("/avoirs/<int:id>/pdf")
@login_required
@permission_required("ventes", "read")
def avoir_pdf(id):
    """Téléchargement PDF d’un avoir."""
    from werkzeug.exceptions import HTTPException

    try:
        avec_cachet = _arg_bool("avec_cachet")
        avoir = (
            Avoir.query.options(
                joinedload(Avoir.client),
                joinedload(Avoir.facture),
                joinedload(Avoir.lignes).joinedload(LigneAvoir.produit),
            )
            .filter_by(id=id)
            .first_or_404()
        )
        ctx = _ctx_pdf_vente_ht(avoir)
        dp = ctx["doc_params"]
        lieu = (getattr(dp, "lieu_signature", None) or "St Louis").strip()
        logo_path = get_logo_filepath()
        cachet_path = get_cachet_filepath() if avec_cachet else None
        pdf_io = build_avoir_pdf_bytesio(
            avoir,
            dp,
            ctx["montant_lettres"],
            format_montant_espace,
            logo_path,
            _date_lieu_fr(avoir.date_emission, lieu),
            cachet_path=cachet_path,
            avec_cachet=bool(cachet_path),
        )
        return send_file(
            pdf_io,
            download_name=download_name_document(
                "Avoir",
                avoir.numero,
                avoir.client.raison_sociale if avoir.client else None,
            ),
            as_attachment=True,
            mimetype="application/pdf",
        )
    except HTTPException:
        raise
    except Exception as e:
        current_app.logger.exception("PDF avoir échoué : %s", e)
        flash(
            "Impossible de générer le PDF de l’avoir. Réessayez ou contactez l’administrateur.",
            "danger",
        )
        return redirect(url_for("ventes.avoir_detail", id=id))

@ventes_bp.route('/bons-livraison/<int:id>/pdf')
@login_required
@permission_required('ventes', 'read')
def bl_pdf(id):
    avec_cachet = _arg_bool("avec_cachet")
    bl = (
        BonLivraison.query.options(
            joinedload(BonLivraison.client),
            joinedload(BonLivraison.lignes).joinedload(LigneBL.produit),
            joinedload(BonLivraison.lignes).joinedload(LigneBL.lot),
        )
        .filter_by(id=id)
        .first_or_404()
    )
    ctx = pdf_company_context()
    ctx["bl"] = bl
    ctx["bl_qtes"] = quantites_affichees_bl(bl)
    logo_path = get_logo_filepath()
    cachet_path = get_cachet_filepath() if avec_cachet else None
    try:
        pdf_io = build_bl_pdf_bytesio(
            bl,
            ctx["doc_params"],
            logo_path,
            cachet_path=cachet_path,
            avec_cachet=bool(cachet_path),
        )
    except Exception as e:
        current_app.logger.warning("PDF BL ReportLab → HTML : %s", e)
        try:
            html = render_template("ventes/pdf_bl.html", **ctx)
            pdf_io = generate_pdf(html)
        except Exception as e2:
            flash(str(e2), "danger")
            return redirect(url_for("ventes.bons_livraison"))
    return send_file(
        pdf_io,
        download_name=download_name_document(
            "BL",
            bl.numero,
            bl.client.raison_sociale if bl.client else None,
        ),
        as_attachment=True,
        mimetype="application/pdf",
    )
