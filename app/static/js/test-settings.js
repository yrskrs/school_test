(function () {
  const mode = document.getElementById('attempt_limit_mode');
  const limit = document.getElementById('max_attempts');
  if (mode && limit) {
    function updateAttemptLimit() {
      limit.disabled = mode.value === 'unlimited';
      limit.required = !limit.disabled;
    }
    mode.addEventListener('change', updateAttemptLimit);
    updateAttemptLimit();
  }

  const picker = document.querySelector('[data-class-picker]');
  if (!picker) return;
  const checkboxes = Array.from(picker.querySelectorAll('input[name="class_names"]'));
  const customInput = picker.querySelector('#custom_class_names');
  const countBadge = picker.querySelector('[data-class-picker-count]');
  const selectAllBtn = picker.querySelector('[data-class-select-all]');
  const clearBtn = picker.querySelector('[data-class-clear]');

  function countCustom() {
    if (!customInput || !customInput.value.trim()) return 0;
    const seen = new Set(checkboxes.filter(cb => cb.checked).map(cb => cb.value.trim()));
    return customInput.value
      .split(',')
      .map(s => s.trim())
      .filter(s => s && !seen.has(s)).length;
  }

  function updateCount() {
    const total = checkboxes.filter(cb => cb.checked).length + countCustom();
    if (countBadge) countBadge.textContent = `Обрано: ${total}`;
  }

  checkboxes.forEach(cb => cb.addEventListener('change', updateCount));
  if (customInput) customInput.addEventListener('input', updateCount);
  if (selectAllBtn) {
    selectAllBtn.addEventListener('click', () => {
      checkboxes.forEach(cb => { cb.checked = true; });
      updateCount();
    });
  }
  if (clearBtn) {
    clearBtn.addEventListener('click', () => {
      checkboxes.forEach(cb => { cb.checked = false; });
      if (customInput) customInput.value = '';
      updateCount();
    });
  }
  updateCount();
})();
