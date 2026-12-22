(() => {
  const { createElement: h, useEffect, useLayoutEffect, useRef, useState } = React;
  const { Alert, Button, Card, ColorPicker, Input, InputNumber, Modal, Select, Slider, Space, Tabs, Upload } = window.antd || {};
  const defaultAccent = '#1677ff';
  const palettePresets = [
    ['蓝色', defaultAccent], ['红色', '#c92232'], ['绿色', '#166a53'],
    ['紫色', '#703fc4'], ['橙色', '#e4a12e'], ['黑色', '#202530'],
  ];
  const imageTypes = '.png,.jpg,.jpeg,.webp,.gif';
  const emptyTabIcon = 'data:image/svg+xml,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"/>');
  const backgroundUpload = { noun: '背景', size: 10, accept: imageTypes + ',.mp4,.webm', types: 'PNG、JPG、WebP、GIF、MP4、WebM' };
  const slots = {
    logo: { label: '明亮版 Logo', size: 2, accept: imageTypes, types: 'PNG、JPG、WebP、GIF' },
    darkLogo: { label: '黑暗版 Logo', size: 2, accept: imageTypes, types: 'PNG、JPG、WebP、GIF' },
    favicon: { label: '标签页图标', noun: '图标', size: 2, accept: '.ico,.png', types: 'ICO、PNG' },
    background: { ...backgroundUpload, label: '导航背景' },
    homeBackground: { ...backgroundUpload, label: '首页背景' },
    font: { label: '标题字体', noun: '字体', size: 12, accept: '.woff2,.woff,.ttf,.otf', types: 'WOFF2、WOFF、TTF、OTF' },
  };
  const backgroundDefaults = {
    background: null, shadeColor: '#181b25', shadeOpacity: 0, blur: 0,
    gradientColor: '#171b22', gradientOpacity: 0, gradientAngle: 90,
  };
  const defaults = {
    ...backgroundDefaults, accent: defaultAccent, logo: null, darkLogo: null, favicon: null,
    homeBackground: { ...backgroundDefaults, lightBacklightColor: null, darkBacklightColor: null, glowColor: null }, pages: {},
  };
  const hex = value => /^#[0-9a-f]{6}$/i.test(value || '');
  const rgb = color => color.slice(1).match(/../g).map(value => parseInt(value, 16));
  const mixColor = (first, second, ratio) => first.map((n, index) => n * (1 - ratio) + second[index] * ratio);
  const mixHex = (color, target, fraction) => '#' + mixColor(color, [target, target, target], fraction)
    .map(value => Math.round(value).toString(16).padStart(2, '0')).join('');
  const luminance = color => color.map(value => {
    const channel = value / 255;
    return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
  }).reduce((sum, value, index) => sum + value * [0.2126, 0.7152, 0.0722][index], 0);
  function palette(value, dark) {
    let accent = hex(value) ? value : defaultAccent;
    const preferred = rgb(accent);
    if (dark && luminance(preferred) < 0.32) {
      let low = 0;
      let high = 1;
      for (let step = 0; step < 8; step++) {
        const amount = (low + high) / 2;
        if (luminance(rgb(mixHex(preferred, 255, amount))) < 0.32) low = amount;
        else high = amount;
      }
      accent = mixHex(preferred, 255, high);
    }
    const color = rgb(accent);
    const useWhite = luminance(color) <= 0.179;
    return { accent, soft: mixHex(color, dark ? 28 : 255, dark ? 0.86 : 0.92),
      ink: dark ? mixHex(color, 255, 0.14) : luminance(color) <= 0.125 ? accent : '#17202e',
      onAccent: useWhite ? '#fff' : '#000', hover: mixHex(color, useWhite ? 0 : 255, 0.12) };
  }

  function hydrate(snapshot) {
    return { revision: snapshot.revision, settings: { ...defaults, ...snapshot.settings } };
  }
  async function loadSettings() {
    const response = await fetch('/hub/appearance', { credentials: 'same-origin', cache: 'no-store' });
    if (!response.ok) throw new Error('外观设置暂时无法读取。');
    return hydrate(await response.json());
  }
  function serializedAsset(asset) {
    if (!asset?.file) return Promise.resolve(asset);
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve({ name: asset.name, data: String(reader.result).split(',', 2)[1] });
      reader.onerror = () => reject(new Error('无法读取素材文件，请重新选择。'));
      reader.readAsDataURL(asset.file);
    });
  }
  async function saveSettings({ settings: value, revision }, csrf) {
    if (!Number.isInteger(revision)) throw new Error('请重新打开外观设置后再保存。');
    const home = homeBackground(value);
    const pages = await Promise.all(Object.entries(value.pages).map(async ([name, page]) =>
      [name, { ...page, font: await serializedAsset(page.font) }]));
    const settings = { ...value, pages: Object.fromEntries(pages),
      homeBackground: { ...home, background: await serializedAsset(home.background) } };
    for (const slot of ['logo', 'darkLogo', 'favicon', 'background']) settings[slot] = await serializedAsset(value[slot]);
    const response = await fetch('/hub/appearance', { method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRF': csrf }, body: JSON.stringify({ revision, settings }) });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.ok) throw new Error(data.message || '外观设置未能保存。');
    return hydrate(data);
  }

  function useMedia(asset) {
    const file = asset?.file;
    const [local, setLocal] = useState(null);
    useEffect(() => {
      if (!file) return undefined;
      const url = URL.createObjectURL(file);
      setLocal({ file, url });
      return () => URL.revokeObjectURL(url);
    }, [file]);
    return file ? (local?.file === file ? local.url : null) : asset?.url;
  }
  function useTabIcon(asset) {
    const url = useMedia(asset);
    useEffect(() => {
      const link = document.createElement('link');
      link.rel = 'icon';
      link.href = url || emptyTabIcon;
      document.head.append(link);
      return () => link.remove();
    }, [url]);
  }
  function sampleTone(media) {
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = 1;
    const context = canvas.getContext('2d');
    if (!context) return null;
    context.drawImage(media, 0, 0, 1, 1);
    return Array.from(context.getImageData(0, 0, 1, 1).data);
  }
  const rgba = (color, opacity) => 'rgb(' + rgb(color).join(' ') + ' / ' + opacity / 100 + ')';
  function useBackground(settings, base, className, gradientWeight = .5) {
    const background = useMedia(settings.background);
    const video = useRef(null);
    const [tone, setTone] = useState(null);
    const [reduced, setReduced] = useState(() => matchMedia('(prefers-reduced-motion: reduce)').matches);
    useEffect(() => {
      const media = matchMedia('(prefers-reduced-motion: reduce)');
      const change = event => setReduced(event.matches);
      media.addEventListener('change', change);
      return () => media.removeEventListener('change', change);
    }, []);
    useEffect(() => {
      const media = video.current;
      if (!media) return;
      if (reduced) media.pause();
      else media.play().catch(() => {});
    }, [background, reduced]);

    const mediaStyle = settings.blur ? {
      filter: `blur(${settings.blur}px)`,
      '--background-bleed': `${settings.blur * 4}px`,
    } : undefined;
    const sample = tone?.url === background && background ? tone.color : null;
    const backdrop = sample ? mixColor(base, sample, sample[3] / 255) : base;
    const shaded = mixColor(backdrop, rgb(settings.shadeColor), settings.shadeOpacity / 100);
    const contrast = mixColor(shaded, rgb(settings.gradientColor), settings.gradientOpacity / 100 * gradientWeight);
    const lightInk = contrast.reduce((sum, value, index) => sum + value * [0.299, 0.587, 0.114][index], 0) < 132;
    const rememberTone = event => {
      try { setTone({ url: background, color: sampleTone(event.currentTarget) }); } catch { /* An unreadable local image can still display. */ }
    };
    const active = Boolean(background || settings.shadeOpacity || settings.gradientOpacity);
    const backgroundLayers = active && h('div', { className, 'aria-hidden': true },
      background && (settings.background.kind === 'video'
        ? h('video', { key: background, ref: video, src: background, style: mediaStyle,
          autoPlay: !reduced, muted: true, playsInline: true, loop: true, onLoadedData: rememberTone })
        : h('img', { key: background, alt: '', src: background, style: mediaStyle, onLoad: rememberTone })),
      h('span', { style: { backgroundColor: rgba(settings.shadeColor, settings.shadeOpacity) } }),
      h('span', { style: { backgroundImage: `linear-gradient(${settings.gradientAngle}deg, ${rgba(settings.gradientColor, settings.gradientOpacity)}, transparent)` } }));
    return { active, lightInk, backgroundLayers };
  }

  function useHeaderBranding(settings, dark) {
    const angle = settings.gradientAngle * Math.PI / 180;
    const { active, lightInk, backgroundLayers } = useBackground(settings,
      rgb(dark ? '#202225' : '#ffffff'), 'masthead-branding', 0.5 + Math.sin(angle) * 0.38);
    const lightLogo = useMedia(settings.logo);
    const darkLogo = useMedia(settings.darkLogo);
    const logo = lightInk ? darkLogo || lightLogo : lightLogo || darkLogo;
    const style = active ? {
      '--masthead-ink': lightInk ? '#fff' : '#17202e',
      '--masthead-muted': lightInk ? '#f2f3f5' : '#364152',
      '--masthead-highlight': palette(settings.accent, lightInk).accent,
    } : undefined;
    return { logo, logoPending: !logo && Boolean(settings.logo || settings.darkLogo),
      style, backgroundLayers, logoVariant: lightInk ? 'dark' : 'light' };
  }

  function homeBackground(settings) {
    const { backlightColor, ...saved } = settings?.homeBackground || {};
    return { ...defaults.homeBackground, lightBacklightColor: backlightColor ?? null, darkBacklightColor: backlightColor ?? null, ...saved };
  }

  function useHomeBackground(settings, dark) {
    const { backgroundLayers } = useBackground(homeBackground(settings),
      rgb(dark ? '#141517' : '#f6f7f9'), 'landing-background');
    return backgroundLayers;
  }

  let fontCount = 0;
  const families = { sans: 'Inter, "Microsoft YaHei UI", system-ui, sans-serif', serif: '"Noto Serif SC", "Songti SC", SimSun, Georgia, serif' };
  function usePageFont(asset) {
    const source = asset?.file || asset?.url;
    const [activeFont, setActiveFont] = useState(null);
    useEffect(() => {
      if (!source) return undefined;
      let cancelled = false;
      let face;
      const input = typeof source === 'string' ? Promise.resolve('url(' + JSON.stringify(source) + ')') : source.arrayBuffer();
      input.then(content => {
        face = new FontFace('HubTitle' + ++fontCount, content);
        return face.load();
      }).then(loaded => {
        if (cancelled) return;
        document.fonts.add(loaded);
        setActiveFont({ source, name: loaded.family });
      }).catch(() => {});
      return () => { cancelled = true; if (face) document.fonts.delete(face); };
    }, [source]);
    return activeFont?.source === source && source ? activeFont.name : undefined;
  }

  function textRuns(page, field) {
    const runs = page[field + 'Runs'];
    if (Array.isArray(runs)) return runs;
    const marks = field === 'title' ? {
      size: page.size, family: page.fontFamily, color: page.color || undefined,
      weight: page.weight, italic: page.italic || undefined,
    } : {};
    return [{ text: page[field], marks }];
  }

  function runStyle(marks, font) {
    const { size, family, color, weight, italic, underline, strike } = marks;
    return {
      fontSize: typeof size === 'number' && Number.isFinite(size) && size >= 0 ? size + 'px' : undefined,
      fontFamily: family === 'upload' ? font : families[family],
      color: hex(color) ? color : undefined,
      fontWeight: [400, 600, 700].includes(weight) ? weight : undefined,
      fontStyle: italic === undefined ? undefined : italic ? 'italic' : 'normal',
      textDecoration: underline !== undefined || strike !== undefined
        ? [underline && 'underline', strike && 'line-through'].filter(Boolean).join(' ') || 'none'
        : undefined,
    };
  }

  function renderText(page, field, font) {
    return textRuns(page, field).map((run, index) => h('span', { key: index, style: runStyle(run.marks, font) }, run.text));
  }

  const joinRuns = runs => runs.map(run => run.text).join('');
  function appendRun(runs, text, marks = {}) {
    if (!text) return;
    const last = runs.at(-1);
    if (last && JSON.stringify(last.marks) === JSON.stringify(marks)) last.text += text;
    else runs.push({ text, marks });
  }

  function readRuns(root) {
    const runs = [];
    function visit(node, marks) {
      if (node.nodeType === Node.TEXT_NODE) {
        appendRun(runs, node.data.replace(/\u00a0/g, ' '), marks);
        return;
      }
      if (node.nodeName === 'BR') {
        if (node.previousSibling || node.nextSibling) appendRun(runs, '\n', marks);
        return;
      }
      const format = node.dataset?.headingFormat;
      const childMarks = format ? JSON.parse(format) : marks;
      const block = node.nodeName === 'DIV' || node.nodeName === 'P';
      if (block && node.previousSibling && !runs.at(-1)?.text.endsWith('\n')) appendRun(runs, '\n');
      node.childNodes.forEach(child => visit(child, childMarks));
      if (block && node.nextSibling && !runs.at(-1)?.text.endsWith('\n')) appendRun(runs, '\n');
    }
    root.childNodes.forEach(node => visit(node, {}));
    return runs;
  }

  function sliceRuns(runs, start, end) {
    const result = [];
    let offset = 0;
    for (const run of runs) {
      const next = offset + run.text.length;
      if (next > start && offset < end) appendRun(result, run.text.slice(Math.max(0, start - offset), end - offset), run.marks);
      offset = next;
    }
    return result;
  }

  function RichField({ label, value, font, hasUpload, defaultWeight, onChange }) {
    const editor = useRef(null);
    const saved = useRef(null);
    const written = useRef({});
    const [size, setSize] = useState('');
    const [marks, setMarks] = useState({});

    function write(runs) {
      const element = editor.current;
      const content = document.createDocumentFragment();
      for (const run of runs) {
        const span = document.createElement('span');
        span.dataset.headingFormat = JSON.stringify(run.marks);
        Object.assign(span.style, Object.fromEntries(Object.entries(runStyle(run.marks, font)).filter(([, value]) => value !== undefined)));
        span.textContent = run.text;
        content.append(span);
      }
      element.replaceChildren(content);
      written.current = { value: JSON.stringify(runs), font };
    }

    useLayoutEffect(() => {
      if (written.current.value === JSON.stringify(value) && written.current.font === font) return;
      write(value);
      saved.current = null;
      setMarks(value[0]?.marks || {});
      setSize(value[0]?.marks.size ?? '');
    }, [value, font]);

    function remember() {
      const element = editor.current;
      const selection = window.getSelection();
      if (!selection?.rangeCount) return;
      const range = selection.getRangeAt(0);
      if (!element.contains(range.startContainer) || !element.contains(range.endContainer)) return;
      const offset = (node, position) => {
        const prefix = document.createRange();
        prefix.selectNodeContents(element);
        prefix.setEnd(node, position);
        return joinRuns(readRuns(prefix.cloneContents())).length;
      };
      const start = offset(range.startContainer, range.startOffset);
      const end = offset(range.endContainer, range.endOffset);
      saved.current = { start, end };
      const current = sliceRuns(readRuns(element), start, start + 1)[0]?.marks
        || sliceRuns(readRuns(element), Math.max(0, start - 1), start)[0]?.marks || {};
      setMarks(current);
      setSize(current.size ?? '');
    }

    function restore(start, end) {
      const element = editor.current;
      element.focus({ preventScroll: true });
      const range = document.createRange();
      const point = offset => {
        const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
        let node = walker.nextNode();
        while (node) {
          if (offset <= node.length) return [node, offset];
          offset -= node.length;
          node = walker.nextNode();
        }
        return [element, element.childNodes.length];
      };
      range.setStart(...point(start));
      range.setEnd(...point(end));
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
    }

    function replace(runs, start, end, refocus) {
      write(runs);
      saved.current = { start, end };
      if (refocus) restore(start, end);
      onChange(runs);
    }

    function format(patch, refocus = true) {
      const runs = readRuns(editor.current);
      const length = joinRuns(runs).length;
      const selected = saved.current;
      const { start, end } = selected && selected.start !== selected.end ? selected : { start: 0, end: length };
      const result = sliceRuns(runs, 0, start);
      for (const run of sliceRuns(runs, start, end)) appendRun(result, run.text, { ...run.marks, ...patch });
      for (const run of sliceRuns(runs, end, length)) appendRun(result, run.text, run.marks);
      setMarks(current => ({ ...current, ...patch }));
      replace(result, start, end, refocus);
    }

    function insert(text) {
      remember();
      const runs = readRuns(editor.current);
      const length = joinRuns(runs).length;
      const { start, end } = saved.current || { start: length, end: length };
      const result = sliceRuns(runs, 0, start);
      const format = sliceRuns(runs, Math.max(0, start - 1), start + 1)[0]?.marks || marks;
      appendRun(result, text, format);
      for (const run of sliceRuns(runs, end, length)) appendRun(result, run.text, run.marks);
      replace(result, start + text.length, start + text.length, true);
    }

    const bold = (marks.weight ?? defaultWeight) === 700;
    function resize(event) {
      const input = event.currentTarget.value.trim();
      const pixels = input === '' ? undefined : Number(input);
      if (pixels !== undefined && (!Number.isFinite(pixels) || pixels < 0)) {
        setSize(marks.size ?? '');
        return;
      }
      if (pixels !== marks.size) format({ size: pixels }, false);
    }
    const tool = (caption, title, active, patch) => h(Button, { size: 'small', 'aria-label': label + title,
      'aria-pressed': active, title, onMouseDown: event => event.preventDefault(), onClick: () => format(patch) }, caption);

    return h('div', { className: 'heading-field' },
      h('label', { id: 'look-' + label }, label),
      h('div', { className: 'heading-tools', role: 'group', 'aria-label': label + '格式' },
        tool(h('b', null, 'B'), '加粗', bold, { weight: bold ? 400 : 700 }),
        tool(h('i', null, 'I'), '斜体', Boolean(marks.italic), { italic: !marks.italic }),
        tool(h('u', null, 'U'), '下划线', Boolean(marks.underline), { underline: !marks.underline }),
        tool(h('s', null, 'S'), '删除线', Boolean(marks.strike), { strike: !marks.strike }),
        h(Select, { size: 'small', 'aria-label': label + '字体', value: marks.family || 'default', options: [
          { value: 'default', label: '默认字体' }, { value: 'sans', label: '无衬线' }, { value: 'serif', label: '衬线' },
          ...(hasUpload ? [{ value: 'upload', label: '上传的字体' }] : []),
        ], onChange: family => format({ family: family === 'default' ? undefined : family }, false) }),
        h(Select, { size: 'small', 'aria-label': label + '字重', value: marks.weight ?? 'default', options: [
          { value: 'default', label: '默认字重' }, { value: 400, label: '常规' },
          { value: 600, label: '中粗' }, { value: 700, label: '粗体' },
        ], onChange: weight => format({ weight: weight === 'default' ? undefined : weight }, false) }),
        h(Input, { size: 'small', className: 'heading-size', 'aria-label': label + '字号', suffix: 'px',
          placeholder: '自动', inputMode: 'decimal', value: size,
          onChange: event => setSize(event.target.value), onBlur: resize,
          onPressEnter: event => event.currentTarget.blur() }),
        h(ColorPicker, { size: 'small', 'aria-label': label + '颜色', format: 'hex', allowClear: true,
          disabledAlpha: true, value: marks.color || '', onClear: () => format({ color: undefined }, false),
          onChange: color => format({ color: color.toHexString() }, false) })),
      h('div', { ref: editor, className: 'heading-input', role: 'textbox', 'aria-labelledby': 'look-' + label,
        'aria-multiline': true, contentEditable: true, suppressContentEditableWarning: true,
        onMouseUp: remember, onKeyUp: remember, onBlur: remember,
        onInput: event => {
          const runs = readRuns(event.currentTarget);
          written.current = { value: JSON.stringify(runs), font };
          remember();
          onChange(runs);
        },
        onPaste: event => { event.preventDefault(); insert(event.clipboardData.getData('text/plain').replace(/\r\n?/g, '\n')); },
        onDrop: event => event.preventDefault(),
        onKeyDown: event => {
          if (event.nativeEvent.isComposing) return;
          if (event.key === 'Enter') { event.preventDefault(); insert('\n'); return; }
          if (!(event.ctrlKey || event.metaKey)) return;
          const shortcut = { b: { weight: bold ? 400 : 700 }, i: { italic: !marks.italic }, u: { underline: !marks.underline } }[event.key.toLowerCase()];
          if (shortcut) { event.preventDefault(); remember(); format(shortcut); }
        } }));
  }

  function AssetPicker({ slot, asset, onChange, small = false }) {
    const [error, setError] = useState('');
    const uploadVersion = useRef(0);
    useEffect(() => () => { uploadVersion.current += 1; }, []);
    const { accept, size, types, label, noun = 'Logo' } = slots[slot];
    const font = slot === 'font';
    const logoRow = small && !font;
    async function choose(file) {
      const version = ++uploadVersion.current;
      const ext = '.' + file.name.split('.').at(-1).toLowerCase();
      if (!accept.split(',').includes(ext) || !file.size || file.size > size * 1024 * 1024) {
        setError('请选择不超过 ' + size + ' MB 的 ' + types + ' 文件。');
        return Upload.LIST_IGNORE;
      }
      const kind = font ? 'font' : ['.mp4', '.webm'].includes(ext) ? 'video' : 'image';
      let warning = '';
      try {
        if (font) await new FontFace('HubTitleValidation', await file.arrayBuffer()).load();
        if (slot === 'favicon') {
          const image = new Image();
          const url = URL.createObjectURL(file);
          try {
            image.src = url;
            await image.decode();
          } finally { URL.revokeObjectURL(url); }
        }
      } catch { warning = font ? '这个字体无法加载，请更换文件。' : '这个图标无法读取，请更换文件。'; }
      if (version !== uploadVersion.current) return Upload.LIST_IGNORE;
      setError(warning);
      if (!warning) onChange({ file, kind, name: file.name });
      return Upload.LIST_IGNORE;
    }
    const upload = h(Upload, { accept, showUploadList: false, beforeUpload: choose },
      h(Button, { size: small ? 'small' : 'middle', 'aria-label': label + (asset ? '更换' : '上传') },
        (asset ? '更换' : '上传') + (logoRow ? '' : ' ' + noun)));
    const remove = asset && h(Button, { size: 'small', type: 'text', 'aria-label': '移除' + label, onClick: () => {
      uploadVersion.current += 1;
      setError('');
      onChange(null);
    } }, logoRow ? '移除' : '移除 ' + noun);
    return h('div', { className: 'appearance-upload' + (logoRow ? ' appearance-logo-upload' : '') },
      h('span', { className: 'appearance-file', title: asset?.name }, asset?.name || '尚未上传'),
      h(Space, { wrap: true, size: 4 }, ...(logoRow ? [remove, upload] : [upload, remove])),
      !small && h('small', null, types + ' · 最大 ' + size + ' MB'),
      error && h(Alert, { type: 'error', showIcon: true, message: error }));
  }

  function NumberControl({ id, label, max, unit, value, onChange }) {
    return h('div', { className: 'appearance-effect-row' }, h('label', { htmlFor: id }, label),
      h('div', { className: 'appearance-number' },
        h(Slider, { min: 0, max, value, 'aria-label': label + '滑杆', onChange }),
        h(InputNumber, { id, min: 0, max, precision: 0, suffix: unit, value, onChange: next => next !== null && onChange(next) })));
  }
  function ColorControl({ id, label, value, onChange }) {
    return h('div', { className: 'appearance-effect-row' }, h('label', { htmlFor: id }, label),
      h(ColorPicker, { id, 'aria-label': label, format: 'hex', showText: true, disabledAlpha: true, value,
        onChange: color => onChange(color.toHexString()) }));
  }


  function BackgroundSettings({ title, slot, settings, prefix, update }) {
    const color = (name, label) => h(ColorControl, { id: prefix + name, label,
      value: settings[name], onChange: value => update(name, value) });
    const number = (name, label, max, unit) => h(NumberControl, { id: prefix + name, label, max, unit,
      value: settings[name], onChange: value => update(name, value) });
    return h('section', { className: 'appearance-part', 'aria-label': title }, h('h2', null, title),
      h(AssetPicker, { slot, asset: settings.background, onChange: value => update('background', value) }),
      h('div', { className: 'appearance-effects' },
        h('section', { 'aria-label': '压暗与模糊' }, h('h3', null, '压暗与模糊'), color('shadeColor', '压暗颜色'),
          number('shadeOpacity', '压暗不透明度', 100, '%'), number('blur', '毛玻璃模糊', 32, 'px')),
        h('section', { 'aria-label': '线性渐变' }, h('h3', null, '线性渐变'), color('gradientColor', '渐变颜色'),
          number('gradientOpacity', '渐变不透明度', 100, '%'), number('gradientAngle', '渐变角度', 360, '°'))));
  }

  function pageSettings(item, settings) {
    const { title, subtitle } = item;
    return { title, subtitle, ...settings.pages[item.key] };
  }

  function valid(settings) {
    return Object.values(settings.pages).every(value => value.title.trim() && value.subtitle.trim());
  }

  function HomePreview({ render }) {
    const frame = useRef(null);
    const [scale, setScale] = useState(0);
    const [expanded, setExpanded] = useState(false);
    useLayoutEffect(() => {
      const observer = new ResizeObserver(([entry]) => setScale(entry.contentRect.width / 1280));
      observer.observe(frame.current);
      return () => observer.disconnect();
    }, []);
    return h('section', { className: 'appearance-home-preview', 'aria-label': '首页预览' },
      h('div', { className: 'appearance-preview-label' }, h('h3', null, '首页预览'),
        h(Button, { size: 'small', onClick: () => setExpanded(true) }, '全屏预览')),
      h('div', { ref: frame, className: 'appearance-preview-frame' },
        !expanded && scale > 0 && h('div', { className: 'appearance-preview-stage', 'aria-hidden': true,
          style: { transform: 'scale(' + scale + ')' } }, render())),
      h(Modal, { open: expanded, title: '首页全屏预览', footer: null, width: '100vw', rootClassName: 'appearance-fullscreen',
        onCancel: () => setExpanded(false) }, expanded && render()));
  }

  function Editor({ settings: pending, setPending, pages, dirty, busy, onSave, onDiscard, dark, renderPreview }) {
    const [key, setKey] = useState(pages[0].key);
    const item = pages.find(entry => entry.key === key);
    const page = pageSettings(item, pending);
    const font = usePageFont(page.font);
    const isHome = key === 'home';
    const home = homeBackground(pending);
    const update = (name, value) => setPending(previous => ({ ...previous, [name]: value }));
    const edit = patch => setPending(previous => ({ ...previous, pages: {
      ...previous.pages, [key]: { ...pageSettings(item, previous), ...patch },
    } }));
    const editHomeBackground = (name, value) => setPending(previous => ({ ...previous,
      homeBackground: { ...homeBackground(previous), [name]: value },
    }));
    const lightColor = (field, id, label, fallback) =>
      h('div', { className: 'appearance-effect-row' }, h('label', { htmlFor: id }, label),
        h(ColorPicker, { id, 'aria-label': label + '颜色', format: 'hex', showText: true,
          disabledAlpha: true, allowClear: true, value: home[field] || fallback,
          onChange: color => editHomeBackground(field, color.toHexString()),
          onClear: () => editHomeBackground(field, null) }));
    const editFont = asset => {
      const patch = { font: asset };
      if (asset && !page.font) patch.titleRuns = textRuns(page, 'title').map(run =>
        ({ ...run, marks: { ...run.marks, family: 'upload' } }));
      if (!asset) {
        for (const field of ['title', 'subtitle']) {
          patch[field + 'Runs'] = textRuns(page, field).map(run => run.marks.family === 'upload'
            ? { ...run, marks: { ...run.marks, family: undefined } } : run);
        }
      }
      edit(patch);
    };
    const headingFields = h('div', { className: 'appearance-effect-fields', key },
      ...[['title', '标题', 700], ['subtitle', '副标题', isHome ? 600 : 400]].map(([field, label, defaultWeight]) =>
        h(RichField, { key: field, label, defaultWeight, font, hasUpload: Boolean(page.font), value: textRuns(page, field),
          onChange: runs => edit({ [field]: joinRuns(runs), [field + 'Runs']: runs }) })),
      h(AssetPicker, { slot: 'font', asset: page.font, small: true, onChange: editFont }),
      h('p', { className: 'appearance-help' }, slots.font.types + ' · 最大 12 MB'));
    const tabContent = isHome
      ? h('div', { className: 'appearance-home-settings' },
        headingFields,
        h(BackgroundSettings, { title: '首页背景', slot: 'homeBackground', settings: home,
          prefix: 'look-home-', update: editHomeBackground }),
        h('section', { className: 'appearance-effect-fields', 'aria-label': '老虎机灯光' },
          h('h3', null, '老虎机灯光'),
          h('div', { className: 'appearance-backlight-colors' },
            lightColor('lightBacklightColor', 'look-slot-backlight-light', '明亮背景光', '#efb997'),
            lightColor('darkBacklightColor', 'look-slot-backlight-dark', '黑暗背景光', '#a15036')),
          h(NumberControl, { id: 'look-slot-backlight-opacity', label: '背景光不透明度', max: 100, unit: '%',
            value: home.backlightOpacity ?? (home.background ? 56 : 76),
            onChange: value => editHomeBackground('backlightOpacity', value) }),
          lightColor('glowColor', 'look-slot-glow', '老虎机底光', dark ? '#210b0e' : '#7f342c')),
        h(HomePreview, { render: () => renderPreview(item) }))
      : h('div', { className: 'appearance-hero-editor' }, headingFields,
        h('section', { className: 'appearance-title-preview', 'aria-label': '页头预览' },
          h('h3', null, '页头预览'), renderPreview(item)));
    return h(React.Fragment, null,
      h('header', { className: 'page-head' }, h('div', null, h('h1', null, '外观设置'), h('p', null, '管理中枢配色、导航栏、标签页图标和页头设置。')),
        h(Space, { wrap: true, size: 6 },
          h(Button, { onClick: onDiscard, disabled: !dirty || busy }, '放弃更改'),
          h(Button, { type: 'primary', loading: busy, disabled: !dirty || !valid(pending), onClick: onSave }, '保存'))),
      h(Card, { className: 'panel appearance-editor' },
        h('div', { className: 'appearance-identity' },
          h('section', { className: 'appearance-branding', 'aria-label': '中枢 Logo' }, h('h2', null, '中枢 Logo'),
            h('div', { className: 'appearance-logo-list' }, ...['logo', 'darkLogo', 'favicon'].map(slot =>
              h('div', { key: slot, className: 'appearance-logo-row' },
                h('h3', null, slots[slot].label), h(AssetPicker, { slot, asset: pending[slot], small: true, onChange: value => update(slot, value) })))),
            h('div', { className: 'appearance-help appearance-brand-formats' },
              h('span', null, 'Logo 支持 ' + slots.logo.types + ' · 每版最大 ' + slots.logo.size + ' MB'),
              h('span', null, '标签页图标支持 ' + slots.favicon.types + ' · 最大 ' + slots.favicon.size + ' MB'))),
          h('section', { className: 'appearance-accent', 'aria-label': '强调色' }, h('h2', null, '强调色'),
            h('div', { className: 'appearance-controls' },
              h('div', { className: 'accent-swatches', role: 'group', 'aria-label': '预设强调色' },
                ...palettePresets.map(([name, value]) => h('button', { type: 'button', key: value, className: 'accent-swatch', title: name,
                  'aria-label': name, 'aria-pressed': pending.accent === value, style: { '--swatch': value }, onClick: () => update('accent', value) }))),
              h('div', { className: 'appearance-accent-actions' },
                h(ColorPicker, { size: 'small', 'aria-label': '自选强调色', value: pending.accent, format: 'hex', showText: true, disabledAlpha: true, onChange: value => update('accent', value.toHexString()) }),
                h(Button, { size: 'small', disabled: pending.accent === defaultAccent, onClick: () => update('accent', defaultAccent) }, '恢复默认'))))),
        h(BackgroundSettings, { title: '导航栏背景', slot: 'background', settings: pending, prefix: 'look-', update }),
        h('section', { className: 'appearance-part', 'aria-label': '页头设置' }, h('h2', null, '页头设置'),
          h(Tabs, { activeKey: key, onChange: setKey, items: pages.map(entry => ({
            key: entry.key, label: entry.label, children: entry.key === key ? tabContent : null,
          })) }),
          !valid(pending) && h(Alert, { message: '标题与副标题需要填写。', type: 'warning', showIcon: true }))));
  }

  window.HubAppearance = { defaults, loadSettings, saveSettings, palette, pageSettings, renderText, usePageFont,
    useTabIcon, useHeaderBranding, useHomeBackground, homeBackground, valid, Editor };
})();
