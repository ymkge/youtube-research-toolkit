const API_BASE_URL = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8001';

export interface Channel {
  id: number;
  youtube_channel_id: string;
  title: string;
  description: string | null;
  custom_url: string | null;
  published_at: string | null;
  subscriber_count: number;
  view_count: number;
  video_count: number;
  thumbnail_url: string | null;
  average_video_duration: number | null; // 平均動画時間 (秒)
  average_views_per_video: number | null; // 1動画あたりの平均再生数
  average_upload_frequency: number | null; // 平均動画投稿頻度 (週単位)
  country: string | null; // 国名コード (JP, US など)
  sort_order: number; // 表示順
  is_pinned: boolean; // ピン留め状態
  is_own_channel?: boolean; // 自チャンネルフラグ
  latest_video_published_at: string | null; // 最新動画アップロード日時
  daily_sub_growth?: number; // 前日比登録者増加数
  daily_view_growth_rate?: number; // 前日比総再生数成長率 (%)
  short_video_count?: number; // Shorts動画本数
  live_stream_count?: number; // LIVE配信本数
  regular_video_count?: number; // 通常動画本数
  short_ratio?: number; // Shorts割合 (%)
  live_ratio?: number; // LIVE割合 (%)
  weekly_video_count?: number; // 直近1週間(7日間)投稿本数
  anomaly_type?: string | null; // 異常検知タイプ ("ad_suspected" | "artificial_sub_growth" | "ghost_views" | null)
  anomaly_score?: number | null; // 疑わしさスコア (0.0 ~ 1.0)
  anomaly_reason?: string | null; // 検知理由
  tags?: string[]; // チャンネルに付与された分類タグ一覧
  top_videos?: TopVideo[]; // 再生数TOP3動画
  updated_at: string;
}

export interface TopVideo {
  id: number;
  youtube_video_id: string;
  title: string;
  view_count: number;
  like_count?: number | null;
  comment_count?: number | null;
  published_at: string;
  is_short: boolean;
  duration?: string | null;
  thumbnail_url?: string | null;
  multiplier_vs_avg?: number | null;
  daily_view_growth?: number;
}

export interface RegisterResponse {
  channel: Channel;
  isNew: boolean;
}

export interface ChannelStatsHistory {
  id: number;
  channel_id: number;
  subscriber_count: number;
  view_count: number;
  video_count: number;
  recorded_at: string; // YYYY-MM-DD
}

export interface WeekdayStatItem {
  weekday: number; // 0: 月, 1: 火, 2: 水, 3: 木, 4: 金, 5: 土, 6: 日
  day_name: string; // "月", "火", "水", "木", "金", "土", "日"
  video_count: number; // 該当曜日に投稿された動画本数
  average_views: number; // 該当曜日投稿動画の平均再生数
  total_views: number; // 該当曜日投稿動画の合計再生数
  average_daily_growth: number; // 該当曜日の平均日次再生数増加量 (履歴ベース)
}

export interface ChannelWeekdayStatsResponse {
  channel_id: number;
  channel_title: string;
  best_upload_day: string | null;
  worst_upload_day: string | null;
  best_growth_day: string | null;
  items: WeekdayStatItem[];
}

export interface AIAnalysisTheme {
  theme_name: string;
  reason_for_popularity: string;
  example_video_title: string;
}

export interface FeaturedVideoInfo {
  youtube_video_id: string;
  title: string;
  url: string;
  view_count: number;
  spike_ratio: number;
  thumbnail_url?: string | null;
}

export interface GrowthFactorDetail {
  thumbnail_title_factors: string;
  posting_frequency_impact: string;
  conversion_rate_evaluation: string;
}

export interface OwnChannelPrescription {
  gap_analysis: string;
  actionable_steps: string[];
  priority_improvement: string;
}

export interface AIAnalysisResponse {
  channel_summary: string;
  recent_growth_analysis?: string | null;
  decline_reason_analysis?: string | null;
  growth_factor_detail?: GrowthFactorDetail | null;
  own_channel_prescription?: OwnChannelPrescription | null;
  featured_videos?: FeaturedVideoInfo[];
  strengths: string[];
  weaknesses: string[];
  top_performing_themes: AIAnalysisTheme[];
  positioning_advice: string[];
  generated_at: string;
}

/**
 * 登録済みチャンネル一覧を取得します。
 */
export async function fetchChannels(): Promise<Channel[]> {
  const res = await fetch(`${API_BASE_URL}/api/channels/`);
  if (!res.ok) {
    throw new Error('チャンネル一覧の取得に失敗しました。');
  }
  return res.json();
}

/**
 * 新しいチャンネルを登録します（重複時は更新）。
 */
export async function registerChannel(identifier: string, importLimit: number = 100): Promise<RegisterResponse> {
  const res = await fetch(`${API_BASE_URL}/api/channels/`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({ identifier, import_limit: importLimit }),
  });

  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    const message = errorData.detail || 'チャンネルの登録に失敗しました。';
    throw new Error(message);
  }

  const isNew = res.status === 201;
  const channel = await res.json();
  return { channel, isNew };
}

/**
 * チャンネルを削除します（カスケード削除）。
 */
export async function deleteChannel(channelId: number): Promise<void> {
  const res = await fetch(`${API_BASE_URL}/api/channels/${channelId}`, {
    method: 'DELETE',
  });

  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    const message = errorData.detail || 'チャンネルの削除に失敗しました。';
    throw new Error(message);
  }
}

/**
 * チャンネルのピン留め（最上部固定）状態を更新します。
 */
export async function updateChannelPin(channelId: number, isPinned: boolean): Promise<Channel> {
  const res = await fetch(`${API_BASE_URL}/api/channels/${channelId}/pin?is_pinned=${isPinned}`, {
    method: 'PATCH',
  });

  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    const message = errorData.detail || 'ピン留めの更新に失敗しました。';
    throw new Error(message);
  }

  return res.json();
}

/**
 * ドラッグ＆ドロップ後の表示順を一括保存します。
 */
export async function updateChannelsSort(ids: number[]): Promise<void> {
  const res = await fetch(`${API_BASE_URL}/api/channels/sort`, {
    method: 'PUT',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({ ids }),
  });

  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    const message = errorData.detail || '表示順の更新に失敗しました。';
    throw new Error(message);
  }
}

/**
 * チャンネルの時系列統計データを取得します。
 */
export async function fetchChannelHistory(channelId: number): Promise<ChannelStatsHistory[]> {
  const res = await fetch(`${API_BASE_URL}/api/channels/${channelId}/history`);
  if (!res.ok) {
    throw new Error('統計履歴の取得に失敗しました。');
  }
  return res.json();
}

/**
 * チャンネルの曜日別統計データ（動画平均再生数・日次増分）を取得します。
 */
export async function fetchChannelWeekdayStats(channelId: number): Promise<ChannelWeekdayStatsResponse> {
  const res = await fetch(`${API_BASE_URL}/api/channels/${channelId}/weekday-stats`);
  if (!res.ok) {
    throw new Error('曜日別統計データの取得に失敗しました。');
  }
  return res.json();
}

/**
 * チャンネルのAIポジショニング分析レポートを取得（生成）します。
 * forceReanalyze が true の場合はキャッシュを無視して最新のドメインナレッジで強制再分析を行います。
 */
export async function fetchChannelAIAnalysis(
  channelId: number,
  forceReanalyze: boolean = false
): Promise<AIAnalysisResponse> {
  const url = `${API_BASE_URL}/api/channels/${channelId}/analyze${
    forceReanalyze ? '?force=true' : ''
  }`;
  const res = await fetch(url, {
    method: 'POST',
  });

  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    const message = errorData.detail || 'AI分析の生成に失敗しました。';
    throw new Error(message);
  }

  return res.json();
}

/**
 * 競合比較用インターフェース
 */
export interface ComparisonChannelItem {
  id: number;
  title: string;
  youtube_channel_id: string;
  custom_url?: string | null;
  thumbnail_url: string | null;
  color: string;
  dash_pattern: string;
  has_history: boolean;
  history_count: number;
  subscriber_count?: number;
  is_pinned?: boolean;
  daily_sub_growth?: number;
  daily_view_growth_rate?: number;
  tags?: string[];
}

export interface ComparisonTimelineEntry {
  date: string;
  [key: string]: any;
}

export interface ChannelsComparisonResponse {
  channels: ComparisonChannelItem[];
  timeline: ComparisonTimelineEntry[];
}

/**
 * 全チャンネルの成長率比較タイムラインデータを取得します。
 */
export async function fetchChannelsComparison(): Promise<ChannelsComparisonResponse> {
  const res = await fetch(`${API_BASE_URL}/api/channels/comparison`);
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || '成長率比較データの取得に失敗しました。');
  }
  return res.json();
}

/**
 * 同期ステータスインターフェース
 */
export interface MissingChannelItem {
  id: number;
  youtube_channel_id: string;
  title: string;
  custom_url?: string | null;
  last_recorded_at?: string | null;
}

export interface SyncStatusResponse {
  today: string;
  total_channels: number;
  updated_count: number;
  missing_count: number;
  is_all_updated: boolean;
  missing_channels: MissingChannelItem[];
}

export interface FetchMissingResponse {
  message: string;
  fetched_count: number;
  updated_channels: string[];
}

/**
 * 本日(JST)のデータ同期状態を取得します。
 */
export async function fetchSyncStatus(): Promise<SyncStatusResponse> {
  const res = await fetch(`${API_BASE_URL}/api/channels/sync-status`);
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || '同期ステータスの取得に失敗しました。');
  }
  return res.json();
}

/**
 * 本日未取得のチャンネルデータを即時フェッチして補完します。
 */
export async function fetchMissingTodayStats(): Promise<FetchMissingResponse> {
  const res = await fetch(`${API_BASE_URL}/api/channels/fetch-missing-today`, {
    method: 'POST',
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || '未取得データの補完に失敗しました。');
  }
  return res.json();
}

/**
 * マイルストーン達成日インターフェース
 */
export interface ChannelMilestoneItem {
  channel_id: number;
  youtube_channel_id: string;
  title: string;
  custom_url?: string | null;
  thumbnail_url?: string | null;
  published_at?: string | null;
  current_subscribers: number;
  reached_1k_date?: string | null;
  reached_10k_date?: string | null;
  reached_100k_date?: string | null;
  is_1k_before_tracking: boolean;
  is_10k_before_tracking: boolean;
  is_100k_before_tracking: boolean;
  days_to_1k?: number | null;
  days_1k_to_10k?: number | null;
  days_10k_to_100k?: number | null;
}

export interface ChannelMilestonesResponse {
  total_channels: number;
  milestones: ChannelMilestoneItem[];
}

/**
 * 登録中チャンネルのマイルストーン達成日一覧を取得します。
 */
export async function fetchChannelMilestones(): Promise<ChannelMilestonesResponse> {
  const res = await fetch(`${API_BASE_URL}/api/channels/milestones`);
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || 'マイルストーン達成日の取得に失敗しました。');
  }
  return res.json();
}

/**
 * チャンネルの自チャンネル(is_own_channel)フラグをトグル切り替えします。
 */
export async function toggleOwnChannel(channelId: number): Promise<Channel> {
  const res = await fetch(`${API_BASE_URL}/api/channels/${channelId}/toggle-own`, {
    method: 'POST',
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || '自チャンネル設定の更新に失敗しました。');
  }
  return res.json();
}

/**
 * 登録中の全チャンネルについて、YouTube API から最新のメタデータ（概要欄・タイトル等）を一括同期します。
 */
export async function syncAllChannelMetadata(): Promise<{
  message: string;
  synced_count: number;
  synced_channels: string[];
}> {
  const res = await fetch(`${API_BASE_URL}/api/channels/sync-all-metadata`, {
    method: 'POST',
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || 'チャンネル情報の同期に失敗しました。');
  }
  return res.json();
}

export async function syncSingleChannelVideos(channelId: number): Promise<Channel> {
  const res = await fetch(`${API_BASE_URL}/api/channels/${channelId}/sync-videos`, {
    method: 'POST',
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || '動画の同期に失敗しました。');
  }
  return res.json();
}

export interface TagSummary {
  tag: string;
  count: number;
}

/**
 * チャンネルのタグ一覧を更新します。
 */
export async function updateChannelTags(channelId: number, tags: string[]): Promise<Channel> {
  const res = await fetch(`${API_BASE_URL}/api/channels/${channelId}/tags`, {
    method: 'PUT',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({ tags }),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || 'タグの更新に失敗しました。');
  }
  return res.json();
}

/**
 * 全チャンネルで使われているユニークタグの一覧と付与件数を取得します。
 */
export async function fetchUniqueTags(): Promise<TagSummary[]> {
  const res = await fetch(`${API_BASE_URL}/api/channels/tags`);
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || 'タグ一覧の取得に失敗しました。');
  }
  return res.json();
}
