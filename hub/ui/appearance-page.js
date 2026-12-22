HubNavigation.register('appearance', ({ query, guardLeave, signal }) => {
  const { createElement: h, useEffect, useLayoutEffect, useState } = React;
  const { Alert, Button, Layout } = antd;
  const api = window.HubAppearance;
  const ui = window.HubUI;
  const root = query('#hub-appearance-root');

  function EditorPage() {
    const [saved, setSaved] = useState(null);
    const [draft, setDraft] = useState(null);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState('');
    const [notice, setNotice] = useState('');
    const [user, setUser] = useState(null);
    const theme = ui.useTheme();
    const settings = (draft || saved)?.settings;
    ui.useColors(settings || api.defaults, theme.dark);
    useLayoutEffect(() => () => {
      ui.applyColors(HubComponents.currentAppearance() || api.defaults, HubTheme.current().dark);
    }, []);

    function load() {
      setError('');
      return api.loadSettings().then(setSaved).catch(reason => setError(reason.message || '外观设置暂时无法读取。'));
    }
    useEffect(() => { HubTheme.holdFirstPaint(load()); HubAccount.current().then(setUser); }, []);
    useLayoutEffect(() => guardLeave(() => !busy && (!draft || window.confirm('外观设置还没保存。要放弃更改并离开吗？'))), [busy, draft]);
    useEffect(() => {
      if (!draft) return undefined;
      const warn = event => { event.preventDefault(); event.returnValue = ''; };
      window.addEventListener('beforeunload', warn);
      return () => window.removeEventListener('beforeunload', warn);
    }, [Boolean(draft)]);

    async function save() {
      if (busy || !draft) return;
      setBusy(true);
      setError('');
      setNotice('');
      try {
        const snapshot = await api.saveSettings(draft, root.dataset.csrf);
        if (signal.aborted) return;
        HubComponents.updateAppearance(snapshot.settings);
        setSaved(snapshot);
        setDraft(current => {
          if (current === draft) return null;
          // Edits made during this save follow the version just written by this editor.
          return current?.revision === draft.revision ? { ...current, revision: snapshot.revision } : current;
        });
        setNotice('外观设置已保存，其他同事刷新页面后会看到新样式。');
      } catch (reason) {
        setError(reason.message || '暂时无法保存外观设置。');
      } finally {
        setBusy(false);
      }
    }
    if (!settings) return error
      ? h(Alert, { type: 'error', message: error, action: h(Button, { onClick: load }, '重试') })
      : h('p', { role: 'status' }, '正在读取外观设置…');

    const renderPreview = item => item.key === 'home'
      ? h(Layout, { className: 'appearance-home-document' },
        h(ui.Header, { settings, theme, user, preview: true }),
        h('div', { className: 'public-scroll' }, h(ui.Landing, { settings, dark: theme.dark, preview: true })))
      : h(ui.Heading, { item, settings, catalog: true });
    return h(HubComponents.Provider, { mode: theme, appearance: settings },
    h('div', null,
      error && h(Alert, { type: 'error', message: error, showIcon: true }),
      notice && h(Alert, { type: 'success', message: notice, showIcon: true }),
      h(api.Editor, { settings, pages: ui.pages, renderPreview, dark: theme.dark, dirty: Boolean(draft), busy,
        setPending: change => {
          setNotice('');
          setDraft(current => {
            const base = current || saved;
            return { ...base, settings: change(base.settings) };
          });
        },
        onDiscard: () => { setDraft(null); setError(''); }, onSave: save })));
  }
  HubComponents.mount(root, h(EditorPage), true);
});
