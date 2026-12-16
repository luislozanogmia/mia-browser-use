/* Read-only rendered-DOM snapshot. No fetch, focus, scrolling, storage or page actions. */
(() => {
  if (globalThis.__ghostChanges?.revision === 11 && globalThis.__ghostChanges.build === globalThis.__ghostBuild) return;
  const documentId = crypto.randomUUID();
  const nodeIds = new WeakMap();
  let sequence = 0;
  function fail(code, message) { throw new Error(`${code}: ${message}`); }
  let visibility = new WeakMap();
  function visible(el) {
    if (visibility.has(el)) return visibility.get(el);
    const s = el.ownerDocument.defaultView.getComputedStyle(el);
    let shown = s.display !== 'none' && !['hidden', 'collapse'].includes(s.visibility)
      && s.opacity !== '0' && s.contentVisibility !== 'hidden' && !el.hidden;
    const parent = el.parentElement || el.getRootNode()?.host || el.ownerDocument.defaultView.frameElement;
    if (shown && parent) shown = visible(parent);
    visibility.set(el, shown);
    return shown; // document.hidden deliberately does not affect background reads.
  }
  function excluded(el) {
    return el.matches('script,style,noscript,template,input,textarea,select,[contenteditable]:not([contenteditable="false"]),[data-ghost],ghost-overlay,#ghost-overlay,#ghost-mote-layer');
  }
  function children(el) {
    let shadow = el.shadowRoot;
    try { shadow = globalThis.chrome?.dom?.openOrClosedShadowRoot?.(el) || shadow; } catch { /* Chrome's helper accepts only HTML elements, not SVG. */ }
    if (shadow) return shadow.childNodes;
    if (el.tagName === 'SLOT') return el.assignedNodes({flatten: true}).length ? el.assignedNodes({flatten: true}) : el.childNodes;
    if (el.matches('iframe,frame')) {
      const rect = el.getBoundingClientRect();
      if (rect.width <= 1 || rect.height <= 1 || parseInt(el.ownerDocument.defaultView.getComputedStyle(el).zIndex, 10) < 0) return [];
      let doc;
      try { doc = el.contentDocument; } catch { /* handled below */ }
      if (!doc?.body) fail('FRAME_UNREADABLE', 'a rendered frame is inaccessible; narrow selector to a readable region');
      if (doc.readyState !== 'complete') fail('PAGE_LOADING', 'frame is still loading');
      return [doc.body];
    }
    return el.childNodes;
  }
  function snapshot({selector = null, max_chars = 4000} = {}) {
    visibility = new WeakMap();
    if (document.readyState !== 'complete' || !document.body) fail('PAGE_LOADING', 'document is not ready');
    let root;
    try { root = selector ? document.querySelector(selector) : document.body; }
    catch { fail('INVALID_SELECTOR', 'selector is not valid CSS'); }
    if (!root) fail('SCOPE_NOT_FOUND', 'selector did not match; baseline was not advanced');
    if (!visible(root)) fail('SCOPE_HIDDEN', 'read scope is not rendered');
    const records = [], usedIds = new Set(), identityCounts = new WeakMap();
    function unique(el, attr, value) {
      const tree = el.getRootNode();
      if (!identityCounts.has(tree)) identityCounts.set(tree, new Map());
      const byAttr = identityCounts.get(tree);
      if (!byAttr.has(attr)) {
        const counts = new Map();
        for (const n of tree.querySelectorAll(`[${attr}]`)) {
          const v = n.getAttribute(attr); counts.set(v, (counts.get(v) || 0) + 1);
        }
        byAttr.set(attr, counts);
      }
      return byAttr.get(attr).get(value) === 1;
    }
    let chars = 0, visited = 0;
    // IDs from the site are preferred. A WeakMap identity handles text without IDs;
    // replacement of an unidentified node is removal + addition, never a guessed edit.
    function identity(node, prefix = 'text') {
      if (nodeIds.has(node)) return `${prefix}:${nodeIds.get(node)}`;
      for (let el = node.nodeType === 1 ? node : node.parentElement; el; el = null) {
        const attr = ['data-message-id', 'data-event-urn', 'id'].find(a => el.getAttribute(a));
        if (attr) {
          let path = [], n = node;
          while (n !== el) { path.unshift(Array.prototype.indexOf.call(n.parentNode.childNodes, n)); n = n.parentNode; if (!n) break; }
          const value = el.getAttribute(attr);
          if (value.length > 1024 || !unique(el, attr, value)) break;
          const tree = el.getRootNode();
          if (tree !== document && !nodeIds.has(tree)) nodeIds.set(tree, `tree:${++sequence}`);
          const namespace = tree === document ? '' : `${nodeIds.get(tree)}:`;
          const candidate = `${prefix}:${namespace}${attr}:${value}:${path.join('.')}`;
          if (!usedIds.has(candidate)) { usedIds.add(candidate); return candidate; }
          break; // Duplicate site IDs fall back to document-local identity.
        }
      }
      if (!nodeIds.has(node)) nodeIds.set(node, `node:${++sequence}`);
      const candidate = `${prefix}:${nodeIds.get(node)}`;
      usedIds.add(candidate);
      return candidate;
    }
    function add(record) {
      chars += JSON.stringify(record).length;
      if (chars > max_chars || records.length >= 2000) fail('READ_TOO_LARGE', 'scope exceeds max_chars; narrow selector or raise limit; no partial baseline');
      records.push(record);
    }
    function shownText(el) {
      if (!el) return null;
      // Preserve source text, Unicode, spaces and explicit line breaks. innerText
      // applies CSS text-transform (e.g. Tuesday -> TUESDAY), losing the original.
      function raw(node) {
        if (++visited > 50000) fail('READ_TOO_LARGE', 'DOM traversal limit reached');
        if (node.nodeType === 3) return node.nodeValue;
        if (node.nodeType !== 1 || !visible(node) || excluded(node)) return '';
        if (node.tagName === 'BR') return '\n';
        return [...node.childNodes].map(raw).join('');
      }
      return raw(el);
    }
    let lastMessageMeta = null;
    const linkedin = /(^|\.)linkedin\.com$/i.test(location.hostname);
    const messageSelector = '.msg-s-event-listitem, .msg-s-message-list__event, [data-event-urn]';
    function checkLoading(el) {
      if (el.getAttribute('aria-busy') === 'true' || el.matches('[role="progressbar"], .artdeco-loader, [data-loading="true"]')) fail('PAGE_LOADING', 'rendered scope is busy');
    }
    // Message extraction consumes its subtree, so validate readiness before skipping
    // the ordinary walker. Include loaders beside the body and in shadow/frame DOM.
    function checkMessageReady(node) {
      if (++visited > 50000) fail('READ_TOO_LARGE', 'DOM traversal limit reached');
      if (node.nodeType !== 1 && node.nodeType !== 11) return;
      if (node.nodeType === 1) {
        if (!visible(node) || excluded(node)) return;
        checkLoading(node);
      }
      for (const child of children(node)) checkMessageReady(child);
    }
    function message(el) {
      if (!linkedin || !el.matches(messageSelector)) return false;
      // A group may match the event selector too. Let each nested event
      // own its body instead of consuming the entire group with the first one.
      const bodySelector = '.msg-s-event-listitem__body, .msg-s-event-listitem__text, [data-message-body]';
      const bodies = [...el.querySelectorAll(bodySelector)].filter(node =>
        visible(node) && !node.parentElement.closest(bodySelector));
      if (!bodies.length) return false;
      const owned = bodies.filter(node => node.parentElement.closest(messageSelector) === el);
      if (!owned.length) return false;
      if (bodies.length !== 1) fail('MESSAGE_AMBIGUOUS', 'multiple message bodies in one event');
      const body = owned[0];
      checkMessageReady(el);
      if (body.matches('button,[role=button],[contenteditable=true]') || [...body.querySelectorAll('button,[role=button],[contenteditable=true]')].some(visible)) fail('MESSAGE_AMBIGUOUS', 'message body contains controls; narrow the read scope');
      const item = body.closest('.msg-s-event-listitem') || el;
      const group = body.closest('.msg-s-message-group') || el.closest('.msg-s-message-group') || item;
      const sender = el.querySelector('.msg-s-message-group__name, [data-message-sender]')
        || group.querySelector('.msg-s-message-group__name, [data-message-sender]');
      const time = el.querySelector('time, .msg-s-message-group__timestamp') || group.querySelector('time, .msg-s-message-group__timestamp');
      let date = el.querySelector('.msg-s-message-list__time-heading, [data-message-date]');
      // LinkedIn often groups a displayed date above several events.
      for (let prev = el.previousElementSibling; !date && prev; prev = prev.previousElementSibling) {
        date = prev.matches('.msg-s-message-list__time-heading') ? prev : prev.querySelector('.msg-s-message-list__time-heading');
      }
      const self = group.matches('.msg-s-message-group--self') || item.matches('.msg-s-event-listitem--self') || el.matches('.msg-s-event-listitem--self');
      const other = group.matches('.msg-s-message-group--other') || item.matches('.msg-s-event-listitem--other') || el.matches('.msg-s-event-listitem--other');
      // An explicit self/other marker is required; a preview or a sender guess is not evidence.
      let direction = self ? 'outgoing' : other ? 'incoming' : 'unknown';
      const continuation = !sender && item.matches('.msg-s-event-listitem--last-in-group, .msg-s-event-listitem--middle-in-group, .msg-s-event-listitem--in-group');
      const inherited = continuation ? lastMessageMeta : null;
      if (direction === 'unknown' && inherited) direction = inherited.direction;
      const meta = {sender: sender && visible(sender) ? shownText(sender) : inherited?.sender || null,
        direction, time: time && visible(time) ? shownText(time) : inherited?.time || null,
        datetime: time?.getAttribute('datetime') || inherited?.datetime || null};
      lastMessageMeta = meta;
      add({id: identity(el, 'message'), kind: 'message', text: shownText(body),
        ...meta,
        date: date && visible(date) ? shownText(date) : null});
      return true;
    }
    function walk(node) {
      if (++visited > 50000) fail('READ_TOO_LARGE', 'DOM traversal limit reached');
      if (node.nodeType === 3) {
        if (node.nodeValue.trim()) add({id: identity(node), kind: 'text', text: node.nodeValue});
        return;
      }
      if (node.nodeType !== 1 && node.nodeType !== 11) return;
      if (node.nodeType === 1) {
        if (!visible(node) || excluded(node)) return;
        checkLoading(node);
        if (message(node)) return; // Controls and reactions around the body are never message text.
      }
      for (const child of children(node)) walk(child);
    }
    walk(root);
    if (!records.length) fail('READ_EMPTY', 'no rendered text; cannot confirm an empty scope');
    return {document_id: documentId, url: location.href, scope: selector || 'body', records};
  }
  globalThis.__ghostChanges = {revision: 11, build: globalThis.__ghostBuild, snapshot};
})();
