(() => {
  const { createElement: h, useEffect, useState, useLayoutEffect, useRef, useSyncExternalStore } = React;
  const { ConfigProvider, theme, Button, Card, Checkbox, Tag, Input, Modal, Empty, Form } = antd;
  let settings;
  const updateAppearance = appearance => {
    settings = appearance;
    window.dispatchEvent(new Event('hub:appearance'));
  };
  const currentAppearance = () => settings;
  const subscribeAppearance = listener => {
    window.addEventListener('hub:appearance', listener);
    return () => window.removeEventListener('hub:appearance', listener);
  };
  HubAppearance.loadSettings().then(snapshot => snapshot.settings).catch(() => HubAppearance.defaults).then(initial => {
    if (!settings) updateAppearance(initial);
  });
  const roots = new WeakMap();

  function useTheme() {
    return useSyncExternalStore(HubTheme.subscribe, HubTheme.current);
  }

  function useAppearance() {
    const mode = useTheme();
    const appearance = useSyncExternalStore(subscribeAppearance, currentAppearance);
    return { mode, appearance: appearance ?? HubAppearance.defaults, appearanceReady: Boolean(appearance) };
  }

  function Provider({ children, mode, appearance }) {
    const prefs = useAppearance();
    const dark = (mode || prefs.mode).dark;
    const accent = HubAppearance.palette((appearance || prefs.appearance).accent, dark);
    const base = dark ? '#141517' : '#f6f7f9';
    const line = dark ? '#34373d' : '#e3e6eb';
    const surface = dark ? '#202225' : '#fff';
    const muted = dark ? '#adb4c0' : '#606978';
    const raised = dark ? '#272a30' : '#fff';
    const nonce = document.querySelector('meta[name="hub-style-nonce"]')?.content;
    return h(ConfigProvider, {
      csp: nonce ? { nonce } : undefined,
      button: { autoInsertSpace: false },
      theme: {
        algorithm: dark ? theme.darkAlgorithm : theme.defaultAlgorithm,
        token: {
          colorPrimary: accent.accent, colorPrimaryHover: accent.hover, colorLink: accent.ink,
          colorBgLayout: base, colorBgContainer: surface, colorBorderSecondary: line,
          colorBgElevated: raised, colorBorder: dark ? '#494d56' : '#d6dae2',
          colorText: dark ? '#f3f4f6' : '#191d27', colorTextSecondary: muted,
          borderRadius: 9, borderRadiusSM: 7, borderRadiusLG: 14, controlHeight: 36,
          fontFamily: 'var(--hub-font)', fontWeightStrong: 620,
          boxShadowSecondary: dark ? '0 12px 36px #0006' : '0 12px 36px #1a2b471a',
        },
        components: {
          Button: { primaryColor: accent.onAccent, fontWeight: 550, defaultShadow: 'none', primaryShadow: 'none' },
          Table: { headerBg: dark ? '#26292e' : '#f8f9fb', headerColor: muted, headerSplitColor: 'transparent',
            rowHoverBg: dark ? '#292d34' : '#f4f6fa', cellPaddingBlockSM: 11, cellPaddingInlineSM: 12 },
          Card: { bodyPaddingSM: 16, headerHeightSM: 48, headerFontSizeSM: 16 },
          Modal: { contentBg: raised, headerBg: raised, titleFontSize: 18 },
          Tabs: { itemSelectedColor: accent.ink, itemHoverColor: accent.ink, inkBarColor: accent.accent },
        },
      },
    }, children);
  }

  function mount(node, children, immediate = false) {
    if (!node) return;
    let root = roots.get(node);
    if (!root) {
      root = ReactDOM.createRoot(node);
      roots.set(node, root);
    }
    const render = () => root.render(h(Provider, null, children));
    if (immediate || document.documentElement.classList.contains('hub-ui-starting')) ReactDOM.flushSync(render);
    else render();
  }

  function unmountWithin(container) {
    for (const node of [...container.querySelectorAll('*'), container].reverse()) {
      const root = roots.get(node);
      if (!root) continue;
      roots.delete(node);
      root.unmount();
    }
  }

  function Adopt({ nodes }) {
    const place = useRef(null);
    useLayoutEffect(() => { place.current.replaceChildren(...nodes); }, [nodes]);
    return h('div', { ref: place, className: 'hub-adopted-content' });
  }

  const attributeNames = {
    class: 'className', for: 'htmlFor', tabindex: 'tabIndex', colspan: 'colSpan', rowspan: 'rowSpan',
    maxlength: 'maxLength', minlength: 'minLength', autocomplete: 'autoComplete', inputmode: 'inputMode',
    'stroke-width': 'strokeWidth', 'stroke-linecap': 'strokeLinecap', 'stroke-linejoin': 'strokeLinejoin',
    'viewbox': 'viewBox',
  };
  const booleanAttrs = new Set(['autofocus', 'checked', 'disabled', 'hidden', 'multiple', 'open', 'required', 'selected', 'readonly']);
  const tagTones = { ok: 'success', good: 'success', bad: 'error', idle: 'default', warn: 'warning', wait: 'warning', update: 'processing' };

  function fromNode(node, index, parentSelect = false) {
    if (node.nodeType === Node.TEXT_NODE) return node.textContent;
    if (node.nodeType !== Node.ELEMENT_NODE) return null;
    const tag = node.localName;
    if (tag === 'script') return null;
    const props = { key: index };
    for (const { name, value } of node.attributes) {
      if (name.startsWith('on') || name === 'style') continue;
      if (name === 'value' && ['input', 'select'].includes(tag)) {
        props.defaultValue = value;
      } else if (name === 'checked') {
        props.defaultChecked = true;
      } else if (name === 'selected' && parentSelect) {
        continue;
      } else {
        props[attributeNames[name] || ({ readonly: 'readOnly', autofocus: 'autoFocus' }[name]) || name] =
          booleanAttrs.has(name) ? true : value;
      }
    }
    if (node.style?.length) props.style = Object.fromEntries([...node.style].map(name => [
      name.startsWith('--') ? name : name.replace(/-([a-z])/g, (_, char) => char.toUpperCase()),
      node.style.getPropertyValue(name),
    ]));
    let component = tag;
    const classes = node.classList;
    if (classes.contains('project-tile') && !node.querySelector('img')) {
      const type = node.dataset.type;
      return h('span', { ...props, 'aria-hidden': true }, HubIcon(type === 'download' ? 'Download' : type === 'relay' ? 'Link' : 'Appstore'));
    }
    if (classes.contains('tag') || classes.contains('badge')) {
      component = Tag;
      props.color = [...classes].map(name => tagTones[name]).find(Boolean);
      props.bordered = false;
    } else if (tag === 'button' || (tag === 'a' && (classes.contains('btn') || classes.contains('hub-primary')))) {
      component = Button;
      props.htmlType = props.type || 'button';
      props.type = classes.contains('link') || classes.contains('row-button') ? 'link'
        : [...classes].some(name => ['go', 'primary', 'hub-primary'].includes(name)) ||
          (props.htmlType === 'submit' && !classes.contains('quiet')) ? 'primary' : 'default';
      if (classes.contains('stop') || classes.contains('danger')) props.danger = true;
    } else if (tag === 'input' && props.type === 'checkbox' && !node.closest('.switch')) {
      component = Checkbox;
      delete props.type;
    } else if (tag === 'input' && !['checkbox', 'radio', 'file', 'hidden'].includes(props.type)) {
      component = Input;
    } else if (tag === 'textarea') {
      component = Input.TextArea;
      props.defaultValue = node.textContent;
    } else if (classes.contains('developer-project') && tag === 'article') {
      component = Card;
      props.size = 'small';
    } else if (tag === 'form') {
      component = Form;
      props.layout = 'inline';
    }
    if (tag === 'select') {
      const selected = [...node.options].filter(option => option.hasAttribute('selected')).map(option => option.value);
      if (selected.length) props.defaultValue = props.multiple ? selected : selected[0];
    }
    const isVoid = ['input', 'textarea', 'br', 'hr', 'img', 'col', 'source'].includes(tag);
    return isVoid ? h(component, props) : h(component, props, ...[...node.childNodes].map((child, n) => fromNode(child, n, tag === 'select')));
  }

  function content(html) {
    const source = document.createElement('template');
    source.innerHTML = html;
    return [...source.content.childNodes].map((node, index) => fromNode(node, index));
  }

  let actionDialog;
  function ask(title, { value, onlyOkay = false, danger = false } = {}) {
    actionDialog ??= document.body.appendChild(document.createElement('div'));
    return new Promise(resolve => {
      let input = value;
      const [heading,...description] = String(title).split('\n');
      const view = open => h(Modal, {
        open, title: heading, centered: true, maskClosable: false, closable: false,
        rootClassName: 'hub-action-modal', okText: onlyOkay ? '知道了' : '确定', cancelText: '取消',
        okButtonProps: { danger, autoFocus: onlyOkay },
        cancelButtonProps: { style: onlyOkay ? { display: 'none' } : undefined, autoFocus: value === undefined && !onlyOkay },
        onOk: () => finish(value === undefined ? true : input), onCancel: () => finish(value === undefined ? false : null),
      }, description.length > 0 && h('div', { className: 'action-explanation' }, description.join('\n')), value !== undefined && h(Input, { key: title, autoFocus: true, 'aria-label': title, defaultValue: value,
        onChange: event => { input = event.target.value; } }));
      function finish(answer) { mount(actionDialog, view(false), true); resolve(answer); }
      mount(actionDialog, view(true), true);
    });
  }

  function renderMarkup(node, html) {
    mount(node, content(html), true);
  }

  function upgrade(node) {
    const shell = document.createElement('div');
    shell.className = 'hub-component-slot';
    const html = node.outerHTML;
    node.replaceWith(shell);
    renderMarkup(shell, html);
    return shell.firstElementChild;
  }

  function card(node, props = {}) {
    const children = [...node.childNodes];
    node.replaceChildren();
    mount(node, h(Card, { size: 'small', ...props }, h(Adopt, { nodes: children })), true);
  }

  function dialog(node) {
    const nodes = [...node.childNodes];
    const titleId = node.getAttribute('aria-labelledby');
    const dialogTitle = () => nodes.flatMap(child => child.nodeType === Node.ELEMENT_NODE
      ? [child, ...child.querySelectorAll('[id]')] : []).find(child => child.id === titleId)?.textContent;
    node.replaceChildren();
    node.classList.add('hub-modal-host');
    let isOpen = false;
    let opening = false, modalKey = 0;
    let opener, initialFocus;
    Object.defineProperty(node, 'open', { get: () => isOpen });
    const redraw = () => mount(node, h(Modal, {
      key: modalKey, open: node.open, onCancel: cancel, footer: null, getContainer: false, forceRender: true,
      rootClassName: 'hub-modal', title: dialogTitle(), width: node.classList.contains('group-dialog') ? 620 : 520,
      closable: false, maskClosable: false, focusTriggerAfterClose: false,
      afterOpenChange: opened => {
        if (!opened || !isOpen) return;
        opening = false;
        initialFocus?.focus({ preventScroll: true });
      },
    }, h(Adopt, { nodes })), true);
    function cancel() {
      if (node.dispatchEvent(new Event('cancel', { cancelable: true }))) node.close();
    }
    node.showModal = (trigger = document.activeElement, first = node.querySelector('[autofocus]')) => {
      if (isOpen) return;
      opener = trigger;
      initialFocus = first;
      opening = true;
      isOpen = true;
      redraw();
    };
    node.close = () => {
      if (!isOpen) return;
      isOpen = false;
      // 首帧就取消时 Ant Modal 可能不会触发退场。只在入场被打断时重建关闭态，避免遮罩残留。
      if (opening) modalKey++;
      opening = false;
      const target = opener;
      opener = initialFocus = null;
      redraw();
      // 关闭时立即归还焦点，避免退场动画结束后再抢走用户的新焦点。
      if (target?.isConnected) target.focus({ preventScroll: true });
      node.dispatchEvent(new Event('close'));
    };
    redraw();
  }

  // Keep each field's heading available when a narrow table stacks its cells.
  function recordTable(columns) {
    return {
      className: 'record-table',
      columns: columns.map(column => ({ ...column, onCell: () => ({ 'data-label': column.title }) })),
    };
  }

  window.HubComponents = { Provider, useAppearance, useTheme, updateAppearance, currentAppearance, mount, recordTable, unmountWithin, Adopt, content, renderMarkup, upgrade, card, dialog,
    confirm: (title, danger) => ask(title, { danger }), prompt: (title, value = '') => ask(title, { value }),
    alert: title => ask(title, { onlyOkay: true }), Empty };
})();
