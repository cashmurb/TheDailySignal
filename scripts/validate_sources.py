import argparse, json, time, datetime as dt
from pathlib import Path
from html.parser import HTMLParser
from urllib.parse import urljoin
import requests, feedparser, yaml
ROOT=Path(__file__).resolve().parents[1]
class Discover(HTMLParser):
    def __init__(self): super().__init__(); self.links=[]
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=='link' and 'alternate' in a.get('rel','').split() and a.get('type') in ('application/rss+xml','application/atom+xml') and a.get('href'): self.links.append(a['href'])
def fetch(url,params=None):
    r=requests.get(url,params=params,timeout=20,headers={'User-Agent':'TheDailySignal/0.1 (personal feed validation)' }); r.raise_for_status(); return r

def feed(url):
    r=fetch(url); f=feedparser.parse(r.content)
    if not f.version or not f.entries: raise ValueError('No nonempty RSS/Atom feed detected')
    return {'url':r.url,'entries':len(f.entries),'sample_title':f.entries[0].get('title'),'parser_warning':bool(f.bozo)}
def pubmed(query):
    time.sleep(.5)
    j=fetch('https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi',{'db':'pubmed','term':query,'datetype':'edat','reldate':7,'retmode':'json','retmax':5,'tool':'daily_signal'}).json()['esearchresult']
    return {'count':int(j['count']),'sample_ids':j['idlist'],'warnings':j.get('warninglist',{}),'errors':j.get('errorlist',{})}
def arxiv(query):
    time.sleep(3.1)
    now=dt.datetime.now(dt.timezone.utc); start=now-dt.timedelta(days=7)
    query+=f' AND submittedDate:[{start:%Y%m%d%H%M} TO {now:%Y%m%d%H%M}]'
    r=fetch('https://export.arxiv.org/api/query',{'search_query':query,'max_results':5,'sortBy':'submittedDate','sortOrder':'descending'})
    f=feedparser.parse(r.content)
    if not f.version or any('api/errors' in x.get('id','') for x in f.entries): raise ValueError('Invalid arXiv response')
    return {'count':int(f.feed.get('opensearch_totalresults',0)),'sample_titles':[x.get('title') for x in f.entries]}
def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--offline',action='store_true'); args=ap.parse_args()
    sources=yaml.safe_load((ROOT/'config/sources.yaml').read_text())['sources']; queries=yaml.safe_load((ROOT/'config/queries.yaml').read_text())
    assert len(sources)==34 and len({s['id'] for s in sources})==34
    if args.offline: print('Registry structure OK: 34 unique sources; 11 discovery queries. No network tests performed.'); return
    report=[]
    def run(name,fn):
        try: result=fn(); report.append({'name':name,'status':'response_received','result':result})
        except Exception as e: report.append({'name':name,'status':'failed','error':str(e)})
        print(name,report[-1]['status'],flush=True)
    for s in sources:
        m=s['method']
        if s.get('feed_url'): run(s['name'],lambda:feed(s['feed_url']))
        elif m=='discover':
            def discover():
                r=fetch(s['url']); h=Discover(); h.feed(r.text); return {'candidate_feeds':[urljoin(r.url,x) for x in h.links], 'note':'Candidates only; manually select and validate feed.'}
            run(s['name'],discover)
        elif m=='pubmed_journal': run(s['name'],lambda:pubmed(s['query']))
        elif m not in ('pubmed','arxiv'): report.append({'name':s['name'],'status':'adapter_pending'})
    for k,v in queries['pubmed'].items():run('pubmed:'+k,lambda:pubmed(v))
    for k,v in queries['arxiv'].items():run('arxiv:'+k,lambda:arxiv(v))
    out=ROOT/'validation_report.json'; out.write_text(json.dumps(report,indent=2)); print(out)
if __name__=='__main__':main()
