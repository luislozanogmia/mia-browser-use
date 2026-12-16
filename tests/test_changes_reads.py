"""Real unpacked extension + synthetic rendered pages, never a live account.

Run: python3 -m pytest tests/test_changes_reads.py -q
Requires the optional playwright package and its Chromium installation.
"""
import importlib.util
import json
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'tests' / 'fixtures'


@pytest.fixture(scope='module')
def browser():
    pw = pytest.importorskip('playwright.sync_api')
    with pw.sync_playwright() as p:
        context = p.chromium.launch_persistent_context('', channel='chromium', headless=True,
            args=[f'--disable-extensions-except={ROOT / "extension"}', f'--load-extension={ROOT / "extension"}'])
        worker = context.service_workers[0] if context.service_workers else context.wait_for_event('serviceworker')
        # All HTTP(S) test documents come from fixtures; no LinkedIn account/API is contacted.
        context.route('https://**/*', lambda route: route.fulfill(content_type='text/html',
            body=(FIXTURES / ('changes_linkedin.html' if 'linkedin.com' in route.request.url else 'changes_generic.html')).read_text()))
        yield [context, worker]
        context.close()


@pytest.fixture
def tab(browser):
    context, worker = browser
    page = context.new_page()
    page.goto('https://example.test/monitor')
    tab_id = worker.evaluate('async url => (await chrome.tabs.query({})).find(t => t.url === url).id', page.url)
    # A different tab is active. The monitored tab must stay in the background.
    foreground = context.new_page()
    foreground.goto('https://example.test/foreground')
    foreground.locator('#focus').focus()
    yield page, worker, tab_id, foreground
    page.close()
    foreground.close()


def ready(tab):
    _, worker, tab_id, _ = tab
    worker.evaluate("""async id => {
      for (let n=0; n<100; n++) {
        if ((await chrome.tabs.get(id)).status === 'complete') return;
        await new Promise(r=>setTimeout(r,20));
      }
      throw new Error('test document did not finish loading');
    }""", tab_id)


def read(tab, previous=None, **options):
    _, worker, tab_id, _ = tab
    args = dict(mode='changes', tab_id=tab_id, actor_id='observer', max_chars=100000)
    args.update(options)
    if previous:
        args.update(baseline_id=previous['baseline_id'], version=previous['version'])
    return worker.evaluate('args => handleCommand("ghost_read", args)', args)


def test_full_unchanged_and_dom_mutations(tab):
    page, worker, tab_id, foreground = tab
    before = worker.evaluate('async () => (await chrome.tabs.query({active:true})).map(t => t.id)')
    full = worker.evaluate('args => handleCommand("ghost_read", args)', dict(tab_id=tab_id, actor_id='observer'))
    assert set(full) == {'url', 'title', 'content', 'snapshot'}
    assert 'All regions operational.' in full['content']
    first = read(tab)
    assert first['status'] == 'reset' and first['from_version'] is None
    assert not any('draft never' in r['text'] for r in first['additions'])
    same = read(tab, first)
    assert same['status'] == 'no_changes' and same['version'] == 1
    assert len(json.dumps(same)) < 180
    page.locator('#item-1').evaluate("el => el.firstChild.nodeValue = 'Reply: approved  exactly.\\nNext step.'")
    page.locator('#item-2').evaluate('el => el.remove()')
    page.locator('#feed').evaluate("el => el.insertAdjacentHTML('beforeend','<p id=reply-3>New reply received.</p>')")
    delta = read(tab, same)
    assert len(delta['edits']) == len(delta['additions']) == len(delta['removals']) == 1
    assert delta['edits'][0]['id'] == next(r['id'] for r in first['additions'] if 'First update' in r['text'])
    assert delta['edits'][0]['text'] == 'Reply: approved  exactly.\nNext step.'
    assert read(tab, delta)['status'] == 'no_changes'
    assert worker.evaluate('async () => (await chrome.tabs.query({active:true})).map(t => t.id)') == before
    assert foreground.locator('#focus').evaluate('el => el === document.activeElement')


def test_linkedin_exact_fields_and_exclusions(tab):
    page, _, _, _ = tab
    page.goto('https://www.linkedin.com/messaging/thread/fixture')
    ready(tab)
    first = read(tab)
    messages = [r for r in first['additions'] if r['kind'] == 'message']
    assert len(messages) == 3
    ana = messages[0]
    assert ana['text'] == 'Yes,  exactly.\nSecond line — café ☕'
    assert ana['sender'] == 'Ana Pérez' and ana['direction'] == 'incoming'
    assert ana['date'] == 'December 16, 2026' and ana['time'] == '9:05 AM'
    assert ana['datetime'] == '2026-12-16T09:05:00-06:00'
    assert messages[1]['direction'] == 'outgoing' and messages[2]['direction'] == 'unknown'
    assert all('React' not in r['text'] and 'Unsent' not in r['text'] for r in messages)
    assert next(r for r in first['additions'] if r['text'].startswith('You: I'))['kind'] == 'text'
    assert read(tab, first)['status'] == 'no_changes'
    page.locator('[data-event-urn="urn:li:msg:1"] .msg-s-event-listitem__body').evaluate("el => el.innerText='Edited  reply\\nExact line'")
    page.locator('[data-event-urn="urn:li:msg:2"]').evaluate('el => el.remove()')
    page.locator('#thread').evaluate("el => el.insertAdjacentHTML('beforeend', '<li class=\"msg-s-event-listitem msg-s-event-listitem--other\" data-event-urn=\"urn:li:msg:4\"><span class=msg-s-message-group__name>Ana Pérez</span><time>9:07 AM</time><p class=msg-s-event-listitem__body>New reply</p></li>')")
    delta = read(tab, first)
    assert delta['edits'][0]['id'] == ana['id']
    assert delta['edits'][0]['text'] == 'Edited  reply\nExact line'
    assert delta['additions'][0]['direction'] == 'incoming'
    assert len(delta['removals']) == 1


def test_navigation_reload_stale_and_worker_restart(tab):
    page, worker, _, _ = tab
    first = read(tab)
    page.reload()
    ready(tab)
    reset = read(tab, first)
    assert reset['status'] == 'reset' and reset['baseline_id'] != first['baseline_id']
    page.goto('https://example.test/other')
    ready(tab)
    navigated = read(tab, reset)
    assert navigated['status'] == 'reset' and not navigated['removals']
    missed = read(tab, first)
    assert missed['reset_reason'] == 'baseline_mismatch'
    assert not missed['removals']
    worker.evaluate('changesStore.entries.clear()') # Same loss of memory as MV3 worker restart.
    recovered = read(tab, missed)
    assert recovered['status'] == 'reset' and recovered['reset_reason'] == 'baseline_unavailable'
    assert read(tab, recovered)['status'] == 'no_changes'


def test_actors_scopes_and_concurrent_requests(tab):
    page, worker, tab_id, _ = tab
    a = read(tab)
    b = read(tab, actor_id='second')
    assert a['baseline_id'] != b['baseline_id']
    page.locator('#stable').evaluate("el => el.firstChild.nodeValue='Changed'")
    results = worker.evaluate('args => Promise.all(args.map(a => handleCommand("ghost_read", a)))', [
        dict(tab_id=tab_id, mode='changes', max_chars=100000, actor_id='observer', baseline_id=a['baseline_id'], version=1),
        dict(tab_id=tab_id, mode='changes', max_chars=100000, actor_id='second', baseline_id=b['baseline_id'], version=1)])
    assert all(len(r['edits']) == 1 for r in results)
    selected = read(tab, selector='#feed')
    assert selected['baseline_id'] not in {a['baseline_id'], b['baseline_id']}
    simultaneous = worker.evaluate('args => Promise.all([handleCommand("ghost_read", args), handleCommand("ghost_read", args)])',
        dict(tab_id=tab_id, mode='changes', max_chars=100000, actor_id='observer', baseline_id=results[0]['baseline_id'], version=1))
    assert simultaneous[0]['status'] == 'reset' # stale token: neither silently skips an update
    assert simultaneous[1]['status'] == 'reset'


def test_errors_never_advance_baseline(tab):
    page, worker, tab_id, _ = tab
    first = read(tab)
    for setup, cleanup, code in [
        ("document.body.setAttribute('aria-busy','true')", "document.body.removeAttribute('aria-busy')", 'PAGE_LOADING'),
        ("document.body.style.display='none'", "document.body.style.display=''", 'SCOPE_HIDDEN')]:
        page.evaluate(setup)
        with pytest.raises(Exception, match=code): read(tab, first)
        page.evaluate(cleanup)
        assert read(tab, first)['status'] == 'no_changes'
    for options, code in [({'selector':'#missing'},'SCOPE_NOT_FOUND'), ({'max_chars':1},'READ_TOO_LARGE'), ({'selector':'['},'INVALID_SELECTOR')]:
        with pytest.raises(Exception, match=code): read(tab, first, **options)
    # Simulate denied host permission at the actual injection boundary.
    worker.evaluate("() => {globalThis.originalExecute = chrome.scripting.executeScript; chrome.scripting.executeScript = async () => {throw new Error('Cannot access contents of url; permission denied')};}")
    try:
        with pytest.raises(Exception, match='permission denied'): read(tab, first)
    finally:
        worker.evaluate('() => {chrome.scripting.executeScript = originalExecute;}')
    assert read(tab, first)['status'] == 'no_changes'
    with pytest.raises(Exception, match='TAB_REQUIRED'):
        worker.evaluate('() => handleCommand("ghost_read", {mode:"changes"})')


def test_store_bounds_hashes_ttl_and_inflight_navigation(browser):
    _, worker = browser
    result = worker.evaluate('''async () => {
      let clock = 0;
      const s = new GhostChangesStore({maxEntries:2, maxBytes:2000, ttl:10, now:()=>clock});
      const snap = {document_id:'doc', url:'https://example.test', scope:'body', records:[{id:'x',text:'sensitive unique page text'}]};
      const a = await s.update('a',1,snap,{});
      await s.update('b',2,snap,{}); await s.update('c',3,snap,{});
      const bounded = s.entries.size===2 && !s.entries.has('a');
      const privateTextAbsent = !JSON.stringify([...s.entries.values()].map(e=>[...e.digests])).includes('sensitive');
      clock=11; s.prune();
      const expired = s.entries.size===0;
      let release;
      const task = s.read('a',1,()=>new Promise(r=>release=r),{});
      await new Promise(r=>setTimeout(r,0)); s.invalidateTab(1); release(snap);
      let cancelled=false; try{await task;}catch(e){cancelled=e.message.startsWith('TAB_NAVIGATED');}
      return {bounded,privateTextAbsent,expired,cancelled,retained:s.entries.size};
    }''')
    assert result == dict(bounded=True, privateTextAbsent=True, expired=True, cancelled=True, retained=0)


def test_hermes_capability_gate_preserves_full_reads():
    from in_app_browser_transport import InAppBrowserTransport, InAppBrowserCommandError
    transport = InAppBrowserTransport(token='test-token-that-is-long-enough-0123456789')
    with patch.object(transport, '_send_request', return_value={'content':'full text'}) as send:
        assert transport.call('read', {}) == {'content':'full text'}
        assert send.call_count == 1
        with pytest.raises(InAppBrowserCommandError, match='read_changes_v1'):
            transport.call('read', {'mode':'changes'})
        assert send.call_count == 2 # Only status, never a legacy read.
    with patch.object(transport, '_send_request', side_effect=[{'capabilities':['read_changes_v1']}, {'content':'wrong'}]):
        with pytest.raises(InAppBrowserCommandError, match='full read'):
            transport.call('read', {'mode':'changes'})
    result = {'mode':'changes', 'status':'no_changes', 'baseline_id':'id', 'version':1}
    with patch.object(transport, '_send_request', side_effect=[{'capabilities':['read_changes_v1']}, result]):
        assert transport.call('read', {'mode':'changes'}) == result


def test_order_weak_ids_duplicate_ids_shadow_and_frames(tab):
    page, _, _, _ = tab
    page.locator('#feed').evaluate("""el => {
      el.insertAdjacentHTML('beforeend', '<p class=weak>Weak identity</p><p id=duplicate>Duplicate one</p><p id=duplicate>Duplicate two</p><div id=shadow></div><iframe id=frame srcdoc="<p id=frame-text>Frame text</p>"></iframe>');
      el.querySelector('#shadow').attachShadow({mode:'open'}).innerHTML='<p id=shadow-text>Shadow text</p>';
    }""")
    page.frame_locator('#frame').locator('#frame-text').wait_for()
    first = read(tab, selector='#feed')
    assert {'Frame text', 'Shadow text', 'Weak identity'} <= {r['text'] for r in first['additions']}
    weak_id = next(r['id'] for r in first['additions'] if r['text'] == 'Weak identity')
    page.locator('.weak').evaluate('el => el.parentNode.prepend(el)')
    moved = read(tab, first, selector='#feed')
    assert moved['status'] == 'changes' and moved['positions'][0] == {'id':weak_id,'after_id':None}
    assert not moved['edits'] and not moved['removals']
    page.locator('#duplicate').first.evaluate('el => el.remove()')
    delta = read(tab, moved, selector='#feed')
    assert len(delta['removals']) == 1 and not delta['edits']
    page.locator('#feed').evaluate("el => {el.innerHTML='';}")
    with pytest.raises(Exception, match='READ_EMPTY'): read(tab, delta, selector='#feed')


def test_missed_update_recovery_and_tab_isolation(tab, browser):
    page, worker, tab_id, _ = tab
    first = read(tab)
    page.locator('#stable').evaluate("el => el.firstChild.nodeValue='Intermediate edit'")
    discarded_response = read(tab, first)
    assert discarded_response['version'] == first['version'] + 1
    recovery = read(tab, first) # Client did not receive the edit acknowledgement.
    assert recovery['status'] == 'reset' and recovery['reset_reason'] == 'baseline_mismatch'
    context, _ = browser
    other = context.new_page()
    try:
        other.goto('https://example.test/isolation')
        other_id = worker.evaluate('async url => (await chrome.tabs.query({})).find(t=>t.url===url).id', other.url)
        response = worker.evaluate('args=>handleCommand("ghost_read",args)', dict(mode='changes',tab_id=other_id,actor_id='observer',max_chars=100000))
        assert response['baseline_id'] != recovery['baseline_id']
    finally: other.close()
    assert read(tab, recovery)['status'] == 'no_changes'


def test_legacy_chrome_rejects_silent_full_response():
    from ghost_cli import BrowserClient
    client = BrowserClient(backend='chrome')
    class Legacy:
        def call(self, *args): return {'content':'legacy full response'}
    client.transport = Legacy()
    assert client.call('ghost_read', {})['content'] == 'legacy full response'
    with pytest.raises(ValueError, match='UNSUPPORTED_CAPABILITY'):
        client.call('ghost_read', {'mode':'changes','tab_id':1})


def test_svg_and_css_transforms_do_not_corrupt_exact_messages(tab):
    page, _, _, _ = tab
    page.goto('https://www.linkedin.com/messaging/thread/fixture')
    ready(tab)
    page.locator('#thread').evaluate("""el => {
      el.insertAdjacentHTML('afterbegin','<svg width="60" height="30"><text x="0" y="20">SVG text</text></svg>');
      el.querySelector('.msg-s-message-list__time-heading').style.textTransform='uppercase';
      el.querySelector('.msg-s-message-list__time-heading').setAttribute('aria-hidden','true');
      el.querySelector('.msg-s-event-listitem__body').style.textTransform='uppercase';
      el.querySelector('.msg-s-event-listitem').insertAdjacentHTML('afterbegin','<a class=msg-s-event-listitem__link>Avatar control</a>');
      el.insertAdjacentHTML('beforeend','<li class=msg-s-message-list__event><div class=msg-s-event__content><p>Shared post</p><button>React to shared post</button></div></li>');
    }""")
    response = read(tab)
    messages = [x for x in response['additions'] if x['kind']=='message']
    assert messages[0]['sender']=='Ana Pérez' # Prefer sender name over avatar control.
    assert messages[0]['text']=='Yes,  exactly.\nSecond line — café ☕'
    assert messages[0]['date']=='December 16, 2026'
    assert len(messages)==3 and all('Shared post' not in x['text'] for x in messages)
    page.locator('.msg-s-event-listitem__body').first.evaluate("el=>el.insertAdjacentHTML('beforeend','<button>Reaction</button>')")
    with pytest.raises(Exception, match='MESSAGE_AMBIGUOUS'): read(tab,response)


def test_grouped_sender_and_time_inheritance(tab):
    page, _, _, _ = tab
    page.goto('https://www.linkedin.com/messaging/thread/fixture')
    ready(tab)
    page.locator('[data-event-urn="urn:li:msg:1"]').evaluate("""el=>el.insertAdjacentHTML('afterend',
        '<li class="msg-s-event-listitem msg-s-event-listitem--last-in-group" data-event-urn="continuation"><p class=msg-s-event-listitem__body>Same sender, another line.</p></li>')""")
    result=read(tab)
    continuation=next(r for r in result['additions'] if r['text']=='Same sender, another line.')
    assert continuation['sender']=='Ana Pérez' and continuation['time']=='9:05 AM'
    assert continuation['direction']=='incoming'


def test_browser_process_restart_clears_extension_baselines(tmp_path, browser):
    # Physical extension reinitialization through a browser restart. This avoids
    # the test build's unsupported self-reload/UI paths, documented in the report.
    profile=tmp_path/'profile'
    browser_type=browser[0].browser.browser_type
    def launch():
        context=browser_type.launch_persistent_context(str(profile),channel='chromium',headless=True,
            args=[f'--disable-extensions-except={ROOT / "extension"}',f'--load-extension={ROOT / "extension"}'])
        context.route('https://example.test/**',lambda route:route.fulfill(
            content_type='text/html; charset=utf-8',body=(FIXTURES/'changes_generic.html').read_text()))
        worker=context.service_workers[0] if context.service_workers else context.wait_for_event('serviceworker')
        return context,worker
    def open_tab(context,worker):
        page=context.new_page();page.goto('https://example.test/restart')
        tab_id=worker.evaluate('async url=>(await chrome.tabs.query({})).filter(t=>t.url===url).at(-1).id',page.url)
        return page,worker,tab_id,None
    context,worker=launch()
    try: baseline=read(open_tab(context,worker))
    finally:context.close()
    context,worker=launch()
    try:
        assert worker.evaluate('changesStore.entries.size')==0
        restarted=open_tab(context,worker)
        result=read(restarted,baseline)
        assert result['status']=='reset' and result['reset_reason']=='baseline_unavailable'
        assert result['baseline_id']!=baseline['baseline_id'] and not result['removals']
        assert read(restarted,result)['status']=='no_changes'
    finally:context.close()


@pytest.mark.parametrize('position,markup', [
    ('body', '<span aria-busy="true">Loading replacement</span>'),
    ('body', '<span role="progressbar">Loading replacement</span>'),
    ('item', '<span class="artdeco-loader">Loading metadata</span>'),
    ('item', '<span data-loading="true">Loading metadata</span>'),
])
def test_linkedin_nested_loading_preserves_baseline(tab, position, markup):
    """Consumed message subtrees must still reject loading without inventing edits."""
    page, _, _, _ = tab
    page.goto('https://www.linkedin.com/messaging/thread/fixture')
    ready(tab)
    baseline = read(tab)
    item = page.locator('[data-event-urn="urn:li:msg:1"]')
    target = item.locator('.msg-s-event-listitem__body') if position == 'body' else item
    target.evaluate('(el, markup) => el.insertAdjacentHTML("beforeend", markup)', markup)
    with pytest.raises(Exception, match='PAGE_LOADING'):
        read(tab, baseline)
    target.locator('span').last.evaluate('el => el.remove()')
    recovered = read(tab, baseline)
    assert recovered['status'] == 'no_changes'
    assert recovered['baseline_id'] == baseline['baseline_id']
    assert recovered['version'] == baseline['version']


def test_grouped_events_keep_each_message_and_report_later_edits(tab):
    page, _, _, _ = tab
    page.goto('https://www.linkedin.com/messaging/thread/fixture')
    ready(tab)
    first = read(tab, selector='#thread')
    messages = [r for r in first['additions'] if r['kind'] == 'message']
    assert len(messages) == 3
    page.locator('#thread').evaluate("""thread => {
        const group = document.createElement('div');
        group.className = 'msg-s-message-list__event';
        const items = thread.querySelectorAll('li');
        items[0].before(group);
        group.append(...items);
    }""")
    grouped = read(tab, first, selector='#thread')
    assert not grouped.get('removals')
    page.locator('li p').last.evaluate("el => el.textContent = 'Updated status'")
    edited = read(tab, grouped, selector='#thread')
    assert edited['status'] == 'changes'
    assert [(r['id'], r['text']) for r in edited['edits']] == [(messages[-1]['id'], 'Updated status')]
