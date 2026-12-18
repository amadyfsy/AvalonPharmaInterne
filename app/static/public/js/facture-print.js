(function () {
  var modalEl = document.getElementById('modalImprimerFacture');
  if (!modalEl) return;

  var modal = window.bootstrap && window.bootstrap.Modal
    ? window.bootstrap.Modal.getOrCreateInstance(modalEl)
    : null;
  var pendingBaseUrl = '';
  var pendingMode = 'print'; // print | download
  var pendingDocType = 'facture'; // facture | bl
  var pendingHasAvoir = false;
  var btnSeul = document.getElementById('btnFactureSeule');
  var btnAvecBl = document.getElementById('btnFactureAvecBl');
  var blNumEl = document.getElementById('modalImprimerBlNum');
  var titleEl = document.getElementById('modalImprimerFactureLabel');
  var descEl = document.getElementById('modalImprimerFactureDesc');
  var cachetWrap = document.getElementById('modalCachetWrap');
  var cachetCb = document.getElementById('modalAvecCachet');

  function setModalCopy(mode, docType) {
    var isBl = docType === 'bl';
    var isProforma = docType === 'proforma';
    var isAvoir = docType === 'avoir';
    var isDl = mode === 'download';
    if (titleEl) {
      if (isBl) {
        titleEl.innerHTML = isDl
          ? '<i class="bi bi-download me-2 text-primary"></i>Télécharger le BL'
          : '<i class="bi bi-printer me-2 text-primary"></i>Imprimer le BL';
      } else if (isProforma) {
        titleEl.innerHTML = isDl
          ? '<i class="bi bi-download me-2 text-primary"></i>Télécharger la proforma'
          : '<i class="bi bi-printer me-2 text-primary"></i>Imprimer la proforma';
      } else if (isAvoir) {
        titleEl.innerHTML = isDl
          ? '<i class="bi bi-download me-2 text-primary"></i>Télécharger l’avoir'
          : '<i class="bi bi-printer me-2 text-primary"></i>Imprimer l’avoir';
      } else {
        titleEl.innerHTML = isDl
          ? '<i class="bi bi-download me-2 text-primary"></i>Télécharger la facture'
          : '<i class="bi bi-printer me-2 text-primary"></i>Imprimer la facture';
      }
    }
    if (descEl) {
      if (isBl || isProforma || isAvoir) {
        descEl.textContent = isDl
          ? 'Choisissez les options du PDF à télécharger.'
          : 'Choisissez les options du document à imprimer.';
      } else if (pendingHasAvoir) {
        descEl.textContent = isDl
          ? 'La page avoir sera jointe au PDF, comme le bon de livraison.'
          : 'La page avoir sera jointe au document, comme le bon de livraison.';
      } else {
        descEl.textContent = isDl
          ? 'Choisissez le contenu du PDF à télécharger.'
          : 'Choisissez le contenu du document à imprimer.';
      }
    }
    if (btnSeul) {
      if (isBl || isProforma || isAvoir) {
        btnSeul.innerHTML = '<i class="bi bi-file-earmark-text me-2"></i>'
          + (isDl ? 'Télécharger' : 'Continuer');
      } else if (pendingHasAvoir) {
        btnSeul.innerHTML = '<i class="bi bi-file-earmark-text me-2"></i>Facture + avoir';
      } else {
        btnSeul.innerHTML = '<i class="bi bi-file-earmark-text me-2"></i>Facture seule';
      }
    }
  }

  function cachetParam() {
    if (!cachetWrap || cachetWrap.classList.contains('d-none') || !cachetCb) {
      return '0';
    }
    return cachetCb.checked ? '1' : '0';
  }

  function buildUrl(base, avecBl) {
    var sep = base.indexOf('?') >= 0 ? '&' : '?';
    var url = base + sep + 'avec_cachet=' + cachetParam();
    if (pendingDocType === 'facture') {
      url += '&avec_bl=' + (avecBl ? '1' : '0');
    }
    return url;
  }

  function openUrl(avecBl) {
    if (!pendingBaseUrl) return;
    var url = buildUrl(pendingBaseUrl, avecBl);
    if (pendingMode === 'download') {
      window.location.href = url;
    } else {
      window.open(url, '_blank', 'noopener');
    }
    if (modal) modal.hide();
  }

  function prepareCachet(el) {
    var hasCachet = el.getAttribute('data-has-cachet') === '1';
    if (cachetWrap) {
      if (hasCachet) {
        cachetWrap.classList.remove('d-none');
        if (cachetCb) cachetCb.checked = true;
      } else {
        cachetWrap.classList.add('d-none');
      }
    }
  }

  function handleClick(el, mode) {
    var docType = el.getAttribute('data-doc-type') || 'facture';
    var hasBl = docType === 'facture' && el.getAttribute('data-has-bl') === '1';
    var hasAvoir = docType === 'facture' && el.getAttribute('data-has-avoir') === '1';
    var hasCachet = el.getAttribute('data-has-cachet') === '1';
    var baseUrl = el.getAttribute(mode === 'download' ? 'data-pdf-url' : 'data-print-url')
      || el.getAttribute('href');
    if (!baseUrl || baseUrl === '#') return;

    pendingMode = mode;
    pendingDocType = docType;
    pendingHasAvoir = hasAvoir;
    setModalCopy(mode, docType);
    prepareCachet(el);

    // Toujours ouvrir la modale si BL, avoir ou cachet à choisir
    if (!hasBl && !hasAvoir && !hasCachet) {
      var url = buildUrl(baseUrl, false);
      if (mode === 'download') {
        window.location.href = url;
      } else {
        window.open(url, '_blank', 'noopener');
      }
      return;
    }

    pendingBaseUrl = baseUrl;
    var blNum = el.getAttribute('data-bl-num') || '';
    if (btnAvecBl) {
      if (hasBl) {
        btnAvecBl.classList.remove('d-none');
        if (blNumEl) blNumEl.textContent = blNum ? 'BL ' + blNum : '';
      } else {
        btnAvecBl.classList.add('d-none');
      }
    }
    if (modal) {
      modal.show();
    } else {
      var choix = hasBl
        ? window.confirm(
            'Inclure le bon de livraison dans le même document ?\n\nOK = Facture + BL\nAnnuler = Facture seule'
          )
        : false;
      openUrl(choix);
    }
  }

  document.addEventListener('click', function (e) {
    var printEl = e.target.closest('.js-facture-print, .js-bl-print');
    if (printEl) {
      e.preventDefault();
      handleClick(printEl, 'print');
      return;
    }
    var dlEl = e.target.closest('.js-facture-download, .js-bl-download');
    if (dlEl) {
      e.preventDefault();
      handleClick(dlEl, 'download');
      return;
    }
    var choiceBtn = e.target.closest('.js-facture-print-choice');
    if (choiceBtn) {
      openUrl(choiceBtn.getAttribute('data-avec-bl') === '1');
    }
  });
})();
