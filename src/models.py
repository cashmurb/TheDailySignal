from dataclasses import dataclass, field
from html.parser import HTMLParser
from datetime import datetime, timezone


class TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def plain_text(value):
    parser = TextExtractor()
    parser.feed(value or '')
    return ' '.join(' '.join(parser.parts).split())


@dataclass
class Article:
    title: str
    url: str
    source: str
    topic: str
    content_type: str
    published_at: str | None = None
    description: str = ''
    identifiers: dict = field(default_factory=dict)
    discovered_via: str = ''
    stream: str = 'daily'
    collected_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
