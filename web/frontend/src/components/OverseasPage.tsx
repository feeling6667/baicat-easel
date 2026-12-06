import { useState, useEffect, useCallback } from 'react';
import {
  fetchOverseasStatus, runOverseas, overseasDownloadUrl, refreshOverseasUsage,
} from '../lib/api';
import type { OverseasRun, OverseasResult, OverseasRunReq, OverseasStatus } from '../lib/api';
import { IconFire, IconRefresh } from './icons';

type Mode = 'x-search' | 'reddit-search' | 'x-user' | 'subreddit';

const MODES: { id: Mode; label: string; hint: string; ph: string }[] = [
  { id: 'x-search', label: '搜 X', hint: '搜 X（推特）公开帖子，可按语言、最低点赞、时间筛选', ph: 'AI agent' },
  { id: 'reddit-search', label: '搜 Reddit', hint: '搜 Reddit 公开帖子，可限定子版块、排序和时间窗', ph: 'pricing churn' },
  { id: 'x-user', label: 'X 账号', hint: '拉一个 X 账号最近的帖子', ph: '@levelsio' },
  { id: 'subreddit', label: '子版块', hint: '看一个 Reddit 社区的热帖（不带 r/）', ph: 'saas' },
];

const REDDIT_SORTS = ['relevance', 'hot', 'top', 'new', 'comments'];
const SUBREDDIT_SORTS = ['hot', 'new', 'rising', 'top', 'controversial'];
const TIME_WINDOWS = [
  { id: 'all', label: '不限时间' },
  { id: 'week', label: '近一周' },
  { id: 'month', label: '近一月' },
  { id: 'year', label: '近一年' },
];

function fmtNum(n: unknown): string {
  if (typeof n !== 'number' || Number.isNaN(n)) return '—';
  if (Math.abs(n) >= 10000) return (n / 10000).toFixed(1).replace(/\.0$/, '') + '万';
  return String(n);
}

function fmtTime(iso: unknown): string {
  if (typeof iso !== 'string' || !iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  const p = (x: number) => String(x).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

export default function OverseasPage() {
  const [mode, setMode] = useState<Mode>('x-search');
  const [query, setQuery] = useState('');
  const [subreddit, setSubreddit] = useState('');
  const [user, setUser] = useState('');
  const [lang, setLang] = useState('');
  const [minLikes, setMinLikes] = useState('');
  const [sort, setSort] = useState('');
  const [timeWindow, setTimeWindow] = useState('all');
  const [limit, setLimit] = useState('20');
  const [push, setPush] = useState(true);
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<OverseasResult | null>(null);
  const [err, setErr] = useState('');
  const [showLog, setShowLog] = useState(false);
  const [toast, setToast] = useState('');
  // 首次加载时保持 null，避免还没问到后端就先闪一个「未配置 key」
  const [status, setStatus] = useState<OverseasStatus | null>(null);

  const loadStatus = useCallback(() => {
    fetchOverseasStatus()
      .then(setStatus)
      .catch(() => setStatus((s) => s ?? { has_key: false, usage: null, runs: [] }));
  }, []);

  useEffect(() => { loadStatus(); }, [loadStatus]);

  const flash = (msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(''), 2400);
  };

  const active = MODES.find((m) => m.id === mode) ?? MODES[0]!;
  const paramValue = mode === 'x-user' ? user
    : mode === 'subreddit' ? subreddit
      : query;
  const canRun = !busy && !!status?.has_key && paramValue.trim().length > 0;

  const run = async () => {
    setBusy(true); setErr(''); setRes(null);
    const payload: OverseasRunReq = {
      mode,
      limit: Number(limit) || 20,
      push,
      lang: lang.trim(),
      time_window: timeWindow,
    };
    if (mode === 'x-search') {
      payload.query = query.trim();
      payload.min_likes = Number(minLikes) || 0;
      payload.sort = sort === 'top' ? 'top' : 'latest';
    }
    if (mode === 'reddit-search') {
      payload.query = query.trim();
      payload.subreddit = subreddit.trim();
      payload.sort = REDDIT_SORTS.includes(sort) ? sort : 'relevance';
    }
    if (mode === 'x-user') payload.user = user.trim();
    if (mode === 'subreddit') {
      payload.subreddit = subreddit.trim();
      payload.sort = SUBREDDIT_SORTS.includes(sort) ? sort : 'hot';
    }
    try {
      const r = await runOverseas(payload);
      setRes(r);
      loadStatus();
      flash(`采集完成，共 ${r.count} 条${r.pushed ? '，已进待做选题' : ''}`);
    } catch (e) {
      setErr(e instanceof Error ? e.message : '采集失败');
    } finally {
      setBusy(false);
    }
  };

  const onModeChange = (m: Mode) => {
    setMode(m); setRes(null); setErr('');
    setSort(m === 'subreddit' ? 'hot' : m === 'reddit-search' ? 'top' : 'latest');
    setLimit('20');
  };

  const onRefreshUsage = async () => {
    try {
      const u = await refreshOverseasUsage();
      setStatus((s) => ({ has_key: s?.has_key ?? true, runs: s?.runs ?? [], usage: u }));
      flash('余额已刷新');
    } catch (e) {
      flash(e instanceof Error ? e.message : '查询失败');
    }
  };

  const usage = status?.usage;
  const runs = status?.runs ?? [];
  const sortOptions = mode === 'subreddit' ? SUBREDDIT_SORTS : mode === 'reddit-search' ? REDDIT_SORTS : ['latest', 'top'];

  return (
    <div className="page-scroll">
      <div className="page-head">
        <div>
          <h1 className="page-title"><IconFire size={21} /> 海外情报</h1>
          <p className="page-subtitle">
            走 Weir 官方接口取 X / Reddit 公开数据，不用登录、不开浏览器。按返回条数计费，
            默认写入「待做选题」，产物落在 <code style={{ margin: '0 4px' }}>outputs/_weir/</code>。
          </p>
        </div>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          {status === null
            ? <span className="badge">检查中…</span>
            : status.has_key
              ? <span className="badge badge-ok">Weir 已配置</span>
              : <span className="badge badge-warn">未配置 WEIR_API_KEY</span>}
          {usage && <span className="badge">余额 {usage.available} 积分</span>}
          <button className="btn btn-sm" onClick={onRefreshUsage} title="刷新余额" disabled={!status?.has_key}>
            <IconRefresh size={14} />
          </button>
        </div>
      </div>

      {/* 模式选择 */}
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', margin: '16px 0 4px' }}>
        {MODES.map((m) => (
          <button key={m.id} className={`chip ${mode === m.id ? 'active' : ''}`}
            onClick={() => onModeChange(m.id)}>{m.label}</button>
        ))}
      </div>
      <p style={{ color: 'var(--text-tertiary)', fontSize: 12.5, marginBottom: 14 }}>{active.hint}</p>

      {/* 参数表单 */}
      <div className="card" style={{ padding: 16 }}>
        <label className="field-label">
          {mode === 'x-user' ? 'X 账号（@handle 或数字 id）'
            : mode === 'subreddit' ? '子版块名（不带 r/）'
              : '搜索关键词'}
        </label>
        <input className="field" value={paramValue}
          onChange={(e) => {
            const v = e.target.value;
            if (mode === 'x-user') setUser(v);
            else if (mode === 'subreddit') setSubreddit(v);
            else setQuery(v);
          }}
          placeholder={active.ph} style={{ marginBottom: 12 }} />

        {mode === 'reddit-search' && (
          <>
            <label className="field-label">限定子版块（可选，不带 r/）</label>
            <input className="field" value={subreddit} onChange={(e) => setSubreddit(e.target.value)}
              placeholder="saas" style={{ marginBottom: 12 }} />
          </>
        )}

        <div style={{ display: 'flex', gap: 16, alignItems: 'flex-end', flexWrap: 'wrap' }}>
          <div style={{ width: 150 }}>
            <label className="field-label">最多抓多少条</label>
            <input className="field" type="number" min={1} max={100} value={limit}
              onChange={(e) => setLimit(e.target.value)} />
          </div>

          {mode === 'x-search' && (
            <div style={{ width: 120 }}>
              <label className="field-label">语言</label>
              <input className="field" value={lang} onChange={(e) => setLang(e.target.value)}
                placeholder="en / zh" />
            </div>
          )}

          {mode === 'x-search' && (
            <div style={{ width: 130 }}>
              <label className="field-label">最低点赞</label>
              <input className="field" type="number" min={0} value={minLikes}
                onChange={(e) => setMinLikes(e.target.value)} placeholder="0" />
            </div>
          )}

          {(mode === 'x-search' || mode === 'reddit-search' || mode === 'subreddit') && (
            <div style={{ width: 130 }}>
              <label className="field-label">排序</label>
              <select className="field" value={sort || sortOptions[0]} onChange={(e) => setSort(e.target.value)}>
                {sortOptions.map((s) => <option key={s} value={s}>{s}</option>)}
              </select>
            </div>
          )}

          {mode === 'reddit-search' && (
            <div style={{ width: 130 }}>
              <label className="field-label">时间窗</label>
              <select className="field" value={timeWindow} onChange={(e) => setTimeWindow(e.target.value)}>
                {TIME_WINDOWS.map((t) => <option key={t.id} value={t.id}>{t.label}</option>)}
              </select>
            </div>
          )}

          <label style={{ display: 'flex', alignItems: 'center', gap: 7, fontSize: 13, cursor: 'pointer' }}>
            <input type="checkbox" checked={push} onChange={(e) => setPush(e.target.checked)} />
            同时写入选题库
          </label>

          <div style={{ flex: 1 }} />
          <button className="btn btn-primary" disabled={!canRun} onClick={run}>
            {busy ? '采集中…' : '开始采集'}
          </button>
        </div>

        <p style={{ color: 'var(--text-tertiary)', fontSize: 12, marginTop: 10 }}>
          X 每条 1 积分、Reddit 每条 3 积分，另加每次调用 1 积分；失败调用不扣费。
          配额有限的账号建议先小 limit 试一次。
        </p>
      </div>

      {status && !status.has_key && (
        <div className="card" style={{ marginTop: 14, borderColor: 'var(--amber-soft)' }}>
          <div style={{ fontSize: 13.5 }}>
            还没配置 Weir API Key。去左下角
            <strong style={{ margin: '0 4px' }}>技能库 →「海外选题情报」</strong>
            里填写即可（写进项目根 <code>.env</code> 的
            <code style={{ margin: '0 4px' }}>WEIR_API_KEY</code>）；
            没有 key 的话到 <a href="https://weirapp.io/dashboard/keys" target="_blank" rel="noreferrer">weirapp.io</a> 生成。
          </div>
        </div>
      )}

      {err && (
        <div className="card" style={{ marginTop: 14, borderColor: 'var(--red-soft)', color: 'var(--red)' }}>
          {err}
        </div>
      )}

      {/* 结果 */}
      {res && (
        <div style={{ marginTop: 18 }}>
          <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', marginBottom: 14 }}>
            {[
              { label: '采集条数', value: String(res.count) },
              { label: '总点赞', value: fmtNum(res.summary.total_likes) },
              { label: '最高点赞', value: fmtNum(res.summary.max_likes) },
              { label: '本次扣费', value: res.credits ? `${res.credits.charged} 积分` : '—' },
            ].map((s) => (
              <div key={s.label} className="card" style={{ flex: '1 1 120px', padding: 14 }}>
                <div style={{ fontSize: 22, fontWeight: 600 }}>{s.value}</div>
                <div style={{ fontSize: 12.5, color: 'var(--text-secondary)', marginTop: 2 }}>{s.label}</div>
              </div>
            ))}
          </div>

          <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 10, flexWrap: 'wrap' }}>
            <a className="btn btn-sm" href={overseasDownloadUrl(res.file)} download>下载 JSON</a>
            <button className="btn btn-sm btn-ghost" onClick={() => setShowLog((v) => !v)}>
              {showLog ? '隐藏日志' : '查看日志'}
            </button>
            <span style={{ color: 'var(--text-tertiary)', fontSize: 12 }}>
              {res.file}{res.pushed ? ' · 已进待做选题' : ' · 未入库'}
            </span>
          </div>

          {showLog && (
            <pre style={{
              background: 'var(--surface-2, #111)', border: '1px solid var(--border)',
              borderRadius: 8, padding: 12, fontSize: 12, maxHeight: 200,
              overflow: 'auto', whiteSpace: 'pre-wrap',
            }}>{res.log || '（无日志）'}</pre>
          )}

          <div className="card" style={{ padding: 0, overflow: 'auto', maxHeight: 460 }}>
            <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13 }}>
              <thead>
                <tr style={{ position: 'sticky', top: 0, background: 'var(--surface-2, #16181d)' }}>
                  {['标题', '点赞', '评论', '转发', '作者', '发布时间', '链接'].map((h) => (
                    <th key={h} style={{
                      textAlign: 'left', padding: '9px 10px', fontWeight: 500,
                      color: 'var(--text-secondary)', fontSize: 12,
                      borderBottom: '1px solid var(--border)', whiteSpace: 'nowrap',
                    }}>{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {res.items.map((it, i) => {
                  const st = (it.stats ?? {}) as Record<string, unknown>;
                  const url = typeof it.url === 'string' ? it.url : '';
                  const author = String(it._author_name ?? '—');
                  const where = typeof it._community === 'string' && it._community ? `r/${it._community}` : author;
                  return (
                    <tr key={String(it.id ?? i)}>
                      <td style={{ padding: '8px 10px', borderBottom: '1px solid var(--border)', maxWidth: 320 }}>
                        <span style={{ display: 'block', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {String(it.title ?? '') || '（无标题）'}
                        </span>
                      </td>
                      <td style={{ padding: '8px 10px', borderBottom: '1px solid var(--border)', whiteSpace: 'nowrap' }}>{fmtNum(st.likes)}</td>
                      <td style={{ padding: '8px 10px', borderBottom: '1px solid var(--border)', whiteSpace: 'nowrap' }}>{fmtNum(st.comments)}</td>
                      <td style={{ padding: '8px 10px', borderBottom: '1px solid var(--border)', whiteSpace: 'nowrap' }}>{fmtNum(st.reposts)}</td>
                      <td style={{ padding: '8px 10px', borderBottom: '1px solid var(--border)', whiteSpace: 'nowrap', maxWidth: 150, overflow: 'hidden', textOverflow: 'ellipsis' }}>{where}</td>
                      <td style={{ padding: '8px 10px', borderBottom: '1px solid var(--border)', whiteSpace: 'nowrap', color: 'var(--text-secondary)', fontSize: 12 }}>{fmtTime(it.published)}</td>
                      <td style={{ padding: '8px 10px', borderBottom: '1px solid var(--border)', whiteSpace: 'nowrap' }}>
                        {url ? <a href={url} target="_blank" rel="noreferrer">打开</a> : '—'}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {res.truncated && (
            <p style={{ color: 'var(--text-tertiary)', fontSize: 12, marginTop: 8 }}>
              表格只预览前 300 条，完整数据请下载 JSON。
            </p>
          )}
        </div>
      )}

      {/* 历史记录 */}
      <div style={{ marginTop: 24 }}>
        <h2 style={{ fontSize: 15, marginBottom: 10, color: 'var(--text-secondary)' }}>
          采集记录（{runs.length}）
        </h2>
        {runs.length === 0 ? (
          <div className="card" style={{ color: 'var(--text-tertiary)', fontSize: 13 }}>
            还没有采集记录。选一个模式，点「开始采集」。
          </div>
        ) : (
          <div className="card" style={{ padding: 0, overflow: 'auto', maxHeight: 300 }}>
            <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13 }}>
              <thead>
                <tr style={{ background: 'var(--surface-2, #16181d)' }}>
                  {['类型', '对象', '条数', '时间', '操作'].map((h) => (
                    <th key={h} style={{
                      textAlign: 'left', padding: '9px 10px', fontWeight: 500,
                      color: 'var(--text-secondary)', fontSize: 12,
                      borderBottom: '1px solid var(--border)',
                    }}>{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {runs.map((r: OverseasRun) => (
                  <tr key={r.file}>
                    <td style={{ padding: '8px 10px', borderBottom: '1px solid var(--border)' }}>{r.kind}</td>
                    <td style={{ padding: '8px 10px', borderBottom: '1px solid var(--border)', maxWidth: 220, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{r.key || '—'}</td>
                    <td style={{ padding: '8px 10px', borderBottom: '1px solid var(--border)' }}>{r.count}</td>
                    <td style={{ padding: '8px 10px', borderBottom: '1px solid var(--border)', color: 'var(--text-secondary)', fontSize: 12, whiteSpace: 'nowrap' }}>{fmtTime(r.at)}</td>
                    <td style={{ padding: '8px 10px', borderBottom: '1px solid var(--border)', whiteSpace: 'nowrap' }}>
                      <a href={overseasDownloadUrl(r.file)} download>JSON</a>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {toast && <div className="toast ok"><span className="toast-icon">✓</span>{toast}</div>}
    </div>
  );
}
