(() => {
  'use strict';

  const root = document.documentElement;
  if (document.currentScript?.hasAttribute('data-xuma-recording') && new URLSearchParams(location.search).get('rec') === '1') {
    root.setAttribute('data-theme-recording', '');
    return;
  }

  const key = 'xuma-press:theme';
  const modes = [['light', '☀', '浅色'], ['system', '◐', '跟随'], ['dark', '☾', '深色']];
  const normalize = value => modes.some(([mode]) => value === mode) ? value : 'system';
  const controls = [];
  let mode;
  function apply(value) {
    mode = normalize(value);
    root.dataset.xumaTheme = mode;
    controls.forEach(input => { input.checked = input.value === mode; });
  }

  // 在首屏确定显式偏好；file://、隐私模式等无法写入时，仍能在本页切换。
  try { apply(localStorage.getItem(key)); } catch { apply('system'); }

  document.addEventListener('DOMContentLoaded', () => {
    document.querySelectorAll('[data-xuma-theme-switch]').forEach((mount, index) => {
      const group = document.createElement('fieldset');
      group.className = 'xuma-theme';
      group.innerHTML = '<legend>页面主题</legend>' + modes.map(([value, icon, label]) =>
        `<label${value === 'system' ? ' title="跟随系统主题"' : ''}><input type="radio" name="xuma-theme-${index}" value="${value}"${value === 'system' ? ' aria-label="跟随系统主题"' : ''}><span><span aria-hidden="true">${icon}</span>${label}</span></label>`
      ).join('');
      group.querySelectorAll('input').forEach(input => controls.push(input));
      group.addEventListener('change', event => {
        apply(event.target.value);
        try { localStorage.setItem(key, mode); } catch { /* 本页仍已生效 */ }
      });
      mount.append(group);
    });
    apply(mode);
  });

  window.addEventListener('storage', event => {
    if (event.key !== key && event.key !== null) return;
    try { if (event.storageArea === localStorage) apply(event.newValue); } catch { /* 存储不可用 */ }
  });
})();
