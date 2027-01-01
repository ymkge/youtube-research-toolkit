'use client';

import React, { useState } from 'react';
import { Tag, X, Plus } from 'lucide-react';
import { updateChannelTags } from '../utils/api';
import { useToast } from './Toast';
import styles from './ChannelCard.module.css';

interface ChannelTagEditorProps {
  channelId: number;
  tags?: string[];
  allAvailableTags?: string[];
  onUpdateTags?: (channelId: number, newTags: string[]) => void;
  onSelectTag?: (tag: string) => void;
}

export default function ChannelTagEditor({
  channelId,
  tags = [],
  allAvailableTags,
  onUpdateTags,
  onSelectTag,
}: ChannelTagEditorProps) {
  const [isAddingTag, setIsAddingTag] = useState(false);
  const [newTagInput, setNewTagInput] = useState('');
  const [isUpdatingTags, setIsUpdatingTags] = useState(false);
  const { showToast } = useToast();

  const handleAddTag = async (e: React.FormEvent) => {
    e.preventDefault();
    e.stopPropagation();
    const trimmed = newTagInput.trim();
    if (!trimmed || isUpdatingTags) return;

    if (tags.includes(trimmed)) {
      setNewTagInput('');
      setIsAddingTag(false);
      return;
    }

    const updatedTags = [...tags, trimmed];
    setIsUpdatingTags(true);
    try {
      await updateChannelTags(channelId, updatedTags);
      onUpdateTags?.(channelId, updatedTags);
      setNewTagInput('');
      setIsAddingTag(false);
    } catch (err: any) {
      console.error('タグ追加エラー:', err);
      showToast(err.message || 'タグの追加に失敗しました。', 'error');
    } finally {
      setIsUpdatingTags(false);
    }
  };

  const handleRemoveTag = async (e: React.MouseEvent, tagToRemove: string) => {
    e.stopPropagation();
    if (isUpdatingTags) return;

    const updatedTags = tags.filter((t) => t !== tagToRemove);
    setIsUpdatingTags(true);
    try {
      await updateChannelTags(channelId, updatedTags);
      onUpdateTags?.(channelId, updatedTags);
    } catch (err: any) {
      console.error('タグ削除エラー:', err);
      showToast(err.message || 'タグの削除に失敗しました。', 'error');
    } finally {
      setIsUpdatingTags(false);
    }
  };

  return (
    <div className={styles.tagsRow}>
      <div className={styles.tagsHeader}>
        <Tag size={12} className={styles.tagSectionIcon} />
        <span className={styles.tagSectionLabel}>タグ:</span>
      </div>
      <div className={styles.tagList}>
        {tags.map((tag) => (
          <span
            key={tag}
            className={styles.tagBadge}
            onClick={(e) => {
              e.stopPropagation();
              onSelectTag?.(tag);
            }}
            title={`クリックして「${tag}」で絞り込み`}
          >
            <span className={styles.tagText}>{tag}</span>
            <button
              type="button"
              className={styles.removeTagBtn}
              onClick={(e) => handleRemoveTag(e, tag)}
              title={`「${tag}」タグを削除`}
              disabled={isUpdatingTags}
            >
              <X size={10} />
            </button>
          </span>
        ))}

        {isAddingTag ? (
          <form
            className={styles.addTagForm}
            onSubmit={handleAddTag}
            onClick={(e) => e.stopPropagation()}
          >
            <input
              type="text"
              className={styles.addTagInput}
              placeholder="タグ名 (例: ポモドーロ)"
              value={newTagInput}
              onChange={(e) => setNewTagInput(e.target.value)}
              list={`datalist-tags-${channelId}`}
              autoFocus
              disabled={isUpdatingTags}
              onKeyDown={(e) => {
                if (e.key === 'Escape') {
                  setIsAddingTag(false);
                  setNewTagInput('');
                }
              }}
            />
            {allAvailableTags && allAvailableTags.length > 0 && (
              <datalist id={`datalist-tags-${channelId}`}>
                {allAvailableTags
                  .filter((t) => !tags.includes(t))
                  .map((t) => (
                    <option key={t} value={t} />
                  ))}
              </datalist>
            )}
            <button
              type="submit"
              className={styles.submitTagBtn}
              disabled={!newTagInput.trim() || isUpdatingTags}
            >
              追加
            </button>
            <button
              type="button"
              className={styles.cancelTagBtn}
              onClick={() => {
                setIsAddingTag(false);
                setNewTagInput('');
              }}
            >
              取消
            </button>
          </form>
        ) : (
          <button
            type="button"
            className={styles.addTagTriggerBtn}
            onClick={(e) => {
              e.stopPropagation();
              setIsAddingTag(true);
            }}
            title="新しいタグを追加"
            disabled={isUpdatingTags}
          >
            <Plus size={11} />
            <span>タグ追加</span>
          </button>
        )}
      </div>
    </div>
  );
}
