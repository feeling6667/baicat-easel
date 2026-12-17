import { Component, useState, useEffect, useCallback, useRef } from 'react';
import type { ReactNode } from 'react';
import { fetchTrendSources, fetchTrends, createIdea } from '../lib/api';
import type { TrendGroup, TrendSource, TrendMode, TopicRef } from '../lib/api';
import { IconFire, IconRefresh, IconBookmark, IconCheck, IconChat } from './icons';
import TrendSourcesDialog from './TrendSourcesDialog';
import ContentPanel from './ContentPanel';

interface TrendsPageProps {
  // 查看与审核原文 → 跳 chat；这里只有标题，传字符串
  onUseTopic: (topic: TopicRef | string) => void;
}

class TrendBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() {
    return this.state.failed ? <div className="page-scroll trends-page"><div className="notice-error" role="alert">热点页面暂时无法显示，其他工作台功能仍可使用。<button className="btn btn-sm" onClick={() => this.setState({ failed: false })}>重新加载热点</button></div></div> : this.props.children;
  }
}

/** 模式切换：默认「我的赛道」。key 与后端 mode 参数一一对应。 */
const MODES: { key: TrendMode; label: string }[] = [
  { key: 'resonance', label: '我的赛道' },
  { key: 'all', label: '全网热搜' },
];

export default function TrendsPage(props: TrendsPageProps) {
  return <TrendBoundary><TrendsPanel {...props} /></TrendBoundary>;
}

function TrendsPanel({ onUseTopic }: TrendsPageProps) {
  const [mode, setMode] = useState<TrendMode>('resonance');
  const [sources, setSources] = useState<TrendSource[]>([]);
  const [selected, setSelected] = useState<string[]>([]);
  const [ready, setReady] = useState(false);
  const [groups, setGroups] = useState<TrendGroup[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [updated, setUpdated] = useState(0);
  const [saved, setSaved] = useState<Set<string>>(new Set());
  const [managerOpen, setManagerOpen] = useState(false);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [saveError, setSaveError] = useState('');
  const requestId = useRef(0);
  const discoveryId = useRef(0);
  const initialized = useRef(false);

  const resonance = mode === 'resonance';

  const save = async (key: string, title: string, source: string, url?: string) => {
    if (saved.has(key)) return;
    try {
      await createIdea({ title, source, source_url: url || '', status: 'pending' });
      setSaved((prev) => new Set(prev).add(key));
    } catch { setSaveError('收藏失败，请稍后重试。'); }
  };

  const load = useCallback((pfs: string[]) => {
    const id = ++requestId.current;
    if (pfs.length === 0) { setGroups([]); setLoading(false); setError(''); return; }
    setGroups((prev) => prev.filter((g) => pfs.includes(g.platform) || (mode === 'resonance' && g.platform === 'resonance')));
    setLoading(true);
    setError('');
    fetchTrends(pfs.join(','), 15, mode)
      .then((d) => { if (requestId.current === id) { setGroups(d.trends); setUpdated(d.updated); setWarnings(d.warnings); } })
      .catch((e: unknown) => {
        if (requestId.current === id) setError(e instanceof Error ? e.message : '热点拉取失败，请稍后重试。');
      })
      .finally(() => { if (requestId.current === id) setLoading(false); });
  }, [mode]);

  const discover = useCallback(() => {
    const id = ++discoveryId.current;
    requestId.current++;
    setReady(false);
    setLoading(false);
    setError('');
    return fetchTrendSources().then((d) => {
      if (discoveryId.current !== id) return;
      setSources(d.sources);
      setWarnings(d.warnings);
      const first = !initialized.current;
      initialized.current = true;
      setSelected((prev) => first ? d.sources.filter((s) => s.default).map((s) => s.id)
        : d.sources.filter((s) => prev.includes(s.id)).map((s) => s.id));
      setGroups((prev) => prev.filter((g) => d.sources.some((s) => s.id === g.platform)));
      setReady(true);
    }).catch((e: unknown) => {
      if (discoveryId.current === id) {
        setGroups([]);
        setSources([]);
        setError(e instanceof Error ? e.message : '无法加载热点数据源。');
      }
    });
  }, []);

  const invalidate = useCallback(() => { requestId.current++; discoveryId.current++; }, []);
  useEffect(() => { void discover(); return invalidate; }, [discover, invalidate]);
  useEffect(() => { if (ready) load(selected); }, [load, selected, ready]);
  useEffect(() => {
    if (!groups.some(group => group.error?.code === 'busy')) return;
    const timer = window.setTimeout(() => load(selected), 1500);
    return () => window.clearTimeout(timer);
  }, [groups, selected, load]);

  const toggle = (k: string) =>
    setSelected((prev) => prev.includes(k) ? prev.filter((x) => x !== k) : [...prev, k]);

  const noPlatform = selected.length === 0;
  const noResult = !loading && !error && !noPlatform && groups.length === 0;

  return (
    <div className="page-scroll trends-page" aria-busy={loading}>
      <div className="page-head">
        <div>
          <h1 className="page-title"><IconFire size={22} /> 热点雷达</h1>
          <p className="page-subtitle">
            {resonance ? '从各平台和自定义来源筛选有共鸣的选题，查看与审核原文。' : '汇集平台热搜与自定义数据源，挑选题，查看与审核原文。'}
            {updated > 0 && <span style={{ color: 'var(--text-tertiary)' }}> · {new Date(updated * 1000).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })} 查询</span>}
          </p>
        </div>
        <div className="trend-actions"><button className="btn btn-sm" onClick={() => setManagerOpen(true)}>数据源</button>
        <button className="btn btn-sm" onClick={() => { void discover(); }} disabled={loading}>
          <IconRefresh size={14} /> {loading ? '刷新中…' : '刷新'}
        </button></div>
      </div>

      <div className="trend-modes">
        {MODES.map((m) => (
          <button key={m.key} className={`chip ${mode === m.key ? 'active' : ''}`}
            onClick={() => setMode(m.key)}>{m.label}</button>
        ))}
      </div>

      <div className="trend-platforms trend-source-controls" role="group" aria-label="选择热点数据源">
        {sources.map((p) => (
          <button key={p.id} className={`chip ${selected.includes(p.id) ? 'active' : ''}`}
            aria-pressed={selected.includes(p.id)} onClick={() => toggle(p.id)}>{p.label}</button>
        ))}
      </div>

      {error && <div className="notice-error" role="alert">{error}</div>}
      {saveError && <div className="notice-error" role="alert">{saveError}</div>}
      {warnings.map((warning, i) => <div className="notice-error" role="status" key={i}>{warning}</div>)}
      {!ready && !error && <div className="trend-platforms" role="status">正在加载数据源…</div>}
      {ready && sources.length === 0 && <div className="trend-platforms">尚未启用数据源，请在本地热点数据源配置中添加或启用。</div>}
      {ready && sources.length > 0 && selected.length === 0 && <div className="trend-platforms">请选择上方的数据源查看热点。</div>}
      {loading && <div className="trend-platforms" role="status">正在获取热点…</div>}

      {loading && <div className="trend-empty">{resonance ? '正在按你的赛道捞热点…' : '正在拉取全网热搜…'}</div>}
      {noPlatform && !loading && <div className="trend-empty">请至少选择一个平台。</div>}
      {noResult && <div className="trend-empty">{resonance ? '这次没捞到与你赛道共鸣的热点，换几个平台或稍后刷新试试。' : '这次没取到热搜数据，换几个平台或稍后刷新试试。'}</div>}

      {/* 我的赛道只返回单组时铺满；后端尚未落地该契约时退回多列，避免挤成一列 */}
      <div className={`trend-grid ${resonance && groups.length === 1 ? 'single' : ''}`}>
        {groups.map((g) => (
          <ContentPanel key={g.platform} className="trend-col" label={`${g.label}热点列表`} header={
            <div className="trend-col-head"><span className="trend-source-label" title={g.label}>{g.label}</span><span className="trend-count">{g.items.length}</span></div>}>
            <div className="trend-source-status">
              {g.fetched_at && <span>采集于 {new Date(g.fetched_at).toLocaleString('zh-CN')}</span>}
              {g.stale && <span> · 缓存已过期</span>}
              {g.error && <div role="status">{g.error.message}{g.stale ? '，暂用上次结果' : ''}</div>}
            </div>
              {g.items.length === 0 && !loading && (
                <div className="trend-empty">
                  {!g.ok ? '该数据源暂时不可用' : resonance ? '暂无共鸣热点，试试多选几个数据源' : '采集成功，暂无热点'}
                </div>
              )}
              {g.items.map((it, i) => (
                <div key={it.id} className="trend-item">
                  <span className={`trend-rank ${i < 3 ? 'top' : ''}`}>{i + 1}</span>
                  <div className="trend-main">
                    <a className="trend-title" href={it.url || undefined} target="_blank" rel="noreferrer"
                      title={it.title}>{it.title}</a>
                    {resonance ? (
                      <div className="trend-sub">
                        {it.label && <span className="trend-meta">{it.label}</span>}
                        {typeof it.score === 'number' && <span className="trend-score">共鸣 {it.score}</span>}
                        {it.hot && <span className="trend-hot">{it.hot}</span>}
                      </div>
                    ) : (
                      it.hot && <span className="trend-hot">{it.hot}</span>
                    )}
                  </div>
                  <div className="trend-item-actions">
                    <button className="trend-save" title={saved.has(`${g.platform}:${it.id}`) ? '已收藏到选题库' : '收藏到选题库'}
                      aria-label={`${saved.has(`${g.platform}:${it.id}`) ? '已收藏' : '收藏选题'}：${it.title}`}
                      onClick={() => save(`${g.platform}:${it.id}`, it.title, it.label || g.label, it.url)}>
                      {saved.has(`${g.platform}:${it.id}`) ? <IconCheck size={14} /> : <IconBookmark size={14} />}
                    </button>
                    <button className="trend-use" title="查看与审核原文" aria-label={`查看与审核原文：${it.title}`}
                      onClick={() => onUseTopic({ title: it.title, url: it.url, source: it.label || g.label })}><IconChat size={14} /></button>
                  </div>
                </div>
              ))}
          </ContentPanel>
        ))}
      </div>
      {managerOpen && <TrendSourcesDialog onClose={() => setManagerOpen(false)} onChanged={addedId => {
        void discover().then(() => { if (addedId) setSelected(prev => [...new Set([...prev, addedId])]); });
      }} />}
    </div>
  );
}
