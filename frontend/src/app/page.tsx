'use client';

import React, { useEffect, useState } from 'react';
import { fetchChannels, Channel, deleteChannel, updateChannelPin, updateChannelsSort, fetchChannelAIAnalysis, AIAnalysisResponse } from './utils/api';
import ChannelRegisterForm from './components/ChannelRegisterForm';
import ChannelCard from './components/ChannelCard';
import AIAnalysisModal from './components/AIAnalysisModal';
import GrowthComparisonView from './components/GrowthComparisonView';
import { SyncStatusBanner } from './components/SyncStatusBanner';
import { MilestoneModal } from './components/MilestoneModal';
import { useToast } from './components/Toast';
import DashboardFilterBar, { SortKey, SortOrder, RankFilter, SignalFilter, TrendMetric } from './components/DashboardFilterBar';
import { LayoutDashboard, LineChart as LineChartIcon, RotateCcw, Trophy, Filter } from 'lucide-react';
import styles from './page.module.css';

export default function Home() {
  const { showToast } = useToast();
  const [activeTab, setActiveTab] = useState<'dashboard' | 'comparison'>('dashboard');
  const [channels, setChannels] = useState<Channel[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [draggedId, setDraggedId] = useState<number | null>(null);

  // フィルター＆ソート＆トレンド一括表示用ステート
  const [searchQuery, setSearchQuery] = useState('');
  const [selectedTag, setSelectedTag] = useState<string>('ALL');
  const [rankFilter, setRankFilter] = useState<RankFilter>('ALL');
  const [signalFilter, setSignalFilter] = useState<SignalFilter>('ALL');
  const [excludeAnomaly, setExcludeAnomaly] = useState(false);
  const [sortBy, setSortBy] = useState<SortKey>('custom');
  const [sortOrder, setSortOrder] = useState<SortOrder>('desc');
  const [isAllTrendExpanded, setIsAllTrendExpanded] = useState(false);
  const [trendMetric, setTrendMetric] = useState<TrendMetric>('views');
  const [isAllTopVideosExpanded, setIsAllTopVideosExpanded] = useState(false);

  // 全ユニークタグ一覧と各タグ件数の即時集計 (Single Source of Truth)
  const tagSummaries = React.useMemo(() => {
    const counts: Record<string, number> = {};
    channels.forEach((c) => {
      if (c.tags && Array.isArray(c.tags)) {
        c.tags.forEach((t) => {
          if (t && t.trim()) {
            const clean = t.trim();
            counts[clean] = (counts[clean] || 0) + 1;
          }
        });
      }
    });
    return Object.entries(counts)
      .map(([tag, count]) => ({ tag, count }))
      .sort((a, b) => b.count - a.count || a.tag.localeCompare(b.tag));
  }, [channels]);

  const allAvailableTags = React.useMemo(() => {
    return tagSummaries.map((s) => s.tag);
  }, [tagSummaries]);

  // タグ更新ハンドラー (既存メトリクス・バッジ欠落を完全に防ぐ安全マージ)
  const handleUpdateTags = (channelId: number, newTags: string[]) => {
    setChannels((prev) =>
      prev.map((c) => (c.id === channelId ? { ...c, tags: newTags } : c))
    );
  };

  // AI分析表示モーダル用のステート
  const [activeAnalysisChannel, setActiveAnalysisChannel] = useState<Channel | null>(null);
  const [isAILoading, setIsAILoading] = useState(false);
  const [aiAnalysis, setAiAnalysis] = useState<AIAnalysisResponse | null>(null);
  const [aiError, setAiError] = useState<string | null>(null);

  // マイルストーン表示モーダル用のステート
  const [isMilestoneModalOpen, setIsMilestoneModalOpen] = useState(false);

  // フィルター条件およびソート条件に基づいてチャンネル配列を動的に計算
  const filteredAndSortedChannels = React.useMemo(() => {
    // 1. キーワードおよびランク/ピン留め/急成長・衰退シグナルによるフィルタリング
    const filtered = channels.filter((channel) => {
      if (searchQuery.trim()) {
        const query = searchQuery.toLowerCase().trim();
        const matchTitle = channel.title.toLowerCase().includes(query);
        const matchUrl = channel.custom_url ? channel.custom_url.toLowerCase().includes(query) : false;
        if (!matchTitle && !matchUrl) return false;
      }

      if (excludeAnomaly && channel.anomaly_type) {
        return false;
      }

      if (selectedTag !== 'ALL') {
        if (!channel.tags || !channel.tags.includes(selectedTag)) {
          return false;
        }
      }

      if (signalFilter === 'HOT') {
        const isSubHot = (channel as any).daily_sub_growth !== undefined && (channel as any).daily_sub_growth >= 100;
        const isViewHot = (channel as any).daily_view_growth_rate !== undefined && (channel as any).daily_view_growth_rate >= 2.0;
        if (!isSubHot && !isViewHot) return false;
      } else if (signalFilter === 'DECLINING') {
        const isSubDeclining = (channel as any).daily_sub_growth !== undefined && (channel as any).daily_sub_growth < 0;
        const isViewDeclining = (channel as any).daily_view_growth_rate !== undefined && (channel as any).daily_view_growth_rate < 0;
        if (!isSubDeclining && !isViewDeclining) return false;
      } else if (signalFilter === 'AD_SUSPECTED') {
        if (!channel.anomaly_type) return false;
      }

      const subs = channel.subscriber_count || 0;
      switch (rankFilter) {
        case 'DIAMOND':
          return subs >= 100000;
        case 'GOLD':
          return subs >= 10000 && subs < 100000;
        case 'SILVER':
          return subs >= 1000 && subs < 10000;
        case 'BRONZE':
          return subs < 1000;
        case 'PINNED':
          return channel.is_pinned === true;
        case 'ALL':
        default:
          return true;
      }
    });

    // 2. ソート順を適用
    return filtered.sort((a, b) => {
      if (a.is_pinned !== b.is_pinned) {
        return a.is_pinned ? -1 : 1;
      }

      if (sortBy === 'custom') {
        return a.sort_order - b.sort_order;
      }

      let valA = 0;
      let valB = 0;

      switch (sortBy) {
        case 'subscribers':
          valA = a.subscriber_count || 0;
          valB = b.subscriber_count || 0;
          break;
        case 'views':
          valA = a.view_count || 0;
          valB = b.view_count || 0;
          break;
        case 'videos':
          valA = a.video_count || 0;
          valB = b.video_count || 0;
          break;
        case 'avg_views':
          valA = a.average_views_per_video || 0;
          valB = b.average_views_per_video || 0;
          break;
      }

      return sortOrder === 'desc' ? valB - valA : valA - valB;
    });
  }, [channels, searchQuery, selectedTag, rankFilter, signalFilter, excludeAnomaly, sortBy, sortOrder]);

  const resetFilters = () => {
    setSearchQuery('');
    setSelectedTag('ALL');
    setRankFilter('ALL');
    setSignalFilter('ALL');
    setExcludeAnomaly(false);
  };

  const handleShowAIAnalysis = async (channel: Channel, forceReanalyze: boolean = false) => {
    setActiveAnalysisChannel(channel);
    setIsAILoading(true);
    setAiError(null);
    setAiAnalysis(null);

    try {
      const data = await fetchChannelAIAnalysis(channel.id, forceReanalyze);
      setAiAnalysis(data);
    } catch (err: any) {
      setAiError(err.message || 'AI分析の生成に失敗しました。');
      console.error('AI分析のロードに失敗しました:', err);
    } finally {
      setIsAILoading(false);
    }
  };

  const handleForceReanalyze = () => {
    if (activeAnalysisChannel) {
      handleShowAIAnalysis(activeAnalysisChannel, true);
    }
  };

  const loadChannels = async () => {
    try {
      setIsLoading(true);
      const data = await fetchChannels();
      setChannels(data);
    } catch (err: any) {
      setError(err.message || 'チャンネルデータの取得に失敗しました。');
    } finally {
      setIsLoading(false);
    }
  };

  useEffect(() => {
    loadChannels();
  }, []);

  const handleRegisterSuccess = (newChannel: Channel) => {
    // すでに同じチャンネルが存在する場合は最新データに置き換え、無い場合は追加
    setChannels((prev) => {
      const exists = prev.some((c) => c.youtube_channel_id === newChannel.youtube_channel_id);
      let updatedList = [];
      if (exists) {
        updatedList = prev.map((c) =>
          c.youtube_channel_id === newChannel.youtube_channel_id ? newChannel : c
        );
      } else {
        updatedList = [...prev, newChannel];
      }

      // ピン留め順 ➔ ソート順で再ソートして整合性を維持
      return [...updatedList].sort((a, b) => {
        if (a.is_pinned !== b.is_pinned) {
          return a.is_pinned ? -1 : 1;
        }
        return a.sort_order - b.sort_order;
      });
    });
  };

  const handleDeleteChannel = async (channelId: number) => {
    try {
      await deleteChannel(channelId);
      // 削除成功時にローカルステートから除外
      setChannels((prev) => prev.filter((c) => c.id !== channelId));
    } catch (err: any) {
      showToast(err.message || '削除中にエラーが発生しました。', 'error');
      throw err; // 子コンポーネントにエラーを伝える
    }
  };

  const handlePinToggle = async (channelId: number, isPinned: boolean) => {
    try {
      const updatedChannel = await updateChannelPin(channelId, isPinned);
      
      setChannels((prev) => {
        const next = prev.map((c) => (c.id === channelId ? updatedChannel : c));
        // ピン留め優先、次に sort_order 順に再ソート
        return [...next].sort((a, b) => {
          if (a.is_pinned !== b.is_pinned) {
            return a.is_pinned ? -1 : 1;
          }
          return a.sort_order - b.sort_order;
        });
      });
    } catch (err: any) {
      showToast(err.message || 'ピン留めの更新に失敗しました。', 'error');
      throw err;
    }
  };

  // ドラッグ＆ドロップハンドラ
  const handleDragStart = (e: React.DragEvent, id: number) => {
    setDraggedId(id);
    e.dataTransfer.effectAllowed = 'move';
    e.dataTransfer.setData('text/plain', id.toString());
  };

  const handleDragOver = (e: React.DragEvent, overId: number) => {
    e.preventDefault();
    if (draggedId === null || draggedId === overId) return;

    setChannels((prev) => {
      const draggedIdx = prev.findIndex((c) => c.id === draggedId);
      const overIdx = prev.findIndex((c) => c.id === overId);

      if (draggedIdx === -1 || overIdx === -1) return prev;

      const draggedCard = prev[draggedIdx];
      const overCard = prev[overIdx];

      // UX向上: ピンエリアに運ばれたカードは自動でピン状態をターゲットに合わせる
      if (draggedCard.is_pinned !== overCard.is_pinned) {
        draggedCard.is_pinned = overCard.is_pinned;
      }

      const next = [...prev];
      next.splice(draggedIdx, 1);
      next.splice(overIdx, 0, draggedCard);
      return next;
    });
  };

  const handleDragEnd = async () => {
    if (draggedId === null) return;
    setDraggedId(null);
    setSortBy('custom'); // ドラッグ＆ドロップ完了時はカスタム順に復帰

    // 最終的な表示順を抽出して一括保存
    const ids = channels.map((c) => c.id);
    try {
      await updateChannelsSort(ids);

      // ピン状態がドラッグによって変わったカードをDB側にも非同期で保存
      const activeCard = channels.find((c) => c.id === draggedId);
      if (activeCard) {
        await updateChannelPin(activeCard.id, activeCard.is_pinned);
      }
    } catch (err: any) {
      console.error('並び順の保存に失敗しました:', err);
    }
  };

  return (
    <div className={styles.container}>
      <header className={styles.header}>
        <div className={styles.logoArea}>
          <h1 className={styles.title}>YouTube Research Toolkit</h1>
          <p className={styles.subtitle}>
            競合チャンネルの成長プロセスを追跡し、差別化のポジショニングを分析する
          </p>
        </div>

        {/* タブナビゲーション */}
        <div className={styles.tabNav}>
          <button
            className={`${styles.tabBtn} ${activeTab === 'dashboard' ? styles.tabActive : ''}`}
            onClick={() => setActiveTab('dashboard')}
          >
            <LayoutDashboard size={16} />
            <span>ダッシュボード</span>
            {channels.length > 0 && (
              <span className={styles.tabBadge}>{channels.length}</span>
            )}
          </button>
          <button
            className={`${styles.tabBtn} ${activeTab === 'comparison' ? styles.tabActive : ''}`}
            onClick={() => setActiveTab('comparison')}
          >
            <LineChartIcon size={16} />
            <span>成長率比較分析</span>
          </button>

          {/* 🏆 達成マイルストーンモーダル起動ボタン */}
          <button
            className={styles.milestoneTabBtn}
            onClick={() => setIsMilestoneModalOpen(true)}
            title="1K/10K/100K到達日・達成スピード一覧を確認"
          >
            <Trophy size={16} />
            <span>達成マイルストーン</span>
          </button>
        </div>
      </header>

      <main className={styles.main}>
        <SyncStatusBanner onRefreshData={loadChannels} />
        {activeTab === 'dashboard' ? (
          <>
            <section className={styles.registerSection}>
              <ChannelRegisterForm onRegisterSuccess={handleRegisterSuccess} />
            </section>

            <section className={styles.dashboardSection}>
              <div className={styles.sectionHeader}>
                <div className={styles.titleInfo}>
                  <h2 className={styles.sectionTitle}>追跡中の競合チャンネル</h2>
                  {!isLoading && (
                    <span className={styles.countBadge}>
                      表示: <strong>{filteredAndSortedChannels.length}</strong> / {channels.length} 件
                    </span>
                  )}
                </div>

                {/* 検索・フィルター ＆ ソートコントロール */}
                {!isLoading && channels.length > 0 && (
                  <DashboardFilterBar
                    channels={channels}
                    searchQuery={searchQuery}
                    onSearchQueryChange={setSearchQuery}
                    selectedTag={selectedTag}
                    onSelectTag={setSelectedTag}
                    tagSummaries={tagSummaries}
                    rankFilter={rankFilter}
                    onRankFilterChange={setRankFilter}
                    signalFilter={signalFilter}
                    onSignalFilterChange={setSignalFilter}
                    excludeAnomaly={excludeAnomaly}
                    onExcludeAnomalyChange={setExcludeAnomaly}
                    isAllTopVideosExpanded={isAllTopVideosExpanded}
                    onToggleAllTopVideos={() => setIsAllTopVideosExpanded(!isAllTopVideosExpanded)}
                    isAllTrendExpanded={isAllTrendExpanded}
                    onToggleAllTrends={() => setIsAllTrendExpanded(!isAllTrendExpanded)}
                    trendMetric={trendMetric}
                    onTrendMetricChange={setTrendMetric}
                    sortBy={sortBy}
                    onSortByChange={setSortBy}
                    sortOrder={sortOrder}
                    onToggleSortOrder={() => setSortOrder(sortOrder === 'desc' ? 'asc' : 'desc')}
                  />
                )}
              </div>

              {isLoading ? (
                <div className={styles.loadingArea}>
                  <span className={styles.spinner}></span>
                  <p>チャンネルデータを読み込み中...</p>
                </div>
              ) : error ? (
                <div className={styles.errorArea}>
                  <p>{error}</p>
                  <button onClick={loadChannels} className={styles.retryButton}>
                    再試行
                  </button>
                </div>
              ) : channels.length === 0 ? (
                <div className={styles.emptyArea}>
                  <p>現在追跡中のチャンネルはありません。</p>
                  <p className={styles.emptyTip}>
                    上のフォームから、競合チャンネルのID（UC...）またはハンドル名（@...）を登録してください。
                  </p>
                </div>
              ) : filteredAndSortedChannels.length === 0 ? (
                <div className={styles.emptyFilterState}>
                  <Filter size={32} className={styles.emptyFilterIcon} />
                  <h3>条件に一致するチャンネルが見つかりませんでした</h3>
                  <p>検索キーワードや指定されたフィルター条件を変更してお試しください。</p>
                  <button onClick={resetFilters} className={styles.resetFilterBtn}>
                    <RotateCcw size={14} />
                    <span>フィルターをリセット</span>
                  </button>
                </div>
              ) : (
                <div className={styles.grid}>
                  {filteredAndSortedChannels.map((channel) => (
                    <ChannelCard 
                      key={channel.id} 
                      channel={channel} 
                      onDelete={handleDeleteChannel}
                      onPinToggle={handlePinToggle}
                      onDragStart={handleDragStart}
                      onDragOver={handleDragOver}
                      onDragEnd={handleDragEnd}
                      isDraggingNow={channel.id === draggedId}
                      onShowAIAnalysis={handleShowAIAnalysis}
                      isAllTrendExpanded={isAllTrendExpanded}
                      allTrendMetric={trendMetric}
                      isAllTopVideosExpanded={isAllTopVideosExpanded}
                      isHotFilterActive={signalFilter === 'HOT'}
                      onSelectTag={(tag) => setSelectedTag(tag)}
                      onUpdateTags={handleUpdateTags}
                      allAvailableTags={allAvailableTags}
                    />
                  ))}
                </div>
              )}
            </section>
          </>
        ) : (
          <section className={styles.comparisonSection}>
            <GrowthComparisonView />
          </section>
        )}
      </main>

      {/* 🤖 AI分析結果詳細モーダル */}
      <AIAnalysisModal
        isOpen={activeAnalysisChannel !== null}
        onClose={() => setActiveAnalysisChannel(null)}
        isLoading={isAILoading}
        error={aiError}
        analysis={aiAnalysis}
        channelTitle={activeAnalysisChannel?.title || ''}
        onReanalyze={handleForceReanalyze}
      />

      {/* 🏆 マイルストーン達成日一覧モーダル */}
      <MilestoneModal
        isOpen={isMilestoneModalOpen}
        onClose={() => setIsMilestoneModalOpen(false)}
      />
    </div>
  );
}
