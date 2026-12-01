"""Offline portfolio adaptation of a Selenium availability monitor.
No hotel access, reservations or external notifications are performed.
"""
from html.parser import HTMLParser
from pathlib import Path

class AvailabilityParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.available = False
        self.blocked = False

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        classes = set((attributes.get('class') or '').split())
        # Restrict detection to the booking button, not other similarly colored elements.
        if 'no-room' in classes:
            self.blocked = True
        if tag == 'button' and 'booking-button' in classes:
            self.available = (attributes.get('data-status') == 'available'
                              and 'disabled' not in attributes)


def is_available(html):
    parser = AvailabilityParser()
    parser.feed(html)
    return parser.available and not parser.blocked


def replay(snapshots):
    previous = False
    for path in snapshots:
        current = is_available(path.read_text(encoding='utf-8'))
        print(f'{path.name}: {"空きあり" if current else "空きなし"}')
        if current and not previous:
            print('  [通知デモ] 空き枠を検知しました。')
        previous = current


if __name__ == '__main__':
    replay(sorted(Path(__file__).with_name('fixtures').glob('*.html')))
