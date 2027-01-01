'use client';

import React from 'react';
import {
  Search,
  X,
  Tag,
  Flame,
  TrendingUp,
  TrendingDown,
  BarChart2,
  ArrowUpDown,
  ArrowUp,
  ArrowDown,
} from 'lucide-react';
import { Channel } from '../utils/api';
import styles from '../page.module.css';

export type SortKey = 'custom' | 'subscribers' | 'views' | 'videos' | 'avg_views';
export type SortOrder = 'desc' | 'asc';
export type RankFilter = 'ALL' | 'DIAMOND' | 'GOLD' | 'SILVER' | 'BRONZE' | 'PINNED';
export type SignalFilter = 'ALL' | 'HOT' | 'DECLINING' | 'AD_SUSPECTED';
export type TrendMetric = 'views' | 'subscribers' | 'videos' | 'weekday';

interface DashboardFilterBarProps {
  channels: Channel[];
  searchQuery: string;
  onSearchQueryChange: (val: string) => void;
  selectedTag: string;
  onSelectTag: (tag: string) => void;
  tagSummaries: { tag: string; count: number }[];
  rankFilter: RankFilter;
  onRankFilterChange: (val: RankFilter) => void;
  signalFilter: SignalFilter;
  onSignalFilterChange: (val: SignalFilter) => void;
  excludeAnomaly: boolean;
  onExcludeAnomalyChange: (val: boolean) => void;
  isAllTopVideosExpanded: boolean;
  onToggleAllTopVideos: () => void;
  isAllTrendExpanded: boolean;
  onToggleAllTrends: () => void;
  trendMetric: TrendMetric;
  onTrendMetricChange: (val: TrendMetric) => void;
  sortBy: SortKey;
  onSortByChange: (val: SortKey) => void;
  sortOrder: SortOrder;
  onToggleSortOrder: () => void;
}

export default function DashboardFilterBar({
  channels,
  searchQuery,
  onSearchQueryChange,
  selectedTag,
  onSelectTag,
  tagSummaries,
  rankFilter,
  onRankFilterChange,
  signalFilter,
  onSignalFilterChange,
  excludeAnomaly,
  onExcludeAnomalyChange,
  isAllTopVideosExpanded,
  onToggleAllTopVideos,
  isAllTrendExpanded,
  onToggleAllTrends,
  trendMetric,
  onTrendMetricChange,
  sortBy,
  onSortByChange,
  sortOrder,
  onToggleSortOrder,
}: DashboardFilterBarProps) {
  return (
    <div className={styles.controlsRow}>
      {/* キーワード検索窓 */}
      <div className={styles.searchWrapper}>
        <Search size={14} className={styles.searchIcon} />
        <input
          type="text"
          placeholder="チャンネル名・ハンドル名で検索..."
          value={searchQuery}
          onChange={(e) => onSearchQueryChange(e.target.value)}
          className={styles.searchInput}
        />
        {searchQuery && (
          <button
            onClick={() => onSearchQueryChange('')}
            className={styles.clearSearchBtn}
            title="検索文字をクリア"
          >
            <X size={12} />
          </button>
        )}
      </div>

      {/* タグフィルター */}
      <div className={styles.tagFilterWrapper}>
        <Tag size={13} className={styles.tagFilterIcon} />
        <select
          value={selectedTag}
          onChange={(e) => onSelectTag(e.target.value)}
          className={`${styles.tagSelect} ${selectedTag !== 'ALL' ? styles.tagSelectActive : ''}`}
          title="登録チャンネルのタグで絞り込み"
        >
          <option value="ALL">🏷️ タグ: すべて ({channels.length})</option>
          {tagSummaries.map((ts) => (
            <option key={ts.tag} value={ts.tag}>
              🏷️ {ts.tag} ({ts.count})
            </option>
          ))}
        </select>
        {selectedTag !== 'ALL' && (
          <button
            onClick={() => onSelectTag('ALL')}
            className={styles.clearTagBtn}
            title="タグフィルターを解除"
          >
            <X size={12} />
          </button>
        )}
      </div>

      {/* 規模ランク・ピン留めフィルターチップ */}
      <div className={styles.filterChipGroup}>
        <button
          className={`${styles.filterChip} ${rankFilter === 'ALL' ? styles.chipActive : ''}`}
          onClick={() => onRankFilterChange('ALL')}
        >
          すべて
        </button>
        <button
          className={`${styles.filterChip} ${rankFilter === 'DIAMOND' ? styles.chipActive : ''}`}
          onClick={() => onRankFilterChange('DIAMOND')}
          title="登録者数 10万人以上"
        >
          💎 10万+
        </button>
        <button
          className={`${styles.filterChip} ${rankFilter === 'GOLD' ? styles.chipActive : ''}`}
          onClick={() => onRankFilterChange('GOLD')}
          title="登録者数 1万人〜10万人未満"
        >
          🥇 1万+
        </button>
        <button
          className={`${styles.filterChip} ${rankFilter === 'SILVER' ? styles.chipActive : ''}`}
          onClick={() => onRankFilterChange('SILVER')}
          title="登録者数 1,000人〜1万人未満"
        >
          🥈 1千+
        </button>
        <button
          className={`${styles.filterChip} ${rankFilter === 'BRONZE' ? styles.chipActive : ''}`}
          onClick={() => onRankFilterChange('BRONZE')}
          title="登録者数 1,000人未満"
        >
          🥉 1千未満
        </button>
        <button
          className={`${styles.filterChip} ${rankFilter === 'PINNED' ? styles.chipActive : ''}`}
          onClick={() => onRankFilterChange('PINNED')}
          title="ピン留め済みチャンネルのみ表示"
        >
          📌 ピン留め
        </button>
        <button
          className={`${styles.filterChip} ${styles.hotFilterChip} ${signalFilter === 'HOT' ? styles.hotChipActive : ''}`}
          onClick={() => onSignalFilterChange(signalFilter === 'HOT' ? 'ALL' : 'HOT')}
          title="前日比で登録者+100名以上または再生数+2.0%以上急増中のチャンネル"
        >
          🔥 急成長 (
          {
            channels.filter(
              (c) => (c.daily_sub_growth ?? 0) >= 100 || (c.daily_view_growth_rate ?? 0) >= 2.0
            ).length
          }
          )
        </button>
        <button
          className={`${styles.filterChip} ${styles.declineFilterChip} ${signalFilter === 'DECLINING' ? styles.declineChipActive : ''}`}
          onClick={() => onSignalFilterChange(signalFilter === 'DECLINING' ? 'ALL' : 'DECLINING')}
          title="前日比で登録者数が減少中の衰退チャンネル"
        >
          📉 衰退 (
          {
            channels.filter(
              (c) => (c.daily_sub_growth ?? 0) < 0 || (c.daily_view_growth_rate ?? 0) < 0
            ).length
          }
          )
        </button>
        <button
          className={`${styles.filterChip} ${styles.adFilterChip} ${signalFilter === 'AD_SUSPECTED' ? styles.adChipActive : ''}`}
          onClick={() =>
            onSignalFilterChange(signalFilter === 'AD_SUSPECTED' ? 'ALL' : 'AD_SUSPECTED')
          }
          title="広告出稿や不自然な急増が疑われるチャンネルのみ表示"
        >
          📢 広告疑い ({channels.filter((c) => Boolean(c.anomaly_type)).length})
        </button>
        <button
          className={`${styles.excludeAnomalyBtn} ${excludeAnomaly ? styles.excludeAnomalyBtnActive : ''}`}
          onClick={() => onExcludeAnomalyChange(!excludeAnomaly)}
          title={
            excludeAnomaly
              ? '広告・異常疑いの除外を解除'
              : '広告出稿や業者依頼が疑われるチャンネルを一覧から除外'
          }
        >
          {excludeAnomaly ? '🚫 異常疑いを除外中' : '🛡️ 異常疑いを除外'}
        </button>
      </div>

      {/* 牽引動画TOP3一括制御ボタン */}
      <button
        onClick={onToggleAllTopVideos}
        className={`${styles.toggleAllTopVideosBtn} ${isAllTopVideosExpanded ? styles.toggleActiveTopVideos : ''}`}
        title={
          isAllTopVideosExpanded
            ? '表示中のチャンネルの牽引動画TOP3を一括で閉じる'
            : '表示中のチャンネルの牽引動画TOP3を一括で展開'
        }
      >
        <Flame size={14} className={isAllTopVideosExpanded ? styles.activeFlameIcon : ''} />
        <span>{isAllTopVideosExpanded ? 'TOP3一括閉じる' : 'TOP3一括表示'}</span>
      </button>

      {/* トレンドグラフ一括制御 */}
      <div className={styles.trendControlGroup}>
        <button
          onClick={onToggleAllTrends}
          className={`${styles.toggleAllTrendsBtn} ${isAllTrendExpanded ? styles.toggleActive : ''}`}
          title={
            isAllTrendExpanded
              ? '表示中のチャンネルのトレンド表示を一括で閉じる'
              : '表示中のチャンネルのトレンド表示を一括で展開'
          }
        >
          {isAllTrendExpanded ? (
            <>
              <TrendingDown size={14} />
              <span>一括閉じる</span>
            </>
          ) : (
            <>
              <TrendingUp size={14} />
              <span>トレンド一括表示</span>
            </>
          )}
        </button>

        <div className={styles.trendMetricSelectWrapper}>
          <BarChart2 size={14} className={styles.trendMetricIcon} />
          <select
            value={trendMetric}
            onChange={(e) => onTrendMetricChange(e.target.value as TrendMetric)}
            className={styles.trendMetricSelect}
            title="一括表示・切替する統計指標を選択"
          >
            <option value="views">🎬 指標: 総再生数</option>
            <option value="subscribers">👥 指標: 登録者数</option>
            <option value="videos">📹 指標: 動画数</option>
            <option value="weekday">📅 指標: 曜日別</option>
          </select>
        </div>
      </div>

      {/* ソートコントロール */}
      <div className={styles.sortControlGroup}>
        <div className={styles.sortSelectWrapper}>
          <ArrowUpDown size={14} className={styles.sortIcon} />
          <select
            value={sortBy}
            onChange={(e) => onSortByChange(e.target.value as SortKey)}
            className={styles.sortSelect}
            title="並び替え基準を選択"
          >
            <option value="custom">カスタム順 (手動ドラッグ順)</option>
            <option value="subscribers">登録者数順</option>
            <option value="views">総再生数順</option>
            <option value="videos">動画数順</option>
            <option value="avg_views">平均再生数順</option>
          </select>
        </div>

        {sortBy !== 'custom' && (
          <button
            onClick={onToggleSortOrder}
            className={styles.sortOrderBtn}
            title={
              sortOrder === 'desc'
                ? '多い順 (降順) -> 少ない順に切替'
                : '少ない順 (昇順) -> 多い順に切替'
            }
          >
            {sortOrder === 'desc' ? (
              <>
                <ArrowDown size={14} />
                <span>多い順</span>
              </>
            ) : (
              <>
                <ArrowUp size={14} />
                <span>少ない順</span>
              </>
            )}
          </button>
        )}
      </div>
    </div>
  );
}
