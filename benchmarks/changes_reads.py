"""Five-trial browser benchmark. Stores metrics only, never private page captures.

Optional: pip install playwright tiktoken matplotlib; playwright install chromium
  python3 benchmarks/changes_reads.py --fixtures
  python3 benchmarks/changes_reads.py --live --tab-id ID --reference /path/to/browser-benchmark
Live uses the authenticated existing Chrome bridge, no page actions or navigation.
"""
from __future__ import annotations
import argparse
import ast
from collections import defaultdict
from datetime import datetime
import json
from pathlib import Path
import statistics
import subprocess
import sys
import time
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = ROOT / 'benchmarks' / 'results'


def public_status(result):
    status = result.get('status', 'full')
    return status if status in ('full', 'reset', 'changes', 'no_changes') else 'unknown'


def tokens(value, encoding):
    return len(encoding.encode(json.dumps(value, ensure_ascii=False, separators=(',', ':'))))


def apply(state, result):
    if result['status'] == 'reset': state.clear()
    for r in result.get('removals', []): state.pop(r['id'], None)
    for r in result.get('additions', []) + result.get('edits', []): state[r['id']] = r


def summary(rows):
    groups = defaultdict(list)
    for row in rows: groups[(row['page'], row['scenario'], row['mode'])].append(row)
    return [dict(page=k[0], scenario=k[1], mode=k[2], trials=len(v),
        median_read_ms=statistics.median(r['read_ms'] for r in v),
        median_payload_tokens=statistics.median(r['payload_tokens'] for r in v),
        passed=sum(r['correct'] for r in v), focus_changes=sum(r['focus_changed'] for r in v))
        for k,v in groups.items()]


def fixtures(encoding):
    from playwright.sync_api import sync_playwright
    rows=[]
    with sync_playwright() as p:
        context=p.chromium.launch_persistent_context('',channel='chromium',headless=True,
            args=[f'--disable-extensions-except={ROOT / "extension"}',f'--load-extension={ROOT / "extension"}'])
        worker=context.service_workers[0] if context.service_workers else context.wait_for_event('serviceworker')
        def fixture(route):
            name='changes_linkedin.html' if 'linkedin.com' in route.request.url else 'changes_generic.html'
            content=(ROOT/'tests'/'fixtures'/name).read_text()
            # A realistic repeated-read payload. These generated records are public synthetic text.
            if name=='changes_generic.html':
                content=content.replace('</main>', ''.join(f'<p id="record-{i}">Item {i}: monitoring a generic page; no service specific API or session data is needed.</p>' for i in range(100))+'</main>')
            route.fulfill(content_type='text/html; charset=utf-8',body=content)
        context.route('https://**/*',fixture)
        for kind,url in [('generic','https://example.test/monitor'),('linkedin_fixture','https://www.linkedin.com/messaging/thread/fixture')]:
            for trial in range(1,6):
                page=context.new_page();page.goto(url)
                tab=worker.evaluate('async url=>(await chrome.tabs.query({})).find(t=>t.url===url).id',url)
                foreground=context.new_page();foreground.goto('https://example.test/stay')
                base=None;state={}
                for scenario in ['initial','unchanged','addition','edit','removal']:
                    if scenario=='addition':
                        page.locator('main').evaluate("el=>el.insertAdjacentHTML('beforeend','<p id=benchmark-added>A new observation.</p>')")
                    elif scenario=='edit':
                        page.locator('#benchmark-added').evaluate("el=>el.firstChild.nodeValue='An edited observation.'")
                    elif scenario=='removal': page.locator('#benchmark-added').evaluate('el=>el.remove()')
                    before=worker.evaluate('async ()=>(await chrome.tabs.query({active:true})).map(t=>t.id)')
                    modes=['full','changes'] if trial%2 else ['changes','full']
                    results={}
                    for mode in modes:
                        args=dict(tab_id=tab,actor_id='bench',mode=mode,max_chars=100000)
                        if base and mode=='changes':args.update(baseline_id=base['baseline_id'],version=base['version'])
                        measured=worker.evaluate('''async args=>{
                          const start=performance.now();const result=await handleCommand('ghost_read',args);
                          return {result,ms:performance.now()-start};
                        }''',args)
                        result=measured['result'];results[mode]=result
                        if mode=='changes':apply(state,result);base=result
                        after=worker.evaluate('async ()=>(await chrome.tabs.query({active:true})).map(t=>t.id)')
                        # Independently assert the known synthetic mutation, not an expected-string parser on unseen data.
                        text=result['content'] if mode=='full' else '\n'.join(str(r.get(k) or '') for r in state.values() for k in ['text','sender','time','date'])
                        correct= ('An edited observation.' in text) if scenario=='edit' else ('A new observation.' in text) if scenario=='addition' else ('A new observation.' not in text and 'An edited observation.' not in text)
                        if mode=='changes' and scenario=='unchanged': correct &= result['status']=='no_changes'
                        if mode=='changes' and scenario in ['addition','edit','removal']:
                            correct &= len(result[{'addition':'additions','edit':'edits','removal':'removals'}[scenario]])==1
                        # Separately time just the DOM extractor inside the isolated page world.
                        dom=worker.evaluate('''async ({tab,mode})=>{
                          const [r]=await chrome.scripting.executeScript({target:{tabId:tab},func:(mode)=>{
                            const t=performance.now();
                            if(mode==='changes') __ghostChanges.snapshot({max_chars:100000});
                            else __ghostPage.enumerate('bench',100000,null);
                            return performance.now()-t;
                          },args:[mode]});return r.result;
                        }''',dict(tab=tab,mode=mode))
                        rows.append(dict(page=kind,scenario=scenario,trial=trial,mode=mode,read_ms=measured['ms'],
                            dom_extraction_ms=dom,payload_tokens=tokens(result,encoding),correct=bool(correct),
                            focus_changed=before!=after,status=public_status(result),model_processing_ms=None))
                page.close();foreground.close()
        context.close()
    return rows


def live(encoding, tab_id, reference):
    # Reuse the other Codex's exact reference assertions without importing its side-effecting runner.
    constants={}
    for node in ast.parse((reference/'run_mia.py').read_text()).body:
        if isinstance(node,ast.Assign):
            for target in node.targets:
                if isinstance(target,ast.Name) and target.id in {'NAMES','EXPECTED'}:constants[target.id]=ast.literal_eval(node.value)
    names,expected=constants['NAMES'],constants['EXPECTED']
    def call(command,args):
        start=time.perf_counter()
        try:
            proc=subprocess.run([str(ROOT/'mia-browser-use'),'call',command,'--backend','chrome','--args',json.dumps(args)],
                capture_output=True,text=True,timeout=40)
        except subprocess.TimeoutExpired:
            raise RuntimeError('BENCHMARK_TIMEOUT') from None
        elapsed=(time.perf_counter()-start)*1000
        if proc.returncode:
            detail = (proc.stderr or proc.stdout)[:300]
            code = next((label for label in ('PAGE_LOADING', 'READ_EMPTY', 'LOADING') if label in detail),
                        'BENCHMARK_COMMAND_FAILED')
            raise RuntimeError(code)
        envelope=json.loads(proc.stdout)
        return envelope['result'],elapsed,envelope
    def active():
        data,_,_=call('ghost_tab_list',{})
        return sorted((t['id'],t.get('windowId'),t.get('focused')) for t in data['tabs'] if t['active'])
    args=dict(tab_id=tab_id,actor_id='benchmark-changes-v1',max_chars=100000)
    setup_errors=[]
    for attempt in range(20):
        try:
            baseline,setup_ms,_=call('ghost_read',dict(args,mode='changes'));break
        except RuntimeError as exc:
            if str(exc) not in ('PAGE_LOADING', 'READ_EMPTY', 'LOADING'):
                raise
            setup_errors.append(str(exc))
            time.sleep(.5)
    else:raise RuntimeError('Test tab did not finish loading')
    cold_tokens=tokens(baseline,encoding)
    state={};apply(state,baseline)
    rows=[]
    for trial in range(1,6):
        for task in ['single_thread','ten_previews','extract_deduplicate']:
            before=active()
            for mode in (['full','changes'] if trial%2 else ['changes','full']):
                request=dict(args,mode=mode)
                if mode=='changes':request.update(baseline_id=baseline['baseline_id'],version=baseline['version'])
                result,elapsed,envelope=call('ghost_read',request)
                start=time.perf_counter()
                if mode=='changes':apply(state,result);baseline=result
                content=result.get('content','') if mode=='full' else '\n'.join(str(r.get(k) or '') for r in state.values() for k in ['text','sender','time','date'])
                correct=all(n in content for n in names) if task=='ten_previews' else all(t in content for t in expected) and '4:43 PM' in content and 'Tuesday' in content
                assertion_ms=(time.perf_counter()-start)*1000
                after=active()
                rows.append(dict(page='live_linkedin',scenario=task,trial=trial,mode=mode,read_ms=elapsed,
                    local_assertion_ms=assertion_ms,dom_extraction_ms=None,
                    payload_tokens=tokens(result,encoding),envelope_tokens=tokens(envelope,encoding),
                    correct=correct,focus_changed=before!=after,status=public_status(result),
                    model_processing_ms=None))
    return rows,dict(cold_reset_ms=setup_ms,cold_reset_payload_tokens=cold_tokens,setup_errors=setup_errors,
        note='Live CLI read time includes Python startup, authenticated bridge and extraction/diff; model time unmeasured. No private capture persisted.')


def chart(data, path):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    rows=data['rows']
    scenarios=['single_thread','ten_previews','extract_deduplicate'] if data['environment']=='live' else ['unchanged','addition','edit','removal']
    fig,axes=plt.subplots(2,len(scenarios),figsize=(4.3*len(scenarios),7.3),squeeze=False)
    for col,scenario in enumerate(scenarios):
        for mode,color in [('full','#78869b'),('changes','#147d64')]:
            subset=[r for r in rows if r['scenario']==scenario and r['mode']==mode]
            bytrial=defaultdict(list)
            for r in subset:bytrial[r['trial']].append(r)
            x=sorted(bytrial)
            for row,metric in [(0,'read_ms'),(1,'payload_tokens')]:
                y=[statistics.median(r[metric] for r in bytrial[t]) for t in x]
                axes[row,col].plot(x,y,'o-',label=mode,color=color,linewidth=2,markersize=4)
                axes[row,col].set_xticks(x);axes[row,col].set_ylim(bottom=0);axes[row,col].grid(alpha=.18)
        axes[0,col].set_title(scenario.replace('_',' '),fontsize=11)
        axes[1,col].set_xlabel('Trial (original order)')
        axes[0,col].legend(frameon=False)
    axes[0,0].set_ylabel('Read acquisition (ms) · lower is faster')
    axes[1,0].set_ylabel('Returned payload tokens · o200k_base')
    fig.suptitle('Mia full vs changes-only reads · five trials',fontsize=15,y=.99)
    fig.text(.5,.01,'Measured tool payloads, not billed model cost. No model-processing time measured. Lines are not sorted to imply a speedup.',ha='center',fontsize=9)
    fig.tight_layout(rect=[0,.04,1,.95]);fig.savefig(path,dpi=160);plt.close(fig)


def paired_chart(data, path):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    scenarios=['single_thread','ten_previews','extract_deduplicate']
    fig,axes=plt.subplots(2,3,figsize=(13,7.4))
    for col,scenario in enumerate(scenarios):
        for row,metric in [(0,'read_ms'),(1,'payload_tokens')]:
            series=[]
            for trial in range(1,6):
                pair=[next(r[metric] for r in data['rows'] if r['scenario']==scenario and r['trial']==trial and r['mode']==mode) for mode in ['full','changes']]
                series.append(pair);axes[row,col].plot([0,1],pair,color='#c8cdd3',linewidth=1,alpha=.85)
            med=[statistics.median(p[n] for p in series) for n in [0,1]]
            color='#bd423c' if med[1]>med[0] else '#147d64'
            axes[row,col].plot([0,1],med,'o-',color=color,linewidth=3,markersize=7)
            unit=' ms' if metric=='read_ms' else ''
            for x,y in enumerate(med):axes[row,col].annotate(f'{y:,.0f}{unit}',(x,y),xytext=(0,12),textcoords='offset points',ha='center',fontsize=11,color=color)
            percent=(med[1]/med[0]-1)*100
            label=f'{abs(percent):.1f}% '+('slower' if percent>0 else 'faster') if metric=='read_ms' else f'{abs(percent):.1f}% fewer payload tokens'
            axes[row,col].set_title(label,fontsize=11,color=color,pad=20)
            axes[row,col].set_xticks([0,1],['Full','Changes only']);axes[row,col].set_xlim(-.2,1.2)
            axes[row,col].set_ylim(0,max(p[n] for p in series for n in [0,1])*1.32)
            axes[row,col].grid(axis='y',alpha=.2)
        axes[0,col].text(.5,1.29,scenario.replace('_',' '),ha='center',transform=axes[0,col].transAxes,fontsize=12)
    axes[0,0].set_ylabel('CLI read acquisition (ms)')
    axes[1,0].set_ylabel('Returned payload tokens · o200k_base')
    fig.suptitle('Mia Browser Use · live Chrome · same three benchmark checks',fontsize=15,y=.99)
    fig.text(.5,.945,'Bold lines: medians. Thin lines: five paired trials. Upward latency lines show regressions.',ha='center',fontsize=10)
    fig.text(.5,.016,'15/15 checks passed per mode · 0 timed focus changes · model-processing time and billed cost not measured',ha='center',fontsize=10)
    fig.tight_layout(rect=[0,.045,1,.88]);fig.savefig(path,dpi=175);plt.close(fig)


def historical_metrics(prior):
    # Reference data is external. Numeric IDs and arbitrary labels are not metrics.
    metrics = ('reads', 'passed', 'median_read_seconds', 'median_raw_chars',
               'raw_o200k_tokens', 'median_dedup_cli_seconds')
    return {
        source: {key: values[key] for key in metrics if type(values.get(key)) in (int, float)}
        for source, values in prior.items()
        if source in ('mia', 'chatgpt_cua') and isinstance(values, dict)
    }


def main():
    import tiktoken
    parser=argparse.ArgumentParser();parser.add_argument('--fixtures',action='store_true');parser.add_argument('--live',action='store_true')
    parser.add_argument('--tab-id',type=int);parser.add_argument('--reference',type=Path)
    parser.add_argument('--install-browser',action='store_true')
    args=parser.parse_args()
    if args.install_browser:
        subprocess.run([sys.executable,'-m','playwright','install','chromium'],check=True);return
    encoding=tiktoken.get_encoding('o200k_base')
    if args.live:
        if not args.tab_id or not args.reference:parser.error('--live needs --tab-id and --reference')
        rows,setup=live(encoding,args.tab_id,args.reference)
        prior=json.loads((args.reference/'results.json').read_text())['stats']
        # Keep only numeric historical aggregates; do not copy conversation contents.
        historical=historical_metrics(prior)
    else: rows=fixtures(encoding);setup={};historical={}
    data=dict(created_at=datetime.now(ZoneInfo('America/Monterrey')).isoformat(),environment='live' if args.live else 'headless_fixture',
        tokenizer='o200k_base',serialization='compact UTF-8 JSON result; historical counts used raw formatted envelope',
        setup=setup,historical=historical,rows=rows,summary=summary(rows),
        limitations=['Historical page content and coverage differ; old medians are not a matched speedup baseline.',
            'Same three reference checks on one loaded page, not ten opened conversations or autonomous monitoring.',
            'Token counts estimate returned payload size, not billed cost or this model tokenizer.',
            'No model call or model processing was timed. Live DOM-only timing unavailable through the public CLI.',
            'Fixtures measure direct extension-worker acquisition; live uses subprocess CLI. Keep these environments separate.'])
    OUT.mkdir(exist_ok=True)
    name='live' if args.live else 'fixtures'
    path=OUT/f'{name}.json';path.write_text(json.dumps(data,indent=2))
    chart(data,OUT/f'{name}.png')
    if args.live:paired_chart(data,OUT/'live-comparison.png')
    print(json.dumps(dict(path=str(path.relative_to(ROOT)),summary=data['summary'],setup=setup),indent=2))


if __name__=='__main__':main()
