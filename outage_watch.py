"""Mass-impact event watch for NOWBRIEF. No browser, no login: runs on GitHub Actions.
Writes outage_watch_latest.json. Reddit/LinkedIn/X are NOT read here (they block datacenter IPs);
Claude cross-checks the top candidates in logged-in Chrome when Martin says "run nowbrief".
"""
import json, re, sys, time, datetime as dt, urllib.request, urllib.parse
import xml.etree.ElementTree as ET
from collections import defaultdict

UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120 Safari/537.36'}
KW = re.compile(r"\b(outage|outages|down|not working|offline|disruption|glitch|breach|hacked|data leak|ransomware|blackout|power cut|grid failure|crash|crashes|suspended|halted|shutdown|recall|strike|evacuat\w*|earthquake|explosion|collapse)\b", re.I)
STATUS = {
    'Cloudflare': 'https://www.cloudflarestatus.com/api/v2/summary.json',
    'GitHub': 'https://www.githubstatus.com/api/v2/summary.json',
    'OpenAI': 'https://status.openai.com/api/v2/summary.json',
    'Discord': 'https://discordstatus.com/api/v2/summary.json',
    'Zoom': 'https://status.zoom.us/api/v2/summary.json',
    'Slack-like Atlassian': 'https://status.atlassian.com/api/v2/summary.json',
    'Vercel': 'https://www.vercel-status.com/api/v2/summary.json',
    'Reddit': 'https://www.redditstatus.com/api/v2/summary.json',
    'Twilio': 'https://status.twilio.com/api/v2/summary.json',
    'Dropbox': 'https://status.dropbox.com/api/v2/summary.json',
    'Coinbase': 'https://status.coinbase.com/api/v2/summary.json',
    'Netlify': 'https://www.netlifystatus.com/api/v2/summary.json',
}
GEOS = ['US', 'IN', 'GB', 'KE', 'NG', 'AU']
NEWS_QUERIES = ['outage', 'down for users', 'not working users report', 'data breach', 'service disruption', 'power outage', 'app down', 'bank outage', 'network outage']


def get(url, timeout=25):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout).read()


def safe(fn, *a):
    try:
        return fn(*a)
    except Exception as e:
        print('WARN', fn.__name__, a[:1], str(e)[:80], file=sys.stderr)
        return []


def trends(geo):
    root = ET.fromstring(get(f'https://trends.google.com/trending/rss?geo={geo}'))
    ns = {'ht': 'https://trends.google.com/trending/rss'}
    out = []
    for it in root.iter('item'):
        title = it.findtext('title')
        traffic = it.findtext('ht:approx_traffic', namespaces=ns) or ''
        heads = [(n.findtext('ht:news_item_title', namespaces=ns), n.findtext('ht:news_item_source', namespaces=ns)) for n in it.findall('ht:news_item', ns)]
        out.append(dict(geo=geo, term=title, traffic=traffic, news=[h for h in heads if h[0]]))
    return out


def news(q):
    url = 'https://news.google.com/rss/search?q=' + urllib.parse.quote(q + ' when:12h') + '&hl=en-US&gl=US&ceid=US:en'
    root = ET.fromstring(get(url))
    out = []
    for it in root.iter('item'):
        src = it.find('source')
        out.append(dict(q=q, title=it.findtext('title'), src=src.text if src is not None else '', link=it.findtext('link'), pub=it.findtext('pubDate')))
    return out[:25]


def status(name, url):
    d = json.loads(get(url, 15))
    inc = [dict(name=i['name'], impact=i.get('impact'), status=i.get('status')) for i in d.get('incidents', [])]
    return dict(service=name, indicator=d['status']['indicator'], desc=d['status']['description'], incidents=inc)


def hn():
    since = int(time.time()) - 6 * 3600
    url = 'https://hn.algolia.com/api/v1/search_by_date?tags=story&hitsPerPage=40&numericFilters=' + urllib.parse.quote(f'created_at_i>{since},points>15')
    d = json.loads(get(url))
    return [dict(title=h['title'], points=h['points'], comments=h['num_comments'], id=h['objectID']) for h in d['hits'] if KW.search(h['title'] or '')]


def norm(t):
    t = re.sub(r'\s+-\s+[^-]+$', '', t or '')
    w = [x for x in re.findall(r'[a-z0-9]+', t.lower()) if len(x) > 3 and x not in ('down', 'outage', 'users', 'report', 'reports', 'after', 'amid', 'this', 'that', 'with', 'from', 'what', 'know', 'about', 'says', 'back', 'live', 'updates')]
    return set(w)


def cluster(items):
    clusters = []
    for it in items:
        ws = norm(it['title'])
        if len(ws) < 2:
            continue
        for c in clusters:
            if len(ws & c['words']) >= 2 and len(ws & c['words']) / min(len(ws), len(c['words'])) >= 0.4:
                c['items'].append(it); c['words'] |= ws; break
        else:
            clusters.append(dict(words=set(ws), items=[it]))
    out = []
    for c in clusters:
        srcs = {i['src'] for i in c['items'] if i['src']}
        if len(srcs) >= 2:
            out.append(dict(score=len(srcs), outlets=sorted(srcs)[:8], headline=c['items'][0]['title'], link=c['items'][0]['link'], pub=c['items'][0]['pub'], keywords=sorted(c['words'])[:8]))
    return sorted(out, key=lambda x: -x['score'])


def main():
    items = []
    for q in NEWS_QUERIES:
        items += safe(news, q); time.sleep(2)
    clusters = cluster(items)
    trend_hits = []
    for g in GEOS:
        for t in safe(trends, g):
            blob = t['term'] + ' ' + ' '.join(h[0] for h in t['news'])
            if KW.search(blob):
                trend_hits.append(t)
    stat = [s for s in (safe(status, n, u) for n, u in STATUS.items()) if s]
    stat_bad = [s for s in stat if s['indicator'] != 'none' or s['incidents']]
    res = dict(generated=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
               note='Candidates only. Cross-check in Reddit/LinkedIn/X (logged-in Chrome) and 2+ news/tracker sources before writing.',
               news_clusters=clusters[:15], google_trends_flagged=trend_hits[:20], status_pages_degraded=stat_bad,
               hackernews=safe(hn)[:10], status_pages_checked=len(stat))
    json.dump(res, open('outage_watch_latest.json', 'w', encoding='utf8'), indent=1, ensure_ascii=False)
    print('clusters', len(clusters), 'trend_hits', len(trend_hits), 'status_bad', len(stat_bad), 'hn', len(res['hackernews']))
    for c in clusters[:8]:
        print(c['score'], c['headline'][:90])


main()
