from fastapi import APIRouter, Depends, HTTPException, status, Response, Query
from sqlalchemy import func
from sqlalchemy.orm import Session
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
    ChannelWeekdayStatsResponse,
    WeekdayStatItem
)
from app.schemas.channel_stats_history import ChannelStatsHistoryResponse
from app.schemas.sync_status import SyncStatusResponse, FetchMissingResponse, MissingChannelItem
from app.schemas.milestones import ChannelMilestonesResponse, ChannelMilestoneItem
from app.schemas.ai_analysis import AIAnalysisResponse
from app.services.ai import ai_service
from app.services.youtube import youtube_service
from app.services.anomaly_detection import detect_channel_anomalies
from typing import List, Optional
import json
import datetime
import re

router = APIRouter()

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

    # 1. 平均動画時間 ＆ フォーマット分類 (Shorts / LIVE / 通常動画)
    total_seconds = 0
    duration_count = 0
    short_count = 0
    live_count = 0
    regular_count = 0

    # 直近1週間 (168時間) 投稿本数の算出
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

    # 2. 1動画あたりの平均視聴回数 (動画平均再生数)
    total_views = sum(v.view_count for v in videos)
    avg_views = total_views / len(videos)

    # 3. 平均動画投稿頻度 (週単位) & 4. 最新動画の投稿日時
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

def sync_channel_videos(db: Session, channel: Channel, uploads_playlist_id: str, import_limit: int = 100):
    """
    指定されたチャンネルの最新動画データを YouTube API から同期し、
    メトリクスを再計算して親の Channel レコードを更新します。
    """
    if uploads_playlist_id:
        recent_videos = youtube_service.get_recent_videos(
            uploads_playlist_id, limit=import_limit
        )
        for video_data in recent_videos:
            db_video = db.query(Video).filter(
                Video.youtube_video_id == video_data["youtube_video_id"]
            ).first()

            if db_video:
                # 既存動画の再生数増加量を計算 (同日内再同期ガード付き)
                new_views = video_data.get("view_count", 0)
                old_views = db_video.view_count or 0
                now_utc = datetime.datetime.utcnow()
                today_utc = now_utc.date()

                last_sync_date = db_video.last_growth_updated_at.date() if db_video.last_growth_updated_at else None
                if last_sync_date == today_utc and db_video.previous_view_count is not None and db_video.previous_view_count > 0:
                    # 同日内の再同期: 前日基準値 (previous_view_count) を固定し、当日差分を保護
                    if new_views >= db_video.previous_view_count:
                        db_video.daily_view_growth = new_views - db_video.previous_view_count
                else:
                    # 新しい日付での初回同期: 直前再生数を previous_view_count に保存
                    if new_views >= old_views:
                        db_video.daily_view_growth = new_views - old_views
                        db_video.previous_view_count = old_views
                db_video.last_growth_updated_at = now_utc

                # 既存動画の統計データを非破壊型 Upsert で安全更新
                for key, value in video_data.items():
                    if value is not None or getattr(db_video, key, None) is None:
                        setattr(db_video, key, value)
                db_video.updated_at = datetime.datetime.utcnow()
            else:
                # 新規動画の追加
                new_views = video_data.get("view_count", 0)
                pub_at = video_data.get("published_at")
                now_utc = datetime.datetime.now(datetime.timezone.utc)

                # 公開から48時間以内の新着動画であれば初速として daily_view_growth にセット
                # 48時間以上前の過去動画の初回インポートであれば前日増分は 0、previous_view_count を現在値として初期化
                is_fresh_upload = False
                if pub_at:
                    pub_at_utc = pub_at if pub_at.tzinfo else pub_at.replace(tzinfo=datetime.timezone.utc)
                    is_fresh_upload = (now_utc - pub_at_utc) <= datetime.timedelta(hours=48)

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
                    last_growth_updated_at=datetime.datetime.utcnow(),
                    **video_data
                )
                db.add(new_video)
        db.flush()

    # 統計情報の算出と親テーブルへの保存
    avg_duration, avg_views, avg_freq, latest_upload, short_cnt, live_cnt, reg_cnt, short_rat, live_rat, w_cnt = calculate_channel_metrics(db, channel.id)
    channel.average_video_duration = avg_duration
    channel.average_views_per_video = avg_views
    channel.average_upload_frequency = avg_freq
    channel.latest_video_published_at = latest_upload

    # 実態優先自動補正 (セルフヒーリング & Max Guard)
    # DB内の全動画レコードから再生数合計と本数を直接算出
    vids = db.query(Video).filter(Video.channel_id == channel.id).all()
    if vids:
        sum_views = sum(v.view_count for v in vids if v.view_count)
        vid_count = len(vids)

        # 1. 総再生数の補正 (APIの統計情報が古い過去のラグ値であっても、動画個別の再生数合計SUM(views)を優先採用)
        if sum_views > (channel.view_count or 0):
            channel.view_count = sum_views

        # 2. 動画数の補正 (APIが古い過去の動画数を返してきても、DB内の動画本数を下限値として保証)
        if vid_count > (channel.video_count or 0):
            channel.video_count = vid_count

    channel.videos_synced_at = datetime.datetime.utcnow()
    channel.updated_at = datetime.datetime.utcnow()
    sync_parent_channel_stats(db, channel.id)
    db.commit()

@router.post("/", response_model=ChannelResponse, status_code=status.HTTP_201_CREATED)
def register_channel(payload: ChannelCreateRequest, response: Response, db: Session = Depends(get_db)):
    # 1. YouTube API から情報を取得
    try:
        info = youtube_service.get_channel_info(payload.identifier)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"YouTube API からのチャンネル情報取得に失敗しました: {str(e)}"
        )

    # 2. 既に DB に存在するか判定
    existing_channel = db.query(Channel).filter(
        Channel.youtube_channel_id == info["youtube_channel_id"]
    ).first()

    if existing_channel:
        # 最新情報で更新
        for key, value in info.items():
            if key != "uploads_playlist_id":
                setattr(existing_channel, key, value)
        existing_channel.updated_at = datetime.datetime.utcnow()
        channel = existing_channel
    else:
        # ソート順の最大値を取得して末尾に追加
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

    # 3. 直近動画データの自動取得 ＆ DB同期
    uploads_playlist_id = info.get("uploads_playlist_id")
    sync_channel_videos(db, channel, uploads_playlist_id, import_limit=payload.import_limit)
    db.refresh(channel)

    # 4. 初回統計履歴の自動生成（新規追加時）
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

    try:
        import os, json
        history_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "data", "history"))
        os.makedirs(history_dir, exist_ok=True)
        json_path = os.path.join(history_dir, f"{channel.youtube_channel_id}.json")

        # GitHub Actions が Target Discovery で検知できるよう、ファイルが存在しない場合のみ初回作成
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

    # レスポンスオブジェクトの返却
    avg_duration, avg_views, avg_freq, latest_upload, short_cnt, live_cnt, reg_cnt, short_rat, live_rat, w_cnt = calculate_channel_metrics(db, channel.id)
    res = ChannelResponse.model_validate(channel)
    res.short_video_count = short_cnt
    res.live_stream_count = live_cnt
    res.regular_video_count = reg_cnt
    res.short_ratio = short_rat
    res.live_ratio = live_rat
    res.weekly_video_count = w_cnt
    return res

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

        # 実態数値 (SUM of Video views & COUNT of videos) との比較補正
        channel.subscriber_count = target_sub
        channel.view_count = max(target_view, sum_views, channel.view_count or 0)
        channel.video_count = max(target_video, vid_count, channel.video_count or 0)

        # 最新履歴 (ChannelStatsHistory) の最新日付レコードも親 Channel の実態修復値と 100% 完全同期
        if latest_history:
            latest_history.view_count = channel.view_count
            latest_history.video_count = channel.video_count

        db.flush()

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
    """
    登録されているすべてのチャンネル一覧と、
    各チャンネルの算出指標（前日比増加数・割合・投稿頻度など）を返します。
    """
    channels = db.query(Channel).order_by(Channel.sort_order.asc(), Channel.id.asc()).all()

    if not channels:
        return []

    channel_ids = [c.id for c in channels]

    # たった1回のSQLクエリで全チャンネルの時系列履歴を降順取得 (N+1問題の排除)
    all_histories = (
        db.query(ChannelStatsHistory)
        .filter(ChannelStatsHistory.channel_id.in_(channel_ids))
        .order_by(ChannelStatsHistory.channel_id.asc(), ChannelStatsHistory.recorded_at.desc())
        .all()
    )

    # チャンネルIDごとに履歴をグループ化
    history_map = {}
    for h in all_histories:
        if h.channel_id not in history_map:
            history_map[h.channel_id] = []
        history_map[h.channel_id].append(h)

    # たった1回のSQLクエリで全チャンネルの動画を一括取得 (N+1問題の完全排除)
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

        # メモリ上の履歴・動画データのみで実態数値を算出 (N+1クエリおよびGET時のDB更新を排除)
        sum_views = sum(v.view_count for v in ch_videos if v.view_count) if ch_videos else 0
        vid_count = len(ch_videos) if ch_videos else 0
        latest_h = ch_histories[0] if ch_histories else None

        effective_sub = latest_h.subscriber_count if latest_h else (c.subscriber_count or 0)
        effective_view = max(latest_h.view_count if latest_h else 0, sum_views, c.view_count or 0)
        effective_video = max(latest_h.video_count if latest_h else 0, vid_count, c.video_count or 0)

        # 前日比登録者増加数 & 総再生数成長率(%)の計算 (直近2件の差分)
        sub_growth = 0
        view_growth_rate = 0.0
        if len(ch_histories) >= 2:
            latest_sub = ch_histories[0].subscriber_count or 0
            prev_sub = ch_histories[1].subscriber_count or 0
            sub_growth = latest_sub - prev_sub

            latest_view = effective_view
            prev_view = ch_histories[1].view_count or 0

            # 過去動画の初回インポートによる再生数の急増（偽成長ジャンプ）を防ぐ補正
            # ch_videos の日次増分合計（オーガニックな成長）が存在する場合、または動画数が前日比で増加している場合
            organic_growth = sum((v.daily_view_growth or 0) for v in ch_videos)
            raw_view_diff = latest_view - prev_view
            prev_vid_cnt = ch_histories[1].video_count or 0
            curr_vid_cnt = effective_video

            # 動画本数が増加しており、かつ差分が動画の日次増分合計と大きく乖離している場合（過去動画インポート時）
            if curr_vid_cnt > prev_vid_cnt and organic_growth > 0 and raw_view_diff > organic_growth:
                effective_diff = organic_growth
            else:
                effective_diff = raw_view_diff

            if prev_view > 0:
                growth_rate = (effective_diff / prev_view) * 100.0
                view_growth_rate = round(growth_rate, 2)

        # 広告出稿・外部業者ブースト等の異常検知を実行 (インメモリ高速判定)
        anomaly = detect_channel_anomalies(c, ch_videos, ch_histories)

        # 前日再生数急増動画 TOP3 の抽出 (インメモリ高速処理)
        top_videos_list = []
        if ch_videos:
            # daily_view_growth > 0 の動画がある場合は増加量降順でソート、なければ累計再生数順にフォールバック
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
    指定されたID of チャンネルと、カスケードされたすべての紐づく動画を物理削除します。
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
    
    # トリム & 重複排除 (順序保持)
    cleaned_tags = []
    seen = set()
    for t in payload.tags:
        clean = str(t).strip()
        if clean and clean not in seen:
            seen.add(clean)
            cleaned_tags.append(clean)
            
    db_channel.tags = json.dumps(cleaned_tags, ensure_ascii=False)
    db_channel.updated_at = datetime.datetime.utcnow()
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
    指定されたチャンネルの自チャンネル(is_own_channel)フラグをトグル更新します。
    ONにセットする場合は、他のすべてのチャンネルの自チャンネルフラグをOFFにリセットします（単一選択排他制御）。
    """
    db_channel = db.query(Channel).filter(Channel.id == channel_id).first()
    if not db_channel:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="指定されたチャンネルが見つかりませんでした。"
        )

    target_state = not bool(getattr(db_channel, 'is_own_channel', False))

    if target_state:
        # 他の全チャンネルの is_own_channel を False に一括更新（単一選択制御）
        db.query(Channel).filter(Channel.id != channel_id).update({Channel.is_own_channel: False})
    
    db_channel.is_own_channel = target_state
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
def update_channels_sort(payload: ChannelSortRequest, db: Session = Depends(get_db)):
    """
    ドラッグ＆ドロップ後の表示順を一括保存します。
    """
    for idx, channel_id in enumerate(payload.ids):
        db_channel = db.query(Channel).filter(Channel.id == channel_id).first()
        if db_channel:
            db_channel.sort_order = idx
    db.commit()
    return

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
    
    # 親 Channel カラムと ChannelStatsHistory の自動動的修復 (セルフヒーリング)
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

    # 1. 投稿動画の曜日別集計 (JST: UTC+9 基準)
    from collections import defaultdict
    videos = db.query(Video).filter(Video.channel_id == channel_id).all()

    DAY_NAMES = ["月", "火", "水", "木", "金", "土", "日"]
    jst = datetime.timezone(datetime.timedelta(hours=9))

    # 各曜日の再生数リスト [weekday: [view1, view2, ...]]
    weekday_video_views = defaultdict(list)
    for v in videos:
        if v.published_at:
            pub_dt = v.published_at if v.published_at.tzinfo else v.published_at.replace(tzinfo=datetime.timezone.utc)
            pub_jst = pub_dt.astimezone(jst)
            weekday_video_views[pub_jst.weekday()].append(v.view_count or 0)

    # 2. チャンネル日次履歴ベースの曜日別日次増分集計
    histories = db.query(ChannelStatsHistory).filter(
        ChannelStatsHistory.channel_id == channel_id
    ).order_by(ChannelStatsHistory.recorded_at.asc()).all()

    weekday_daily_growths = defaultdict(list)
    for i in range(1, len(histories)):
        prev_h = histories[i - 1]
        curr_h = histories[i]
        diff = max(0, (curr_h.view_count or 0) - (prev_h.view_count or 0))
        # recorded_at は JST 日付
        rec_date = curr_h.recorded_at
        weekday_daily_growths[rec_date.weekday()].append(diff)

    # 3. 7曜日の統計アイテムを構築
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

    # 4. Best / Worst 曜日の算出
    # 動画が1本以上投稿されている曜日の中から判定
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
    # 1. チャンネルの存在チェック
    db_channel = db.query(Channel).filter(Channel.id == channel_id).first()
    if not db_channel:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="指定されたチャンネルが見つかりませんでした。"
        )
    
    # 2. 最新100件の動画を取得
    videos = db.query(Video).filter(
        Video.channel_id == channel_id
    ).order_by(Video.published_at.desc()).limit(100).all()
    
    if not videos:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="分析に必要な動画データがありません。先にチャンネル動画を同期してください。"
        )

    # 3. インテリジェント・24時間スマートキャッシュの判定 (force=False の場合のみ試行)
    if not force and db_channel.ai_analysis and db_channel.ai_analysis_generated_at:
        now = datetime.datetime.utcnow()
        analysis_gen_time = db_channel.ai_analysis_generated_at.replace(tzinfo=None)
        # 条件1: 24時間以内であるか
        is_within_24h = (now - analysis_gen_time) <= datetime.timedelta(hours=24)
        
        # 条件2: 動画同期による更新が入っていないか (videos_synced_at を優先比較)
        sync_reference_time = db_channel.videos_synced_at.replace(tzinfo=None) if db_channel.videos_synced_at else (db_channel.updated_at.replace(tzinfo=None) if db_channel.updated_at else None)
        is_not_stale_by_sync = (sync_reference_time is None) or (analysis_gen_time >= sync_reference_time)

        if is_within_24h and is_not_stale_by_sync:
            try:
                cached_data = json.loads(db_channel.ai_analysis)
                cached_data["generated_at"] = db_channel.ai_analysis_generated_at
                return AIAnalysisResponse(**cached_data)
            except Exception as e:
                print(f"Failed to parse cached AI analysis for channel {channel_id}, purging invalid cache: {e}")
                # 破損したキャッシュをクリアしてセルフヒーリング
                db_channel.ai_analysis = None
                db_channel.ai_analysis_generated_at = None
                db.commit()

    # 4. API キーの設定チェックとエラーハンドリング
    if not ai_service.is_configured():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Gemini APIキーが設定されていません。バックエンドの環境変数 GEMINI_API_KEY を設定してください。"
        )

    # 5. コンテキストデータの整形
    avg_duration, avg_views, avg_freq, latest_upload, s_cnt, l_cnt, r_cnt, s_rat, l_rat, w_cnt = calculate_channel_metrics(db, db_channel.id)
    
    channel_dict = {
        "title": db_channel.title,
        "subscriber_count": db_channel.subscriber_count,
        "view_count": db_channel.view_count,
        "average_views_per_video": avg_views or 0,
        "weekly_video_count": w_cnt,
        "description": db_channel.description
    }

    # 自チャンネルデータの検索 (分析対象チャンネル自身が自チャンネルの場合は除外)
    own_db_channel = db.query(Channel).filter(
        Channel.is_own_channel == True,
        Channel.id != db_channel.id
    ).first()

    own_channel_dict = None
    if own_db_channel:
        o_dur, o_views, o_freq, o_upload, _, _, _, _, _, o_w_cnt = calculate_channel_metrics(db, own_db_channel.id)
        own_channel_dict = {
            "title": own_db_channel.title,
            "subscriber_count": own_db_channel.subscriber_count,
            "view_count": own_db_channel.view_count,
            "average_views_per_video": o_views or 0,
            "weekly_video_count": o_w_cnt,
            "description": own_db_channel.description
        }
    
    # is_featured 判定 (ピン留め OR 前日比登録者急増 OR 前日比再生数成長率上昇)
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

    # 6. AI分析の実行とエラーハンドリング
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

    # 7. 結果をキャッシュ保存
    generated_at_val = datetime.datetime.utcnow()
    analysis_result.generated_at = generated_at_val
    
    # model_dump_json() は datetime も適切にシリアライズします
    db_channel.ai_analysis = analysis_result.model_dump_json()
    db_channel.ai_analysis_generated_at = generated_at_val
    # commit時のonupdateによるミリ秒のズレを防ぐため、updated_at も同一の値を明示的に代入
    db_channel.updated_at = generated_at_val
    db.commit()

    return analysis_result


@router.get("/sync-status", response_model=SyncStatusResponse)
def get_sync_status(db: Session = Depends(get_db)):
    """
    本日 (JST) の時系列統計データが全チャンネルで取り込まれているかを検証・返却します。
    """
    from datetime import timezone, timedelta
    from app.schemas.sync_status import SyncStatusResponse, MissingChannelItem

    JST = timezone(timedelta(hours=+9))
    today_date = datetime.datetime.now(JST).date()
    today_str = today_date.isoformat()

    all_channels = db.query(Channel).all()
    total_channels = len(all_channels)

    updated_count = 0
    missing_channels = []

    for channel in all_channels:
        # 本日の履歴が存在するかチェック
        history_record = db.query(ChannelStatsHistory).filter(
            ChannelStatsHistory.channel_id == channel.id,
            ChannelStatsHistory.recorded_at == today_date
        ).first()

        if history_record:
            updated_count += 1
        else:
            # 最終記録日を取得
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
    from datetime import timezone, timedelta
    import os
    import json
    from app.schemas.sync_status import FetchMissingResponse

    if not youtube_service.is_configured():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="YouTube API Key が設定されていません。YOUTUBE_API_KEY 環境変数を設定してください。"
        )

    JST = timezone(timedelta(hours=+9))
    today_date = datetime.datetime.now(JST).date()
    today_str = today_date.isoformat()

    all_channels = db.query(Channel).all()
    updated_titles = []

    history_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "data", "history"))
    os.makedirs(history_dir, exist_ok=True)

    for channel in all_channels:
        # 本日の履歴が存在するか確認
        existing_history = db.query(ChannelStatsHistory).filter(
            ChannelStatsHistory.channel_id == channel.id,
            ChannelStatsHistory.recorded_at == today_date
        ).first()

        # 未取得の場合のみ API をフェッチ (ID ➔ ハンドル名二重フォールバック)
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

                # 1. 親Channelの最新数値更新
                channel.subscriber_count = sub_count
                channel.view_count = view_count
                channel.video_count = video_count

                # 2. ChannelStatsHistoryの新規レコード作成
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

    # 動画リストの再同期も自動連動
    for channel in all_channels:
        try:
            info = youtube_service.get_channel_info(channel.youtube_channel_id)
            uploads_playlist_id = info.get("uploads_playlist_id") if info else None
            if uploads_playlist_id:
                sync_channel_videos(db, channel, uploads_playlist_id, import_limit=50)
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
                sync_channel_videos(db, channel, uploads_id, import_limit=import_limit)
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
    指定された単一チャンネルの最新動画リストおよび前日比増分 (daily_view_growth) を即時同期します。
    """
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
            sync_channel_videos(db, channel, uploads_id, import_limit=100)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"動画の同期に失敗しました: {str(e)}"
        )

    # 同期後のチャンネル情報を返却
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

    # チャンネルIDとハンドルのマッピング作成
    target_cids = [c.youtube_channel_id for c in all_channels if c.youtube_channel_id]
    channel_handles_map = {c.youtube_channel_id: c.custom_url for c in all_channels if c.custom_url}

    # 一括バッチ取得 (最大50件/1リクエスト、hl=ja)
    batch_info_map = youtube_service.get_channels_info_batch(target_cids, channel_handles_map)

    synced_titles = []
    now_utc = datetime.datetime.utcnow()

    for channel in all_channels:
        cid = channel.youtube_channel_id
        info = batch_info_map.get(cid)
        if not info:
            continue

        # 1. 基本メタデータのホワイトリスト更新 (ユーザー設定カラム is_own_channel, is_pinned, sort_order は不変)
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

        # 2. 統計情報の更新（再生数・動画数はMax Guard、登録者数は実態反映のため最新値を許容）
        api_subs = info.get("subscriber_count", 0)
        api_views = info.get("view_count", 0)
        api_vids = info.get("video_count", 0)

        if api_subs is not None and api_subs >= 0:
            channel.subscriber_count = api_subs
        if api_views > (channel.view_count or 0):
            channel.view_count = api_views
        if api_vids > (channel.video_count or 0):
            channel.video_count = api_vids

        # 3. 当日の履歴レコード (ChannelStatsHistory) も同時に同期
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

        # 経過日数の計算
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


