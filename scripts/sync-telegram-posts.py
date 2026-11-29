from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen


CHANNEL = 'sergeylisowsky'
FIRST_POST_AFTER = 156
CHANNEL_URL = f'https://t.me/s/{CHANNEL}'
FEED = Path(__file__).resolve().parents[1] / 'telegram-feed.json'
SARATOV = timezone(timedelta(hours=4))


def excerpt(text, limit):
    return text if len(text) <= limit else text[:limit - 1].rsplit(' ', 1)[0] + '…'


class ChannelPage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.posts = {}
        self.depth = 0
        self.message_depth = None
        self.text_depth = None
        self.post_id = None
        self.date = None
        self.text = []
        self.text_fallback = None
        self.is_date_link = False

    def handle_starttag(self, tag, attributes):
        attributes = dict(attributes)
        classes = set(attributes.get('class', '').split())
        if tag == 'div':
            self.depth += 1
            if self.message_depth is None and 'tgme_widget_message' in classes:
                match = re.fullmatch(f'{CHANNEL}/([1-9][0-9]*)', attributes.get('data-post', ''))
                if match:
                    self.message_depth = self.depth
                    self.post_id = int(match.group(1))
                    self.date = None
                    self.text = []
                    self.text_fallback = 'Публикация в Telegram'
                    self.is_date_link = False
            elif self.message_depth is not None and 'tgme_widget_message_text' in classes:
                self.text_depth = self.depth

        if self.message_depth is None:
            return
        if tag == 'a' and 'tgme_widget_message_date' in classes:
            self.is_date_link = True
        if tag == 'time' and self.is_date_link and attributes.get('datetime'):
            self.date = datetime.fromisoformat(attributes['datetime']).astimezone(SARATOV)
        if tag == 'br' and self.text_depth is not None:
            self.text.append('\n')
        if tag == 'img' and self.text_depth is not None and attributes.get('alt'):
            self.text.append(attributes['alt'])
        if 'tgme_widget_message_photo_wrap' in classes:
            self.text_fallback = 'Фото в Telegram'
        elif 'tgme_widget_message_video' in classes:
            self.text_fallback = 'Видео в Telegram'

    def handle_endtag(self, tag):
        if tag == 'a':
            self.is_date_link = False
        if tag != 'div':
            return
        if self.depth == self.text_depth:
            self.text_depth = None
        if self.depth == self.message_depth:
            if self.date:
                paragraphs = [' '.join(line.split()) for line in ''.join(self.text).splitlines()]
                paragraphs = [line for line in paragraphs if line]
                title = excerpt(paragraphs[0], 88) if paragraphs else self.text_fallback
                body = ' '.join(paragraphs) if paragraphs else ''
                self.posts[self.post_id] = {
                    'id': self.post_id,
                    'title': title,
                    'date': self.date.strftime('%d.%m.%Y'),
                    'summary': excerpt(body, 300) if body != title else '',
                }
            self.message_depth = None
        self.depth -= 1

    def handle_data(self, data):
        if self.text_depth is not None:
            self.text.append(data)


def read_page(before=None):
    url = CHANNEL_URL if before is None else CHANNEL_URL + '?' + urlencode({'before': before})
    request = Request(url, headers={'User-Agent': 'FELIX channel catalog', 'Accept': 'text/html'})
    with urlopen(request, timeout=30) as response:
        html = response.read().decode('utf-8')
    parser = ChannelPage()
    parser.feed(html)
    parser.close()
    if not parser.posts:
        raise RuntimeError('Telegram preview returned no readable publications')
    return parser.posts


def sync():
    payload = json.loads(FEED.read_text(encoding='utf-8'))
    existing = {post['id']: post for post in payload['posts']}
    latest_known = max(existing, default=FIRST_POST_AFTER)
    page = read_page()
    newest = max(page)
    observed = {}
    while True:
        observed.update(page)
        oldest = min(page)
        if oldest <= latest_known:
            break
        page = read_page(before=oldest)
        if min(page) >= oldest:
            raise RuntimeError('Telegram pagination did not advance')

    # Keep older records outside the fetched range. In the fetched range,
    # the public channel listing is authoritative, including removed posts.
    updated = {key: post for key, post in existing.items() if not oldest <= key <= newest}
    updated.update({key: post for key, post in observed.items() if key > FIRST_POST_AFTER})
    result = {'schema': 1, 'posts': [updated[key] for key in sorted(updated, reverse=True)]}
    if result != payload:
        temporary = FEED.with_suffix('.tmp')
        temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        temporary.replace(FEED)
    print(f'Telegram public preview: latest={newest}, catalog={len(updated)} posts')


if __name__ == '__main__':
    sync()
