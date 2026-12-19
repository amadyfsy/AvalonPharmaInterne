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
  var pendingHasBl = false;
  var btnSeul = document.getElementById('btnFactureSeule');
  var btnAvecBl = document.getElementById('btnFactureAvecBl');
  var btnAvecAvoir = document.getElementById('btnFactureAvecAvoir');
  var btnBlAvoir = document.getElementById('btnFactureBlAvoir');
  var blNumEl = document.getElementById('modalImprimerBlNum');
  var blAvoirNumEl = document.getElementById('modalImprimerBlAvoirNum');
  var titleEl = document.getElementById('modalImprimerFactureLabel');
  var descEl = document.getElementById('modalImprimerFactureDesc');
  var cachetWrap = document.getElementById('modalCachetWrap');
  var cachetCb = document.getElementById('modalAvecCachet');

  function setPrimary(btn, isPrimary) {
    if (!btn) return;
    btn.classList.toggle('btn-primary', isPrimary);
    btn.classList.toggle('btn-outline-primary', !isPrimary);
  }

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
          ? 'L’avoir est téléchargeable seul, et il est toujours joint au PDF de la facture.'
          : 'L’avoir est un document joint au PDF de la facture, comme le bon de livraison.';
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
        btnSeul.setAttribute('data-avec-avoir', '1');
      } else {
        btnSeul.innerHTML = '<i class="bi bi-file-earmark-text me-2"></i>Facture seule';
        btnSeul.setAttribute('data-avec-avoir', '0');
      }
    }
  }

  function cachetParam() {
    if (!cachetWrap || cachetWrap.classList.contains('d-none') || !cachetCb) {
      return '0';
    }
    return cachetCb.checked ? '1' : '0';
  }

  function buildUrl(base, avecBl, avecAvoir) {
    var url;
    try {
      url = new URL(base, window.location.origin);
    } catch (err) {
      var sep = base.indexOf('?') >= 0 ? '&' : '?';
      var fallback = base + sep + 'avec_cachet=' + cachetParam();
      if (pendingDocType === 'facture') {
        fallback += '&avec_bl=' + (avecBl ? '1' : '0');
        fallback += '&avec_avoir=' + (avecAvoir ? '1' : '0');
      }
      return fallback;
    }
    url.searchParams.set('avec_cachet', cachetParam());
    if (pendingDocType === 'facture') {
      url.searchParams.set('avec_bl', avecBl ? '1' : '0');
      url.searchParams.set('avec_avoir', (avecAvoir || pendingHasAvoir) ? '1' : '0');
    }
    return url.pathname + url.search;
  }

  function openUrl(avecBl, avecAvoir) {
    if (!pendingBaseUrl) return;
    var url = buildUrl(pendingBaseUrl, avecBl, avecAvoir);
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

  function showChoice(btn, visible) {
    if (!btn) return;
    btn.classList.toggle('d-none', !visible);
  }

  function prepareFactureChoices(hasBl, hasAvoir, blNum) {
    var combo = hasBl && hasAvoir;
    showChoice(btnBlAvoir, combo);
    showChoice(btnAvecAvoir, hasAvoir);
    showChoice(btnAvecBl, hasBl && !hasAvoir);
    showChoice(btnSeul, true);
    if (btnAvecBl) btnAvecBl.setAttribute('data-avec-avoir', hasAvoir ? '1' : '0');
    if (blNumEl) blNumEl.textContent = blNum ? 'BL ' + blNum : '';
    if (blAvoirNumEl) {
      blAvoirNumEl.textContent = blNum
        ? 'BL ' + blNum + ' · page avoir jointe'
        : 'Page avoir jointe';
    }

    setPrimary(btnBlAvoir, combo);
    setPrimary(btnAvecAvoir, hasAvoir && !hasBl);
    setPrimary(btnAvecBl, hasBl && !hasAvoir);
    setPrimary(btnSeul, !hasBl && !hasAvoir);

    var grid = modalEl.querySelector('.d-grid');
    if (grid) {
      if (combo && btnBlAvoir) grid.insertBefore(btnBlAvoir, grid.firstChild);
      else if (hasAvoir && !hasBl && btnAvecAvoir) grid.insertBefore(btnAvecAvoir, grid.firstChild);
      else if (hasBl && btnAvecBl) grid.insertBefore(btnAvecBl, grid.firstChild);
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
    pendingHasBl = hasBl;
    setModalCopy(mode, docType);
    prepareCachet(el);

    if (docType !== 'facture') {
      if (!hasCachet) {
        var simpleUrl = buildUrl(baseUrl, false, false);
        if (mode === 'download') {
          window.location.href = simpleUrl;
        } else {
          window.open(simpleUrl, '_blank', 'noopener');
        }
        return;
      }
      pendingBaseUrl = baseUrl;
      prepareFactureChoices(false, false, '');
      if (btnSeul) {
        btnSeul.setAttribute('data-avec-bl', '0');
        btnSeul.setAttribute('data-avec-avoir', '0');
      }
      if (modal) modal.show();
      return;
    }

    if (!hasBl && !hasAvoir && !hasCachet) {
      var url = buildUrl(baseUrl, false, false);
      if (mode === 'download') {
        window.location.href = url;
      } else {
        window.open(url, '_blank', 'noopener');
      }
      return;
    }

    pendingBaseUrl = baseUrl;
    var blNum = el.getAttribute('data-bl-num') || '';
    prepareFactureChoices(hasBl, hasAvoir, blNum);
    if (modal) {
      modal.show();
    } else {
      var defBl = hasBl;
      var defAvoir = hasAvoir;
      openUrl(defBl, defAvoir);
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
    if (choiceBtn && !choiceBtn.classList.contains('d-none')) {
      var avecBl = choiceBtn.getAttribute('data-avec-bl') === '1';
      var avecAvoir = choiceBtn.getAttribute('data-avec-avoir') === '1';
      if (pendingDocType === 'facture' && pendingHasAvoir) {
        avecAvoir = true;
      }
      openUrl(avecBl, avecAvoir);
    }
  });
})();
