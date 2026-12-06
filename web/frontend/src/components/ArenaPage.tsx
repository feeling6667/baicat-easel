import { useState, useEffect, useMemo, useRef } from 'react';
import {
  fetchArenaConfig,
  saveArenaConfig,
  fetchArenaHistory,
  runArena,
  fetchArenaStatus,
  pickArenaCandidate,
  fetchIdeas,
  readLink,
} from '../lib/api';
import type {
  ArenaModelOption,
  ArenaHistoryItem,
  ArenaStatusResp,
  ArenaCandidate,
} from '../lib/api';

type SimpleIdea = { id: string; title: string; url?: string; note?: string };

function extractIdeaUrl(it: SimpleIdea): string {
  if (it.url && /^https?:\/\//i.test(it.url.trim())) return it.url.trim();
  const m = (it.note || '').match(/https?:\/\/[^\s"'<>]+/i);
  return m ? m[0] : '';
}

export interface ArenaLaunchPayload {
  nonce: number;
  text: string;
  url?: string;
}

interface ArenaPageProps {
  onSendToChat: (prompt: string) => void;
  onOpenOutput: (relPath: string) => void;
  launchPayload?: ArenaLaunchPayload | null;
  embedded?: boolean;
}

type CardTab = 'story' | 'pages' | 'copy';

export default function ArenaPage({ onSendToChat, onOpenOutput, launchPayload, embedded }: ArenaPageProps) {
  const [selected, setSelected] = useState<string[]>([]);
  const [available, setAvailable] = useState<ArenaModelOption[]>([]);
  const [magpieErr, setMagpieErr] = useState<string | null>(null);
  const [customId, setCustomId] = useState('');
  const [savingCfg, setSavingCfg] = useState(false);
  const [cfgNotice, setCfgNotice] = useState('');
  const [showPicker, setShowPicker] = useState(true);

  const [sourceText, setSourceText] = useState('');
  const [sourceUrl, setSourceUrl] = useState('');
  const [selectedIdeaTitle, setSelectedIdeaTitle] = useState('');
  const [showFullSource, setShowFullSource] = useState(false);
  const [ideas, setIdeas] = useState<SimpleIdea[]>([]);
  const [history, setHistory] = useState<ArenaHistoryItem[]>([]);
  const [activeDir, setActiveDir] = useState('');
  const [status, setStatus] = useState<ArenaStatusResp | null>(null);
  const [starting, setStarting] = useState(false);
  const [runErr, setRunErr] = useState('');

  const [cardTabs, setCardTabs] = useState<Record<number, CardTab>>({});
  const [pickingIdx, setPickingIdx] = useState<number | null>(null);
  const [pickResult, setPickResult] = useState<{ idx: number; ok: boolean; msg: string; dir: string } | null>(null);

  const pollTimer = useRef<number | null>(null);
  const lastNonce = useRef<number>(0);

  const loadConfig = async (): Promise<string[]> => {
    try {
      const res = await fetchArenaConfig();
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
    void loadHistory(!launchPayload);
    fetchIdeas()
      .then((list) => setIdeas((list || []).filter((x) => (x.title || '').length >= 80).slice(0, 30)))
      .catch(() => {});
  }, []);

  // 从选题库卡片点击「并发赛马」时自动带入素材并开跑
  useEffect(() => {
    if (!launchPayload || launchPayload.nonce === lastNonce.current) return;
    lastNonce.current = launchPayload.nonce;
    let cancelled = false;
    (async () => {
      setRunErr('');
      setPickResult(null);
      setStarting(true);
      try {
        let finalText = (launchPayload.text || '').trim();
        // 如果标题较短且带视频/网页链接，先尝试扒出口播正文
        if (finalText.length < 100 && launchPayload.url && /^https?:\/\//i.test(launchPayload.url)) {
          setSourceText(`${finalText}\n\n（正在读取原链接口播/正文，请稍候…）`);
          try {
            const lk = await readLink(launchPayload.url);
            if (lk?.ok && (lk.text || '').trim()) {
              finalText = `${finalText}\n\n${lk.text!.trim()}`;
            }
          } catch {
            /* 读不到就保留原标题并继续 */
          }
        }
        if (cancelled) return;
        setSourceText(finalText);
        setSourceUrl((launchPayload.url || '').trim());
        setSelectedIdeaTitle(finalText.replace(/\s+/g, ' ').slice(0, 36));
        const modelsToUse = selected.length > 0 ? selected : await loadConfig();
        if (cancelled) return;
        if (!modelsToUse.length) {
          setRunErr('请先勾选至少 1 个参赛模型');
          return;
        }
        const res = await runArena(finalText, modelsToUse, (launchPayload.url || '').trim());
        if (cancelled) return;
        setActiveDir(res.dir_name);
        setStatus({
          dir_name: res.dir_name,
          running: true,
          models: res.models,
          source: finalText,
          source_url: (launchPayload.url || '').trim(),
          candidates: [],
        });
        void loadHistory(false);
      } catch (e) {
        if (!cancelled) setRunErr(e instanceof Error ? e.message : String(e));
      } finally {
        if (!cancelled) setStarting(false);
      }
    })();
    return () => { cancelled = true; };
  }, [launchPayload]);

  useEffect(() => {
    if (pollTimer.current) {
      window.clearInterval(pollTimer.current);
      pollTimer.current = null;
    }
    if (!activeDir) return;

    let cancelled = false;
    const pull = async () => {
      try {
        const s = await fetchArenaStatus(activeDir);
        if (cancelled) return;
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
      setCfgNotice(`已保存 ${res.selected.length} 个默认参赛模型（选题库点「做内容」也会自动用这套阵容）`);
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
      // 顺手记住当前选中的模型，避免下次打开忘掉
      await saveArenaConfig(selected).catch(() => {});
      const res = await runArena(txt, selected, sourceUrl);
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

  const handlePick = async (idx: number, skipGate = false) => {
    if (!activeDir) return;
    setPickingIdx(idx);
    setPickResult(null);
    try {
      const res = await pickArenaCandidate(activeDir, idx, { skip_structure_gate: skipGate });
      setPickResult({
        idx,
        ok: res.ok,
        msg: res.ok ? `方案 #${idx} 已通过双闸门并落盘到 outputs/${res.dir_name}/` : (res.output || '未通过闸门检查'),
        dir: res.dir_name,
      });
    } catch (e) {
      setPickResult({
        idx,
        ok: false,
        msg: e instanceof Error ? e.message : String(e),
        dir: activeDir,
      });
    } finally {
      setPickingIdx(null);
    }
  };

  const getTab = (idx: number): CardTab => cardTabs[idx] || 'story';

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

  const renderCandidateCard = (c: ArenaCandidate) => {
    const tab = getTab(c.index);
    const g = c.gates;
    const d = c.data;
    const pages = d?.storyboard?.pages || [];
    const copy = d?.copy;
    const sgOk = Boolean(g && g.structure_sb_passed && g.structure_cp_passed);

    return (
      <div
        key={c.index}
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
              耗时 {c.elapsed_s}s · 结构 <b style={{ color: 'var(--text)' }}>{d?.storyboard?.structure_tag || c.assigned_tag}</b>
              {d?.flavor ? ` · ${d.flavor}` : ''}
            </div>
          </div>
          {c.ok ? (
            <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap', justifyContent: 'flex-end', flexShrink: 0 }}>
              <span style={{
                fontSize: 11, padding: '2px 7px', borderRadius: 6, fontWeight: 600,
                background: g?.copy_gate_passed ? 'rgba(22,163,74,0.18)' : 'rgba(234,88,12,0.2)',
                color: g?.copy_gate_passed ? '#16a34a' : '#ea580c',
              }}>
                查重{g?.copy_gate_passed ? '✓' : `×${g?.copy_gate_violations}`}
              </span>
              <span style={{
                fontSize: 11, padding: '2px 7px', borderRadius: 6, fontWeight: 600,
                background: sgOk ? 'rgba(22,163,74,0.18)' : 'rgba(220,38,38,0.2)',
                color: sgOk ? '#16a34a' : '#dc2626',
              }}>
                反套路{sgOk ? '✓' : '×'}
              </span>
              <span style={{
                fontSize: 11, padding: '2px 7px', borderRadius: 6, fontWeight: 500,
                background: 'var(--surface-2)', color: 'var(--text)',
                border: '1px solid var(--border)',
              }}>
                {pages.length}页 / P1:{g?.p1_chars ?? '-'}字
              </span>
            </div>
          ) : (
            <span style={{ fontSize: 11, padding: '2px 8px', borderRadius: 6, background: 'rgba(220,38,38,0.14)', color: '#b91c1c' }}>
              失败
            </span>
          )}
        </div>

        {!c.ok ? (
          <div style={{ fontSize: 12, color: '#b91c1c', whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
            {c.error || '调用失败'}
          </div>
        ) : (
          <>
            {/* 切换页签 */}
            <div style={{ display: 'flex', gap: 6, borderBottom: '1px solid var(--border, rgba(0,0,0,0.08))', paddingBottom: 8 }}>
              {([
                ['story', '整篇故事'],
                ['pages', `分镜 (${pages.length}页)`],
                ['copy', '抖音配文'],
              ] as [CardTab, string][]).map(([k, lbl]) => (
                <button
                  key={k}
                  type="button"
                  onClick={() => setCardTabs((prev) => ({ ...prev, [c.index]: k }))}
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

            {/* 底部采纳操作 */}
            <div style={{ marginTop: 'auto', paddingTop: 8, borderTop: '1px solid var(--border, rgba(0,0,0,0.08))', display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <button
                type="button"
                className="btn btn-primary"
                disabled={pickingIdx !== null}
                onClick={() => void handlePick(c.index, false)}
                style={{ fontSize: 12, padding: '6px 12px' }}
              >
                {pickingIdx === c.index ? '采纳落盘中…' : `采纳方案 #${c.index}`}
              </button>
              {pickResult && pickResult.idx === c.index && !pickResult.ok && (
                <button
                  type="button"
                  className="btn"
                  disabled={pickingIdx !== null}
                  onClick={() => void handlePick(c.index, true)}
                  style={{ fontSize: 12, padding: '6px 10px' }}
                >
                  人工放行落盘
                </button>
              )}
              {pickResult && pickResult.idx === c.index && pickResult.ok && (
                <>
                  <button
                    type="button"
                    className="btn"
                    style={{ fontSize: 12, padding: '6px 10px' }}
                    onClick={() => onSendToChat(`请对 outputs/${pickResult.dir} 直接使用 baicatcha 生图（默认走 API，封面带字），检查图片后整理交付草稿并进发布队列。`)}
                  >
                    去对话页直接生图 →
                  </button>
                  <button
                    type="button"
                    className="btn"
                    style={{ fontSize: 12, padding: '6px 10px' }}
                    onClick={() => onOpenOutput(pickResult.dir)}
                  >
                    查看产物
                  </button>
                </>
              )}
            </div>

            {pickResult && pickResult.idx === c.index && (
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
            一份素材同时交给多个模型出故事、切分镜、写配文，并排挑出最满意的再送去生图。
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
              value=""
              onChange={(e) => {
                const it = ideas.find((x) => x.id === e.target.value);
                if (it) {
                  setSourceText(it.title);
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
              <option value="">从选题库长故事素材里挑一条填入…</option>
              {ideas.map((it) => (
                <option key={it.id} value={it.id}>
                  {it.title.slice(0, 32)}…
                </option>
              ))}
            </select>
          )}
        </div>
        <textarea
          rows={4}
          value={sourceText}
          onChange={(e) => { setSourceText(e.target.value); setSelectedIdeaTitle(''); }}
          placeholder="把真实故事文案粘贴到这里（建议完整故事正文，避免只丢一句空标题）…"
          style={{
            width: '100%', boxSizing: 'border-box', padding: 10, borderRadius: 8, fontSize: 13, lineHeight: 1.6,
            border: '1px solid var(--border-strong)',
            background: 'var(--surface-2)', color: 'var(--text)',
            resize: 'vertical',
          }}
        />
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 10, gap: 10, flexWrap: 'wrap' }}>
          <div style={{ fontSize: 12, color: 'var(--text-secondary, #666)' }}>
            当前上场：{selected.join('  /  ') || '未选模型'}
          </div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            {runErr && <span style={{ fontSize: 12, color: '#b91c1c' }}>{runErr}</span>}
            <button
              type="button"
              className="btn btn-primary"
              disabled={starting || Boolean(status?.running)}
              onClick={() => void handleStartRun()}
              style={{ padding: '8px 18px', fontSize: 13, fontWeight: 600 }}
            >
              {starting ? '正在启动…' : status?.running ? '赛马并发运行中…' : `开始并发赛马（${selected.length} 个模型）`}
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
            {status.error && (
              <span style={{ fontSize: 12, color: '#b91c1c' }}>运行报错：{status.error}</span>
            )}
          </div>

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
                    本轮选取的原素材（{status.source.length} 字）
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
                    onClick={() => {
                      setSourceText(status.source);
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
            {status.candidates.map((c) => renderCandidateCard(c))}
            {status.running && status.models
              .map((m, i) => ({ m, idx: i + 1 }))
              .filter(({ idx }) => !status.candidates.some((c) => c.index === idx))
              .map(({ m, idx }) => (
                <div key={`pending-${idx}`} style={{ ...cardStyle, opacity: 0.7 }}>
                  <div style={{ fontWeight: 600, fontSize: 14 }}>#{idx} · {m}</div>
                  <div style={{ fontSize: 12, color: 'var(--text-secondary, #666)', marginTop: 12 }}>
                    正在并发生成故事 + 分镜 + 配文…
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
