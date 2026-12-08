import json
import xml.etree.ElementTree as ET
from src.models import Article

BASE = 'https://eutils.ncbi.nlm.nih.gov/entrez/eutils/'


def text(node):
    return ' '.join(''.join(node.itertext()).split()) if node is not None else ''


def parse_articles(data, topic, query_name):
    root = ET.fromstring(data)
    if root.find('.//ERROR') is not None:
        raise ValueError('PubMed returned an XML error')
    articles = []
    for record in root.findall('PubmedArticle'):
        citation = record.find('MedlineCitation')
        if citation is None:
            continue
        pmid = citation.findtext('PMID')
        article = citation.find('Article')
        if article is None or not pmid:
            continue
        title = text(article.find('ArticleTitle'))
        if not title:
            continue
        abstract = ' '.join(text(x) for x in article.findall('Abstract/AbstractText'))
        ids = {'pmid': pmid}
        for node in record.findall('PubmedData/ArticleIdList/ArticleId'):
            if node.get('IdType') == 'doi' and node.text:
                ids['doi'] = node.text
        date = article.find('ArticleDate')
        published = None
        if date is not None and all(date.findtext(k) for k in ('Year', 'Month', 'Day')):
            published = '-'.join(date.findtext(k).zfill(2) for k in ('Year', 'Month', 'Day'))
        articles.append(Article(title, f'https://pubmed.ncbi.nlm.nih.gov/{pmid}/',
                                article.findtext('Journal/Title') or 'PubMed', topic,
                                'research_paper', published, abstract, ids, query_name))
    return articles


def collect(client, query, topic, query_name, days=7, limit=20):
    params = {'db': 'pubmed', 'term': query, 'datetype': 'edat', 'reldate': days,
              'retmode': 'json', 'retmax': limit, 'sort': 'pub date', 'tool': 'daily_signal'}
    result = json.loads(client.get(BASE + 'esearch.fcgi', params, 'pubmed', 0.5))['esearchresult']
    if result.get('errorlist'):
        raise ValueError(str(result['errorlist']))
    ids = result['idlist']
    if not ids:
        return [], int(result['count'])
    data = client.get(BASE + 'efetch.fcgi', {'db': 'pubmed', 'id': ','.join(ids),
                      'retmode': 'xml', 'tool': 'daily_signal'}, 'pubmed', 0.5)
    return parse_articles(data, topic, query_name), int(result['count'])
