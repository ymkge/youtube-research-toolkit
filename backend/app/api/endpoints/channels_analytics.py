from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.orm import Session
from typing import List
from collections import defaultdict
import datetime
import json

from app.core.datetime_utils import utc_now
from app.db.session import get_db
from app.models.channel import Channel
from app.models.video import Video
from app.models.channel_stats_history import ChannelStatsHistory
from app.schemas.channel import ChannelWeekdayStatsResponse, WeekdayStatItem
from app.schemas.channel_stats_history import ChannelStatsHistoryResponse
from app.schemas.milestones import ChannelMilestonesResponse, ChannelMilestoneItem
from app.schemas.ai_analysis import AIAnalysisResponse
from app.services.ai import ai_service
from app.services.channel_stats import calculate_channel_metrics, sync_parent_channel_stats

router = APIRouter()


@router.get("/{channel_id}/history", response_model=List[ChannelStatsHistoryResponse])
def get_channel_history(channel_id: int, db: Session = Depends(get_db)):
    """
    指定されたチャンネルの時系列統計データを日付昇順で取得します。
    """
    db_channel = db.query(Channel).filter(Channel.id == channel_id).first()
    if not db_channel:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="指定されたチャンネルが見つかりませんでした。"
        )

    sync_parent_channel_stats(db, channel_id)

    history = db.query(ChannelStatsHistory).filter(
        ChannelStatsHistory.channel_id == channel_id
    ).order_by(ChannelStatsHistory.recorded_at.asc()).all()

    return history


@router.get("/{channel_id}/weekday-stats", response_model=ChannelWeekdayStatsResponse)
def get_channel_weekday_stats(channel_id: int, db: Session = Depends(get_db)):
    """
    指定されたチャンネルについて、曜日別 (月〜日) の動画平均再生数および平均日次再生数増加量を集計して返却します。
    """
    db_channel = db.query(Channel).filter(Channel.id == channel_id).first()
    if not db_channel:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="指定されたチャンネルが見つかりませんでした。"
        )

    videos = db.query(Video).filter(Video.channel_id == channel_id).all()

    DAY_NAMES = ["月", "火", "水", "木", "金", "土", "日"]
    jst = datetime.timezone(datetime.timedelta(hours=9))

    weekday_video_views = defaultdict(list)
    for v in videos:
        if v.published_at:
            pub_dt = v.published_at if v.published_at.tzinfo else v.published_at.replace(tzinfo=datetime.timezone.utc)
            pub_jst = pub_dt.astimezone(jst)
            weekday_video_views[pub_jst.weekday()].append(v.view_count or 0)

    histories = db.query(ChannelStatsHistory).filter(
        ChannelStatsHistory.channel_id == channel_id
    ).order_by(ChannelStatsHistory.recorded_at.asc()).all()

    weekday_daily_growths = defaultdict(list)
    for i in range(1, len(histories)):
        prev_h = histories[i - 1]
        curr_h = histories[i]
        diff = max(0, (curr_h.view_count or 0) - (prev_h.view_count or 0))
        rec_date = curr_h.recorded_at
        weekday_daily_growths[rec_date.weekday()].append(diff)

    items: List[WeekdayStatItem] = []
    for w in range(7):
        v_list = weekday_video_views[w]
        v_cnt = len(v_list)
        t_views = sum(v_list)
        avg_views = round(t_views / v_cnt, 1) if v_cnt > 0 else 0.0

        g_list = weekday_daily_growths[w]
        avg_growth = round(sum(g_list) / len(g_list), 1) if g_list else 0.0

        items.append(WeekdayStatItem(
            weekday=w,
            day_name=DAY_NAMES[w],
            video_count=v_cnt,
            average_views=avg_views,
            total_views=t_views,
            average_daily_growth=avg_growth
        ))

    active_items = [it for it in items if it.video_count > 0]
    best_upload_day = None
    worst_upload_day = None
    if active_items:
        best_upload_day = max(active_items, key=lambda it: it.average_views).day_name
        worst_upload_day = min(active_items, key=lambda it: it.average_views).day_name

    growth_active = [it for it in items if it.average_daily_growth > 0]
    best_growth_day = max(growth_active, key=lambda it: it.average_daily_growth).day_name if growth_active else None

    return ChannelWeekdayStatsResponse(
        channel_id=db_channel.id,
        channel_title=db_channel.title,
        best_upload_day=best_upload_day,
        worst_upload_day=worst_upload_day,
        best_growth_day=best_growth_day,
        items=items
    )


@router.post("/{channel_id}/analyze", response_model=AIAnalysisResponse)
def analyze_channel(channel_id: int, force: bool = Query(False), db: Session = Depends(get_db)):
    """
    指定されたチャンネルのAIポジショニング分析レポートを生成、またはキャッシュから返却します。
    force=True の場合はキャッシュを無視して最新のドメインナレッジで強制再分析を行います。
    """
    db_channel = db.query(Channel).filter(Channel.id == channel_id).first()
    if not db_channel:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="指定されたチャンネルが見つかりませんでした。"
        )

    videos = db.query(Video).filter(
        Video.channel_id == channel_id
    ).order_by(Video.published_at.desc()).limit(100).all()

    if not videos:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="分析に必要な動画データがありません。先にチャンネル動画を同期してください。"
        )

    if not force and db_channel.ai_analysis and db_channel.ai_analysis_generated_at:
        now = utc_now()
        analysis_gen_time = db_channel.ai_analysis_generated_at.replace(tzinfo=None)
        is_within_24h = (now - analysis_gen_time) <= datetime.timedelta(hours=24)

        sync_reference_time = (
            db_channel.videos_synced_at.replace(tzinfo=None)
            if db_channel.videos_synced_at
            else (db_channel.updated_at.replace(tzinfo=None) if db_channel.updated_at else None)
        )
        is_not_stale_by_sync = (sync_reference_time is None) or (analysis_gen_time >= sync_reference_time)

        if is_within_24h and is_not_stale_by_sync:
            try:
                cached_data = json.loads(db_channel.ai_analysis)
                cached_data["generated_at"] = db_channel.ai_analysis_generated_at
                return AIAnalysisResponse(**cached_data)
            except Exception as e:
                print(f"Failed to parse cached AI analysis for channel {channel_id}, purging invalid cache: {e}")
                db_channel.ai_analysis = None
                db_channel.ai_analysis_generated_at = None
                db.commit()

    if not ai_service.is_configured():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Gemini APIキーが設定されていません。バックエンドの環境変数 GEMINI_API_KEY を設定してください。"
        )

    _, avg_views, _, _, _, _, _, _, _, w_cnt = calculate_channel_metrics(db, db_channel.id)

    channel_dict = {
        "title": db_channel.title,
        "subscriber_count": db_channel.subscriber_count,
        "view_count": db_channel.view_count,
        "average_views_per_video": avg_views or 0,
        "weekly_video_count": w_cnt,
        "description": db_channel.description
    }

    own_db_channel = db.query(Channel).filter(
        Channel.is_own_channel == True,
        Channel.id != db_channel.id
    ).first()

    own_channel_dict = None
    if own_db_channel:
        _, o_views, _, _, _, _, _, _, _, o_w_cnt = calculate_channel_metrics(db, own_db_channel.id)
        own_channel_dict = {
            "title": own_db_channel.title,
            "subscriber_count": own_db_channel.subscriber_count,
            "view_count": own_db_channel.view_count,
            "average_views_per_video": o_views or 0,
            "weekly_video_count": o_w_cnt,
            "description": own_db_channel.description
        }

    sub_growth = getattr(db_channel, 'daily_sub_growth', 0) or 0
    view_growth_rate = getattr(db_channel, 'daily_view_growth_rate', 0.0) or 0.0
    is_featured_flag = bool(db_channel.is_pinned or sub_growth >= 100 or view_growth_rate >= 2.0)

    videos_list = [
        {
            "youtube_video_id": v.youtube_video_id,
            "title": v.title,
            "published_at": v.published_at,
            "view_count": v.view_count,
            "like_count": v.like_count,
            "comment_count": v.comment_count,
            "duration": v.duration,
            "tags": v.tags,
            "thumbnail_url": getattr(v, 'thumbnail_url', None) or f"https://i.ytimg.com/vi/{v.youtube_video_id}/hqdefault.jpg"
        }
        for v in videos
    ]

    try:
        analysis_result = ai_service.analyze_channel_positioning(
            channel_dict,
            videos_list,
            is_featured=is_featured_flag,
            own_channel_data=own_channel_dict
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"AI分析サービスに一時的に接続できません: {str(e)}"
        )

    generated_at_val = utc_now()
    analysis_result.generated_at = generated_at_val

    db_channel.ai_analysis = analysis_result.model_dump_json()
    db_channel.ai_analysis_generated_at = generated_at_val
    db_channel.updated_at = generated_at_val
    db.commit()

    return analysis_result


@router.get("/milestones", response_model=ChannelMilestonesResponse)
def get_channel_milestones(db: Session = Depends(get_db)):
    """
    登録中の全チャンネルについて、登録者数 1,000人 / 1万人 / 10万人の到達日および到達スピード（経過日数）を算出・返却します。
    """
    channels = db.query(Channel).all()
    milestone_items = []

    for channel in channels:
        histories = db.query(ChannelStatsHistory).filter(
            ChannelStatsHistory.channel_id == channel.id
        ).order_by(ChannelStatsHistory.recorded_at.asc()).all()

        pub_date = channel.published_at.date() if channel.published_at else None
        pub_date_str = pub_date.isoformat() if pub_date else None

        r1k_date = None
        r10k_date = None
        r100k_date = None

        is_1k_before = False
        is_10k_before = False
        is_100k_before = False

        if histories:
            first_h = histories[0]
            if first_h.subscriber_count >= 1000:
                is_1k_before = True
                r1k_date = first_h.recorded_at.isoformat()
            if first_h.subscriber_count >= 10000:
                is_10k_before = True
                r10k_date = first_h.recorded_at.isoformat()
            if first_h.subscriber_count >= 100000:
                is_100k_before = True
                r100k_date = first_h.recorded_at.isoformat()

            for h in histories:
                rec_str = h.recorded_at.isoformat()
                if not r1k_date and h.subscriber_count >= 1000:
                    r1k_date = rec_str
                if not r10k_date and h.subscriber_count >= 10000:
                    r10k_date = rec_str
                if not r100k_date and h.subscriber_count >= 100000:
                    r100k_date = rec_str

        days_to_1k = None
        if pub_date and r1k_date and not is_1k_before:
            d1k = datetime.date.fromisoformat(r1k_date)
            days_to_1k = (d1k - pub_date).days

        days_1k_to_10k = None
        if r1k_date and r10k_date and not is_10k_before:
            d1k = datetime.date.fromisoformat(r1k_date)
            d10k = datetime.date.fromisoformat(r10k_date)
            days_1k_to_10k = (d10k - d1k).days

        days_10k_to_100k = None
        if r10k_date and r100k_date and not is_100k_before:
            d10k = datetime.date.fromisoformat(r10k_date)
            d100k = datetime.date.fromisoformat(r100k_date)
            days_10k_to_100k = (d100k - d10k).days

        item = ChannelMilestoneItem(
            channel_id=channel.id,
            youtube_channel_id=channel.youtube_channel_id,
            title=channel.title,
            custom_url=channel.custom_url,
            thumbnail_url=channel.thumbnail_url,
            published_at=pub_date_str,
            current_subscribers=channel.subscriber_count,
            reached_1k_date=r1k_date,
            reached_10k_date=r10k_date,
            reached_100k_date=r100k_date,
            is_1k_before_tracking=is_1k_before,
            is_10k_before_tracking=is_10k_before,
            is_100k_before_tracking=is_100k_before,
            days_to_1k=days_to_1k,
            days_1k_to_10k=days_1k_to_10k,
            days_10k_to_100k=days_10k_to_100k,
        )
        milestone_items.append(item)

    return ChannelMilestonesResponse(
        total_channels=len(milestone_items),
        milestones=milestone_items
    )
