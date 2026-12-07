import requests
from bs4 import BeautifulSoup
from datetime import datetime
import json
from unidecode import unidecode
from utils import get_start_and_end_dates, clean_text
import os
import argparse
import time
import re
from urllib.parse import urljoin


DEBATES_URL = 'https://www.theyworkforyou.com/pwdata/scrapedxml/debates/'
RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}


def fetch_url(url, attempts=5):
    """Retry transient failures without silently dropping debate records."""
    if attempts < 1:
        raise ValueError('attempts must be positive')
    for attempt in range(attempts):
        retry_after = None
        try:
            response = requests.get(url, timeout=(20, 120), headers={'User-Agent': 'FL-LLM-Benchmark-Dataset/1.0 (research dataset collector)'})
            response.raise_for_status()
            return response
        except requests.HTTPError as exc:
            if exc.response is None or exc.response.status_code not in RETRYABLE_STATUS or attempt == attempts - 1:
                raise
            retry_after = exc.response.headers.get('Retry-After')
        except (requests.ConnectionError, requests.Timeout):
            if attempt == attempts - 1:
                raise
        delay = 5 * 2 ** attempt
        if retry_after and retry_after.isdigit():
            delay = max(delay, int(retry_after))
        print(f'UK request failed; retrying in {delay}s ({attempt + 2}/{attempts}): {url}', flush=True)
        time.sleep(delay)


def getDebateUrls(start_date: datetime, end_date: datetime):
    response = fetch_url(DEBATES_URL)
    soup = BeautifulSoup(response.content, 'html.parser')
    filtered_links = []
    saw_debates = False
    for anchor in soup.find_all('a', href=True):
        href = anchor['href']
        match = re.fullmatch(r'debates(\d{4}-\d{2}-\d{2})[a-z]*\.xml', href)
        if not match:
            continue
        saw_debates = True
        link_date = datetime.strptime(match.group(1), "%Y-%m-%d")
        if start_date <= link_date <= end_date:
            filtered_links.append(urljoin(DEBATES_URL, href))
    if not saw_debates:
        raise RuntimeError("UK directory response contained no debate XML links")
    return list(dict.fromkeys(filtered_links))

def getSpeeches(url:str):
    # input e.g. https://www.theyworkforyou.com/pwdata/scrapedxml/debates/debates2024-07-26b.xml
    try:
        response = fetch_url(url)
        soup = BeautifulSoup(response.content,features="xml") #pip3 install lxml
        speeches = soup.find_all('speech')
        result = []
        date = url.split('/')[-1][7:17]
        # Extract the speaker names and the corresponding speech text
        for speech in speeches:
            if speech.get('nospeaker', '') == 'true':
                continue
            speaker = speech['speakername']
            speech_text = " ".join([p.get_text() for p in speech.find_all('p')])
            speech_text = clean_text(unidecode(speech_text))
            partition = {
                        'url': url, 
                        'date_str': date, # 'yyyy-mm-dd'
                        'title': '',
                        'speaker': speaker,
                        'data': speech_text,
                        'chamber': '',
                        'country': 'GBR',
                        }
            result.append(partition)
        return result
    except Exception:
        print(f'Failed to retrieve or parse UK debate: {url}', flush=True)
        raise
            
    
if __name__ == '__main__':
    # parser = argparse.ArgumentParser("Pass year and month")
    # parser.add_argument('-y', '--year', help='year',type=int)
    # parser.add_argument('-m', '--month', help='month',type=int)
    # args = parser.parse_args()
    # if args:
    #     year = args.year
    #     month = args.month
    print(f'Extracting UK parliamentary dataset.')
    if int(os.getenv("YEAR", "0")) != 0 and int(os.getenv("MONTH", "0")) != 0:
        year = int(os.getenv("YEAR", "0"))
        month = int(os.getenv("MONTH", "0"))
    elif datetime.now().month == 1:
        year = datetime.now().year - 1
        month = 12
    else:
        year = datetime.now().year
        month = datetime.now().month - 1
    start_date, end_date = get_start_and_end_dates(year, month)
    urls = getDebateUrls(start_date, end_date)
    result = []
    for url in urls:
        result_by_date = getSpeeches(url)
        if result_by_date:
            result.extend(result_by_date)
    result_dir = './result/gbr'
    if not os.path.exists(result_dir):
        os.makedirs(result_dir)
    print(len(result))
    with open(os.path.join(result_dir, f'{datetime.strftime(start_date, "%Y-%m")}.json'), 'w') as fw:
        json.dump(result, fw, indent=2)