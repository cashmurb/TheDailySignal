import unittest
from src.ingest import pubmed, arxiv
from src.models import plain_text


class CollectorTests(unittest.TestCase):
    def test_pubmed(self):
        data = b'''<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>123</PMID><Article><ArticleTitle>A <i>neural</i> study</ArticleTitle><Abstract><AbstractText>Results here.</AbstractText></Abstract><Journal><Title>Test Journal</Title></Journal></Article></MedlineCitation><PubmedData><ArticleIdList><ArticleId IdType="doi">10.1/test</ArticleId></ArticleIdList></PubmedData></PubmedArticle></PubmedArticleSet>'''
        item = pubmed.parse_articles(data, 'neurotechnology', 'test')[0]
        self.assertEqual(item.title, 'A neural study')
        self.assertEqual(item.identifiers['doi'], '10.1/test')
        self.assertEqual(item.description, 'Results here.')
        self.assertIsNone(item.published_at)

    def test_arxiv(self):
        data = b'''<feed xmlns="http://www.w3.org/2005/Atom" xmlns:o="http://a9.com/-/spec/opensearch/1.1/"><o:totalResults>4</o:totalResults><entry><id>http://arxiv.org/abs/1234.5678v1</id><title>Test paper</title><summary>Test abstract</summary></entry></feed>'''
        items, count = arxiv.parse_articles(data, 'ai_ml', 'test')
        self.assertEqual(count, 4)
        self.assertEqual(items[0].identifiers['arxiv'], '1234.5678v1')
        self.assertEqual(items[0].url, 'https://arxiv.org/abs/1234.5678v1')

    def test_html(self):
        self.assertEqual(plain_text('<p>Hello &amp; world</p>'), 'Hello & world')
