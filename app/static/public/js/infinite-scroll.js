/**
 * Infinite scroll — charge 20 éléments au fur et à mesure.
 *
 * Sur [data-infinite-scroll] (souvent un <tbody>) :
 *   data-endpoint, data-page, data-has-next ("1"|"0"),
 *   data-form (sélecteur formulaire filtres, optionnel),
 *   data-partial-param / data-partial-value (défaut partial=rows)
 *
 * Sentinel : [data-infinite-sentinel] dans le même [data-infinite-root] si possible.
 * Réponse serveur : HTML de lignes + en-tête X-Has-Next: 0|1
 *   (repli : élément [data-batch-has-next] dans le fragment)
 */
(function () {
  function qs(sel, root) {
    return (root || document).querySelector(sel);
  }

  function buildParams(el, page) {
    var params = new URLSearchParams();
    var formSel = el.getAttribute('data-form');
    if (formSel) {
      var form = qs(formSel);
      if (form) {
        new FormData(form).forEach(function (value, key) {
          if (value !== null && String(value).trim() !== '') {
            params.set(key, String(value).trim());
          }
        });
      }
    }
    var pageKey = el.getAttribute('data-page-param') || 'page';
    if (page && page > 1) params.set(pageKey, String(page));
    params.set(
      el.getAttribute('data-partial-param') || 'partial',
      el.getAttribute('data-partial-value') || 'rows'
    );
    return params;
  }

  function setSentinel(sentinel, state) {
    if (!sentinel) return;
    if (state === 'loading') {
      sentinel.hidden = false;
      sentinel.innerHTML =
        '<div class="text-muted small py-2"><span class="spinner-border spinner-border-sm me-2" role="status" aria-hidden="true"></span>Chargement…</div>';
    } else if (state === 'end') {
      sentinel.hidden = false;
      sentinel.innerHTML = '<div class="text-muted small py-2">Fin de la liste</div>';
    } else if (state === 'idle') {
      sentinel.hidden = false;
      sentinel.innerHTML = '<div class="py-2" style="height:1px"></div>';
    } else {
      sentinel.hidden = true;
      sentinel.innerHTML = '';
    }
  }

  function parseFragment(html) {
    var hasNext = null;
    var holder = document.createElement('table');
    holder.innerHTML = '<tbody>' + html + '</tbody>';
    var tbody = holder.querySelector('tbody');
    var meta = tbody.querySelector('[data-batch-has-next]');
    if (meta) {
      hasNext = meta.getAttribute('data-batch-has-next');
      meta.remove();
    }
    return {
      nodes: Array.prototype.slice.call(tbody.children),
      hasNext: hasNext,
    };
  }

  function bind(el) {
    if (!el || el._infiniteBound) return;
    el._infiniteBound = true;

    var scope = el.closest('[data-infinite-root]') || document;
    var sentinel = qs('[data-infinite-sentinel]', scope);
    var loading = false;
    var abortCtrl = null;

    function hasNext() {
      return el.getAttribute('data-has-next') === '1';
    }

    function loadMore() {
      if (loading || !hasNext()) return;
      var nextPage = (parseInt(el.getAttribute('data-page') || '1', 10) || 1) + 1;
      loading = true;
      setSentinel(sentinel, 'loading');

      if (abortCtrl) abortCtrl.abort();
      abortCtrl = typeof AbortController !== 'undefined' ? new AbortController() : null;

      var endpoint = el.getAttribute('data-endpoint') || window.location.pathname;
      var url = endpoint + '?' + buildParams(el, nextPage).toString();

      fetch(url, {
        headers: { 'X-Requested-With': 'XMLHttpRequest', 'Accept': 'text/html' },
        credentials: 'same-origin',
        signal: abortCtrl ? abortCtrl.signal : undefined,
      })
        .then(function (res) {
          if (!res.ok) throw new Error('HTTP ' + res.status);
          var headerNext = res.headers.get('X-Has-Next');
          return res.text().then(function (html) {
            return { html: html, headerNext: headerNext };
          });
        })
        .then(function (payload) {
          var parsed = parseFragment(payload.html);
          parsed.nodes.forEach(function (n) {
            el.appendChild(n);
          });
          el.setAttribute('data-page', String(nextPage));

          var nextFlag = '0';
          if (payload.headerNext === '1' || payload.headerNext === '0') {
            nextFlag = payload.headerNext;
          } else if (parsed.hasNext === '1' || parsed.hasNext === '0') {
            nextFlag = parsed.hasNext;
          } else {
            nextFlag = parsed.nodes.length >= 20 ? '1' : '0';
          }
          el.setAttribute('data-has-next', nextFlag);
          setSentinel(sentinel, nextFlag === '1' ? 'idle' : 'end');
        })
        .catch(function (err) {
          if (err && err.name === 'AbortError') return;
          setSentinel(sentinel, 'idle');
          console.warn('infinite-scroll', err);
        })
        .finally(function () {
          loading = false;
        });
    }

    if (!hasNext()) {
      setSentinel(sentinel, 'hidden');
      return;
    }
    setSentinel(sentinel, 'idle');

    if ('IntersectionObserver' in window && sentinel) {
      var io = new IntersectionObserver(
        function (entries) {
          entries.forEach(function (entry) {
            if (entry.isIntersecting) loadMore();
          });
        },
        { root: null, rootMargin: '280px 0px', threshold: 0 }
      );
      io.observe(sentinel);
      el._infiniteIo = io;
    } else if (sentinel) {
      window.addEventListener(
        'scroll',
        function () {
          if (!hasNext() || loading) return;
          if (sentinel.getBoundingClientRect().top < window.innerHeight + 280) loadMore();
        },
        { passive: true }
      );
    }
  }

  function init(root) {
    (root || document).querySelectorAll('[data-infinite-scroll]').forEach(bind);
  }

  window.AvalonInfiniteScroll = { init: init, bind: bind };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () {
      init();
    });
  } else {
    init();
  }
})();
