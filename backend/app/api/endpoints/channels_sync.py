from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.orm import Session
import datetime
from datetime import timezone, timedelta
import os

from app.core.datetime_utils import utc_now
from app.db.session import get_db
from app.models.channel import Channel
from app.models.channel_stats_history import ChannelStatsHistory
from app.schemas.channel import ChannelResponse
from app.schemas.sync_status import SyncStatusResponse, FetchMissingResponse, MissingChannelItem
from app.services.channel_stats import sync_channel_videos
from app.services.youtube import youtube_service

router = APIRouter()


@router.get("/sync-status", response_model=SyncStatusResponse)
def get_sync_status(db: Session = Depends(get_db)):
    """
    本日 (JST) の時系列統計データが全チャンネルで取り込まれているかを検証・返却します。
    """
    JST = timezone(timedelta(hours=+9))
    today_date = datetime.datetime.now(JST).date()
    today_str = today_date.isoformat()

    all_channels = db.query(Channel).all()
    total_channels = len(all_channels)

    updated_count = 0
    missing_channels = []

    for channel in all_channels:
        history_record = db.query(ChannelStatsHistory).filter(
            ChannelStatsHistory.channel_id == channel.id,
            ChannelStatsHistory.recorded_at == today_date
        ).first()

        if history_record:
            updated_count += 1
        else:
            latest_history = db.query(ChannelStatsHistory).filter(
                ChannelStatsHistory.channel_id == channel.id
            ).order_by(ChannelStatsHistory.recorded_at.desc()).first()

            last_date_str = latest_history.recorded_at.isoformat() if latest_history else None

            missing_channels.append(MissingChannelItem(
                id=channel.id,
                youtube_channel_id=channel.youtube_channel_id,
                title=channel.title,
                custom_url=channel.custom_url,
                last_recorded_at=last_date_str
            ))

    missing_count = total_channels - updated_count
    is_all_updated = (missing_count == 0)

    return SyncStatusResponse(
        today=today_str,
        total_channels=total_channels,
        updated_count=updated_count,
        missing_count=missing_count,
        is_all_updated=is_all_updated,
        missing_channels=missing_channels
    )


@router.post("/fetch-missing-today", response_model=FetchMissingResponse)
def fetch_missing_today_stats(db: Session = Depends(get_db)):
    """
    本日 (JST) の統計データが未取得のチャンネルに対して、YouTube API から最新データをフェッチして補完します。
    """
    if not youtube_service.is_configured():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="YouTube API Key が設定されていません。YOUTUBE_API_KEY 環境変数を設定してください。"
        )

    JST = timezone(timedelta(hours=+9))
    today_date = datetime.datetime.now(JST).date()

    all_channels = db.query(Channel).all()
    updated_titles = []

    history_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "data", "history"))
    os.makedirs(history_dir, exist_ok=True)

    for channel in all_channels:
        existing_history = db.query(ChannelStatsHistory).filter(
            ChannelStatsHistory.channel_id == channel.id,
            ChannelStatsHistory.recorded_at == today_date
        ).first()

        if not existing_history:
            try:
                info = None
                try:
                    info = youtube_service.get_channel_info(channel.youtube_channel_id)
                except Exception:
                    if channel.custom_url and channel.custom_url.startswith("@"):
                        try:
                            info = youtube_service.get_channel_info(channel.custom_url)
                        except Exception:
                            info = None

                if not info:
                    print(f"Failed to fetch missing stats for {channel.title}")
                    continue

                sub_count = info["subscriber_count"]
                view_count = info["view_count"]
                video_count = info["video_count"]

                channel.subscriber_count = sub_count
                channel.view_count = view_count
                channel.video_count = video_count

                new_record = ChannelStatsHistory(
                    channel_id=channel.id,
                    subscriber_count=sub_count,
                    view_count=view_count,
                    video_count=video_count,
                    recorded_at=today_date
                )
                db.add(new_record)
                updated_titles.append(channel.title)

            except Exception as e:
                print(f"Failed to fetch missing stats for {channel.title}: {e}")

    db.commit()

    for channel in all_channels:
        try:
            info = youtube_service.get_channel_info(channel.youtube_channel_id)
            uploads_playlist_id = info.get("uploads_playlist_id") if info else None
            if uploads_playlist_id:
                sync_channel_videos(db, channel, uploads_playlist_id, import_limit=50, yt_service=youtube_service)
        except Exception as ex:
            print(f"Video sync warning for {channel.title}: {ex}")

    return FetchMissingResponse(
        message=f"本日未取得だった {len(updated_titles)} 件のチャンネルデータおよび最新動画リストを補テン・同期しました。",
        fetched_count=len(updated_titles),
        updated_channels=updated_titles
    )


@router.post("/sync-all-videos")
def sync_all_channel_videos(import_limit: int = Query(100, ge=1, le=100), db: Session = Depends(get_db)):
    """
    登録中の全チャンネルについて、YouTube API から最新動画リストの一括同期を実行し、
    直近7日投稿数等のメトリクスを最新化します。
    """
    if not youtube_service.is_configured():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="YouTube API Key が設定されていません。"
        )

    all_channels = db.query(Channel).all()
    synced_titles = []

    for channel in all_channels:
        try:
            info = youtube_service.get_channel_info(channel.youtube_channel_id)
            uploads_id = info.get("uploads_playlist_id") if info else None
            if uploads_id:
                sync_channel_videos(db, channel, uploads_id, import_limit=import_limit, yt_service=youtube_service)
                synced_titles.append(channel.title)
        except Exception as e:
            print(f"Failed to sync videos for {channel.title}: {e}")

    return {
        "message": f"全 {len(synced_titles)} 件のチャンネルの最新動画リストを正常に同期・最新化しました。",
        "synced_count": len(synced_titles),
        "synced_channels": synced_titles
    }


@router.post("/{channel_id}/sync-videos", response_model=ChannelResponse)
def sync_single_channel_videos(channel_id: int, db: Session = Depends(get_db)):
    """
    指定された単一チャンネルの最新動画リストを YouTube API から取得・同期し、
    更新された最新のチャンネル情報（メトリクス・動画内訳・牽引動画TOP3含む）を返却します。
    """
    from app.api.endpoints.channels import get_channels

    if not youtube_service.is_configured():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="YouTube API Key が設定されていません。"
        )

    channel = db.query(Channel).filter(Channel.id == channel_id).first()
    if not channel:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="指定されたチャンネルが見つかりませんでした。"
        )

    try:
        info = youtube_service.get_channel_info(channel.youtube_channel_id)
        uploads_id = info.get("uploads_playlist_id") if info else None
        if uploads_id:
            sync_channel_videos(db, channel, uploads_id, import_limit=100, yt_service=youtube_service)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"動画の同期に失敗しました: {str(e)}"
        )

    db.refresh(channel)
    res_list = get_channels(db=db)
    target = next((ch for ch in res_list if ch.id == channel.id), None)
    if not target:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="更新後データの取得に失敗しました。")
    return target


@router.post("/sync-all-metadata")
def sync_all_channel_metadata(db: Session = Depends(get_db)):
    """
    登録中の全チャンネルについて、YouTube API から最新のメタデータ（概要欄・タイトル・アイコン・カスタムURL・国）
    および最新統計（Max Guard適用）を一括取得して最新化します。
    ユーザー設定（自チャンネル、ピン留め、ソート順）およびAI分析キャッシュは安全に保護されます。
    """
    if not youtube_service.is_configured():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="YouTube API Key が設定されていません。"
        )

    all_channels = db.query(Channel).all()
    if not all_channels:
        return {
            "message": "登録されているチャンネルがありません。",
            "synced_count": 0,
            "synced_channels": []
        }

    target_cids = [c.youtube_channel_id for c in all_channels if c.youtube_channel_id]
    channel_handles_map = {c.youtube_channel_id: c.custom_url for c in all_channels if c.custom_url}

    batch_info_map = youtube_service.get_channels_info_batch(target_cids, channel_handles_map)

    synced_titles = []
    now_utc = utc_now()

    for channel in all_channels:
        cid = channel.youtube_channel_id
        info = batch_info_map.get(cid)
        if not info:
            continue

        if info.get("description") is not None:
            channel.description = info["description"]
        if info.get("title"):
            channel.title = info["title"]
        if info.get("thumbnail_url"):
            channel.thumbnail_url = info["thumbnail_url"]
        if info.get("custom_url"):
            channel.custom_url = info["custom_url"]
        if info.get("country"):
            channel.country = info["country"]

        api_subs = info.get("subscriber_count", 0)
        api_views = info.get("view_count", 0)
        api_vids = info.get("video_count", 0)

        if api_subs is not None and api_subs >= 0:
            channel.subscriber_count = api_subs
        if api_views > (channel.view_count or 0):
            channel.view_count = api_views
        if api_vids > (channel.video_count or 0):
            channel.video_count = api_vids

        today_date = datetime.date.today()
        today_history = db.query(ChannelStatsHistory).filter(
            ChannelStatsHistory.channel_id == channel.id,
            ChannelStatsHistory.recorded_at == today_date
        ).first()
        if today_history:
            if api_subs is not None and api_subs >= 0:
                today_history.subscriber_count = api_subs
            if api_views > (today_history.view_count or 0):
                today_history.view_count = api_views
            if api_vids > (today_history.video_count or 0):
                today_history.video_count = api_vids
        else:
            new_record = ChannelStatsHistory(
                channel_id=channel.id,
                subscriber_count=channel.subscriber_count or 0,
                view_count=channel.view_count or 0,
                video_count=channel.video_count or 0,
                recorded_at=today_date
            )
            db.add(new_record)

        channel.updated_at = now_utc
        synced_titles.append(channel.title)

    db.commit()

    return {
        "message": f"全 {len(synced_titles)} 件のチャンネル情報（概要欄・タイトル等）を最新化しました。",
        "synced_count": len(synced_titles),
        "synced_channels": synced_titles
    }
