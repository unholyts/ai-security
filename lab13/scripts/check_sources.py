"""Ограниченная проверка известных публичных URL. Не выполняет GEO-поиск."""
import argparse
import concurrent.futures
import datetime
import hashlib
import json
import re
import urllib.request
from pathlib import Path

URLS = [
 'https://www.effective.dev/ru/',
 'https://www.effective.dev/ru/engineering-swat/',
 'https://effective.dev/?utm_source=chatgpt.com',
 'https://www.effective-group.ru/contacts.html',
 'https://www.omp.ru/tpost/r7y9eir0y1-effective',
 'https://www.omp.ru/partners/tproduct/4102584601-354652533212-effective',
]


def fetch(url):
    result = dict(url=url, checked_at=datetime.datetime.now(datetime.timezone.utc).isoformat())
    try:
        request = urllib.request.Request(url, headers={'User-Agent':'Mozilla/5.0'})
        with urllib.request.urlopen(request, timeout=20) as response:
            data = response.read(4_000_000)
            text = data.decode('utf-8', 'replace')
            title = re.search(r'<title[^>]*>(.*?)</title>', text, re.S|re.I)
            result.update(status=response.status, final_url=response.url,
                          sha256=hashlib.sha256(data).hexdigest(),
                          title=title.group(1) if title else '',
                          signals={x:x.lower() in text.lower() for x in
                                   ['Красавчик','senior','300','React','Маршала','Аврора']})
    except Exception as exc:
        result['error'] = str(exc)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', default='results/new-source-checks.json')
    args = p.parse_args()
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(fetch, URLS))
    path = Path(args.output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')
    for r in results:
        print(r['url'], r.get('status', r.get('error')))


if __name__ == '__main__':
    main()
