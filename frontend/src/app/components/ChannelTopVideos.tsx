'use client';

import React from 'react';
import { Flame, RotateCw, Play, ExternalLink } from 'lucide-react';
import { TopVideo } from '../utils/api';
import styles from './ChannelCard.module.css';

interface ChannelTopVideosProps {
  topVideos?: TopVideo[];
  isSyncingVideos: boolean;
  onSyncVideos: (e: React.MouseEvent) => void;
  formatNumber: (num: number) => string;
  formatDate: (dateStr: string | null) => string;
}

export default function ChannelTopVideos({
  topVideos,
  isSyncingVideos,
  onSyncVideos,
  formatNumber,
  formatDate,
}: ChannelTopVideosProps) {
  return (
    <div className={styles.topVideosSection}>
      <div className={styles.topVideosHeader}>
        <div className={styles.topVideosTitle}>
          <Flame size={14} className={styles.topVideosHeaderIcon} />
          <span>前日急増動画 TOP3（急成長要因）</span>
        </div>
        <div className={styles.topVideosHeaderRight}>
          <span className={styles.topVideosSub}>前日再生数増分 / 累計</span>
          <button
            className={`${styles.syncVideosBtn} ${isSyncingVideos ? styles.syncSpinning : ''}`}
            onClick={onSyncVideos}
            title="このチャンネルの動画再生数を今すぐ再同期"
            disabled={isSyncingVideos}
          >
            <RotateCw size={11} />
          </button>
        </div>
      </div>

      {topVideos && topVideos.length > 0 ? (
        <div className={styles.topVideosList}>
          {topVideos.map((vid, idx) => (
            <a
              key={vid.youtube_video_id || vid.id}
              href={`https://www.youtube.com/watch?v=${vid.youtube_video_id}`}
              target="_blank"
              rel="noopener noreferrer"
              className={styles.topVideoItem}
              title={`${vid.title} (前日増加: +${(vid.daily_view_growth || 0).toLocaleString()}回 / 累計: ${vid.view_count.toLocaleString()}回)`}
            >
              <div className={styles.topVideoRankBadge}>
                {idx === 0 ? '🥇' : idx === 1 ? '🥈' : '🥉'}
              </div>
              <div className={styles.topVideoThumbnailWrapper}>
                {vid.thumbnail_url ? (
                  <img
                    src={vid.thumbnail_url}
                    alt={vid.title}
                    className={styles.topVideoThumbnail}
                    referrerPolicy="no-referrer"
                    loading="lazy"
                    decoding="async"
                  />
                ) : (
                  <div className={styles.topVideoThumbnailPlaceholder}>
                    <Play size={14} />
                  </div>
                )}
                {vid.is_short && (
                  <span className={styles.topVideoShortTag}>Shorts</span>
                )}
              </div>
              <div className={styles.topVideoContent}>
                <div className={styles.topVideoItemTitle}>{vid.title}</div>
                <div className={styles.topVideoStatsRow}>
                  {vid.daily_view_growth !== undefined && vid.daily_view_growth > 0 ? (
                    <span
                      className={styles.growthHitBadge}
                      title={`前日からの再生数増加: +${vid.daily_view_growth.toLocaleString()}回`}
                    >
                      🔥 前日 +{vid.daily_view_growth.toLocaleString()}回
                    </span>
                  ) : null}

                  <span
                    className={styles.topVideoViewCount}
                    title={`累計再生数: ${vid.view_count.toLocaleString()}回${vid.multiplier_vs_avg ? ` (チャンネル平均の ${vid.multiplier_vs_avg.toFixed(1)}倍)` : ''}`}
                  >
                    <Play size={10} className={styles.statMiniIcon} />
                    {formatNumber(vid.view_count)}回
                  </span>

                  <span className={styles.topVideoPublishDate} title={`公開日: ${formatDate(vid.published_at)}`}>
                    {formatDate(vid.published_at)}
                  </span>
                </div>
              </div>
              <ExternalLink size={12} className={styles.topVideoLinkIcon} />
            </a>
          ))}
        </div>
      ) : (
        <div className={styles.topVideosEmpty}>
          動画データが同期されていないか、動画が存在しません。
        </div>
      )}
    </div>
  );
}
