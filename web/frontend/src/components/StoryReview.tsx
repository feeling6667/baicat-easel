import type { MaterialReview } from '../lib/api';

const level = { strong: '强', medium: '中', weak: '弱', not_applicable: '不适用' };
const status = { resolved: '已有结果', open: '选择未决', thin: '经过单薄', unclear: '经过不明' };

function Criteria({ title, rows }: { title: string; rows: MaterialReview['story'] }) {
  return <details>
    <summary>{title} · {rows.length} 项</summary>
    {rows.map(row => <div key={row.id} style={{ margin: '8px 0' }}>
      <strong>{row.label} · {level[row.level]}</strong>　{row.reason}
      {row.evidence.length > 0 && <div style={{ color: 'var(--text-secondary)' }}>{row.evidence.join(' / ')}</div>}
    </div>)}
  </details>;
}

export default function StoryReview({ report }: { report: MaterialReview }) {
  const { recommendation: rec, progression, audience, story, visual, factual_support: facts, completeness } = report;
  const drivers = audience.filter(row => row.level === 'strong');
  return <section aria-label="素材创作价值审核" style={{ lineHeight: 1.75, margin: '12px 0', overflowWrap: 'anywhere' }}>
    <strong>{rec.grade === '补充原文' ? rec.label : `${rec.grade} · ${rec.label}`}　{status[progression.status]}</strong>
    <div>{rec.reason}</div>
    {completeness.missing.length > 0 && <div>待补内容　{completeness.missing.join('、')}</div>}
    <div><b>值得保留</b>　{rec.best}</div>
    <div><b>最大短板</b>　{rec.weakest}</div>
    <div><b>放弃理由</b>　{rec.drop_reason}</div>
    <div><b>强互动动机</b>　{drivers.map(row => row.label).join('、') || '暂无明显强项'}</div>
    <div><b>编辑建议</b>　{rec.edit_advice}</div>
    <details>
      <summary>原文经过、可画场景与创作风险</summary>
      <div>{completeness.reason}</div>
      <div>{[progression.cause, progression.action, progression.response, progression.change].filter(Boolean).join(' → ')}</div>
      <div style={{ color: 'var(--text-secondary)' }}>{progression.evidence.join(' / ')}</div>
      <div>图文化潜力 · {level[visual.level]}　{visual.reason}</div>
      {visual.scenes.map((scene, i) => <div key={i}>{scene.description}　{scene.evidence.join(' / ')}</div>)}
      <div>原文支撑 · {level[facts.level]}　{facts.risk}</div>
      {facts.unsupported_elements.length > 0 && <div>缺乏依据　{facts.unsupported_elements.join('、')}</div>}
    </details>
    <Criteria title="故事性" rows={story} />
    <Criteria title="观众心理" rows={audience} />
    <small style={{ color: 'var(--text-secondary)' }}>审核模型 · {report.model}</small>
  </section>;
}
