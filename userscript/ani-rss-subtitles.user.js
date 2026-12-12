// ==UserScript==
// @name         ANI-RSS 备用字幕
// @namespace    local.ani-rss.subtitle-sidecar
// @version      0.3.0
// @description  在备用 RSS 列表管理字幕源和自动提取任务
// @homepageURL  https://github.com/paolino16/ani-rss-subtitle-sidecar
// @updateURL    https://raw.githubusercontent.com/paolino16/ani-rss-subtitle-sidecar/main/userscript/ani-rss-subtitles.user.js
// @downloadURL  https://raw.githubusercontent.com/paolino16/ani-rss-subtitle-sidecar/main/userscript/ani-rss-subtitles.user.js
// @match        http://localhost:7789/*
// @match        http://127.0.0.1:7789/*
// @grant        GM_xmlhttpRequest
// @grant        GM_getValue
// @grant        GM_setValue
// @connect      127.0.0.1
// @run-at       document-idle
// ==/UserScript==

(() => {
  'use strict';
  // Only the locally generated installer includes a pairing value.
  const initialPairing = '';
  const storedPairing = GM_getValue('sidecar-pairing', '');
  const pairing = initialPairing || storedPairing;
  if (initialPairing && initialPairing !== storedPairing) GM_setValue('sidecar-pairing', initialPairing);
  const views = new WeakMap();
  const results = new Map();
  const refreshing = new Map();
  const refreshAfter = 8000;
  const statuses = {queued:'待提交', adding:'提交中', downloading:'下载中',
                    waiting:'等待主视频', attached:'已挂载', error:'处理失败'};
  const style = document.createElement('style');
  style.textContent = `
    .standby-rss-view {
      container: standby / inline-size;
      --sub-name-width: 28%;
      --sub-offset-width: 72px;
      --sub-actions-width: 148px;
    }
    .standby-rss-view .standby-table:has(.ani-sub-convert) {--sub-actions-width:222px}
    .el-dialog .standby-rss-view.ani-sub-has-rows {height:auto;min-height:248px;margin-bottom:12px}
    .standby-rss-view.ani-sub-has-rows .standby-table {height:auto!important;max-height:400px}
    .standby-rss-view.ani-sub-has-rows .el-table__body-wrapper .el-scrollbar__wrap {max-height:356px}
    .standby-rss-view .standby-table :is(.el-table__header,.el-table__body) {
      table-layout:fixed; width:100%!important; min-width:0
    }
    .standby-rss-view .standby-table .el-table__body-wrapper .el-scrollbar__view { width:100% }
    .standby-rss-view .standby-table :is(.el-table__header,.el-table__body) col:nth-child(1) {width:var(--sub-name-width)!important}
    .standby-rss-view .standby-table :is(.el-table__header,.el-table__body) col:nth-child(2) {width:auto!important}
    .standby-rss-view .standby-table :is(.el-table__header,.el-table__body) col:nth-child(3) {width:var(--sub-offset-width)!important}
    .standby-rss-view .standby-table :is(.el-table__header,.el-table__body) col:nth-child(4) {width:var(--sub-actions-width)!important}
    .standby-rss-view .standby-table:has(td:nth-child(3) .el-input-number) { --sub-offset-width:124px }
    .standby-rss-view .standby-table .el-input-number {max-width:100%}
    .standby-rss-view:is(.ani-sub-has-rows, .ani-sub-loading) .standby-table .el-table__empty-block {display:none}
    .standby-rss-view .standby-table :is(th,td):nth-child(3) .cell {text-align:center}
    .standby-rss-view .standby-table th:nth-child(4) .cell {text-align:right;padding-right:16px}
    .standby-rss-view .standby-table td:nth-child(4) .cell > .flex,
    .standby-rss-view .standby-table .cell.ani-sub-actions {
      display:flex;align-items:center;justify-content:flex-end;flex-wrap:wrap;gap:4px;
    }
    .standby-rss-view .standby-table td:nth-child(4) .el-button {
      padding:0 6px;margin:0;min-height:30px;min-width:28px;
    }
    .standby-rss-view .standby-table td:nth-child(4) .ani-sub-icon {
      width:32px;height:32px;padding:0;color:var(--el-text-color-regular)
    }
    .standby-rss-view .standby-table .ani-sub-icon:hover:not(:disabled) {
      background:var(--el-color-primary-light-9);color:var(--el-color-primary)
    }
    .standby-rss-view .standby-table .ani-sub-icon:disabled { cursor:not-allowed;opacity:.55 }
    .standby-rss-view .standby-table td:nth-child(4) .ani-sub-convert {
      width:auto;padding:0 7px;gap:4px;color:var(--el-color-primary);font-size:12px
    }
    .standby-rss-view .ani-sub-row td.el-table__cell {padding:9px 0}
    .ani-sub-row .cell .ani-sub-heading, .ani-sub-row .cell .ani-sub-copy {
      display:flex;gap:7px;align-items:center;min-width:0;line-height:20px;font-size:13px
    }
    .ani-sub-heading strong,.ani-sub-copy span,.ani-sub-meta {
      display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0;
    }
    .ani-sub-heading strong {font-weight:550;color:var(--el-text-color-primary)}
    .ani-sub-heading .el-tag {flex:none;font-weight:400;font-size:11px;height:18px;line-height:16px;padding:0 5px}
    .ani-sub-meta {font-size:12px;line-height:18px;margin-top:2px;color:var(--el-text-color-regular)}
    .ani-sub-meta.is-error,.ani-sub-feedback.is-error {color:var(--el-color-danger)}
    .ani-sub-meta.is-progress {color:var(--el-color-primary)}
    .ani-sub-row .cell .ani-sub-copy {
      color:var(--el-text-color-primary);font-family:inherit;max-width:100%;background:none;
      padding:0;border:0;cursor:pointer;text-align:left
    }
    .ani-sub-copy svg {color:var(--el-text-color-secondary);flex:none}
    .ani-sub-copy:hover span,.ani-sub-copy:hover svg {color:var(--el-color-primary)}
    .ani-sub-row button:focus-visible,.ani-sub-convert:focus-visible {
      outline:2px solid var(--el-color-primary);outline-offset:-2px
    }
    .ani-sub-row .ani-sub-form {background:var(--el-fill-color-lighter);padding:14px 12px}
    .ani-sub-form .ani-sub-grid {display:grid;gap:12px;align-items:end;min-width:0}
    .ani-sub-form .ani-sub-feed {grid-template-columns:minmax(104px,1fr) minmax(160px,2.3fr) 78px; margin-bottom:12px}
    .ani-sub-form .ani-sub-options {grid-template-columns:78px 112px minmax(140px,1fr)}
    .ani-sub-form .ani-sub-field {display:flex;flex-direction:column;gap:5px;min-width:0}
    .ani-sub-form .ani-sub-label {
      font-size:12px;font-weight:500;color:var(--el-text-color-regular);line-height:16px;text-align:left
    }
    .ani-sub-form .el-input {width:100%;min-width:0;--el-input-height:32px}
    .ani-sub-form .el-input__inner {height:30px;min-width:0;font-size:13px}
    .ani-sub-form .el-input__wrapper {padding:0 9px;min-height:32px}
    .ani-sub-form .ani-sub-switch {
      display:flex;align-items:stretch;height:32px;box-sizing:border-box;padding:2px;
      border-radius:var(--el-border-radius-base);background:var(--el-fill-color);gap:2px
    }
    .ani-sub-switch button {
      flex:1;position:relative;color:var(--el-text-color-regular);font:inherit;font-size:13px;cursor:pointer;
      white-space:nowrap;line-height:24px;padding:0 8px;background:none;border:0;border-radius:3px
    }
    .ani-sub-switch button:hover {color:var(--el-color-primary)}
    .ani-sub-switch button[aria-pressed=true] {
      color:var(--el-color-primary);background:var(--el-bg-color);box-shadow:var(--el-box-shadow-lighter);font-weight:500
    }
    .ani-sub-form .ani-sub-suffix {display:flex;align-items:center;gap:8px;min-width:0}
    .ani-sub-suffix .el-input {flex:1}
    .ani-sub-suffix .ani-sub-switch {flex:none}
    .ani-sub-suffix .el-input__inner[readonly] {color:var(--el-text-color-regular);cursor:text}
    .ani-sub-suffix .el-input__wrapper:has([readonly]) {background:var(--el-fill-color-light)}
    .ani-sub-form .ani-sub-foot {display:flex;align-items:center;justify-content:flex-end;gap:8px;flex-wrap:wrap;margin-top:12px}
    .ani-sub-form .ani-sub-foot .el-button {margin:0;min-height:32px;min-width:64px;padding:0 14px}
    .ani-sub-preview {margin-right:auto;overflow-wrap:anywhere;min-width:120px;flex:1;line-height:18px;font-size:12px;color:var(--el-text-color-regular)}
    .ani-sub-options-note {display:block;line-height:1.5;margin-top:8px;color:var(--el-text-color-regular);font-size:12px}
    .ani-sub-options-note[hidden] {display:none}
    .ani-sub-feedback {margin-left:auto;font-size:12px;align-self:center;line-height:18px;text-align:right;color:var(--el-text-color-regular)}
    .ani-sub-feedback:empty {display:none}
    .standby-rss-view .standby-toolbar {display:flex;align-items:center;flex-wrap:wrap}
    @container standby (max-width:680px) {
      .standby-rss-view .standby-table {--sub-actions-width:124px;--sub-offset-width:52px;--sub-name-width:32%}
      .standby-rss-view .standby-table:has(.ani-sub-convert) {--sub-actions-width:178px}
      .ani-sub-form .ani-sub-feed {grid-template-columns:minmax(98px,1fr) minmax(118px,1.7fr) 68px;gap:8px}
      .ani-sub-form .ani-sub-options {grid-template-columns:68px 104px minmax(138px,1fr);gap:8px}
      .ani-sub-suffix .ani-sub-switch button {padding-inline:6px}
      .standby-rss-view .standby-table td:nth-child(4) .cell > .flex {gap:2px}
      .standby-rss-view .standby-table td:nth-child(4) .ani-sub-convert {width:30px;padding:0}
      .ani-sub-convert .ani-sub-convert-label {display:none}
    }
    @container standby (max-width:520px) {
      .standby-rss-view .standby-table {--sub-actions-width:90px;--sub-offset-width:46px;--sub-name-width:36%}
      .standby-rss-view .standby-table:has(.ani-sub-convert) {--sub-actions-width:114px}
      .standby-table .ani-sub-heading .el-tag {padding-inline:3px}
      .standby-table .ani-sub-row td.el-table__cell > .cell {padding-inline:4px}
      .ani-sub-form .ani-sub-feed {grid-template-columns:1fr 72px}
      .ani-sub-form .ani-sub-feed .ani-sub-field:nth-child(2) {grid-column:1/-1;grid-row:2}
      .ani-sub-form .ani-sub-options {grid-template-columns:78px 112px 1fr}
      .ani-sub-form .ani-sub-options .ani-sub-field:last-child {grid-column:1/-1}
      .ani-sub-form .ani-sub-foot .ani-sub-preview {flex-basis:100%}
    }
  `;
  document.head.append(style);

  function request(path, body) {
    if (!pairing) return Promise.reject(Error('请先在暴力猴中安装本机生成的配对版脚本'));
    return new Promise((resolve, reject) => GM_xmlhttpRequest({
      method: 'POST', url: 'http://127.0.0.1:17790' + path, timeout: path === '/lookup' ? 5000 : 45000,
      headers: {Authorization: 'Bearer ' + pairing, 'Content-Type': 'application/json'},
      data: JSON.stringify(body),
      onload(response) {
        try {
          const result = JSON.parse(response.responseText);
          if (response.status !== 200) throw Error(result.error || '请求失败');
          resolve(result);
        } catch (error) { reject(error); }
      },
      onerror: () => reject(Error('无法连接本机字幕后台')),
      ontimeout: () => reject(Error('本机字幕后台响应超时')),
    }));
  }

  function button(text, action) {
    const control = document.createElement('button');
    control.type = 'button';
    control.className = 'el-button el-button--small is-text is-has-bg';
    control.textContent = text;
    control.addEventListener('click', event => {
      event.stopPropagation();
      action();
    });
    return control;
  }

  function element(tag, className, text) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (text !== undefined) el.textContent = text;
    return el;
  }

  const icons = {
    编辑: 'M13 6l5 5M4 20l5-1L20 8a2 2 0 0 0 0-3l-1-1a2 2 0 0 0-3 0L5 15z',
    暂停: 'M8 5v14M16 5v14',
    恢复: 'M7 4l13 8-13 8z',
    重试: 'M3 11a9 9 0 1 1 2 7M3 4v7h7',
    复制: 'M9 9h11v12H9zM5 15H3V3h12v2',
    转为仅字幕: 'M3 5h18v14H3zM6 11h3M12 11h6M6 15h7M16 15h2'
  };

  function icon(name, size = 16) {
    const ns = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(ns, 'svg');
    const path = document.createElementNS(ns, 'path');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('width', size);
    svg.setAttribute('height', size);
    svg.setAttribute('aria-hidden', 'true');
    path.setAttribute('fill', 'none');
    path.setAttribute('stroke', 'currentColor');
    path.setAttribute('stroke-width', name === '暂停' ? 2.8 : 1.8);
    path.setAttribute('stroke-linejoin', 'round');
    path.setAttribute('stroke-linecap', 'round');
    path.setAttribute('d', icons[name]);
    svg.append(path);
    return svg;
  }

  function iconButton(name, run) {
    const control = button('', run);
    control.classList.add('ani-sub-icon');
    control.title = name;
    control.setAttribute('aria-label', name);
    control.append(icon(name));
    return control;
  }

  function readForm(dialog) {
    const rows = new Map();
    for (const row of dialog.querySelectorAll('.el-form-item')) {
      const label = row.querySelector('.el-form-item__label')?.textContent.trim();
      if (label && !rows.has(label)) rows.set(label, row);
    }
    const url = rows.get('主 RSS')?.querySelector('input[placeholder="https://xxx.xxx"]')?.value.trim();
    const title = rows.get('标题')?.querySelector('input')?.value.trim();
    const season = rows.get('季')?.querySelector('input')?.value;
    return url && title && season ? {url, title, season: Number(season)} : null;
  }

  function field(caption, value, options = {}) {
    const label = element('label', 'ani-sub-field');
    const wrap = element('div', 'el-input');
    const inner = element('div', 'el-input__wrapper');
    const input = element('input', 'el-input__inner');
    Object.assign(input, {type: 'text', value, required: true}, options);
    input.setAttribute('aria-label', caption);
    input.addEventListener('focus', () => inner.classList.add('is-focus'));
    input.addEventListener('blur', () => inner.classList.remove('is-focus'));
    inner.append(input);
    wrap.append(inner);
    label.append(element('span', 'ani-sub-label', caption), wrap);
    return {label, input, wrap};
  }

  function choice(caption, values, initial) {
    const field = element('div', 'ani-sub-field');
    const group = element('div', 'ani-sub-switch');
    group.setAttribute('role', 'group');
    group.setAttribute('aria-label', caption);
    function select(value) {
      group.dataset.value = value;
      for (const option of group.children) option.setAttribute('aria-pressed', String(option.value === value));
    }
    for (const [value, title] of values) {
      const option = button(title, () => {
        select(value);
        group.dispatchEvent(new Event('change'));
      });
      option.value = value;
      option.className = '';
      group.append(option);
    }
    select(initial);
    field.append(element('span', 'ani-sub-label', caption), group);
    return {field, group, select};
  }

  function safeGroupName(name) {
    return Array.from(name.normalize('NFKC').replace(/[^\p{L}\p{M}\p{N} _&·.-]/gu, '-'))
      .slice(0, 60).join('').replace(/\.{2,}/g, '.').replace(/^[ ._&·-]+|[ ._&·-]+$/g, '') || '字幕源';
  }

  function closeEditor(view) {
    const editor = view.editor;
    view.editor = null;
    view.feedback('');
    paint(view);
    if (editor.anchor) editor.anchor.querySelector('.ani-sub-convert')?.focus();
    else view.body.querySelector('[data-subtitle-rule="' + editor.rule.id + '"] [aria-label="编辑"]')?.focus();
  }

  function drawEditor(view) {
    const {rule, anchor} = view.editor;
    const converting = Boolean(anchor);
    const source = rule.source;
    const row = element('tr', 'el-table__row ani-sub-row ani-sub-editor');
    const td = element('td', 'el-table__cell');
    td.colSpan = 4;
    const panel = element('div', 'ani-sub-form');
    const label = field('字幕组', source.label, {maxLength:100});
    const rss = field('RSS 地址', source.url, {type:'url', maxLength:4096});
    const offset = field('集数偏移', source.offset ?? 0, {type:'number', min:-10000, max:10000});
    if (!converting) {
      const feed = element('div', 'ani-sub-grid ani-sub-feed');
      feed.append(label.label, rss.label, offset.label);
      panel.append(feed);
    }
    const start = field('起始集数', rule.start ?? '', {type:'number', min:1, max:10000});
    const language = choice('字幕语言', [['chs', '简体'], ['cht', '繁体']], rule.language || 'chs');
    const mode = choice('文件后缀', [['group', '跟随组名'], ['custom', '自定义']],
      converting ? 'group' : rule.versionMode || 'custom');
    const custom = field('自定义后缀', rule.version || '', {maxLength:60});
    const suffix = element('div', 'ani-sub-suffix');
    suffix.append(mode.group, custom.wrap);
    mode.field.append(suffix);
    const options = element('div', 'ani-sub-grid ani-sub-options');
    options.append(start.label, language.field, mode.field);
    panel.append(options);
    const earlier = element('label', 'ani-sub-options-note');
    const backfill = element('input');
    backfill.type = 'checkbox';
    earlier.append(backfill, ' 允许检查更早的集数');
    earlier.hidden = true;
    if (converting) {
      panel.append(element('span', 'ani-sub-options-note', '确认后会刷新页面，请先保存其他订阅修改。'));
    } else {
      start.input.addEventListener('input', () => {
        earlier.hidden = !(start.input.valueAsNumber < rule.start);
        backfill.checked = false;
      });
      panel.append(earlier);
    }
    const footer = element('div', 'ani-sub-foot');
    const preview = element('span', 'ani-sub-preview');
    let savedCustom = rule.versionMode === 'group' ? '' : custom.input.value;
    function previewFile() {
      const automatic = mode.group.dataset.value === 'group';
      custom.input.readOnly = automatic;
      if (automatic) custom.input.value = safeGroupName(label.input.value);
      const value = custom.input.value.normalize('NFKC').trim() || '后缀';
      preview.textContent = '主视频名.' + language.group.dataset.value + '.' + value + '.ass';
    }
    function editSuffix() {
      mode.select('custom');
      custom.input.value = savedCustom || custom.input.value;
      previewFile();
      custom.input.focus();
      custom.input.select();
    }
    mode.group.addEventListener('change', () => {
      if (mode.group.dataset.value === 'custom') editSuffix();
      else previewFile();
    });
    custom.input.addEventListener('click', () => {
      if (custom.input.readOnly) editSuffix();
    });
    custom.input.addEventListener('input', () => {
      savedCustom = custom.input.value;
      custom.input.setCustomValidity('');
      previewFile();
    });
    label.input.addEventListener('input', previewFile);
    language.group.addEventListener('change', previewFile);
    previewFile();

    const cancel = () => { if (!view.busy) closeEditor(view); };
    async function save() {
      if (view.busy) return;
      const automatic = mode.group.dataset.value === 'group';
      if (!automatic) custom.input.setCustomValidity(custom.input.value.trim() ? '' : '请填写后缀');
      if (![...panel.querySelectorAll('input')].every(input => input.reportValidity())) return;
      if (!converting && start.input.valueAsNumber < rule.start && !backfill.checked) {
        earlier.hidden = false;
        backfill.focus();
        view.feedback('请确认是否允许检查更早的集数', true);
        return;
      }
      const body = {url:rss.input.value.trim(), start:start.input.valueAsNumber,
        language:language.group.dataset.value, version:automatic ? '' : custom.input.value.trim()};
      if (converting) {
        await act(view, '/convert', body);
      } else {
        await act(view, '/edit', {...body, rule:rule.id, offset:offset.input.valueAsNumber,
          label:label.input.value.trim(), versionMode:mode.group.dataset.value});
      }
    }
    const confirm = button(converting ? '确认转换' : '保存', save);
    confirm.className = 'el-button el-button--primary';
    footer.append(preview, button('取消', cancel), confirm);
    panel.append(footer);
    td.append(panel);
    row.append(td);
    row.addEventListener('keydown', event => {
      if (event.isComposing) return;
      if (event.key === 'Escape' || (event.key === 'Enter' && event.target.matches('input:not([type=checkbox])'))) {
        event.preventDefault();
        event.stopPropagation();
        if (event.key === 'Escape') cancel();
        else save();
      }
    });
    if (anchor) anchor.after(row);
    else view.body.append(row);
    const first = converting ? start.input : label.input;
    first.focus({preventScroll:true});
    row.scrollIntoView({block:'nearest'});
  }

  function bindNative(view) {
    const {body, model} = view;
    for (const row of body.querySelectorAll(':scope > tr:not(.ani-sub-row)')) {
      const controls = row.cells[3]?.querySelector('.cell > .flex');
      if (!controls) continue;
      const url = row.cells[1].textContent.trim();
      const source = model.sources.find(item => item.url === url);
      let control = controls.querySelector('.ani-sub-convert');
      if (control && (!source || control.dataset.source !== url)) {
        control.remove();
        control = null;
      }
      if (!source || control) continue;
      control = iconButton('转为仅字幕', () => {
        if (view.busy || view.editor) return;
        const current = view.model.sources.find(item => item.url === url);
        if (!current || row.cells[1].textContent.trim() !== url) return;
        view.editor = {anchor:row, rule:{source:current}};
        view.feedback('');
        paint(view);
      });
      control.classList.add('ani-sub-convert');
      control.append(element('span', 'ani-sub-convert-label', '仅字幕'));
      control.dataset.source = url;
      controls.append(control);
    }
  }

  function statusOf(rule) {
    if (rule.status === 'paused') return {text:'已暂停'};
    const failed = rule.jobs.filter(job => job.status === 'error');
    if (failed.length) {
      const episodes = failed.map(job => job.episode).join('、');
      return {text:'第 ' + episodes + ' 集失败', tone:'is-error',
              hint:failed.map(job => '第 ' + job.episode + ' 集 ' + job.detail).join('\n')};
    }
    const retry = rule.jobs.find(job => job.retryAt > Date.now() / 1000);
    if (retry) return {text:'第 ' + retry.episode + ' 集等待重试', hint:retry.detail, tone:'is-progress'};
    const job = rule.jobs.at(-1);
    if (!job) return {text:rule.detail === 'RSS 已检查' ? '等待更新' : rule.detail || '等待更新'};
    const state = job.status === 'downloading' && job.detail ? job.detail : statuses[job.status] || job.status;
    return {text:'第 ' + job.episode + ' 集' + state,
            hint:job.detail, tone:job.status === 'attached' ? '' : 'is-progress'};
  }

  function drawRule(view, rule, headers) {
    const row = element('tr', 'el-table__row ani-sub-row');
    row.dataset.subtitleRule = rule.id;
    const parts = [];
    for (let i = 0; i < 4; i++) {
      const cell = element('td', 'el-table__cell');
      for (const name of headers[i]?.classList || []) {
        if (name.includes('_column_')) cell.classList.add(name);
      }
      const inner = element('div', 'cell');
      cell.append(inner);
      row.append(cell);
      parts.push(inner);
    }
    const [source, rss, offset, controls] = parts;
    const name = element('strong', '', rule.source.label);
    name.title = rule.source.label;
    const heading = element('div', 'ani-sub-heading');
    const busy = rule.status === 'converting';
    heading.append(name, element('span', 'el-tag el-tag--small el-tag--light', busy ? '待转换' : '仅字幕'));
    const lang = rule.language === 'cht' ? '繁体' : '简体';
    const meta = element('span', 'ani-sub-meta', lang + ' · 第 ' + rule.start + ' 集起');
    meta.title = '后缀 .' + rule.language + '.' + rule.version;
    source.append(heading, meta);

    const address = URL.canParse(rule.source.url) ? new URL(rule.source.url) : null;
    const host = address?.host || rule.source.url;
    const groupId = address?.searchParams.get('subgroupid');
    const feedName = groupId ? host + ' · ' + groupId : host;
    const copy = button('', async () => {
      try {
        await navigator.clipboard.writeText(rule.source.url);
        view.feedback('已复制 RSS 地址');
      } catch {
        view.feedback('复制失败，请在编辑中复制完整地址', true);
      }
    });
    copy.className = 'ani-sub-copy';
    copy.title = '复制 ' + rule.source.url;
    copy.setAttribute('aria-label', '复制 RSS 地址：' + host);
    copy.append(element('span', '', feedName), icon('复制', 13));
    const status = statusOf(rule);
    const detail = element('span', 'ani-sub-meta ' + (status.tone || ''), status.text);
    detail.title = status.hint || status.text;
    rss.append(copy, detail);
    offset.textContent = String(rule.source.offset ?? 0);
    controls.classList.add('ani-sub-actions');
    if (!busy) {
      controls.append(iconButton('编辑', () => {
        if (view.busy || view.editor) return;
        view.editor = {rule};
        view.feedback('');
        paint(view);
      }));
      const toggle = iconButton(rule.status === 'paused' ? '恢复' : '暂停',
        () => act(view, '/toggle', {rule:rule.id}));
      controls.append(toggle);
      if (rule.jobs.some(job => job.status === 'error')) {
        controls.append(iconButton('重试', () => act(view, '/retry', {rule:rule.id})));
      }
    }
    view.body.append(row);
  }

  function lockControls(view) {
    for (const control of view.section.querySelectorAll('.ani-sub-row button,.ani-sub-row input,.ani-sub-convert')) {
      control.disabled = Boolean(view.busy || (view.editor && !control.closest('.ani-sub-editor')));
    }
  }

  function paint(view) {
    const {body, section, model, editor} = view;
    if (!body || !model) return;
    bindNative(view);
    const headers = section.querySelectorAll('.standby-table .el-table__header thead tr:first-child > th');
    const anchor = editor?.anchor;
    if (anchor && (!body.contains(anchor) || anchor.cells[1]?.textContent.trim() !== editor.rule.source.url)) {
      view.editor = null;
      view.feedback('备用源已变动，请重新选择', true);
    }
    const fingerprint = JSON.stringify([model.rules, view.editor?.rule.id, view.editor?.rule.source.url]);
    const hasAllRows = view.rowCount === body.querySelectorAll('.ani-sub-row').length;
    if (view.fingerprint !== fingerprint || !hasAllRows) {
      body.querySelectorAll('.ani-sub-row').forEach(row => row.remove());
      section.classList.toggle('ani-sub-has-rows', model.rules.length > 0);
      if (view.editor?.anchor) drawEditor(view);
      for (const rule of model.rules) {
        if (view.editor?.rule.id === rule.id) drawEditor(view);
        else drawRule(view, rule, headers);
      }
      view.rowCount = model.rules.length + (view.editor?.anchor ? 1 : 0);
      view.fingerprint = fingerprint;
    }
    lockControls(view);
  }

  function remember(key, model) {
    results.delete(key);
    results.set(key, {model, time:Date.now()});
    if (results.size > 32) results.delete(results.keys().next().value);
  }

  async function act(view, route, payload) {
    const {section, key} = view;
    if (view.busy || views.get(section) !== view) return;
    const dialog = section.closest('.el-dialog');
    if (!dialog || key !== JSON.stringify(readForm(dialog))) return;
    view.busy = true;
    lockControls(view);
    view.feedback('正在保存…');
    refreshing.delete(key);
    try {
      const result = await request(route, {subscription:view.model.subscription, ...payload});
      if (route === '/convert') {
        results.delete(key);
        location.reload();
        return;
      }
      const model = {...view.model, rules:result.rules};
      remember(key, model);
      if (views.get(section) !== view) return;
      view.model = model;
      view.editor = null;
      paint(view);
      view.feedback(route === '/retry' ? '已提交重试' : '已保存');
    } catch (error) {
      if (views.get(section) === view) view.feedback(error.message, true);
    } finally {
      view.busy = false;
      if (views.get(section) === view) {
        lockControls(view);
        if (!view.editor) view.body.querySelector('[data-subtitle-rule="' + payload.rule + '"] [aria-label="编辑"]')?.focus({preventScroll:true});
      }
    }
  }

  function lookup(fields, key) {
    if (refreshing.has(key)) return refreshing.get(key);
    const operation = request('/lookup', fields).then(model => {
      if (refreshing.get(key) === operation) remember(key, model);
      return model;
    }).finally(() => {
      if (refreshing.get(key) === operation) refreshing.delete(key);
    });
    refreshing.set(key, operation);
    return operation;
  }

  function createView(section, key) {
    section.querySelectorAll('.ani-sub-row,.ani-sub-convert,.ani-sub-feedback').forEach(item => item.remove());
    section.classList.remove('ani-sub-has-rows', 'ani-sub-loading');
    const message = element('span', 'ani-sub-feedback');
    message.setAttribute('role', 'status');
    section.querySelector('.standby-toolbar')?.append(message);
    const view = {section, key, model:results.get(key)?.model, feedback(text, error = false) {
      clearTimeout(view.hideMessage);
      message.textContent = text;
      message.classList.toggle('is-error', error);
      if (text && !error && !text.endsWith('…')) view.hideMessage = setTimeout(() => { message.textContent = ''; }, 2400);
    }};
    views.set(section, view);
    return view;
  }

  function refresh(dialog) {
    if (!dialog.isConnected || !dialog.getClientRects().length) return;
    const fields = readForm(dialog);
    const key = JSON.stringify(fields);
    const section = dialog.querySelector('.standby-rss-view');
    const visible = section?.getClientRects().length;
    if (!visible) {
      // The native tab mounts lazily. Start the read while the basic form is visible.
      if (fields && dialog.querySelector('[id="tab-standby-rss"]') &&
          !refreshing.has(key) && Date.now() - (results.get(key)?.time || 0) > refreshAfter) {
        lookup(fields, key).catch(() => {});
      }
      return;
    }
    let view = views.get(section);
    if (view?.key !== key) view = createView(section, key);
    if (!fields) return;
    const body = section.querySelector('.standby-table .el-table__body tbody');
    if (!body) return;
    if (view.body !== body) {
      view.body = body;
      view.fingerprint = null;
    }
    const cached = results.get(key);
    if (cached && !view.busy && !view.editor) view.model = cached.model;
    paint(view);
    if (view.busy || view.editor || view.pending) return;
    if (Date.now() - Math.max(cached?.time || 0, view.failedAt || 0) < refreshAfter) return;
    if (!view.model) section.classList.add('ani-sub-loading');
    const pending = lookup(fields, key);
    view.pending = pending;
    const slow = setTimeout(() => {
      if (!view.model && views.get(section) === view) view.feedback('读取字幕源…');
    }, 180);
    pending.then(model => {
      if (views.get(section) !== view || view.busy || view.editor || results.get(key)?.model !== model) return;
      view.model = model;
      if (view.failedAt || section.classList.contains('ani-sub-loading')) view.feedback('');
      view.failedAt = 0;
      paint(view);
    }).catch(error => {
      if (views.get(section) !== view || view.busy || view.editor) return;
      view.failedAt = Date.now();
      view.feedback(error.message, true);
    }).finally(() => {
      clearTimeout(slow);
      view.pending = null;
      if (views.get(section) === view) section.classList.remove('ani-sub-loading');
    });
  }

  let scheduled = false;
  function schedule() {
    if (scheduled || document.hidden) return;
    scheduled = true;
    requestAnimationFrame(() => {
      scheduled = false;
      for (const dialog of document.querySelectorAll('.el-dialog:has([id="tab-standby-rss"]),.el-dialog:has(.standby-rss-view)')) {
        refresh(dialog);
      }
    });
  }

  // Observe native mounts and tab changes only. Our own rows never trigger a render loop.
  const observer = new MutationObserver(records => {
    for (const record of records) {
      const target = record.target;
      if (target.closest?.('.ani-sub-row,.ani-sub-feedback,.ani-sub-convert')) continue;
      if (record.type === 'attributes') {
        if (target.matches('.el-overlay,.el-dialog,.el-tab-pane,[id="tab-standby-rss"],[id="pane-standby-rss"]')) {
          schedule();
          return;
        }
        continue;
      }
      for (const node of [...record.addedNodes, ...record.removedNodes]) {
        if (node.nodeType !== 1 || node.matches('.ani-sub-row,.ani-sub-feedback,.ani-sub-convert')) continue;
        if (target.closest?.('.standby-table') ||
            node.matches('.el-overlay,.el-dialog,.standby-rss-view,.el-form-item') ||
            node.querySelector('.standby-rss-view,[id="tab-standby-rss"],.el-dialog')) {
          schedule();
          return;
        }
      }
    }
  });
  observer.observe(document.body, {subtree:true, childList:true, attributes:true,
    attributeFilter:['aria-selected', 'hidden', 'style']});
  document.addEventListener('click', event => {
    if (event.target.closest?.('.el-tabs__item,[id="tab-standby-rss"],.standby-table button')) schedule();
  }, true);
  document.addEventListener('visibilitychange', schedule);
  setInterval(() => {
    if (document.hidden) return;
    for (const section of document.querySelectorAll('.standby-rss-view')) {
      const dialog = section.closest('.el-dialog');
      if (dialog && section.getClientRects().length) refresh(dialog);
    }
  }, refreshAfter);
  schedule();
})();
