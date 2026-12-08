import time
import requests


class Client:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers['User-Agent'] = 'TheDailySignal/0.1 (personal research reader)'
        self.last_request = {}

    def get(self, url, params=None, service='rss', interval=0):
        elapsed = time.monotonic() - self.last_request.get(service, 0)
        time.sleep(max(0, interval - elapsed))
        try:
            response = self.session.get(url, params=params, timeout=(10, 25))
            response.raise_for_status()
            return response.content
        finally:
            self.last_request[service] = time.monotonic()
