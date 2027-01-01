from fastapi import APIRouter, Depends, HTTPException, status, Response
from sqlalchemy import func
from sqlalchemy.orm import Session
from typing import List
import json
import datetime

from app.core.datetime_utils import utc_now
from app.db.session import get_db
from app.models.channel import Channel
from app.models.video import Video
from app.models.channel_stats_history import ChannelStatsHistory
from app.schemas.channel import (
    ChannelCreateRequest,
    ChannelResponse,
    ChannelSortRequest,
    ChannelTagsUpdateRequest,
    TagSummaryItem,
    TopVideoResponse,
)
from app.services.anomaly_detection import detect_channel_anomalies
from app.services.channel_stats import (
    parse_iso8601_duration,
    calculate_channel_metrics,
    sync_parent_channel_stats,
    sync_channel_videos,
)
from app.services.youtube import youtube_service
from app.api.endpoints.channels_sync import router as sync_router
from app.api.endpoints.channels_analytics import router as analytics_router

router = APIRouter()


@router.post("/", response_model=ChannelResponse, status_code=status.HTTP_201_CREATED)
def register_channel(payload: ChannelCreateRequest, response: Response, db: Session = Depends(get_db)):
    try:
        info = youtube_service.get_channel_info(payload.identifier)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"YouTube API からのチャンネル情報取得に失敗しました: {str(e)}"
        )

    existing_channel = db.query(Channel).filter(
        Channel.youtube_channel_id == info["youtube_channel_id"]
    ).first()

    if existing_channel:
        response.status_code = status.HTTP_200_OK
        existing_channel.title = info["title"]
        existing_channel.description = info["description"]
        existing_channel.custom_url = info["custom_url"]
        existing_channel.subscriber_count = info["subscriber_count"]
        existing_channel.view_count = info["view_count"]
        existing_channel.video_count = info["video_count"]
        existing_channel.thumbnail_url = info["thumbnail_url"]
        existing_channel.country = info["country"]
        existing_channel.updated_at = utc_now()
        channel = existing_channel
    else:
        max_order = db.query(func.max(Channel.sort_order)).scalar() or 0
        channel = Channel(
            youtube_channel_id=info["youtube_channel_id"],
            title=info["title"],
            description=info["description"],
            custom_url=info["custom_url"],
            published_at=info["published_at"],
            subscriber_count=info["subscriber_count"],
            view_count=info["view_count"],
            video_count=info["video_count"],
            thumbnail_url=info["thumbnail_url"],
            country=info["country"],
            sort_order=max_order + 1
        )
        db.add(channel)

    db.commit()
    db.refresh(channel)

    today_date = datetime.date.today()
    today_str = today_date.isoformat()
    existing_hist = db.query(ChannelStatsHistory).filter(
        ChannelStatsHistory.channel_id == channel.id,
        ChannelStatsHistory.recorded_at == today_date
    ).first()

    if not existing_hist:
        init_hist = ChannelStatsHistory(
            channel_id=channel.id,
            subscriber_count=channel.subscriber_count or 0,
            view_count=channel.view_count or 0,
            video_count=channel.video_count or 0,
            recorded_at=today_date
        )
        db.add(init_hist)
        db.commit()

    sync_channel_videos(
        db,
        channel,
        info.get("uploads_playlist_id"),
        import_limit=payload.import_limit,
        yt_service=youtube_service,
    )

    try:
        import os
        history_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "data", "history"))
        os.makedirs(history_dir, exist_ok=True)
        json_path = os.path.join(history_dir, f"{channel.youtube_channel_id}.json")
        if not os.path.exists(json_path):
            h_data = [{
                "date": today_str,
                "subscriber_count": channel.subscriber_count or 0,
                "view_count": channel.view_count or 0,
                "video_count": channel.video_count or 0
            }]
            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(h_data, f, indent=2, ensure_ascii=False)
    except Exception as ex:
        print(f"Register channel history init warning: {ex}")

    avg_duration, avg_views, avg_freq, latest_upload, short_cnt, live_cnt, reg_cnt, short_rat, live_rat, w_cnt = calculate_channel_metrics(db, channel.id)
    res = ChannelResponse.model_validate(channel)
    res.short_video_count = short_cnt
    res.live_stream_count = live_cnt
    res.regular_video_count = reg_cnt
    res.short_ratio = short_rat
    res.live_ratio = live_rat
    res.weekly_video_count = w_cnt
    return res


@router.get("/tags", response_model=List[TagSummaryItem])
def get_all_tags(db: Session = Depends(get_db)):
    """
    登録されている全チャンネルから現在付与されているタグのユニーク一覧と、それぞれの付与チャンネル数を返却します。
    """
    channels = db.query(Channel).all()
    tag_counts = {}
    for c in channels:
        if c.tags:
            try:
                parsed = json.loads(c.tags)
                if isinstance(parsed, list):
                    for t in parsed:
                        t_clean = str(t).strip()
                        if t_clean:
                            tag_counts[t_clean] = tag_counts.get(t_clean, 0) + 1
            except Exception:
                pass
    sorted_tags = sorted(tag_counts.items(), key=lambda x: (-x[1], x[0]))
    return [TagSummaryItem(tag=tag, count=count) for tag, count in sorted_tags]


@router.get("/", response_model=List[ChannelResponse])
def get_channels(db: Session = Depends(get_db)):
    channels = db.query(Channel).order_by(Channel.is_pinned.desc(), Channel.sort_order.asc(), Channel.id.desc()).all()
    if not channels:
        return []

    channel_ids = [c.id for c in channels]

    all_histories = (
        db.query(ChannelStatsHistory)
        .filter(ChannelStatsHistory.channel_id.in_(channel_ids))
        .order_by(ChannelStatsHistory.channel_id.asc(), ChannelStatsHistory.recorded_at.desc())
        .all()
    )

    history_map = {}
    for h in all_histories:
        if h.channel_id not in history_map:
            history_map[h.channel_id] = []
        history_map[h.channel_id].append(h)

    all_videos = (
        db.query(Video)
        .filter(Video.channel_id.in_(channel_ids))
        .order_by(Video.channel_id.asc(), Video.published_at.desc())
        .all()
    )
    video_map = {}
    for v in all_videos:
        if v.channel_id not in video_map:
            video_map[v.channel_id] = []
        video_map[v.channel_id].append(v)

    res_list = []
    for c in channels:
        ch_videos = video_map.get(c.id, [])
        avg_dur, avg_v, avg_f, latest_u, s_cnt, l_cnt, r_cnt, s_rat, l_rat, w_cnt = calculate_channel_metrics(db, c.id, videos=ch_videos)
        c.average_video_duration = avg_dur
        c.average_views_per_video = avg_v
        c.average_upload_frequency = avg_f
        c.latest_video_published_at = latest_u

        ch_histories = history_map.get(c.id, [])

        sum_views = sum(v.view_count for v in ch_videos if v.view_count) if ch_videos else 0
        vid_count = len(ch_videos) if ch_videos else 0
        latest_h = ch_histories[0] if ch_histories else None

        effective_sub = latest_h.subscriber_count if latest_h else (c.subscriber_count or 0)
        effective_view = max(latest_h.view_count if latest_h else 0, sum_views, c.view_count or 0)
        effective_video = max(latest_h.video_count if latest_h else 0, vid_count, c.video_count or 0)

        sub_growth = 0
        view_growth_rate = 0.0
        if len(ch_histories) >= 2:
            latest_sub = ch_histories[0].subscriber_count or 0
            prev_sub = ch_histories[1].subscriber_count or 0
            sub_growth = latest_sub - prev_sub

            latest_view = effective_view
            prev_view = ch_histories[1].view_count or 0

            organic_growth = sum((v.daily_view_growth or 0) for v in ch_videos)
            raw_view_diff = latest_view - prev_view
            prev_vid_cnt = ch_histories[1].video_count or 0
            curr_vid_cnt = effective_video

            if curr_vid_cnt > prev_vid_cnt and organic_growth > 0 and raw_view_diff > organic_growth:
                effective_diff = organic_growth
            else:
                effective_diff = raw_view_diff

            if prev_view > 0:
                growth_rate = (effective_diff / prev_view) * 100.0
                view_growth_rate = round(growth_rate, 2)

        anomaly = detect_channel_anomalies(c, ch_videos, ch_histories)

        top_videos_list = []
        if ch_videos:
            has_growth = any((v.daily_view_growth or 0) > 0 for v in ch_videos)
            if has_growth:
                sorted_vids = sorted(ch_videos, key=lambda v: (v.daily_view_growth or 0), reverse=True)
            else:
                sorted_vids = sorted(ch_videos, key=lambda v: (v.view_count or 0), reverse=True)

            for tv in sorted_vids[:3]:
                v_count = tv.view_count or 0
                mult = round(v_count / avg_v, 1) if avg_v and avg_v > 0 else 1.0
                thumb_url = getattr(tv, 'thumbnail_url', None) or f"https://i.ytimg.com/vi/{tv.youtube_video_id}/mqdefault.jpg"
                top_videos_list.append(TopVideoResponse(
                    id=tv.id,
                    youtube_video_id=tv.youtube_video_id,
                    title=tv.title,
                    view_count=v_count,
                    like_count=tv.like_count,
                    comment_count=tv.comment_count,
                    published_at=tv.published_at,
                    is_short=bool(tv.is_short),
                    duration=tv.duration,
                    thumbnail_url=thumb_url,
                    multiplier_vs_avg=mult,
                    daily_view_growth=tv.daily_view_growth or 0
                ))

        item_res = ChannelResponse.model_validate(c)
        item_res.subscriber_count = effective_sub
        item_res.view_count = effective_view
        item_res.video_count = effective_video
        item_res.daily_sub_growth = sub_growth
        item_res.daily_view_growth_rate = view_growth_rate
        item_res.short_video_count = s_cnt
        item_res.live_stream_count = l_cnt
        item_res.regular_video_count = r_cnt
        item_res.short_ratio = s_rat
        item_res.live_ratio = l_rat
        item_res.weekly_video_count = w_cnt
        item_res.anomaly_type = anomaly.anomaly_type
        item_res.anomaly_score = anomaly.anomaly_score
        item_res.anomaly_reason = anomaly.anomaly_reason
        item_res.top_videos = top_videos_list
        res_list.append(item_res)

    return res_list


@router.delete("/{channel_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_channel(channel_id: int, db: Session = Depends(get_db)):
    """
    指定されたIDのチャンネルと、カスケードされたすべての紐づく動画を物理削除します。
    """
    db_channel = db.query(Channel).filter(Channel.id == channel_id).first()
    if not db_channel:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="指定されたチャンネルが見つかりませんでした。"
        )
    db.delete(db_channel)
    db.commit()
    return


@router.patch("/{channel_id}/pin", response_model=ChannelResponse)
def update_channel_pin(channel_id: int, is_pinned: bool, db: Session = Depends(get_db)):
    """
    チャンネルのピン留め（最上部固定）状態を更新します。
    """
    db_channel = db.query(Channel).filter(Channel.id == channel_id).first()
    if not db_channel:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="指定されたチャンネルが見つかりませんでした。"
        )
    db_channel.is_pinned = is_pinned
    db.commit()
    db.refresh(db_channel)

    avg_duration, avg_views, avg_freq, latest_upload, s_cnt, l_cnt, r_cnt, s_rat, l_rat, w_cnt = calculate_channel_metrics(db, db_channel.id)
    db_channel.average_video_duration = avg_duration
    db_channel.average_views_per_video = avg_views
    db_channel.average_upload_frequency = avg_freq
    db_channel.latest_video_published_at = latest_upload
    res = ChannelResponse.model_validate(db_channel)
    res.short_video_count = s_cnt
    res.live_stream_count = l_cnt
    res.regular_video_count = r_cnt
    res.short_ratio = s_rat
    res.live_ratio = l_rat
    res.weekly_video_count = w_cnt
    return res


@router.put("/{channel_id}/tags", response_model=ChannelResponse)
def update_channel_tags(channel_id: int, payload: ChannelTagsUpdateRequest, db: Session = Depends(get_db)):
    """
    指定されたチャンネルのタグ一覧を更新します。
    前後空白トリム、空文字除外、順序保持の重複排除を行い、JSON配列文字列として保存します。
    """
    db_channel = db.query(Channel).filter(Channel.id == channel_id).first()
    if not db_channel:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="指定されたチャンネルが見つかりませんでした。"
        )

    cleaned_tags = []
    seen = set()
    for t in payload.tags:
        clean = str(t).strip()
        if clean and clean not in seen:
            seen.add(clean)
            cleaned_tags.append(clean)

    db_channel.tags = json.dumps(cleaned_tags, ensure_ascii=False)
    db_channel.updated_at = utc_now()
    db.commit()
    db.refresh(db_channel)

    avg_duration, avg_views, avg_freq, latest_upload, s_cnt, l_cnt, r_cnt, s_rat, l_rat, w_cnt = calculate_channel_metrics(db, db_channel.id)
    db_channel.average_video_duration = avg_duration
    db_channel.average_views_per_video = avg_views
    db_channel.average_upload_frequency = avg_freq
    db_channel.latest_video_published_at = latest_upload
    res = ChannelResponse.model_validate(db_channel)
    res.short_video_count = s_cnt
    res.live_stream_count = l_cnt
    res.regular_video_count = r_cnt
    res.short_ratio = s_rat
    res.live_ratio = l_rat
    res.weekly_video_count = w_cnt
    return res


@router.post("/{channel_id}/toggle-own", response_model=ChannelResponse)
def toggle_own_channel(channel_id: int, db: Session = Depends(get_db)):
    """
    指定されたチャンネルの自チャンネル (is_own_channel) 状態をトグルします。
    自チャンネルは常に1つだけ存在できるようにするため、ONにする際は他のチャンネルを自動的にOFFにします。
    """
    db_channel = db.query(Channel).filter(Channel.id == channel_id).first()
    if not db_channel:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="指定されたチャンネルが見つかりませんでした。"
        )

    new_state = not bool(db_channel.is_own_channel)

    if new_state:
        db.query(Channel).filter(Channel.id != channel_id).update({"is_own_channel": False})

    db_channel.is_own_channel = new_state
    db.commit()
    db.refresh(db_channel)

    avg_duration, avg_views, avg_freq, latest_upload, s_cnt, l_cnt, r_cnt, s_rat, l_rat, w_cnt = calculate_channel_metrics(db, db_channel.id)
    db_channel.average_video_duration = avg_duration
    db_channel.average_views_per_video = avg_views
    db_channel.average_upload_frequency = avg_freq
    db_channel.latest_video_published_at = latest_upload
    res = ChannelResponse.model_validate(db_channel)
    res.short_video_count = s_cnt
    res.live_stream_count = l_cnt
    res.regular_video_count = r_cnt
    res.short_ratio = s_rat
    res.live_ratio = l_rat
    res.weekly_video_count = w_cnt
    return res


@router.put("/sort", status_code=status.HTTP_204_NO_CONTENT)
def sort_channels(payload: ChannelSortRequest, db: Session = Depends(get_db)):
    """
    チャンネルの表示順(sort_order)を受け取ったID配列の順に一括更新します。
    """
    for idx, channel_id in enumerate(payload.ids):
        db_channel = db.query(Channel).filter(Channel.id == channel_id).first()
        if db_channel:
            db_channel.sort_order = idx
    db.commit()
    return


# サブルーターの統合（URLプレフィックス /api/channels 配下で全エンドポイント互換維持）
router.include_router(sync_router)
router.include_router(analytics_router)
