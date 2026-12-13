function copyTextSafely(text, successMessage) {
  if (navigator.clipboard && window.isSecureContext) {
    return navigator.clipboard.writeText(text).then(() => {
      if (window.showToast) window.showToast('success', successMessage);
      return true;
    }).catch(() => fallbackCopy(text, successMessage));
  }
  return Promise.resolve(fallbackCopy(text, successMessage));
}

function fallbackCopy(text, successMessage) {
  const area = document.createElement('textarea');
  area.value = text;
  area.style.position = 'fixed';
  area.style.left = '-999999px';
  area.style.top = '-999999px';
  document.body.appendChild(area);
  area.focus();
  area.select();
  let ok = false;
  try {
    ok = document.execCommand('copy');
  } catch {
    ok = false;
  }
  area.remove();
  if (ok) {
    if (window.showToast) window.showToast('success', successMessage);
  } else {
    window.prompt('Скопіюйте посилання для учнів:', text);
  }
  return ok;
}

function buildStudentJoinUrl(code) {
  return `${location.origin}/student/login?code=${encodeURIComponent(code)}`;
}

document.addEventListener('DOMContentLoaded', () => {
  document.querySelectorAll('form[data-confirm]').forEach(form => {
    form.addEventListener('submit', event => {
      if (!window.confirm(form.dataset.confirm)) event.preventDefault();
    });
  });

  document.querySelectorAll('[data-copy-code]').forEach(button => {
    button.addEventListener('click', () => {
      copyTextSafely(buildStudentJoinUrl(button.dataset.copyCode), 'Посилання для учнів скопійовано');
    });
  });

  document.querySelectorAll('[data-qr-code]').forEach(button => {
    button.addEventListener('click', () => {
      if (!window.SchoolTestQR) return;
      const code = button.dataset.qrCode;
      window.SchoolTestQR.openZoomModal({
        code,
        url: buildStudentJoinUrl(code),
        title: button.dataset.qrTitle || 'QR-код для входу учнів',
        subtitle: button.dataset.qrSubtitle || '',
      });
    });
  });

  document.querySelectorAll('[data-session-action]').forEach(button => {
    button.addEventListener('click', async () => {
      if (button.dataset.sessionAction === 'stop-all' && !window.confirm('Завершити проходження для всіх учнів цієї сесії?')) return;
      button.disabled = true;
      try {
        const response = await fetch(`/teacher/sessions/${button.dataset.sessionId}/${button.dataset.sessionAction}`, {method: 'POST', headers: {'Accept': 'application/json'}});
        if (!response.ok) throw new Error('Дію не виконано. Оновіть сторінку та спробуйте знову.');
        const result = await response.json();
        const count = result.paused_count ?? result.resumed_count ?? result.stopped_count ?? 0;
        if (window.showToast) window.showToast('success', `Дію виконано для ${count} учнів`);
        button.closest('details').open = false;
      } catch (error) {
        if (window.showToast) window.showToast('error', error.message);
      } finally { button.disabled = false; }
    });
  });

  document.querySelectorAll('[data-preserve-list]').forEach(form => {
    form.addEventListener('submit', async event => {
      if (event.defaultPrevented) return;
      event.preventDefault();
      const button = form.querySelector('button');
      button.disabled = true;
      try {
        const response = await fetch(form.action, {method: 'POST', body: new FormData(form)});
        if (!response.ok) throw new Error('Не вдалося виконати дію');
        location.reload();
      } catch (error) {
        if (window.showToast) window.showToast('error', error.message);
        button.disabled = false;
      }
    });
  });

  document.addEventListener('click', event => {
    document.querySelectorAll('.list-menu[open]').forEach(menu => {
      if (!menu.contains(event.target)) menu.open = false;
    });
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape') {
      document.querySelectorAll('.list-menu[open]').forEach(menu => {
        menu.open = false;
        menu.querySelector('summary').focus();
      });
    }
  });

  initTestLaunchModals();
});

function initTestLaunchModals() {
  const dataEl = document.getElementById('launch-tests-data');
  const configModal = document.getElementById('launch-config-modal');
  const linksModal = document.getElementById('launch-links-modal');
  if (!dataEl || !configModal || !linksModal) return;

  const meta = JSON.parse(dataEl.textContent);
  const titleEl = document.getElementById('launch-modal-title');
  const subtitleEl = document.getElementById('launch-modal-subtitle');
  const activeWarningEl = document.getElementById('launch-active-warning');
  const errorBannerEl = document.getElementById('launch-error-banner');
  const linkModeSection = document.getElementById('launch-link-mode-section');
  const bulkToolbar = document.getElementById('launch-bulk-toolbar');
  const classesContainer = document.getElementById('launch-classes-container');
  const submitBtn = document.getElementById('launch-submit-btn');
  const closeBtn = document.getElementById('launch-modal-close');
  const cancelBtn = document.getElementById('launch-modal-cancel');
  const selectAllBtn = document.getElementById('launch-select-all');
  const clearAllBtn = document.getElementById('launch-clear-all');
  const applyAllDtInput = document.getElementById('launch-apply-all-dt');
  const applyAllBtn = document.getElementById('launch-apply-all-time');

  const linksTitleEl = document.getElementById('links-modal-title');
  const linksSubtitleEl = document.getElementById('links-modal-subtitle');
  const linksBodyEl = document.getElementById('links-modal-body');
  const linksCopyAllBtn = document.getElementById('links-copy-all-btn');
  const linksCloseBtn = document.getElementById('links-modal-close');
  const linksDoneBtn = document.getElementById('links-modal-done');

  let currentTest = null;
  let needsReloadOnClose = false;

  function showLaunchError(message) {
    errorBannerEl.textContent = message || '';
    errorBannerEl.hidden = !message;
  }

  function closeConfigModal() {
    configModal.hidden = true;
    showLaunchError('');
  }

  function closeLinksModal() {
    linksModal.hidden = true;
    if (needsReloadOnClose) {
      needsReloadOnClose = false;
      location.reload();
    }
  }

  function updateLaunchButtonState() {
    const cards = Array.from(classesContainer.querySelectorAll('.launch-class-card'));
    const checkedCount = cards.filter(card => card.querySelector('[data-class-enabled]').checked).length;
    if (checkedCount === 0) {
      submitBtn.disabled = true;
      submitBtn.textContent = 'Оберіть хоча б один клас';
    } else if (checkedCount === 1) {
      submitBtn.disabled = false;
      submitBtn.textContent = 'Запустити сесію';
    } else {
      submitBtn.disabled = false;
      submitBtn.textContent = `Запустити сесії (${checkedCount})`;
    }
    const separateRadio = linkModeSection.querySelector('input[value="separate"]');
    const singleRadio = linkModeSection.querySelector('input[value="single"]');
    if (linkModeSection && !linkModeSection.hidden && separateRadio && singleRadio) {
      singleRadio.disabled = checkedCount < 2;
      if (checkedCount < 2 && singleRadio.checked) {
        separateRadio.checked = true;
      }
    }
  }

  function createClassCard(className, index, isOnlyOption) {
    const card = document.createElement('div');
    card.className = 'launch-class-card';
    card.dataset.className = className;

    const displayLabel = className || 'Без прив’язки до класу';
    const radioName = `start_mode_${index}`;

    card.innerHTML = `
      <div class="launch-class-card-head">
        <label class="checkbox-label launch-class-toggle">
          <input type="checkbox" data-class-enabled checked ${isOnlyOption ? '' : ''}>
          <span class="badge launch-class-badge"></span>
          <span class="launch-class-status-label">Запустити для цього класу</span>
        </label>
      </div>
      <div class="launch-class-card-body">
        <div class="launch-field-row">
          <div class="launch-field">
            <span class="launch-field-label">Час початку тесту</span>
            <div class="launch-start-radios">
              <label class="launch-inline-radio">
                <input type="radio" name="${radioName}" value="now" checked data-start-mode="now">
                <span>Одразу зараз</span>
              </label>
              <label class="launch-inline-radio">
                <input type="radio" name="${radioName}" value="scheduled" data-start-mode="scheduled">
                <span>Запланувати час</span>
              </label>
            </div>
            <div class="launch-datetime-wrap" hidden>
              <input type="datetime-local" data-scheduled-input value="${meta.nowKyivLocal || ''}">
              <span class="form-hint" style="margin:0;">Київський час. До настання часу учні бачитимуть таймер очікування.</span>
            </div>
          </div>
          <div class="launch-field launch-field--date">
            <label class="launch-field-label">Дата уроку (для журналу)</label>
            <input type="date" data-lesson-date value="${meta.todayIso || ''}">
          </div>
        </div>
      </div>
    `;

    card.querySelector('.launch-class-badge').textContent = displayLabel;

    const enabledCheckbox = card.querySelector('[data-class-enabled]');
    const bodyEl = card.querySelector('.launch-class-card-body');
    const radios = card.querySelectorAll(`[name="${radioName}"]`);
    const dtWrap = card.querySelector('.launch-datetime-wrap');
    const dtInput = card.querySelector('[data-scheduled-input]');
    const dateInput = card.querySelector('[data-lesson-date]');

    function syncCardState() {
      const enabled = enabledCheckbox.checked;
      card.classList.toggle('is-disabled', !enabled);
      bodyEl.querySelectorAll('input').forEach(inp => {
        inp.disabled = !enabled;
      });
      const isScheduled = card.querySelector(`[name="${radioName}"]:checked`).value === 'scheduled';
      dtWrap.hidden = !isScheduled;
      if (enabled && isScheduled && !dtInput.value) {
        dtInput.value = meta.nowKyivLocal || '';
      }
      if (enabled && isScheduled && dtInput.value && dateInput) {
        const dtDate = dtInput.value.slice(0, 10);
        if (dtDate) dateInput.value = dtDate;
      }
      updateLaunchButtonState();
    }

    enabledCheckbox.addEventListener('change', syncCardState);
    radios.forEach(r => r.addEventListener('change', syncCardState));
    dtInput.addEventListener('change', () => {
      if (dtInput.value && dateInput) {
        dateInput.value = dtInput.value.slice(0, 10);
      }
    });

    return card;
  }

  function openLaunchModal(testId) {
    const test = meta.tests[String(testId)];
    if (!test) return;
    currentTest = test;
    showLaunchError('');

    titleEl.textContent = 'Налаштування запуску тесту';
    subtitleEl.textContent = test.subject ? `${test.title} · ${test.subject}` : test.title;

    if (test.activeSessionCount > 0) {
      activeWarningEl.textContent = `У цього тесту вже є активні сесії (${test.activeSessionCount}). Ви можете налаштувати та запустити додаткові.`;
      activeWarningEl.hidden = false;
    } else {
      activeWarningEl.hidden = true;
    }

    const classes = (test.targetClasses && test.targetClasses.length > 0) ? test.targetClasses : [''];
    const isMulti = classes.length > 1;

    linkModeSection.hidden = !isMulti;
    bulkToolbar.hidden = !isMulti;
    if (applyAllDtInput) applyAllDtInput.value = meta.nowKyivLocal || '';
    const sepRadio = linkModeSection.querySelector('input[value="separate"]');
    if (sepRadio) sepRadio.checked = true;

    classesContainer.replaceChildren();
    classes.forEach((cls, idx) => {
      classesContainer.appendChild(createClassCard(cls, idx, classes.length === 1));
    });

    updateLaunchButtonState();
    configModal.hidden = false;
  }

  document.querySelectorAll('[data-open-launch]').forEach(btn => {
    btn.addEventListener('click', () => openLaunchModal(btn.dataset.openLaunch));
  });

  if (selectAllBtn) {
    selectAllBtn.addEventListener('click', () => {
      classesContainer.querySelectorAll('[data-class-enabled]').forEach(cb => {
        cb.checked = true;
        cb.dispatchEvent(new Event('change'));
      });
    });
  }
  if (clearAllBtn) {
    clearAllBtn.addEventListener('click', () => {
      classesContainer.querySelectorAll('[data-class-enabled]').forEach(cb => {
        cb.checked = false;
        cb.dispatchEvent(new Event('change'));
      });
    });
  }
  if (applyAllBtn && applyAllDtInput) {
    applyAllBtn.addEventListener('click', () => {
      const val = applyAllDtInput.value;
      if (!val) return;
      classesContainer.querySelectorAll('.launch-class-card').forEach(card => {
        const cb = card.querySelector('[data-class-enabled]');
        if (!cb || !cb.checked) return;
        const schedRadio = card.querySelector('[data-start-mode="scheduled"]');
        const dtInput = card.querySelector('[data-scheduled-input]');
        if (schedRadio && dtInput) {
          schedRadio.checked = true;
          dtInput.value = val;
          schedRadio.dispatchEvent(new Event('change'));
        }
      });
    });
  }

  function renderQrInto(container, url, size) {
    container.replaceChildren();
    if (window.SchoolTestQR) {
      container.appendChild(window.SchoolTestQR.renderSvg(url, { size }));
    }
  }

  function createLinkResultCard({ title, badgeText, statusText, statusClass, code, url, monitorUrl }) {
    const card = document.createElement('div');
    card.className = 'launched-link-card';
    // Only static markup goes through innerHTML; every server-provided value is
    // assigned with textContent so class names or titles cannot inject markup.
    card.innerHTML = `
      <div class="launched-link-main">
        <div class="launched-link-head">
          <span class="badge" data-link-badge></span>
          <span class="badge badge-status" data-link-status></span>
          <span class="badge badge-code" data-link-code></span>
        </div>
        <div class="launched-link-title"></div>
        <div class="launched-link-url-row">
          <input type="text" readonly class="launched-link-input" aria-label="Посилання для учнів">
          <button type="button" class="btn btn-sm btn-primary" data-copy-url>Копіювати посилання</button>
          <button type="button" class="btn btn-sm btn-secondary" data-copy-raw-code>Копіювати код</button>
        </div>
        <div class="launched-link-footer">
          <button type="button" class="btn btn-sm btn-secondary" data-zoom-qr>Збільшити QR-код</button>
        </div>
      </div>
      <div class="launched-link-qr">
        <button type="button" class="qr-thumb-btn" data-zoom-qr title="Натисніть, щоб збільшити QR-код"></button>
      </div>
    `;
    card.querySelector('[data-link-badge]').textContent = badgeText || '';
    const statusEl = card.querySelector('[data-link-status]');
    statusEl.textContent = statusText || '';
    if (statusClass) statusEl.classList.add(statusClass);
    card.querySelector('[data-link-code]').textContent = code || '';
    if (monitorUrl) {
      const monitorLink = document.createElement('a');
      monitorLink.className = 'btn btn-sm btn-secondary';
      monitorLink.href = monitorUrl;
      monitorLink.textContent = 'Відкрити моніторинг →';
      card.querySelector('.launched-link-footer').prepend(monitorLink);
    }
    card.querySelector('.launched-link-title').textContent = title;
    card.querySelector('.launched-link-input').value = url;
    card.querySelector('[data-copy-url]').addEventListener('click', () => {
      copyTextSafely(url, 'Посилання для учнів скопійовано');
    });
    card.querySelector('[data-copy-raw-code]').addEventListener('click', () => {
      copyTextSafely(code, 'Код доступу скопійовано');
    });
    const thumb = card.querySelector('.qr-thumb-btn');
    renderQrInto(thumb, url, 132);
    card.querySelectorAll('[data-zoom-qr]').forEach(el => {
      el.addEventListener('click', () => {
        if (window.SchoolTestQR) {
          window.SchoolTestQR.openZoomModal({
            code,
            url,
            title: currentTest ? currentTest.title : title,
            subtitle: badgeText,
          });
        }
      });
    });
    return card;
  }

  function showLaunchedLinksModal(data) {
    linksBodyEl.replaceChildren();
    const sessions = data.sessions || [];
    const isSingleLink = data.link_mode === 'single' && data.shared_code;
    linksTitleEl.textContent = sessions.length > 1 ? `Запущено сесій: ${sessions.length}` : 'Сесію запущено';
    linksSubtitleEl.textContent = data.test_title || '';

    const copyLines = [];

    if (isSingleLink) {
      const sharedUrl = buildStudentJoinUrl(data.shared_code);
      copyLines.push(`${data.test_title}: ${sharedUrl} (Спільний код: ${data.shared_code})`);
      const sharedCard = createLinkResultCard({
        title: 'Єдине посилання для всіх обраних класів (учень обере клас при вході)',
        badgeText: sessions.map(s => s.class_name).join(', '),
        statusText: 'Спільний вхід',
        statusClass: 'badge-status--in_progress',
        code: data.shared_code,
        url: sharedUrl,
        monitorUrl: null,
      });
      linksBodyEl.appendChild(sharedCard);

      const listWrap = document.createElement('div');
      listWrap.className = 'launched-shared-classes';
      listWrap.innerHTML = '<h4>Запущені класи в цьому посиланні:</h4>';
      const ul = document.createElement('div');
      ul.className = 'launched-shared-classes-list';
      sessions.forEach(s => {
        const row = document.createElement('div');
        row.className = 'launched-shared-class-row';
        const timeText = s.scheduled_start_display
          ? `Початок: ${s.scheduled_start_display}`
          : 'Доступ відкрито одразу';
        row.innerHTML = `
          <div>
            <span class="badge"></span>
            <span class="text-muted" style="font-size:0.88rem;margin-left:0.4rem;"></span>
          </div>
          <a class="btn btn-sm btn-secondary"></a>
        `;
        row.querySelector('.badge').textContent = s.class_name;
        row.querySelector('.text-muted').textContent = timeText;
        const monitorLink = row.querySelector('a');
        monitorLink.href = `/teacher/sessions/${s.id}/monitor`;
        monitorLink.textContent = `Моніторинг (${s.access_code}) →`;
        ul.appendChild(row);
      });
      listWrap.appendChild(ul);
      linksBodyEl.appendChild(listWrap);
      linksCopyAllBtn.hidden = true;
    } else {
      sessions.forEach(s => {
        const url = buildStudentJoinUrl(s.access_code);
        const timeText = s.scheduled_start_display
          ? `⏳ Початок: ${s.scheduled_start_display}`
          : 'Доступ відкрито одразу';
        const statusClass = s.is_scheduled ? 'badge-status--timeout' : 'badge-status--in_progress';
        copyLines.push(`${s.class_name}: ${url} (Код: ${s.access_code})`);
        linksBodyEl.appendChild(createLinkResultCard({
          title: s.scheduled_start_display
            ? `Доступ для учнів відкриється ${s.scheduled_start_display}`
            : 'Учні можуть одразу заходити за посиланням або QR-кодом',
          badgeText: s.class_name,
          statusText: timeText,
          statusClass,
          code: s.access_code,
          url,
          monitorUrl: `/teacher/sessions/${s.id}/monitor`,
        }));
      });
      linksCopyAllBtn.hidden = sessions.length < 2;
      linksCopyAllBtn.onclick = () => {
        copyTextSafely(copyLines.join('\n'), 'Усі посилання скопійовано');
      };
    }

    needsReloadOnClose = true;
    linksModal.hidden = false;
  }

  submitBtn.addEventListener('click', async () => {
    if (!currentTest) return;
    showLaunchError('');
    const cards = Array.from(classesContainer.querySelectorAll('.launch-class-card'));
    const classesPayload = [];
    for (const card of cards) {
      const enabled = card.querySelector('[data-class-enabled]').checked;
      if (!enabled) continue;
      const startMode = card.querySelector('[data-start-mode]:checked').value;
      const dtValue = card.querySelector('[data-scheduled-input]').value;
      const lessonDate = card.querySelector('[data-lesson-date]').value;
      if (startMode === 'scheduled' && !dtValue) {
        showLaunchError(`Вкажіть дату та час початку тесту для класу «${card.dataset.className || 'обраного'}».`);
        return;
      }
      classesPayload.push({
        class_name: card.dataset.className || '',
        start_mode: startMode,
        scheduled_start_at: startMode === 'scheduled' ? dtValue : null,
        lesson_date: lessonDate || meta.todayIso,
      });
    }
    if (!classesPayload.length) {
      showLaunchError('Оберіть хоча б один клас.');
      return;
    }
    const linkModeRadio = linkModeSection.querySelector('input[name="launch_link_mode"]:checked');
    const linkMode = (!linkModeSection.hidden && linkModeRadio && classesPayload.length > 1)
      ? linkModeRadio.value
      : 'separate';

    submitBtn.disabled = true;
    submitBtn.textContent = 'Запуск...';
    try {
      const response = await fetch(`/teacher/tests/${currentTest.id}/start-sessions`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Accept': 'application/json',
        },
        body: JSON.stringify({
          link_mode: linkMode,
          classes: classesPayload,
        }),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(result.detail || 'Не вдалося запустити сесію');
      }
      closeConfigModal();
      showLaunchedLinksModal(result);
    } catch (err) {
      showLaunchError(err.message);
      updateLaunchButtonState();
    }
  });

  [closeBtn, cancelBtn].forEach(el => {
    if (el) el.addEventListener('click', closeConfigModal);
  });
  configModal.addEventListener('click', e => {
    if (e.target === configModal) closeConfigModal();
  });

  [linksCloseBtn, linksDoneBtn].forEach(el => {
    if (el) el.addEventListener('click', closeLinksModal);
  });
  linksModal.addEventListener('click', e => {
    if (e.target === linksModal) closeLinksModal();
  });

  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') {
      if (!linksModal.hidden) closeLinksModal();
      else if (!configModal.hidden) closeConfigModal();
    }
  });
}
