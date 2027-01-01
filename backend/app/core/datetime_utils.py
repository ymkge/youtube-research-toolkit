import datetime


def utc_now() -> datetime.datetime:
    """
    SQLite の既存 timezone-naive UTC データと互換性を保ちつつ、
    非推奨の datetime.utcnow() を使わずに現在の UTC 時刻（naive datetime）を返します。
    """
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
