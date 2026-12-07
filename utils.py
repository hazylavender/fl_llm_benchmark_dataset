from datetime import datetime, timedelta
import calendar
import re
from huggingface_hub import hf_hub_download
from huggingface_hub.utils import EntryNotFoundError

def get_start_and_end_dates(year, month):
    num_days = calendar.monthrange(year, month)[1]
    # dates = [datetime(year, month, day).date() for day in range(1, num_days + 1)]
    return datetime(year, month, 1), datetime(year, month, num_days)


def get_dates_in_a_month(year, month):
    num_days = calendar.monthrange(year, month)[1]
    return [datetime(year, month, day).date() for day in range(1, num_days + 1)]

def get_date_range(start_date, end_date):
    # List to store the dates
    date_range = []
    
    # Iterate from start_date to end_date
    current_date = start_date
    while current_date <= end_date:
        date_range.append(current_date)
        current_date += timedelta(days=1)
    
    return date_range

def starts_with_any(text:str, substrings:list):
    for substring in substrings:
        if text.startswith(substring):
            return True
    return False

def clean_text(text):
    # Remove titles like Mr.Speaker or Madam Speaker from speech
    if starts_with_any(text, ['Mr. Speaker,', 'Madam Speaker,','Mr. President,','Madam President,']):
        return ','.join(text.split(',')[1:]).strip()
    
    # Remove some frequently reoccuring phrases
    phrases = ['I declare the motion carried. ', 'Mr. Speaker, I reserve the balance of my time. ', 'The hon. Member. ']
    for ph in phrases:
        text = text.replace(ph, '')
        
    # Remove ====Note===== Notation
    re_patterns = [r'\{time\}  [0-9]+', r'=*( NOTE | END NOTE )=*']
    for pattern in re_patterns:
        text = re.sub(pattern, '', text)
    
    text = remove_invalid_sentences(text)
    # text = remove_tables(text)
    return text

def remove_invalid_sentences(text):
    # Remove sentences with more than 30% of the characters are not letters 
    sentences = text.split('. ')
    result = []
    for sentence in sentences:
        total_chars = len(sentence.replace(" ", ""))
        letter_chars = sum(1 for char in sentence if char.isalpha())
        if total_chars > 0 and (letter_chars / total_chars) >= 0.70:
            result.append(sentence)
    return '. '.join(result)

def remove_tables(text):
    # Regular expression to match table-like structures
    table_pattern = r"[-]{3,}.*?(?=[A-Z]|\Z)"
    
    cleaned_text = re.sub(table_pattern, '', text, flags=re.DOTALL)
    return cleaned_text.strip()


def file_exists_in_hf_repo(repo_id, file_path, repo_type='dataset', revision="main"):
    try:
        # Try to download the file (will raise an exception if it doesn't exist)
        hf_hub_download(repo_id=repo_id, filename=file_path, repo_type=repo_type, revision=revision)
        return True
    except EntryNotFoundError:
        return False


def retry_get(url, *, attempts=5, on_attempt=None, **kwargs):
    """Retry transient GET failures without logging URLs containing API keys."""
    import random
    import time
    import requests
    from email.utils import parsedate_to_datetime
    from datetime import timezone
    from urllib.parse import urlsplit

    if attempts < 1:
        raise ValueError("attempts must be positive")
    host = urlsplit(url).hostname
    kwargs.setdefault("timeout", (20, 120))
    for attempt in range(1, attempts + 1):
        retry_after = None
        try:
            try:
                response = requests.get(url, **kwargs)
            finally:
                if on_attempt:
                    on_attempt()
            response.raise_for_status()
            return response
        except requests.exceptions.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else None
            failure = f"HTTP {status}"
            if status not in {408, 429, 500, 502, 503, 504}:
                raise RuntimeError(f"{host}: {failure} (not retryable)") from None
            retry_after = exc.response.headers.get("Retry-After")
        except requests.exceptions.SSLError:
            raise RuntimeError(f"{host}: TLS failure (not retryable)") from None
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as exc:
            failure = type(exc).__name__
        except requests.exceptions.RequestException as exc:
            raise RuntimeError(f"{host}: {type(exc).__name__} (not retryable)") from None
        if attempt == attempts:
            raise RuntimeError(f"{host}: {failure}; retries exhausted") from None
        delay = 5 * 2 ** (attempt - 1) + random.uniform(0, 1)
        if retry_after:
            try:
                seconds = int(retry_after)
            except ValueError:
                try:
                    seconds = (parsedate_to_datetime(retry_after) -
                               datetime.now(timezone.utc)).total_seconds()
                except (TypeError, ValueError, OverflowError):
                    seconds = 0
            if seconds > 300:
                raise RuntimeError(f"{host}: Retry-After exceeds 300s; retry later") from None
            delay = max(delay, seconds)
        print(f"RETRY {host}: {failure}; attempt {attempt + 1}/{attempts} in {delay:.1f}s",
              flush=True)
        time.sleep(delay)
