import { useEffect, useState } from 'react';
import { readLink, reviewMaterial, saveArticle } from '../lib/api';
import type { LinkReadResult, TopicRef, MaterialReview } from '../lib/api';
import StoryReview from './StoryReview';

interface Props {
  topic: TopicRef;
  hasMessages: boolean;
  streaming: boolean;
  send: (label: string, prompt: string) => void;
}

const WEEK = 7 * 86400;
const labels = { translate: '翻译全文', create: '我决定继续创作并比稿' };

export default function MaterialCard({ topic, hasMessages, streaming, send }: Props) {
  const url = topic.url || '';
  const [report, setReport] = useState<MaterialReview>();
  const [reviewing, setReviewing] = useState(false);
  const [data, setData] = useState<LinkReadResult>();
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState('');
  const [needsRestart, setNeedsRestart] = useState(false);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState('');
  const [expanded, setExpanded] = useState(!hasMessages);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setBusy(true);
    setError('');
    readLink(url, { refresh: attempt > 0, withStats: false }).then(result => {
      if (cancelled) return;
      setNeedsRestart(!result.story_review);
      const video = result.kind === 'douyin' || result.kind === 'youtube';
      if (!result.ok || result.incomplete || !result.text?.trim() || !result.created ||
          (video && !result.transcript && !result.page_texts?.length)) {
        setError(result.error || result.warnings?.join(' ') || '未取得完整正文，请补充全文。');
        return;
      }
      setData(result);
      setReport(result.review);
    }).catch(e => { if (!cancelled) setError(String(e)); })
      .finally(() => { if (!cancelled) setBusy(false); });
    return () => { cancelled = true; };
  }, [url, attempt]);

  const expires = ((data?.created || 0) + WEEK) * 1000;
  useEffect(() => {
    if (!data) return;
    const timer = window.setTimeout(() => {
      setData(undefined);
      setReport(undefined);
      setError('缓存已过期，请重新读取原文。');
    }, Math.max(0, expires - Date.now()));
    return () => window.clearTimeout(timer);
  }, [data, expires]);

  const save = async () => {
    setBusy(true);
    setError('');
    try {
      setData(await saveArticle(url, topic.title, draft));
      setReport(undefined);
      setDraft('');
      setEditing(false);
      setExpanded(true);
    } catch (e) { setError(String(e)); }
    finally { setBusy(false); }
  };

  const prompt = (action: keyof typeof labels) => '[Easel原文]' + JSON.stringify({
    review_id: report?.review_id, title: topic.title, url, source: topic.source, note: topic.note, created: data?.created, action,
  });
  const review = async () => {
    if (!data?.created) return;
    setReviewing(true);
    setError('');
    setReport(undefined);
    setExpanded(false);
    try {
      const result = await reviewMaterial({ text: '', source_url: url, created: data.created });
      if (result.expires * 1000 > Date.now()) setReport(result);
    } catch (e) { setError(String(e)); }
    finally { setReviewing(false); }
  };
  const submit = (action: keyof typeof labels) => {
    setExpanded(false);
    send(labels[action] + ' · ' + topic.title + '\n' + url, prompt(action));
  };

  return <section className="card" style={{ padding: 16, marginBottom: 16, overflowWrap: 'anywhere' }}>
    <strong>{topic.title === '链接原文' ? data?.title || topic.title : topic.title}</strong>
    <div style={{ margin: '8px 0', fontSize: 13, color: 'var(--text-secondary)' }}>
      {/^https?:\/\//i.test(url) && <a href={url} target="_blank" rel="noreferrer">打开原链接 ↗</a>}
      {data && <> · {data.article_source === 'manual' ? '手动存入' : data.article_source === 'monid' ? 'Monid 正文' : data.cached ? '本地缓存' : '已缓存'} · {data.chars} 字 · {new Date(expires).toLocaleString()} 到期</>}
    </div>
    {needsRestart && <p role="alert">请双击桌面「Easel 工作台」加载新版后台，再回来审核或保存全文。</p>}
    {reviewing && <p role="status">正在核对原文、故事经过与观众心理…</p>}
    {report && data && <StoryReview report={report} />}
    {busy && <p role="status">{editing ? '正在保存…' : '正在读取原文…'}</p>}
    {error && <p role="alert">{error} {data ? '当前仍显示上次缓存的原文。' : '可以打开原链接，复制正文后点「粘贴全文」。'}</p>}
    {editing ? <textarea value={draft} onChange={e => setDraft(e.target.value)}
      placeholder="请粘贴完整原文，保留结尾和更新内容" rows={9} style={{ width: '100%', boxSizing: 'border-box' }} />
      : data && expanded && <div style={{ whiteSpace: 'pre-wrap', lineHeight: 1.85, marginBottom: 12 }}>{data.text}</div>}
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
      {editing ? <>
        <button className="btn btn-sm btn-primary" disabled={busy || !draft.trim()} onClick={save}>保存全文 7 天</button>
        <button className="btn btn-sm" disabled={busy} onClick={() => setEditing(false)}>取消</button>
      </> : <>
        {data && <>
          <button className="btn btn-sm" onClick={() => setExpanded(!expanded)}>{expanded ? '收起原文' : '展开原文'}</button>
          <button className="btn btn-sm" disabled={busy || reviewing || streaming || needsRestart} onClick={() => submit('translate')}>翻译全文</button>
          <button className="btn btn-sm btn-primary" disabled={busy || reviewing || streaming || needsRestart} onClick={() => void review()}>{report ? '重新审核创作价值' : '审核素材创作价值'}</button>
          {report && report.recommendation.grade !== '补充原文' && <button className={report.recommendation.grade === 'C' ? 'btn btn-sm' : 'btn btn-sm btn-primary'} disabled={busy || reviewing || streaming || needsRestart} onClick={() => submit('create')}>{report.recommendation.grade === 'C' ? '了解短板，仍要比稿' : labels.create}</button>}
        </>}
        <button className="btn btn-sm" disabled={busy || reviewing || streaming || needsRestart} onClick={() => setEditing(true)}>粘贴全文</button>
        <button className="btn btn-sm" disabled={busy || reviewing || streaming} onClick={() => { setReport(undefined); setAttempt(a => a + 1); }}>重新读取</button>
      </>}
    </div>
  </section>;
}
