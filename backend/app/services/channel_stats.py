import datetime
import re
from typing import List, Optional
from sqlalchemy.orm import Session

from app.core.datetime_utils import utc_now
from app.models.channel import Channel
from app.models.video import Video
from app.models.channel_stats_history import ChannelStatsHistory
from app.services.youtube import youtube_service


def parse_iso8601_duration(duration_str: str) -> int:
    """
    ISO 8601 duration (e.g. PT15M30S) を秒数に変換します。
    """
    if not duration_str:
        return 0
    pattern = re.compile(r'PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?')
    match = pattern.match(duration_str)
    if not match:
        return 0
    hours = int(match.group(1)) if match.group(1) else 0
    minutes = int(match.group(2)) if match.group(2) else 0
    seconds = int(match.group(3)) if match.group(3) else 0
    return hours * 3600 + minutes * 60 + seconds


def _ensure_utc(dt: datetime.datetime) -> datetime.datetime:
    """datetime オブジェクトをタイムゾーン付き UTC に正規化します。"""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(datetime.timezone.utc)


def calculate_channel_metrics(db: Session, channel_id: int, videos: Optional[List[Video]] = None):
    """
    指定されたチャンネルの直近動画から各種分析指標
    （平均動画時間、動画平均再生数、週あたり平均投稿頻度、最新投稿日時）、
    「Shorts本数」「LIVE本数」「通常動画本数」「Shorts割合」「LIVE割合」および「直近1週間(7日間)投稿本数」を算出します。
    """
    if videos is None:
        videos = db.query(Video).filter(Video.channel_id == channel_id).all()
    if not videos:
        return None, None, None, None, 0, 0, 0, 0.0, 0.0, 0

    total_seconds = 0
    duration_count = 0
    short_count = 0
    live_count = 0
    regular_count = 0

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    seven_days_ago = now_utc - datetime.timedelta(days=7)
    weekly_video_count = 0

    for v in videos:
        dur_sec = parse_iso8601_duration(v.duration) if v.duration else 0
        if dur_sec > 0:
            total_seconds += dur_sec
            duration_count += 1

        is_short = getattr(v, "is_short", False) or (dur_sec > 0 and dur_sec <= 60)
        is_live = getattr(v, "is_live", False)

        if is_short:
            short_count += 1
        elif is_live:
            live_count += 1
        else:
            regular_count += 1

        if v.published_at:
            pub_utc = _ensure_utc(v.published_at)
            if seven_days_ago <= pub_utc <= now_utc:
                weekly_video_count += 1

    avg_duration = total_seconds / duration_count if duration_count > 0 else None

    total_views = sum(v.view_count for v in videos)
    avg_views = total_views / len(videos)

    sorted_videos = sorted(videos, key=lambda x: x.published_at)
    latest_upload = sorted_videos[-1].published_at if sorted_videos else None

    if len(videos) > 1:
        oldest = sorted_videos[0].published_at
        latest = sorted_videos[-1].published_at
        days = (latest - oldest).days
        weeks = max(days, 1) / 7.0
        avg_frequency = len(videos) / weeks
    else:
        avg_frequency = 0.0

    total_v = len(videos)
    short_ratio = round((short_count / total_v) * 100.0, 1) if total_v > 0 else 0.0
    live_ratio = round((live_count / total_v) * 100.0, 1) if total_v > 0 else 0.0

    return avg_duration, avg_views, avg_frequency, latest_upload, short_count, live_count, regular_count, short_ratio, live_ratio, weekly_video_count


def sync_parent_channel_stats(db: Session, channel_id: int):
    """
    指定チャンネルの ChannelStatsHistory から最新 recorded_at のレコードを取得し、
    親 Channel テーブルの subscriber_count / view_count / video_count を同期補正します。
    YouTube API の統計遅延に対して、Video テーブルの個別再生数合計 SUM(views) 及び本数 COUNT(videos) との最大値 (Max Guard) で安全修復します。
    """
    latest_history = (
        db.query(ChannelStatsHistory)
        .filter(ChannelStatsHistory.channel_id == channel_id)
        .order_by(ChannelStatsHistory.recorded_at.desc())
        .first()
    )
    channel = db.query(Channel).filter(Channel.id == channel_id).first()
    if channel:
        vids = db.query(Video).filter(Video.channel_id == channel_id).all()
        sum_views = sum(v.view_count for v in vids if v.view_count) if vids else 0
        vid_count = len(vids) if vids else 0

        target_sub = latest_history.subscriber_count if latest_history else (channel.subscriber_count or 0)
        target_view = latest_history.view_count if latest_history else (channel.view_count or 0)
        target_video = latest_history.video_count if latest_history else (channel.video_count or 0)

        channel.subscriber_count = target_sub
        channel.view_count = max(target_view, sum_views, channel.view_count or 0)
        channel.video_count = max(target_video, vid_count, channel.video_count or 0)

        if latest_history:
            latest_history.view_count = channel.view_count
            latest_history.video_count = channel.video_count

        db.flush()


def sync_channel_videos(
    db: Session,
    channel: Channel,
    uploads_playlist_id: str,
    import_limit: int = 100,
    yt_service=None,
):
    """
    指定されたチャンネルの最新動画データを YouTube API から同期し、
    メトリクスを再計算して親の Channel レコードを更新します。
    """
    service = yt_service or youtube_service
    if uploads_playlist_id:
        recent_videos = service.get_recent_videos(
            uploads_playlist_id, limit=import_limit
        )
        for video_data in recent_videos:
            db_video = db.query(Video).filter(
                Video.youtube_video_id == video_data["youtube_video_id"]
            ).first()

            if db_video:
                new_views = video_data.get("view_count", 0)
                old_views = db_video.view_count or 0
                now_utc = utc_now()
                today_utc = now_utc.date()

                last_sync_date = db_video.last_growth_updated_at.date() if db_video.last_growth_updated_at else None
                if last_sync_date == today_utc and db_video.previous_view_count is not None and db_video.previous_view_count > 0:
                    if new_views >= db_video.previous_view_count:
                        db_video.daily_view_growth = new_views - db_video.previous_view_count
                else:
                    if new_views >= old_views:
                        db_video.daily_view_growth = new_views - old_views
                        db_video.previous_view_count = old_views
                db_video.last_growth_updated_at = now_utc

                for key, value in video_data.items():
                    if value is not None or getattr(db_video, key, None) is None:
                        setattr(db_video, key, value)
                db_video.updated_at = utc_now()
            else:
                new_views = video_data.get("view_count", 0)
                pub_at = video_data.get("published_at")
                now_utc_aware = datetime.datetime.now(datetime.timezone.utc)

                is_fresh_upload = False
                if pub_at:
                    pub_at_utc = pub_at if pub_at.tzinfo else pub_at.replace(tzinfo=datetime.timezone.utc)
                    is_fresh_upload = (now_utc_aware - pub_at_utc) <= datetime.timedelta(hours=48)

                if is_fresh_upload:
                    initial_growth = new_views
                    init_prev_views = 0
                else:
                    initial_growth = 0
                    init_prev_views = new_views

                new_video = Video(
                    channel_id=channel.id,
                    previous_view_count=init_prev_views,
                    daily_view_growth=initial_growth,
                    last_growth_updated_at=utc_now(),
                    **video_data
                )
                db.add(new_video)
        db.flush()

    avg_duration, avg_views, avg_freq, latest_upload, short_cnt, live_cnt, reg_cnt, short_rat, live_rat, w_cnt = calculate_channel_metrics(db, channel.id)
    channel.average_video_duration = avg_duration
    channel.average_views_per_video = avg_views
    channel.average_upload_frequency = avg_freq
    channel.latest_video_published_at = latest_upload

    vids = db.query(Video).filter(Video.channel_id == channel.id).all()
    if vids:
        sum_views = sum(v.view_count for v in vids if v.view_count)
        vid_count = len(vids)

        if sum_views > (channel.view_count or 0):
            channel.view_count = sum_views

        if vid_count > (channel.video_count or 0):
            channel.video_count = vid_count

    channel.videos_synced_at = utc_now()
    channel.updated_at = utc_now()
    sync_parent_channel_stats(db, channel.id)
    db.commit()
