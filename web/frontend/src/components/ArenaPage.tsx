import { useState, useEffect, useMemo, useRef } from 'react';
import {
  fetchArenaConfig,
  saveArenaConfig,
  fetchArenaHistory,
  runArena,
  reviewMaterial,
  fetchArenaStatus,
  pickArenaCandidate,
  fetchIdeas,
  saveStoryFeedback,
} from '../lib/api';
import type {
  StorySource,
  MaterialReview,
  ArenaModelOption,
  ArenaHistoryItem,
  ArenaStatusResp,
  ArenaCandidate,
} from '../lib/api';

import StoryReview from './StoryReview';

type SimpleIdea = { id: string; title: string; source_url?: string; url?: string; note?: string };

function extractIdeaUrl(it: SimpleIdea): string {
  if (it.source_url) return it.source_url;
  if (it.url && /^https?:\/\//i.test(it.url.trim())) return it.url.trim();
  const m = (it.note || '').match(/https?:\/\/[^\s"'<>]+/i);
  return m ? m[0] : '';
}

interface ArenaPageProps {
  onSendToChat: (prompt: string) => void;
  onOpenOutput: (relPath: string) => void;
  embedded?: boolean;
  profile?: string;
}

type CardTab = 'story' | 'pages' | 'copy' | 'review';

export default function ArenaPage({ onSendToChat, onOpenOutput, embedded, profile }: ArenaPageProps) {
  const [selected, setSelected] = useState<string[]>([]);
  const [available, setAvailable] = useState<ArenaModelOption[]>([]);
  const [magpieErr, setMagpieErr] = useState<string | null>(null);
  const [customId, setCustomId] = useState('');
  const [savingCfg, setSavingCfg] = useState(false);
  const [cfgNotice, setCfgNotice] = useState('');
  const [needsRestart, setNeedsRestart] = useState(false);
  const [showPicker, setShowPicker] = useState(true);

  const [sourceType, setSourceType] = useState<StorySource>('external');
  const [note, setNote] = useState('');
  const [fromIdea, setFromIdea] = useState(false);
  const [feedback, setFeedback] = useState<Record<string, string>>({});
  const [sourceText, setSourceText] = useState('');
  const [sourceUrl, setSourceUrl] = useState('');
  const [selectedIdeaTitle, setSelectedIdeaTitle] = useState('');
  const [showFullSource, setShowFullSource] = useState(false);
  const [ideas, setIdeas] = useState<SimpleIdea[]>([]);
  const [history, setHistory] = useState<ArenaHistoryItem[]>([]);
  const [activeDir, setActiveDir] = useState('');
  const [status, setStatus] = useState<ArenaStatusResp | null>(null);
  const [review, setReview] = useState<MaterialReview>();
  const needsReview = sourceType !== 'fiction' && !review;
  const [starting, setStarting] = useState(false);
  const [runErr, setRunErr] = useState('');

  const [cardTabs, setCardTabs] = useState<Record<string, CardTab>>({});
  const [pickingIdx, setPickingIdx] = useState<string | null>(null);
  const [pickResult, setPickResult] = useState<{ idx: string; ok: boolean; msg: string; dir: string } | null>(null);

  const pollTimer = useRef<number | null>(null);

  const loadConfig = async (): Promise<string[]> => {
    try {
      const res = await fetchArenaConfig();
      if (!res.story_editor || !res.reviewed_candidates || !res.story_review) {
        setNeedsRestart(true);
        return [];
      }
      const sel = res.selected || [];
      setSelected(sel);
      setAvailable(res.available || []);
      setMagpieErr(res.magpie_error || null);
      return sel;
    } catch (e) {
      setCfgNotice(`读取模型列表失败：${e instanceof Error ? e.message : String(e)}`);
      return [];
    }
  };

  const loadHistory = async (autoSelectLatest = false) => {
    try {
      const res = await fetchArenaHistory();
      const items = res.items || [];
      setHistory(items);
      if (autoSelectLatest && items.length > 0 && !activeDir) {
        setActiveDir(items[0].dir_name);
      }
    } catch {
      /* ignore */
    }
  };

  useEffect(() => {
    void loadConfig();
    void loadHistory(true);
    fetchIdeas()
      .then((list) => setIdeas(list || []))
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (pollTimer.current) {
      window.clearInterval(pollTimer.current);
      pollTimer.current = null;
    }
    if (!activeDir) return;
    setStatus(null);
    setPickResult(null);
    setCardTabs({});
    let cancelled = false;
    const pull = async () => {
      try {
        const s = await fetchArenaStatus(activeDir);
        if (cancelled) return;
        if (s.candidates.some(candidate => !candidate.candidate_id || !candidate.delivery_status)) {
          setNeedsRestart(true);
          if (pollTimer.current) window.clearInterval(pollTimer.current);
          return;
        }
        setStatus(s);
        if (!s.running && pollTimer.current) {
          window.clearInterval(pollTimer.current);
          pollTimer.current = null;
          void loadHistory(false);
        }
      } catch {
        /* ignore */
      }
    };
    void pull();
    pollTimer.current = window.setInterval(pull, 3000);
    return () => {
      cancelled = true;
      if (pollTimer.current) {
        window.clearInterval(pollTimer.current);
        pollTimer.current = null;
      }
    };
  }, [activeDir]);

  const groupedAvailable = useMemo(() => {
    const map = new Map<string, ArenaModelOption[]>();
    for (const m of available) {
      const list = map.get(m.group) || [];
      list.push(m);
      map.set(m.group, list);
    }
    return Array.from(map.entries());
  }, [available]);

  const toggleModel = (id: string) => {
    setCfgNotice('');
    setSelected((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  const addCustomModel = () => {
    const id = customId.trim();
    if (!id) return;
    if (!available.some((m) => m.id === id)) {
      setAvailable((prev) => [...prev, { id, name: id, group: '自定义' }]);
    }
    if (!selected.includes(id)) {
      setSelected((prev) => [...prev, id]);
    }
    setCustomId('');
    setCfgNotice('');
  };

  const handleSaveConfig = async () => {
    if (selected.length === 0) {
      setCfgNotice('至少勾选 1 个参赛模型');
      return;
    }
    setSavingCfg(true);
    setCfgNotice('');
    try {
      const res = await saveArenaConfig(selected);
      setSelected(res.selected);
      setCfgNotice(`已保存 ${res.selected.length} 个默认参赛模型（审核后确认创作时使用这套阵容）`);
    } catch (e) {
      setCfgNotice(`保存失败：${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setSavingCfg(false);
    }
  };

  const handleStartRun = async () => {
    const txt = sourceText.trim();
    if (!txt) {
      setRunErr('请先粘贴故事素材，或者从上方下拉框选一条选题');
      return;
    }
    if (selected.length === 0) {
      setRunErr('请至少勾选 1 个参赛模型');
      return;
    }
    setRunErr('');
    setPickResult(null);
    setStarting(true);
    try {
      if (needsReview) {
        setReview(await reviewMaterial({ text: txt, models: selected, source_url: sourceUrl, source_type: sourceType, from_idea: fromIdea }));
        return;
      }
      await saveArenaConfig(selected).catch(() => {});
      const res = await runArena(txt, selected, sourceUrl, {
        review_id: review?.review_id, profile: profile || '图文故事', note, source_type: sourceType, from_idea: fromIdea,
      });
      setActiveDir(res.dir_name);
      setStatus({
        dir_name: res.dir_name,
        running: true,
        models: res.models,
        source: txt,
        source_url: sourceUrl,
        candidates: [],
      });
      void loadHistory(false);
    } catch (e) {
      setRunErr(e instanceof Error ? e.message : String(e));
    } finally {
      setStarting(false);
    }
  };

  const handlePick = async (candidate: ArenaCandidate, skipGate = false) => {
    if (!activeDir || activeDir !== status?.dir_name) return;
    const idx = candidate.candidate_id;
    setPickingIdx(idx);
    setPickResult(null);
    try {
      const res = await pickArenaCandidate(activeDir, candidate.index, { candidate_id: idx, skip_structure_gate: skipGate });
      setPickResult({
        idx, ok: res.ok, dir: res.dir_name,
        msg: res.ok ? '已生成可编辑分镜和配文，可在上方切换查看。' : (res.output || '请核对编辑意见'),
      });
      if (res.ok) {
        const updated = await fetchArenaStatus(activeDir);
        setStatus((prev) => prev?.dir_name === activeDir ? updated : prev);
        setCardTabs((prev) => ({ ...prev, [idx]: 'pages' }));
      }
    } catch (e) {
      setPickResult({ idx, ok: false, msg: e instanceof Error ? e.message : String(e), dir: activeDir });
    } finally {
      setPickingIdx(null);
    }
  };

  const saveExample = async (candidate: ArenaCandidate, kind: 'approved' | 'rejected') => {
    const reason = kind === 'rejected' ? window.prompt('这次哪一点最不自然？下次遇到相似素材时会提醒编辑。') : '';
    if (reason === null || (kind === 'rejected' && !reason.trim())) return;
    const id = candidate.candidate_id;
    try {
      await saveStoryFeedback(activeDir, candidate, kind, reason);
      setFeedback((prev) => ({ ...prev, [id]: kind === 'approved' ? '已收为好稿' : '已记录问题' }));
    } catch (e) {
      setFeedback((prev) => ({ ...prev, [id]: String(e) }));
    }
  };

  const cardStyle: React.CSSProperties = {
    background: 'var(--surface)',
    border: '1px solid var(--border)',
    borderRadius: 12,
    padding: 16,
    color: 'var(--text)',
  };

  const pillBtn = (active: boolean): React.CSSProperties => ({
    padding: '5px 10px',
    borderRadius: 999,
    fontSize: 12,
    cursor: 'pointer',
    border: active ? '1px solid var(--accent)' : '1px solid var(--border-strong)',
    background: active ? 'var(--accent)' : 'var(--surface-2)',
    color: active ? 'var(--on-accent)' : 'var(--text)',
    transition: 'all 0.15s',
  });

  const passed = status?.candidates.filter(c => c.delivery_status === 'ready') ?? [];
  const renderCandidateCard = (c: ArenaCandidate) => {
    const id = c.candidate_id;
    const pending = c.delivery_status === 'pending';
    const reviewNeeded = c.delivery_status === 'revise';
    const blocked = pending || reviewNeeded;
    const tab = cardTabs[id] || (blocked && c.review ? 'review' : 'story');
    const g = c.gates;
    const d = c.data;
    const pages = d?.storyboard?.pages || [];
    const copy = d?.copy;
    const tabs: [CardTab, string][] = [['story', '整篇故事']];
    if (c.review || c.layout_review || g) tabs.push(['review', '编辑意见']);
    if (pages.length) tabs.push(['pages', '分镜 (' + pages.length + '页)']);
    if (copy) tabs.push(['copy', '配文']);

    return (
      <div
        key={id}
        style={{
          ...cardStyle,
          display: 'flex',
          flexDirection: 'column',
          gap: 10,
          minWidth: 0,
        }}
      >
        {/* 卡片头部 */}
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 8 }}>
          <div style={{ minWidth: 0 }}>
            <div style={{ fontWeight: 700, fontSize: 14, wordBreak: 'break-all', color: 'var(--text)' }}>
              #{c.index} · {c.model}
            </div>
            <div style={{ fontSize: 12, color: 'var(--text-secondary)', marginTop: 3 }}>
              {c.elapsed_s}s · {d?.flavor || c.assigned_tag || '自由叙事'}
            </div>
          </div>
          {c.ok && <span style={{ fontSize: 12, color: pending || reviewNeeded ? 'var(--text)' : 'var(--text-secondary)' }}>
            {c.picked ? '已采纳' : pending ? '审稿未完成' : reviewNeeded ? '待修改' : c.delivery_status === 'legacy' ? '历史稿' : c.revised ? '返修后通过' : '审稿通过'}
          </span>}
        </div>
        {c.delivery_status === 'failed' ? (
          <div style={{ fontSize: 12, color: '#b91c1c', whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
            {c.error || '调用失败'}
          </div>
        ) : (
          <>
            {/* 切换页签 */}
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, borderBottom: '1px solid var(--border, rgba(0,0,0,0.08))', paddingBottom: 8 }}>
              {tabs.map(([k, lbl]) => (
                <button
                  key={k}
                  type="button"
                  onClick={() => setCardTabs((prev) => ({ ...prev, [id]: k }))}
                  style={pillBtn(tab === k)}
                >
                  {lbl}
                </button>
              ))}
            </div>

            {/* 内容展示区 */}
            <div style={{
              fontSize: 13,
              lineHeight: 1.7,
              maxHeight: 340,
              overflowY: 'auto',
              paddingRight: 4,
              whiteSpace: 'pre-wrap',
              color: 'var(--text)',
            }}>
              {tab === 'story' && (d?.full_story || '（无完整故事稿）')}
              {tab === 'review' && (
                <div>
                  {d?.note && <p>{d.note}</p>}
                  {d?.additions && <p>新增细节 · {d.additions.join('、') || '作者未申报新增'}</p>}
                  {c.review && <p>{c.review.model} 审阅 · {c.review.summary}</p>}
                  {c.revision_error && <p>返修未完成 · {c.revision_error}</p>}
                  {c.review?.issues.map((issue, i) => (
                    <p key={i}>{issue.where} 「{issue.quote}」{issue.problem} {issue.suggestion}</p>
                  ))}
                  {c.layout_review && <p>分镜复审 · {c.layout_review.summary}</p>}
                  {c.layout_review?.issues?.map((issue, i) => (
                    <p key={i}>{issue.where} 「{issue.quote}」{issue.problem} {issue.suggestion}</p>
                  ))}
                  {c.layout_warnings?.map((msg, i) => <p key={i}>{msg}</p>)}
                  {c.copy_check?.messages.map((msg, i) => <p key={i}>{msg}</p>)}
                  {g && <p>历史记录 · 查重{g.copy_gate_passed ? '通过' : '需复核'}，分镜与配文{g.structure_sb_passed && g.structure_cp_passed ? '通过' : '需复核'}</p>}
                  {Boolean(g?.quote_leak_pages?.length) && <p>旁白含引号的页码 · {g?.quote_leak_pages?.join('、')}</p>}
                </div>
              )}
              {tab === 'pages' && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                  {pages.map((pg, i) => (
                    <div key={i} style={{
                      padding: '6px 8px',
                      borderRadius: 8,
                      background: 'var(--bg-subtle, rgba(127,127,127,0.06))',
                    }}>
                      <div><b>P{i + 1}</b>：{pg.narration || '（无旁白）'}</div>
                      {(pg.dialogues || []).length > 0 && (
                        <div style={{ fontSize: 12, color: 'var(--text-secondary, #555)', marginTop: 3 }}>
                          气泡：{(pg.dialogues || []).map((dl) => `${dl.speaker || '角色'}：「${dl.text || ''}」`).join(' / ')}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
              {tab === 'copy' && (
                <div>
                  <div style={{ fontWeight: 700, marginBottom: 8 }}>{copy?.title || '（无标题）'}</div>
                  <div>{copy?.body || '（无正文）'}</div>
                  {(copy?.tags || []).length > 0 && (
                    <div style={{ marginTop: 10, fontSize: 12, color: 'var(--accent, #2563eb)' }}>
                      {(copy?.tags || []).map((t) => `#${t.replace(/^#/, '')}`).join(' ')}
                    </div>
                  )}
                </div>
              )}
            </div>

            {d?.full_story && <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', fontSize: 12 }}>
              <button type="button" className="btn btn-sm" onClick={() => void saveExample(c, 'approved')}>收为好稿</button>
              <button type="button" className="btn btn-sm" onClick={() => void saveExample(c, 'rejected')}>记录问题</button>
              <span role="status">{feedback[id]}</span>
            </div>}
            {/* 底部采纳操作 */}
            <div style={{ marginTop: 'auto', paddingTop: 8, borderTop: '1px solid var(--border, rgba(0,0,0,0.08))', display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <button
                type="button"
                className="btn btn-primary"
                disabled={pickingIdx !== null || Boolean(status?.running) || c.picked || blocked}
                onClick={() => void handlePick(c)}
                style={{ fontSize: 12, padding: '6px 12px' }}
              >
                {pickingIdx === id ? '分镜与审稿中…' : c.picked ? '已采纳' : blocked ? '暂未通过' : pages.length ? '采纳此稿' : '采纳并生成分镜'}
              </button>
              {c.copy_check?.passed !== false && !c.picked && !status?.running && (
                (blocked && tab === 'review') || (pickResult && pickResult.idx === id && !pickResult.ok
                && /有待核实的编辑意见|分镜待核实|分镜检查/.test(pickResult.msg))) && (
                <button
                  type="button"
                  className="btn"
                  disabled={pickingIdx !== null}
                  onClick={() => void handlePick(c, true)}
                  style={{ fontSize: 12, padding: '6px 10px' }}
                >
                  已人工核对，保留并生成分镜
                </button>
              )}
              {(c.picked || (pickResult && pickResult.idx === id && pickResult.ok)) && (
                <>
                  <button
                    type="button"
                    className="btn"
                    style={{ fontSize: 12, padding: '6px 10px' }}
                    onClick={() => onSendToChat(`请对 outputs/${activeDir} 直接使用 baicatcha 生图（默认走 API，封面带字），检查图片后整理交付草稿并进发布队列。`)}
                  >
                    去对话页直接生图 →
                  </button>
                  <button
                    type="button"
                    className="btn"
                    style={{ fontSize: 12, padding: '6px 10px' }}
                    onClick={() => onOpenOutput(activeDir)}
                  >
                    查看产物
                  </button>
                </>
              )}
            </div>

            {pickResult && pickResult.idx === id && (
              <div style={{
                fontSize: 12,
                padding: '6px 8px',
                borderRadius: 6,
                background: pickResult.ok ? 'rgba(22,163,74,0.1)' : 'rgba(220,38,38,0.1)',
                color: pickResult.ok ? '#15803d' : '#b91c1c',
                whiteSpace: 'pre-wrap',
                wordBreak: 'break-word',
              }}>
                {pickResult.msg}
              </div>
            )}
          </>
        )}
      </div>
    );
  };

  if (needsRestart) {
    return (
      <div role="status" style={{ margin: 24, ...cardStyle }}>
        <strong>多模型赛马需要新版后台</strong>
        <p>请双击桌面的「Easel 工作台」。启动器会加载更新，再回到这里刷新页面。</p>
      </div>
    );
  }

  return (
    <div
      className={embedded ? undefined : 'page-scroll'}
      style={{
        height: embedded ? 'auto' : '100%',
        overflowY: embedded ? 'visible' : 'auto',
        boxSizing: 'border-box',
      }}
    >
      <div style={{ padding: embedded ? '4px 0 24px' : '20px 24px 48px', maxWidth: 1440, margin: '0 auto', display: 'flex', flexDirection: 'column', gap: 16 }}>
      {/* 标题栏 */}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
        <div>
          {!embedded && <h2 style={{ margin: 0, fontSize: 20 }}>多模型赛马比稿</h2>}
          <div style={{ fontSize: 13, color: 'var(--text-secondary, #666)', marginTop: embedded ? 0 : 4 }}>
            先审核原文，确认后比稿，采纳后生成分镜与配文。
          </div>
        </div>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          {history.length > 0 && (
            <select
              value={activeDir}
              onChange={(e) => { setPickResult(null); setActiveDir(e.target.value); }}
              style={{
                padding: '6px 10px', borderRadius: 8, fontSize: 12,
                border: '1px solid var(--border-strong)',
                background: 'var(--surface)', color: 'var(--text)',
                maxWidth: 280,
              }}
            >
              {history.map((h) => (
                <option key={h.dir_name} value={h.dir_name}>
                  {h.running ? '[运行中] ' : ''}{h.dir_name} · {h.snippet.slice(0, 18)}
                </option>
              ))}
            </select>
          )}
          <button type="button" className="btn" onClick={() => setShowPicker((v) => !v)} style={{ fontSize: 12 }}>
            {showPicker ? '收起模型设置' : `模型设置（已选 ${selected.length}）`}
          </button>
        </div>
      </div>

      {/* 1. 模型勾选配置面板 */}
      {showPicker && (
        <div style={cardStyle}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8, marginBottom: 12 }}>
            <div style={{ fontWeight: 600, fontSize: 14 }}>
              参赛模型阵容（已选 {selected.length} 个）
            </div>
            <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
              <button type="button" className="btn" onClick={() => void loadConfig()} style={{ fontSize: 12, padding: '5px 10px' }}>
                刷新模型列表
              </button>
              <button
                type="button"
                className="btn btn-primary"
                disabled={savingCfg}
                onClick={() => void handleSaveConfig()}
                style={{ fontSize: 12, padding: '5px 12px' }}
              >
                {savingCfg ? '保存中…' : '保存为默认阵容'}
              </button>
            </div>
          </div>

          {magpieErr && (
            <div style={{ fontSize: 12, color: '#c2410c', marginBottom: 10 }}>
              提示：读取 Magpie 列表异常（{magpieErr}），AGY 底座模型仍可正常使用。
            </div>
          )}

          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {groupedAvailable.map(([grp, list]) => (
              <div key={grp} style={{ display: 'flex', alignItems: 'flex-start', gap: 10, flexWrap: 'wrap' }}>
                <div style={{ fontSize: 12, color: 'var(--text-secondary, #666)', minWidth: 110, paddingTop: 5, fontWeight: 600 }}>
                  {grp}
                </div>
                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', flex: 1 }}>
                  {list.map((m) => {
                    const on = selected.includes(m.id);
                    return (
                      <button
                        key={m.id}
                        type="button"
                        onClick={() => toggleModel(m.id)}
                        style={pillBtn(on)}
                        title={m.id}
                      >
                        {on ? '✓ ' : '+ '}{m.name}
                      </button>
                    );
                  })}
                </div>
              </div>
            ))}
          </div>

          {/* 手动追加自定义模型 ID */}
          <div style={{ display: 'flex', gap: 8, marginTop: 12, alignItems: 'center', flexWrap: 'wrap' }}>
            <input
              type="text"
              value={customId}
              onChange={(e) => setCustomId(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter') addCustomModel(); }}
              placeholder="手动添加模型 ID（如 agy/gemini-4-neon-high 或 magpie 通道名）"
              style={{
                flex: 1, minWidth: 240, padding: '6px 10px', borderRadius: 8, fontSize: 12,
                border: '1px solid var(--border-strong)',
                background: 'var(--surface-2)', color: 'var(--text)',
              }}
            />
            <button type="button" className="btn" onClick={addCustomModel} style={{ fontSize: 12, padding: '6px 12px' }}>
              添加并勾选
            </button>
            {cfgNotice && <span style={{ fontSize: 12, color: 'var(--accent, #2563eb)' }}>{cfgNotice}</span>}
          </div>
        </div>
      )}

      {/* 2. 素材输入 & 发起赛马 */}
      <div style={cardStyle}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, marginBottom: 8, flexWrap: 'wrap' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <div style={{ fontWeight: 600, fontSize: 14 }}>输入原始故事素材</div>
            {(selectedIdeaTitle || sourceText.trim()) && (
              <span style={{
                fontSize: 12,
                padding: '2px 8px',
                borderRadius: 999,
                background: 'var(--accent-soft, rgba(19,125,135,0.14))',
                color: 'var(--accent)',
                border: '1px solid var(--accent-soft-strong, rgba(19,125,135,0.28))',
                maxWidth: 420,
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
              }} title={sourceText}>
                当前选取：{(selectedIdeaTitle || sourceText.trim().replace(/\s+/g, ' ').slice(0, 28))}（{sourceText.trim().length}字）
              </span>
            )}
            {sourceUrl && (
              <a
                href={sourceUrl}
                target="_blank"
                rel="noopener noreferrer"
                style={{ fontSize: 12, color: 'var(--accent)', textDecoration: 'underline', whiteSpace: 'nowrap' }}
                title={sourceUrl}
              >
                原文链接 ↗
              </a>
            )}
          </div>
          {ideas.length > 0 && (
            <select
              value="" disabled={starting}
              onChange={(e) => {
                const it = ideas.find((x) => x.id === e.target.value);
                if (it) {
                  setReview(undefined);
                  setSourceType('external');
                  setSourceText(it.title);
                  setFromIdea(true);
                  setNote(it.note || '');
                  setSourceUrl(extractIdeaUrl(it));
                  setSelectedIdeaTitle(it.title.replace(/\s+/g, ' ').slice(0, 32));
                }
              }}
              style={{
                padding: '5px 10px', borderRadius: 8, fontSize: 12, maxWidth: 320,
                border: '1px solid var(--border-strong)',
                background: 'var(--surface)', color: 'var(--text)',
              }}
            >
              <option value="">从选题库选择素材…</option>
              {ideas.map((it) => (
                <option key={it.id} value={it.id}>
                  {it.title.slice(0, 32)}…
                </option>
              ))}
            </select>
          )}
        </div>
        <label style={{ display: 'flex', gap: 8, alignItems: 'center', margin: '8px 0 12px', fontSize: 13 }}>
          素材类型
          <select value={sourceType} disabled={starting} onChange={e => {
            setReview(undefined);
            setSourceType(e.target.value as StorySource);
          }}>
            <option value="external">外部素材改编</option>
            <option value="own">本人原稿</option>
            <option value="submission">授权投稿</option>
            <option value="fiction">虚构创作</option>
          </select>
          <span style={{ color: 'var(--text-secondary)' }}>画像 · {profile || '图文故事'}</span>
        </label>
        <textarea
          rows={4}
          value={sourceText} disabled={starting}
          onChange={(e) => {
            setReview(undefined);
            setSourceText(e.target.value);
            setSelectedIdeaTitle('');
            setFromIdea(false);
            setSourceUrl('');
          }}
          placeholder="粘贴故事正文或作品链接，虚构创作可提供题面。"
          style={{
            width: '100%', boxSizing: 'border-box', padding: 10, borderRadius: 8, fontSize: 13, lineHeight: 1.6,
            border: '1px solid var(--border-strong)',
            background: 'var(--surface-2)', color: 'var(--text)',
            resize: 'vertical',
          }}
        />
        <label style={{ display: 'flex', gap: 8, alignItems: 'center', marginTop: 8, fontSize: 13 }}>
          编辑备注
          <input value={note} onChange={e => setNote(e.target.value)} placeholder="选填，写你希望保留的语气或重点" style={{ flex: 1, minWidth: 0, padding: 8 }} />
        </label>
        {review && <StoryReview report={review} />}
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 10, gap: 10, flexWrap: 'wrap' }}>
          <div style={{ fontSize: 12, color: 'var(--text-secondary, #666)' }}>
            当前上场：{selected.join('  /  ') || '未选模型'}
          </div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            {review && <button className="btn btn-sm" disabled={starting} onClick={() => setReview(undefined)}>返回修改素材</button>}
            {runErr && <span style={{ fontSize: 12, color: '#b91c1c' }}>{runErr}</span>}
            <button
              type="button"
              className="btn btn-primary"
              disabled={starting || Boolean(status?.running) || review?.recommendation.grade === '补充原文'}
              onClick={() => void handleStartRun()}
              style={{ padding: '8px 18px', fontSize: 13, fontWeight: 600 }}
            >
              {starting ? '正在处理素材…' : status?.running ? '赛马并发运行中…' : needsReview ? '审核素材创作价值'
                : review?.recommendation.grade === '补充原文' ? '请先补全原文'
                : review?.recommendation.grade === 'C' ? '了解短板，仍要比稿' : `确认开始赛马（${selected.length} 个模型）`}
            </button>
          </div>
        </div>
      </div>

      {/* 3. 并排比稿结果区 */}
      {status && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
            <div style={{ fontWeight: 600, fontSize: 15 }}>
              比稿结果 · <code>outputs/{status.dir_name}</code>
              {status.running && (
                <span style={{ marginLeft: 10, fontSize: 12, color: 'var(--accent, #2563eb)' }}>
                  ⏳ 已完成 {status.candidates.length}/{status.models.length || '?'} 个模型，每 3 秒自动刷新…
                </span>
              )}
            </div>
            {!status.running && status.candidates.some(c => c.delivery_status !== 'legacy') && (
              <span role="status">{passed.length ? `审稿通过 ${passed.length} 篇` : '本轮零篇通过，暂停选稿。请查看编辑意见。'}</span>
            )}
            {status.error && (
              <span style={{ fontSize: 12, color: '#b91c1c' }}>运行报错：{status.error}</span>
            )}
          </div>

          {status.plan?.matches && (
            <div style={{ ...cardStyle, lineHeight: 1.7, fontSize: 13 }}>
              <b>{status.plan.focus || '写法匹配'}</b>
              {status.plan.matches.length === 0 && <div>自由讲述 · 没有需要套用的写法</div>}
              {status.plan.matches.map(match => (
                <div key={match.id}>
                  <b>{match.name}</b> · {match.level === 'partial' ? '借用局部' : '整体贴合'} · {match.use}
                  <div style={{ color: 'var(--text-secondary)' }}>原文「{match.evidence.join('」「')}」</div>
                </div>
              ))}
            </div>
          )}
          {status.source && (
            <div style={{
              ...cardStyle,
              padding: '10px 14px',
              background: 'var(--surface-2)',
              borderLeft: '3px solid var(--accent)',
            }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, marginBottom: 6, flexWrap: 'wrap' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                  <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--text-secondary)' }}>
                    {status.source_origin || '原始素材'} · {status.source.length} 字 · {status.profile || '图文故事'}
                  </div>
                  {status.source_url && (
                    <a
                      href={status.source_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      style={{ fontSize: 12, color: 'var(--accent)', textDecoration: 'underline', wordBreak: 'break-all' }}
                      title={status.source_url}
                    >
                      打开原文链接 ↗
                    </a>
                  )}
                </div>
                <div style={{ display: 'flex', gap: 8 }}>
                  {status.source.length > 160 && (
                    <button
                      type="button"
                      className="btn"
                      onClick={() => setShowFullSource((v) => !v)}
                      style={{ fontSize: 11, padding: '2px 8px' }}
                    >
                      {showFullSource ? '收起原文' : '展开全文'}
                    </button>
                  )}
                  <button
                    type="button"
                    className="btn"
                    disabled={starting}
                    onClick={() => {
                      setReview(undefined);
                      setSourceText(status.source);
                      setFromIdea(false);
                      setSourceType(status.source_type || 'external');
                      setNote(status.note || '');
                      setSourceUrl(status.source_url || '');
                      setSelectedIdeaTitle(status.source.replace(/\s+/g, ' ').slice(0, 32));
                    }}
                    style={{ fontSize: 11, padding: '2px 8px' }}
                  >
                    填入上方再赛一轮
                  </button>
                </div>
              </div>
              <div style={{ fontSize: 13, lineHeight: 1.65, color: 'var(--text)', whiteSpace: 'pre-wrap' }}>
                {showFullSource || status.source.length <= 160
                  ? status.source
                  : `${status.source.slice(0, 160)}…`}
              </div>
            </div>
          )}

          <div style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit, minmax(360px, 1fr))',
            gap: 14,
            alignItems: 'stretch',
          }}>
            {passed.map(renderCandidateCard)}
            {status.candidates.filter(c => c.delivery_status !== 'ready').map(renderCandidateCard)}
            {status.running && status.models
              .map((m, i) => ({ m, idx: i + 1 }))
              .filter(({ idx }) => !status.candidates.some((c) => c.index === idx))
              .map(({ m, idx }) => (
                <div key={`pending-${idx}`} style={{ ...cardStyle, opacity: 0.7 }}>
                  <div style={{ fontWeight: 600, fontSize: 14 }}>#{idx} · {m}</div>
                  <div style={{ fontSize: 12, color: 'var(--text-secondary, #666)', marginTop: 12 }}>
                    正在撰写和审阅故事…
                  </div>
                </div>
              ))}
          </div>
        </div>
      )}
      </div>
    </div>
  );
}
